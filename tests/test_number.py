from __future__ import annotations

import pytest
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
