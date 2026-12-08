"""Constants for the Blaze / Origin amplifier integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "blaze_amp"

DEFAULT_PORT = 7621
DEFAULT_SCAN_INTERVAL = timedelta(seconds=10)

# Physical channel ceiling across the supported models (8-channel PZc1008D is
# the largest). Discovery probes 1..MAX_OUTPUTS and keeps the ones that respond.
MAX_OUTPUTS = 8

# OUT-n.GAIN accepts a very wide range with no error (verified +30/-120 dB all
# accepted), so the integration clamps to a safe musical range before writing.
GAIN_MIN = -80.0
GAIN_MAX = 12.0
GAIN_STEP = 0.5

CLIP_LATCH_SECONDS = 30.0

# --- protocol parameter names --------------------------------------------
P_STATE = "SYSTEM.STATUS.STATE"
P_SIGNAL_IN = "SYSTEM.STATUS.SIGNAL_IN"
P_SIGNAL_OUT = "SYSTEM.STATUS.SIGNAL_OUT"

P_SERIAL = "SYSTEM.DEVICE.SERIAL"
P_MODEL = "SYSTEM.DEVICE.MODEL_NAME"
P_VENDOR = "SYSTEM.DEVICE.VENDOR_NAME"
P_FIRMWARE = "SYSTEM.DEVICE.FIRMWARE"
P_FIRMWARE_DATE = "SYSTEM.DEVICE.FIRMWARE_DATE"
P_MAC = "SYSTEM.DEVICE.MAC"
P_WIFI_MAC = "SYSTEM.DEVICE.WIFI_MAC"
P_API_VERSION = "API_VERSION"
P_DEVICE_NAME = "SETUP.SYSTEM.DEVICE_NAME"

P_DANTE_CLOCK = "SYSTEM.DANTE.CLOCK_STATE"
P_DANTE_RATE = "SYSTEM.DANTE.SAMPLE_RATE"
P_DANTE_IP = "SYSTEM.DANTE.IP"


def out_gain(n: int) -> str:
    return f"OUT-{n}.GAIN"


def out_mute(n: int) -> str:
    return f"OUT-{n}.MUTE"


def out_src(n: int) -> str:
    return f"OUT-{n}.SRC"


def out_mode(n: int) -> str:
    return f"OUT-{n}.OUTPUT_MODE"


# Output modes that drive one speaker from two channels: the odd (primary)
# channel takes over the next one, which keeps reporting stale settings that no
# longer affect the audio (verified live: OUT-3 BTL, OUT-4 still "8R"; the
# Blaze web UI greys output 4 out).
PAIRED_OUTPUT_MODES = frozenset({"BTL", "70V", "100V"})


def zone_name(letter: str) -> str:
    return f"ZONE-{letter}.NAME"
