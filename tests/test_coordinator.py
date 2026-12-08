from __future__ import annotations

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.blaze_amp.const import DOMAIN
from custom_components.blaze_amp.coordinator import async_discover

from .helpers import ORIGIN_PARAMS, FakeClient

SERIAL = "PZC1008D00000001"


async def test_discover_blaze_identity_and_active_outputs():
    client = FakeClient()
    info, outputs = await async_discover(client)

    assert info.serial == "PZC1008D00000001"
    assert info.model_name == "PowerZone Connect 1008D"
    assert info.vendor == "Blaze Audio"
    assert info.is_origin is False

    # All 8 channels map to named zones A/C/E/G -> all active.
    assert len(outputs) == 8
    assert all(o.active for o in outputs)

    by_num = {o.number: o for o in outputs}
    # Three outputs share zone "Kitchen Left" -> disambiguated by channel.
    assert by_num[1].name == "Kitchen Left (out 1)"
    assert by_num[2].name == "Kitchen Left (out 2)"
    assert by_num[4].name == "Kitchen Right"
    assert by_num[7].name == "Wine Room (out 7)"


async def test_discover_origin_keeps_only_odd_outputs():
    client = FakeClient(ORIGIN_PARAMS)
    info, outputs = await async_discover(client)

    assert info.is_origin is True
    assert [o.number for o in outputs] == [1]
    assert outputs[0].name == "Backyard"
    assert outputs[0].active is True


async def test_unused_zone_outputs_are_inactive():
    params = dict(FakeClient().params)
    # Point output 8 at an unused (default-named) zone.
    params["OUT-8.SRC"] = "H"
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    out8 = next(o for o in outputs if o.number == 8)
    assert out8.active is False
    assert out8.name == "Output 8"


async def test_signal_present_parsing():
    from custom_components.blaze_amp.coordinator import _signal_present

    assert _signal_present("SIGNAL") is True
    assert _signal_present("ON") is True
    assert _signal_present("OFF") is False
    assert _signal_present(None) is None  # missing -> unknown, not "no signal"


async def test_setup_builds_status_snapshot(setup_integration):
    entry, client = await setup_integration()
    coordinator = entry.runtime_data.coordinator
    status = coordinator.data
    assert status.state == "STANDBY"
    assert status.is_on is False
    assert status.sample_rate == 48000
    assert status.dante_clock == "LOCKED"
    # Only active outputs are polled into the snapshot.
    assert set(status.outputs) == {1, 2, 3, 4, 5, 6, 7, 8}
    assert status.outputs[1].gain == -8.0


@pytest.mark.parametrize("mode", ["BTL", "70V", "100V"])
async def test_paired_mode_consumes_next_output(mode):
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = mode
    # The consumed partner keeps reporting its own stale mode (seen live).
    params["OUT-4.OUTPUT_MODE"] = "8R"
    _, outputs = await async_discover(FakeClient(params))
    by_num = {o.number: o for o in outputs}

    assert by_num[3].active is True
    assert by_num[3].bridged_to is None
    assert by_num[4].active is False
    assert by_num[4].bridged_to == 3
    assert by_num[4].name == "Output 4"


async def test_paired_mode_on_even_output_is_ignored():
    # 70V/100V/BTL apply to the primary (odd) channel only.
    params = dict(FakeClient().params)
    params["OUT-4.OUTPUT_MODE"] = "BTL"
    _, outputs = await async_discover(FakeClient(params))
    by_num = {o.number: o for o in outputs}
    assert by_num[5].active is True
    assert by_num[5].bridged_to is None


async def test_lo_z_and_off_modes_do_not_pair():
    params = dict(FakeClient().params)
    params["OUT-1.OUTPUT_MODE"] = "8R"
    params["OUT-3.OUTPUT_MODE"] = "4R"
    params["OUT-5.OUTPUT_MODE"] = "OFF"
    _, outputs = await async_discover(FakeClient(params))
    assert all(o.active and o.bridged_to is None for o in outputs)


async def test_bridged_partner_gets_no_entities(hass, setup_integration):
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = "BTL"
    entry, _ = await setup_integration(params)
    coordinator = entry.runtime_data.coordinator

    assert 4 not in {o.number for o in coordinator.exposed_outputs}
    assert 4 not in coordinator.data.outputs
    ent_reg = er.async_get(hass)
    for platform, suffix in (
        ("number", "gain"),
        ("switch", "mute"),
        ("binary_sensor", "clip"),
    ):
        assert ent_reg.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_out_4_{suffix}") is None
        assert ent_reg.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_out_3_{suffix}")


async def test_existing_bridged_partner_entities_are_removed(hass, setup_integration):
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = "BTL"
    ent_reg = er.async_get(hass)

    def _preregister(entry):
        # Entities created before output 4 was bridged into output 3.
        for platform, suffix in (
            ("number", "gain"),
            ("switch", "mute"),
            ("binary_sensor", "clip"),
        ):
            ent_reg.async_get_or_create(
                platform, DOMAIN, f"{SERIAL}_out_4_{suffix}", config_entry=entry
            )
        ent_reg.async_get_or_create(
            "number", DOMAIN, f"{SERIAL}_out_3_gain", config_entry=entry
        )

    await setup_integration(params, before_setup=_preregister)

    for platform, suffix in (
        ("number", "gain"),
        ("switch", "mute"),
        ("binary_sensor", "clip"),
    ):
        assert ent_reg.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_out_4_{suffix}") is None
    assert ent_reg.async_get_entity_id("number", DOMAIN, f"{SERIAL}_out_3_gain")
