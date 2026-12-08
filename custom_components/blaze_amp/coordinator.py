"""Discovery and polling for a single Blaze / Origin amplifier."""

from __future__ import annotations

import logging
from dataclasses import replace

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_OUTPUTS,
    P_API_VERSION,
    P_DANTE_CLOCK,
    P_DANTE_IP,
    P_DANTE_RATE,
    P_DEVICE_NAME,
    P_FIRMWARE,
    P_FIRMWARE_DATE,
    P_MAC,
    P_MODEL,
    P_SERIAL,
    P_SIGNAL_IN,
    P_SIGNAL_OUT,
    P_STATE,
    P_VENDOR,
    P_WIFI_MAC,
    P_ZONE_COUNT,
    ZONE_LETTERS,
    out_gain,
    out_mute,
    out_src,
    zone_gain,
    zone_gain_max,
    zone_gain_min,
    zone_gpio_vc,
    zone_mute,
    zone_mute_enable,
    zone_name,
    zone_stereo,
)
from .pyblazeamp import (
    AmpInfo,
    AmpStatus,
    BlazeAmpClient,
    BlazeAmpConnectionError,
    OutputInfo,
    OutputState,
    ZoneInfo,
    ZoneState,
    to_bool,
    to_float,
    to_int,
)

_LOGGER = logging.getLogger(__name__)


def _is_default_zone_name(letter: str, name: str | None) -> bool:
    """True when a zone still carries its factory ``Zone X`` name (= unused)."""
    return not name or name.strip().upper() == f"ZONE {letter}".upper()


def _signal_present(value: str | None) -> bool | None:
    """SIGNAL_IN/OUT report ``"SIGNAL"`` when audio is present, ``"OFF"`` when not.

    Returns None (unknown) when the value is missing rather than a misleading
    "no signal".
    """
    if value is None:
        return None
    return value.strip().upper() not in ("OFF", "NONE", "", "0")


async def async_discover(client: BlazeAmpClient) -> tuple[AmpInfo, list[OutputInfo]]:
    """Read static identity and the active-output map once at setup."""
    ident = await client.async_get(
        [
            P_SERIAL,
            P_MODEL,
            P_VENDOR,
            P_DEVICE_NAME,
            P_FIRMWARE,
            P_FIRMWARE_DATE,
            P_MAC,
            P_WIFI_MAC,
            P_API_VERSION,
        ]
    )
    serial = ident.get(P_SERIAL)
    if not serial:
        raise BlazeAmpConnectionError("amplifier did not return a serial number")

    info = AmpInfo(
        serial=serial,
        model_name=ident.get(P_MODEL, "Amplifier"),
        vendor=ident.get(P_VENDOR, "Blaze Audio"),
        device_name=ident.get(P_DEVICE_NAME),
        firmware=ident.get(P_FIRMWARE),
        firmware_date=ident.get(P_FIRMWARE_DATE),
        mac=ident.get(P_MAC),
        wifi_mac=ident.get(P_WIFI_MAC),
        api_version=ident.get(P_API_VERSION),
    )

    # Probe which physical output channels exist.
    gains = await client.async_get([out_gain(n) for n in range(1, MAX_OUTPUTS + 1)])
    channels = sorted(
        n for n in range(1, MAX_OUTPUTS + 1) if out_gain(n) in gains
    )
    # Origin (ProA) outputs are bridge-tied: only odd channels carry gain.
    if info.is_origin:
        channels = [n for n in channels if n % 2 == 1]

    # Resolve each output's zone assignment and that zone's display name.
    srcs = await client.async_get([out_src(n) for n in channels])
    letters = sorted({srcs[out_src(n)] for n in channels if out_src(n) in srcs})
    zone_names = await client.async_get([zone_name(letter) for letter in letters])

    outputs: list[OutputInfo] = []
    for n in channels:
        letter = srcs.get(out_src(n))
        zname = zone_names.get(zone_name(letter)) if letter else None
        active = letter is not None and not _is_default_zone_name(letter, zname)
        display = zname if active else f"Output {n}"
        outputs.append(
            OutputInfo(
                number=n,
                zone=letter,
                zone_name=zname,
                name=display or f"Output {n}",
                active=active,
            )
        )

    _disambiguate_names(outputs)
    return info, outputs


def _disambiguate_names(outputs: list[OutputInfo]) -> None:
    """Append the channel number when several outputs share one zone name."""
    seen: dict[str, int] = {}
    for o in outputs:
        seen[o.name] = seen.get(o.name, 0) + 1
    for o in outputs:
        if seen[o.name] > 1:
            object.__setattr__(o, "name", f"{o.name} (out {o.number})")


def _group_zones(
    letters: list[str], stereo: dict[str, bool]
) -> list[tuple[str, ...]]:
    """Group zones into stereo-linked pairs and standalone zones, in order.

    ``ZONE-x.STEREO`` links a zone with the *next* zone. A zone already taken
    as the second half of a pair is skipped, so an amp that reports
    ``STEREO=1`` on both zones of a pair still yields one ``(A, B)`` group.
    """
    groups: list[tuple[str, ...]] = []
    i = 0
    while i < len(letters):
        letter = letters[i]
        if stereo.get(letter) and i + 1 < len(letters):
            groups.append((letter, letters[i + 1]))
            i += 2
        else:
            groups.append((letter,))
            i += 1
    return groups


