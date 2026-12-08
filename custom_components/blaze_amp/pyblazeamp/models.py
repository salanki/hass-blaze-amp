"""Data models for the Blaze/Origin amplifier client.

Plain dataclasses — the control protocol is a flat ``PARAM value`` line format,
so there is no JSON layer to validate.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AmpInfo:
    """Static device identity, read once at setup."""

    serial: str
    model_name: str
    vendor: str
    device_name: str | None = None
    firmware: str | None = None
    firmware_date: str | None = None
    mac: str | None = None
    wifi_mac: str | None = None
    api_version: str | None = None

    @property
    def is_origin(self) -> bool:
        """Origin (ProA) amps use bridge-tied outputs (odd channels only)."""
        return "origin" in self.vendor.lower() or self.model_name.upper().startswith(
            "PROA"
        )


@dataclass(frozen=True)
class OutputInfo:
    """Static per-output metadata, discovered once at setup.

    ``name`` is derived from the output's assigned zone (``OUT-n.SRC`` ->
    ``ZONE-<letter>.NAME``); ``active`` is True when that zone has a customized
    name (i.e. it is actually wired to a speaker), False for default ``Zone X``
    names.

    ``bridged_to`` is set when this channel is driven by the previous (odd)
    output in a two-channel mode (BTL / 70V / 100V); such an output is never
    active.
    """

    number: int
    zone: str | None
    zone_name: str | None
    name: str
    active: bool
    bridged_to: int | None = None


@dataclass
class OutputState:
    """Dynamic per-output state, refreshed each poll."""

    number: int
    gain: float | None = None
    mute: bool | None = None


@dataclass
class AmpStatus:
    """Dynamic amp state, refreshed each poll cycle."""

    state: str
    signal_in: bool | None = None
    signal_out: bool | None = None
    dante_clock: str | None = None
    sample_rate: int | None = None
    dante_ip: str | None = None
    outputs: dict[int, OutputState] = field(default_factory=dict)

    @property
    def is_on(self) -> bool:
        """True when the amp is powered on (not in standby)."""
        return self.state.strip().upper() == "ON"
