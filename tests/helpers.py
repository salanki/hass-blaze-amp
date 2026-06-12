"""Shared test data and an in-memory fake amplifier client."""

from __future__ import annotations

from typing import Any

# A realistic 8-channel Blaze (Kitchen-WineRoom) parameter snapshot. Outputs map
# to four named (active) zones A/C/E/G; B/D/F/H keep default names (unused).
BLAZE_PARAMS: dict[str, str] = {
    "SYSTEM.DEVICE.SERIAL": "PZC1008D00000001",
    "SYSTEM.DEVICE.MODEL_NAME": "PowerZone Connect 1008D",
    "SYSTEM.DEVICE.VENDOR_NAME": "Blaze Audio",
    "SYSTEM.DEVICE.FIRMWARE": "1.8.2",
    "SYSTEM.DEVICE.FIRMWARE_DATE": "Jun 12 2025 11:58:27",
    "SYSTEM.DEVICE.MAC": "DE:AD:BE:EF:00:01",
    "SYSTEM.DEVICE.WIFI_MAC": "DE:AD:BE:EF:00:02",
    "API_VERSION": "1.5",
    "SETUP.SYSTEM.DEVICE_NAME": "Blaze Kitchen-WineRoom",
    "SYSTEM.STATUS.STATE": "STANDBY",
    "SYSTEM.STATUS.SIGNAL_IN": "OFF",
    "SYSTEM.STATUS.SIGNAL_OUT": "OFF",
    "SYSTEM.DANTE.CLOCK_STATE": "LOCKED",
    "SYSTEM.DANTE.SAMPLE_RATE": "48000",
    "SYSTEM.DANTE.IP": "192.168.32.186",
    "ZONE-A.NAME": "Kitchen Left",
    "ZONE-B.NAME": "Zone B",
    "ZONE-C.NAME": "Kitchen Right",
    "ZONE-D.NAME": "Zone D",
    "ZONE-E.NAME": "Kitchen SS Spkr",
    "ZONE-F.NAME": "Zone F",
    "ZONE-G.NAME": "Wine Room",
    "ZONE-H.NAME": "Zone H",
}
for _n, _src in {1: "A", 2: "A", 3: "A", 4: "C", 5: "E", 6: "E", 7: "G", 8: "G"}.items():
    BLAZE_PARAMS[f"OUT-{_n}.GAIN"] = "-8.00"
    BLAZE_PARAMS[f"OUT-{_n}.MUTE"] = "0"
    BLAZE_PARAMS[f"OUT-{_n}.SRC"] = _src

# A 2-output Origin (ProA1200.2D): odd channel carries gain, even is bridge-tied.
ORIGIN_PARAMS: dict[str, str] = {
    "SYSTEM.DEVICE.SERIAL": "ORIGIN00001",
    "SYSTEM.DEVICE.MODEL_NAME": "ProA1200.2D",
    "SYSTEM.DEVICE.VENDOR_NAME": "Origin",
    "SYSTEM.DEVICE.FIRMWARE": "1.8.2",
    "API_VERSION": "1.5",
    "SETUP.SYSTEM.DEVICE_NAME": "Origin Backyard",
    "SYSTEM.STATUS.STATE": "STANDBY",
    "SYSTEM.STATUS.SIGNAL_IN": "OFF",
    "SYSTEM.STATUS.SIGNAL_OUT": "OFF",
    "ZONE-A.NAME": "Backyard",
    "ZONE-B.NAME": "Zone B",
    "OUT-1.GAIN": "8.00",
    "OUT-1.MUTE": "0",
    "OUT-1.SRC": "A",
    "OUT-2.GAIN": "0.00",
    "OUT-2.MUTE": "0",
    "OUT-2.SRC": "A",
}


class FakeClient:
    """In-memory amplifier: serves GETs from a param dict, mutates on SET."""

    def __init__(self, params: dict[str, str] | None = None, **_: Any) -> None:
        self.params = dict(params if params is not None else BLAZE_PARAMS)
        self.commands: list[str] = []
        self.sets: list[tuple[str, str]] = []
        self._clip: dict[int, bool] = {}
        self.clip_callback = None
        self.closed = False

    @property
    def host(self) -> str:
        return "fake"

    async def async_get(self, params):
        return {p: self.params[p] for p in params if p in self.params}

    async def async_get_one(self, param):
        return self.params.get(param)

    async def async_set(self, param, value):
        self.params[param] = str(value)
        self.sets.append((param, str(value)))

    async def async_command(self, verb):
        self.commands.append(verb)
        if verb == "POWER_ON":
            self.params["SYSTEM.STATUS.STATE"] = "ON"
        elif verb == "POWER_OFF":
            self.params["SYSTEM.STATUS.STATE"] = "STANDBY"

    async def async_power_on(self):
        await self.async_command("POWER_ON")

    async def async_power_off(self):
        await self.async_command("POWER_OFF")

    async def async_set_output_gain(self, output, gain_db):
        await self.async_set(f"OUT-{output}.GAIN", f"{gain_db:.2f}")

    async def async_set_output_mute(self, output, mute):
        await self.async_set(f"OUT-{output}.MUTE", "1" if mute else "0")

    async def async_start_clip_subscription(self, callback):
        self.clip_callback = callback

    def clip_active(self, output):
        return self._clip.get(output, False)

    def fire_clip(self, output):
        self._clip[output] = True
        if self.clip_callback is not None:
            self.clip_callback()

    async def async_close(self):
        self.closed = True
