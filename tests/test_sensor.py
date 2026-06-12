from __future__ import annotations

from homeassistant.helpers import entity_registry as er

SERIAL = "2542060703P00138"


def _eid(hass, key: str) -> str:
    return er.async_get(hass).async_get_entity_id("sensor", "blaze_amp", f"{SERIAL}_{key}")


async def test_diagnostic_sensors(hass, setup_integration):
    entry, client = await setup_integration()
    assert hass.states.get(_eid(hass, "power_state")).state == "standby"
    assert hass.states.get(_eid(hass, "dante_clock")).state == "LOCKED"
    assert hass.states.get(_eid(hass, "sample_rate")).state == "48000"
    assert hass.states.get(_eid(hass, "dante_ip")).state == "192.168.32.186"
