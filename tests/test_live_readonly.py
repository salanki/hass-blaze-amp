"""Live, read-only tests against a real Blaze / Origin amplifier.

These tests are:
- **read-only** — only GET/SUBSCRIBE; never SET, POWER_ON, or POWER_OFF.
- **opt-in** — excluded by default via the ``live`` marker. Run with
  ``pytest -m live`` (or ``make test-live``).
- **driven by env vars** — skipped cleanly if ``BLAZE_AMP_HOST`` is unset.
- **shape-only** — assert types/shapes, not specific serials or addresses.

Environment variables:
    BLAZE_AMP_HOST   (required) amplifier IP / hostname
    BLAZE_AMP_PORT   (optional) control port, defaults to 7621
"""

from __future__ import annotations

import os

import pytest

from custom_components.blaze_amp.const import (
    P_MODEL,
    P_SERIAL,
    P_STATE,
    P_VENDOR,
)
from custom_components.blaze_amp.coordinator import async_discover
from custom_components.blaze_amp.pyblazeamp import DEFAULT_PORT, BlazeAmpClient

pytestmark = [
    pytest.mark.live,
    pytest.mark.parametrize("expected_lingering_timers", [True]),
    pytest.mark.parametrize("expected_lingering_tasks", [True]),
]


def _client() -> BlazeAmpClient:
    host = os.environ.get("BLAZE_AMP_HOST")
    if not host:
        pytest.skip("BLAZE_AMP_HOST not set")
    port = int(os.environ.get("BLAZE_AMP_PORT", DEFAULT_PORT))
    return BlazeAmpClient(host, port)


async def test_identity_and_state_readable():
    client = _client()
    try:
        data = await client.async_get([P_SERIAL, P_MODEL, P_VENDOR, P_STATE])
    finally:
        await client.async_close()
    assert data.get(P_SERIAL)
    assert data.get(P_MODEL)
    assert data.get(P_STATE) in {"ON", "STANDBY"}


async def test_output_mode_readable():
    client = _client()
    try:
        data = await client.async_get(["OUT-1.OUTPUT_MODE"])
    finally:
        await client.async_close()
    mode = data.get("OUT-1.OUTPUT_MODE")
    if mode is None:
        # Older firmware has no OUTPUT_MODE; discovery then pairs nothing.
        pytest.skip("amp firmware has no OUT-n.OUTPUT_MODE register")
    assert mode in {"OFF", "4R", "8R", "70V", "100V", "BTL"}


async def test_discovery_finds_outputs():
    client = _client()
    try:
        info, outputs = await async_discover(client)
    finally:
        await client.async_close()
    assert info.serial
    assert info.api_version
    # At least one physical output channel should be present.
    assert len(outputs) >= 1
