from __future__ import annotations

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

SERIAL = "PZC1008D00000001"


def _entity_id(hass, key: str) -> str:
    return er.async_get(hass).async_get_entity_id("switch", "blaze_amp", f"{SERIAL}_{key}")


async def test_power_switch_reflects_state_and_toggles(hass, setup_integration):
    entry, client = await setup_integration()
    eid = _entity_id(hass, "power")
    assert hass.states.get(eid).state == STATE_OFF

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": eid}, blocking=True
    )
    assert "POWER_ON" in client.commands
    assert hass.states.get(eid).state == STATE_ON

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": eid}, blocking=True
    )
    assert "POWER_OFF" in client.commands
    assert hass.states.get(eid).state == STATE_OFF


async def test_mute_switch_sets_output(hass, setup_integration):
    entry, client = await setup_integration()
    eid = _entity_id(hass, "out_4_mute")
    assert hass.states.get(eid).state == STATE_OFF

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": eid}, blocking=True
    )
    assert ("OUT-4.MUTE", "1") in client.sets
    assert hass.states.get(eid).state == STATE_ON


async def test_unload_closes_client(hass, setup_integration):
    entry, client = await setup_integration()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert client.closed is True


async def test_power_unknown_state_is_unknown_not_off(hass, setup_integration):
    from .helpers import BLAZE_PARAMS

    params = dict(BLAZE_PARAMS)
    params["SYSTEM.STATUS.STATE"] = "INITIALIZING"
    entry, client = await setup_integration(params)
    # Unexpected state must read 'unknown', never a misleading 'off'.
    assert hass.states.get(_entity_id(hass, "power")).state == "unknown"


async def test_entities_unavailable_after_poll_failure(hass, setup_integration):
    from custom_components.blaze_amp.pyblazeamp import BlazeAmpConnectionError

    entry, client = await setup_integration()
    eid = _entity_id(hass, "power")
    assert hass.states.get(eid).state != "unavailable"

    async def _boom(_params):
        raise BlazeAmpConnectionError("down")

    client.async_get = _boom
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unavailable"


async def _switch(hass, service: str, eid: str) -> None:
    await hass.services.async_call("switch", service, {"entity_id": eid}, blocking=True)


async def test_zone_mute_switch_toggles(hass, setup_integration):
    _, client = await setup_integration()
    eid = _entity_id(hass, "zone_a_mute")
    st = hass.states.get(eid)
    assert st.state == STATE_OFF
    assert st.attributes["friendly_name"].endswith(
        "Kitchen Left + Kitchen Right zone mute"
    )
    assert er.async_get(hass).async_get(eid).entity_category == EntityCategory.CONFIG

    await _switch(hass, "turn_on", eid)
    assert ("ZONE-A.MUTE", "1") in client.sets
    assert hass.states.get(eid).state == STATE_ON

    await _switch(hass, "turn_off", eid)
    assert ("ZONE-A.MUTE", "0") in client.sets
    assert hass.states.get(eid).state == STATE_OFF


async def test_zone_mute_disabled_rejects_without_sending(
    hass, setup_integration, blaze_params
):
    blaze_params["ZONE-G.MUTE_ENABLE"] = "0"
    _, client = await setup_integration(blaze_params)
    eid = _entity_id(hass, "zone_g_mute")
    with pytest.raises(HomeAssistantError, match="mute is disabled"):
        await _switch(hass, "turn_on", eid)
    assert "ZONE-G.MUTE" not in dict(client.sets)


async def test_zone_mute_amp_rejects_disabled(hass, setup_integration):
    _, client = await setup_integration()
    client.fail_sets["ZONE-G.MUTE"] = "E128"
    eid = _entity_id(hass, "zone_g_mute")
    with pytest.raises(HomeAssistantError, match="mute is disabled"):
        await _switch(hass, "turn_on", eid)
    assert hass.states.get(eid).state == STATE_OFF
