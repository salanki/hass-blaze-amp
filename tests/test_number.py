from __future__ import annotations

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

SERIAL = "PZC1008D00000001"


def _gain_eid(hass, n: int) -> str:
    return er.async_get(hass).async_get_entity_id(
        "number", "blaze_amp", f"{SERIAL}_out_{n}_gain"
    )


async def test_gain_number_value_and_set(hass, setup_integration):
    entry, client = await setup_integration()
    eid = _gain_eid(hass, 1)
    assert float(hass.states.get(eid).state) == -8.0

    await hass.services.async_call(
        "number", "set_value", {"entity_id": eid, "value": -4.0}, blocking=True
    )
    assert ("OUT-1.GAIN", "-4.00") in client.sets
    assert float(hass.states.get(eid).state) == -4.0


async def test_gain_out_of_range_rejected(hass, setup_integration):
    from homeassistant.exceptions import ServiceValidationError

    entry, client = await setup_integration()
    eid = _gain_eid(hass, 1)
    # The slider is bounded to a safe musical range; HA rejects out-of-range
    # values at the service layer so an unsafe gain never reaches the amp.
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": eid, "value": 50.0}, blocking=True
        )
    assert "OUT-1.GAIN" not in dict(client.sets)


def _zone_gain_eid(hass, letter: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "number", "blaze_amp", f"{SERIAL}_zone_{letter}_gain"
    )


async def _set(hass, eid: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": eid, "value": value}, blocking=True
    )


async def test_zone_gain_entity_name_value_and_set(hass, setup_integration):
    _, client = await setup_integration()
    eid = _zone_gain_eid(hass, "a")
    st = hass.states.get(eid)
    assert st.attributes["friendly_name"].endswith(
        "Kitchen Left + Kitchen Right zone gain"
    )
    assert float(st.state) == -20.0

    await _set(hass, eid, -10.0)
    assert ("ZONE-A.GAIN", "-10.00") in client.sets
    assert float(hass.states.get(eid).state) == -10.0
    # Zone gain sits under Configuration (user's choice); zone mute is a control.
    assert er.async_get(hass).async_get(eid).entity_category == EntityCategory.CONFIG
    # The secondary zone of a stereo pair gets no entity of its own.
    assert _zone_gain_eid(hass, "b") is None


async def test_zone_gain_uses_zone_limits(hass, setup_integration, blaze_params):
    blaze_params["ZONE-G.GAIN_MAX"] = "-6.00"
    blaze_params["ZONE-G.GAIN_MIN"] = "-40.00"
    await setup_integration(blaze_params)
    st = hass.states.get(_zone_gain_eid(hass, "g"))
    assert st.attributes["min"] == -40.0
    assert st.attributes["max"] == -6.0


async def test_zone_gain_limits_fallback(hass, setup_integration, blaze_params):
    del blaze_params["ZONE-G.GAIN_MAX"]
    del blaze_params["ZONE-G.GAIN_MIN"]
    await setup_integration(blaze_params)
    st = hass.states.get(_zone_gain_eid(hass, "g"))
    assert st.attributes["min"] == -80.0
    assert st.attributes["max"] == 0.0


async def test_zone_gain_gpio_locked_rejects_without_sending(
    hass, setup_integration, blaze_params
):
    blaze_params["ZONE-E.GPIO_VC"] = "1"
    _, client = await setup_integration(blaze_params)
    eid = _zone_gain_eid(hass, "e")
    assert float(hass.states.get(eid).state) == -20.0  # still shown
    with pytest.raises(HomeAssistantError, match="wall volume control"):
        await _set(hass, eid, -5.0)
    assert "ZONE-E.GAIN" not in dict(client.sets)


async def test_zone_gain_amp_rejects_gpio(hass, setup_integration):
    _, client = await setup_integration()
    client.fail_sets["ZONE-E.GAIN"] = "E126"
    eid = _zone_gain_eid(hass, "e")
    with pytest.raises(HomeAssistantError, match="wall volume control"):
        await _set(hass, eid, -5.0)
    assert float(hass.states.get(eid).state) == -20.0  # no optimistic change


async def test_output_gain_entities_unchanged(hass, setup_integration):
    await setup_integration()
    eid = _gain_eid(hass, 4)
    assert eid is not None
    assert hass.states.get(eid).attributes["max"] == 12.0
    assert er.async_get(hass).async_get(eid).entity_category == EntityCategory.CONFIG
