from __future__ import annotations

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.helpers import entity_registry as er

from .helpers import BLAZE_PARAMS

SERIAL = "PZC1008D00000001"


def _eid(hass, key: str) -> str:
    return er.async_get(hass).async_get_entity_id(
        "binary_sensor", "blaze_amp", f"{SERIAL}_{key}"
    )


async def test_signal_sensors_reflect_status(hass, setup_integration):
    params = dict(BLAZE_PARAMS)
    # Real amps report "SIGNAL" (present) vs "OFF" (absent), not ON/OFF.
    params["SYSTEM.STATUS.SIGNAL_OUT"] = "SIGNAL"
    entry, client = await setup_integration(params)
    assert hass.states.get(_eid(hass, "signal_out")).state == STATE_ON
    assert hass.states.get(_eid(hass, "signal_in")).state == STATE_OFF


async def test_clip_sensor_latches_on_push(hass, setup_integration):
    entry, client = await setup_integration()
    eid = _eid(hass, "out_4_clip")
    assert hass.states.get(eid).state == STATE_OFF

    # Simulate a clip event arriving on the subscription socket.
    client.fire_clip(4)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == STATE_ON
