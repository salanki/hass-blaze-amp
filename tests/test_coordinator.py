from __future__ import annotations

from custom_components.blaze_amp.coordinator import async_discover

from .helpers import ORIGIN_PARAMS, FakeClient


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
