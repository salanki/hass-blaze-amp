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
    PAIRED_OUTPUT_MODES,
    ZONE_LETTERS,
    out_gain,
    out_mode,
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

    modes = await client.async_get([out_mode(n) for n in channels if n % 2 == 1])
    bridged = _bridged_partners(channels, modes)
    takes_over = {primary: partner for partner, primary in bridged.items()}

    outputs: list[OutputInfo] = []
    for n in channels:
        letter = srcs.get(out_src(n))
        zname = zone_names.get(zone_name(letter)) if letter else None
        active = (
            letter is not None
            and not _is_default_zone_name(letter, zname)
            and n not in bridged
        )
        display = zname if active else f"Output {n}"
        outputs.append(
            OutputInfo(
                number=n,
                zone=letter,
                zone_name=zname,
                name=display or f"Output {n}",
                active=active,
                bridged_to=bridged.get(n),
                takes_over=takes_over.get(n),
            )
        )

    _disambiguate_names(outputs)
    return info, outputs


def _bridged_partners(channels: list[int], modes: dict[str, str]) -> dict[int, int]:
    """Map each output taken over by its partner to that partner's number.

    An odd (primary) output in a two-channel mode (BTL / 70V / 100V) takes over
    the next channel. The primary's mode alone confirms that, so the partner
    is in this map (and in the primary's ``takes_over``) even if it didn't
    answer the gain probe; the discovered ``outputs`` list only holds channels
    that did, so anything acting on partners must start from ``takes_over``.
    Even outputs are never
    primaries, whatever they report, and firmware without ``OUTPUT_MODE``
    pairs nothing.
    """
    return {
        n + 1: n
        for n in channels
        if n % 2 == 1
        and n + 1 <= MAX_OUTPUTS
        and (modes.get(out_mode(n)) or "").strip().upper() in PAIRED_OUTPUT_MODES
    }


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

    Stereo pairs are fixed in hardware: A/B, C/D, E/F, G/H (``STEREO`` exists
    only on A, C, E and G on a live 4008). ``ZONE-x.STEREO`` on a pair's first
    zone links it with its partner; it never links across pairs, so a missing
    B can't make A pair with C, and ``STEREO=1`` on a second zone is ignored.
    """
    groups: list[tuple[str, ...]] = []
    taken: set[str] = set()
    for letter in letters:
        if letter in taken:
            continue
        idx = ZONE_LETTERS.find(letter)
        partner = (
            ZONE_LETTERS[idx + 1]
            if idx >= 0 and idx % 2 == 0 and idx + 1 < len(ZONE_LETTERS)
            else None
        )
        if partner is not None and stereo.get(letter) and partner in letters:
            groups.append((letter, partner))
            taken.add(partner)
        else:
            groups.append((letter,))
    return groups


def _pair_name(
    group: tuple[str, ...], names: dict[str, str], used: set[str]
) -> str:
    """Entity name for a zone or stereo pair.

    Joins the custom names of the primary and of any partner that an exposed
    output is routed to. On a live 4008 the linked partner is dormant (all
    outputs point at the primary), and it may keep its default ``Zone X`` name
    or an old custom label; either way it is left out. If no zone qualifies,
    the primary's name is used.
    """
    resolved = [names.get(x) or f"Zone {x}" for x in group]
    custom = [
        n
        for x, n in zip(group, resolved, strict=True)
        if not _is_default_zone_name(x, n) and (x == group[0] or x in used)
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
        stereo = {x: bool(to_bool(regs.get(zone_stereo(x)))) for x in letters}
        groups = _group_zones(letters, stereo)
    else:
        # No ZONE.COUNT: probe every possible zone. Resolve the fixed hardware
        # pairs first, then keep groups whose primary answered, so a zone the
        # probe missed can't shift the pairing.
        regs = await client.async_get(
            [zone_name(x) for x in ZONE_LETTERS]
            + [zone_stereo(x) for x in ZONE_LETTERS]
        )
        stereo = {x: bool(to_bool(regs.get(zone_stereo(x)))) for x in ZONE_LETTERS}
        groups = [
            g
            for g in _group_zones(list(ZONE_LETTERS), stereo)
            if zone_name(g[0]) in regs
        ]

    used = {o.zone for o in outputs if o.active and o.zone}

    zones: list[ZoneInfo] = []
    for group in groups:
        if not used.intersection(group):
            continue
        names = {x: regs[zone_name(x)] for x in group if zone_name(x) in regs}
        zones.append(
            ZoneInfo(
                letter=group[0], letters=group, name=_pair_name(group, names, used)
            )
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


async def _async_unprobed_partners(
    client: BlazeAmpClient, outputs: list[OutputInfo]
) -> list[OutputInfo]:
    """Inactive OutputInfos for confirmed partners that discovery never probed.

    Only used to find zones the partner used to serve; never polled or exposed.
    """
    known = {o.number for o in outputs}
    pairs = [
        (o.number, o.takes_over)
        for o in outputs
        if o.takes_over is not None and o.takes_over not in known
    ]
    if not pairs:
        return []
    srcs = await client.async_get([out_src(p) for _, p in pairs])
    letters = {srcs[out_src(p)] for _, p in pairs if srcs.get(out_src(p))}
    names = (
        await client.async_get([zone_name(letter) for letter in letters])
        if letters
        else {}
    )
    found: list[OutputInfo] = []
    for primary, partner in pairs:
        letter = srcs.get(out_src(partner))
        if not letter:
            continue
        found.append(
            OutputInfo(
                number=partner,
                zone=letter,
                zone_name=names.get(zone_name(letter)),
                name=f"Output {partner}",
                active=False,
                bridged_to=primary,
            )
        )
    return found


async def async_zones_lost_to_bridges(
    client: BlazeAmpClient, outputs: list[OutputInfo], zones: list[ZoneInfo]
) -> list[str]:
    """Primary letters of zones dropped only because their outputs are bridged.

    A bridged partner would have been active (its zone has a custom name), so
    before the bridge its zone had gain/mute entities. Re-run zone discovery
    with those partners counted as active; any zone that only appears then
    lost its last active output to a confirmed bridge. Zones still served by
    another output are in ``zones`` and are never returned.

    Partners come from each primary's ``takes_over``, the one source that
    doesn't depend on the partner answering the gain probe. A partner missing
    from ``outputs`` has its route (``SRC``) and zone name read here; if the
    route can't be read, nothing is guessed.
    """
    candidates = outputs + await _async_unprobed_partners(client, outputs)
    partners = {
        o.number
        for o in candidates
        if o.bridged_to is not None
        and o.zone
        and not _is_default_zone_name(o.zone, o.zone_name)
    }
    if not partners:
        return []
    as_before = [
        replace(o, active=True) if o.number in partners else o for o in candidates
    ]
    kept = {z.letter for z in zones}
    return [
        z.letter
        for z in await async_discover_zones(client, as_before)
        if z.letter not in kept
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