def _pair_name(group: tuple[str, ...], names: dict[str, str]) -> str:
    """Entity name for a zone or stereo pair.

    Zones in a pair that still carry their default ``Zone X`` name are left
    out: on a live 4008 the linked partner is dormant (all outputs point at the
    primary) and keeps its default name. If every zone is default-named, the
    primary's name is used.
    """
    resolved = [names.get(x) or f"Zone {x}" for x in group]
    custom = [
        n for x, n in zip(group, resolved, strict=True)
        if not _is_default_zone_name(x, n)
    ]
    return " + ".join(custom) if custom else resolved[0]


async def async_discover_zones(
    client: BlazeAmpClient, outputs: list[OutputInfo]
) -> list[ZoneInfo]:
    """Discover the zones (or stereo-linked zone pairs) the active outputs use."""
    count = to_int(await client.async_get_one(P_ZONE_COUNT))
    if count is not None and count > 0:
        letters = list(ZONE_LETTERS[:count])
        regs = await client.async_get(
            [zone_name(x) for x in letters] + [zone_stereo(x) for x in letters]
        )
    else:
        # No ZONE.COUNT: probe every possible zone and keep the ones that exist.
        regs = await client.async_get(
            [zone_name(x) for x in ZONE_LETTERS]
            + [zone_stereo(x) for x in ZONE_LETTERS]
        )
        letters = [x for x in ZONE_LETTERS if zone_name(x) in regs]

    stereo = {x: bool(to_bool(regs.get(zone_stereo(x)))) for x in letters}
    used = {o.zone for o in outputs if o.active and o.zone}

    zones: list[ZoneInfo] = []
    for group in _group_zones(letters, stereo):
        if not used.intersection(group):
            continue
        names = {x: regs[zone_name(x)] for x in group if zone_name(x) in regs}
        zones.append(
            ZoneInfo(letter=group[0], letters=group, name=_pair_name(group, names))
        )

    # Two groups with the same name would give indistinguishable entities;
    # suffix the primary zone letter, as outputs get "(out n)".
    counts: dict[str, int] = {}
    for z in zones:
        counts[z.name] = counts.get(z.name, 0) + 1
    return [
        replace(z, name=f"{z.name} (zone {z.letter})") if counts[z.name] > 1 else z
        for z in zones
    ]


class BlazeAmpCoordinator(DataUpdateCoordinator[AmpStatus]):
    """Polls amp state; owns the client and its clip subscription."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: BlazeAmpClient,
        info: AmpInfo,
        outputs: list[OutputInfo],
        zones: list[ZoneInfo],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{info.serial}",
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self.info = info
        self.outputs = outputs
        self._exposed = [o for o in outputs if o.active]
        self.zones = zones

    @property
    def exposed_outputs(self) -> list[OutputInfo]:
        """Active outputs that get gain/mute/clip entities."""
        return self._exposed

    @property
    def exposed_zones(self) -> list[ZoneInfo]:
        """Zones (or stereo pairs) that get zone gain/mute entities."""
        return self.zones

    async def _async_update_data(self) -> AmpStatus:
        params = [P_STATE, P_SIGNAL_IN, P_SIGNAL_OUT, P_DANTE_CLOCK, P_DANTE_RATE, P_DANTE_IP]
        for o in self._exposed:
            params.append(out_gain(o.number))
            params.append(out_mute(o.number))
        for z in self.zones:
            params.extend(
                reg(z.letter)
                for reg in (
                    zone_gain,
                    zone_mute,
                    zone_gain_min,
                    zone_gain_max,
                    zone_gpio_vc,
                    zone_mute_enable,
                )
            )
        try:
            data = await self.client.async_get(params)
        except BlazeAmpConnectionError as err:
            raise UpdateFailed(str(err)) from err

        outputs = {
            o.number: OutputState(
                number=o.number,
                gain=to_float(data.get(out_gain(o.number))),
                mute=to_bool(data.get(out_mute(o.number))),
            )
            for o in self._exposed
        }
        zones = {
            z.letter: ZoneState(
                letter=z.letter,
                gain=to_float(data.get(zone_gain(z.letter))),
                mute=to_bool(data.get(zone_mute(z.letter))),
                gain_min=to_float(data.get(zone_gain_min(z.letter))),
                gain_max=to_float(data.get(zone_gain_max(z.letter))),
                gpio_vc=to_int(data.get(zone_gpio_vc(z.letter))),
                mute_enable=to_bool(data.get(zone_mute_enable(z.letter))),
            )
            for z in self.zones
        }
        return AmpStatus(
            state=data.get(P_STATE, "UNKNOWN"),
            signal_in=_signal_present(data.get(P_SIGNAL_IN)),
            signal_out=_signal_present(data.get(P_SIGNAL_OUT)),
            dante_clock=data.get(P_DANTE_CLOCK),
            sample_rate=to_int(data.get(P_DANTE_RATE)),
            dante_ip=data.get(P_DANTE_IP),
            outputs=outputs,
            zones=zones,
        )

    def apply_optimistic_output(self, output: int, **fields: object) -> None:
        """Reflect a just-issued output change immediately (no in-place mutation)."""
        data = self.data
        if data is None or output not in data.outputs:
            return
        new_outputs = dict(data.outputs)
        new_outputs[output] = replace(new_outputs[output], **fields)
        self.async_set_updated_data(replace(data, outputs=new_outputs))

    def apply_optimistic_zone(self, letter: str, **fields: object) -> None:
        """Reflect a just-issued zone change immediately (no in-place mutation)."""
        data = self.data
        if data is None or letter not in data.zones:
            return
        new_zones = dict(data.zones)
        new_zones[letter] = replace(new_zones[letter], **fields)
        self.async_set_updated_data(replace(data, zones=new_zones))
