from __future__ import annotations

from custom_components.blaze_amp.coordinator import (
    _group_zones,
    async_discover,
    async_discover_zones,
)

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


def test_group_zones_pairs_and_singles():
    assert _group_zones(list("ABCD"), {"A": True, "C": False}) == [
        ("A", "B"),
        ("C",),
        ("D",),
    ]


def test_group_zones_both_flags_set():
    # The amp may report STEREO=1 on both zones of a pair: still one A+B group,
    # never chaining on into B+C.
    assert _group_zones(list("ABCD"), {"A": True, "B": True}) == [
        ("A", "B"),
        ("C",),
        ("D",),
    ]


def test_group_zones_last_zone_linked():
    assert _group_zones(list("AB"), {"B": True}) == [("A",), ("B",)]


def test_group_zones_uses_fixed_hardware_pairs():
    # Pairs are always A/B, C/D, E/F, G/H: a missing B never makes A pair with C.
    assert _group_zones(list("ACD"), {"A": True}) == [("A",), ("C",), ("D",)]
    assert _group_zones(list("BCDE"), {"B": True, "D": True}) == [
        ("B",),
        ("C",),
        ("D",),
        ("E",),
    ]


async def test_discover_zones_without_zone_count_keeps_c_independent():
    # Fallback probing that omits B must not pair A with C.
    params = dict(FakeClient().params)
    del params["ZONE.COUNT"]
    del params["ZONE-B.NAME"]
    params["OUT-4.SRC"] = "C"
    params["ZONE-C.NAME"] = "Patio"
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    by_letter = {z.letter: z for z in zones}
    assert by_letter["A"].letters == ("A", "B")
    assert by_letter["C"].letters == ("C",)
    assert by_letter["C"].name == "Patio"


async def test_discover_zones_blaze_groups_and_names():
    client = FakeClient()
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert [(z.letter, z.letters, z.name) for z in zones] == [
        ("A", ("A", "B"), "Kitchen Left + Kitchen Right"),
        ("E", ("E",), "Kitchen SS Spkr"),
        ("G", ("G",), "Wine Room"),
    ]


async def test_discover_zones_pair_with_default_named_partner():
    params = dict(FakeClient().params)
    params["ZONE-B.NAME"] = "Zone B"
    params["OUT-4.SRC"] = "A"
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    # Live 4008: the linked partner is dormant and keeps its default name, so
    # it is left out of the entity name.
    assert zones[0].name == "Kitchen Left"


async def test_discover_zones_unrouted_partner_name_is_left_out():
    # Linked A+B with every output on A: B is dormant, so an old custom label
    # left on it must not show up in the entity name.
    params = dict(FakeClient().params)
    params["ZONE-B.NAME"] = "Old Patio"
    params["OUT-4.SRC"] = "A"
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert zones[0].letters == ("A", "B")
    assert zones[0].name == "Kitchen Left"


async def test_discover_zones_without_zone_count():
    params = dict(FakeClient().params)
    del params["ZONE.COUNT"]
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert [z.letter for z in zones] == ["A", "E", "G"]


async def test_discover_zones_origin():
    client = FakeClient(ORIGIN_PARAMS)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert [(z.letters, z.name) for z in zones] == [(("A",), "Backyard")]


async def test_poll_includes_zone_state(setup_integration):
    entry, _ = await setup_integration()
    zones = entry.runtime_data.coordinator.data.zones
    assert set(zones) == {"A", "E", "G"}
    assert zones["A"].gain == -20.0
    assert zones["A"].mute is False
    assert zones["A"].gain_min == -80.0
    assert zones["A"].gain_max == 0.0
    assert zones["A"].gain_locked is False
    assert zones["A"].mute_locked is False


async def test_discover_zones_disambiguates_duplicate_names():
    params = dict(FakeClient().params)
    params["ZONE-G.NAME"] = "Kitchen SS Spkr"  # same name as zone E
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert [z.name for z in zones] == [
        "Kitchen Left + Kitchen Right",
        "Kitchen SS Spkr (zone E)",
        "Kitchen SS Spkr (zone G)",
    ]


def test_pair_name_rules():
    from custom_components.blaze_amp.coordinator import _pair_name

    ab = {"A", "B"}
    assert _pair_name(("A", "B"), {"A": "Kitchen Left", "B": "Zone B"}, ab) == "Kitchen Left"
    assert (
        _pair_name(("A", "B"), {"A": "Kitchen Left", "B": "Kitchen Right"}, ab)
        == "Kitchen Left + Kitchen Right"
    )
    assert _pair_name(("A", "B"), {"A": "Zone A", "B": "Kitchen Right"}, ab) == "Kitchen Right"
    assert _pair_name(("A", "B"), {"A": "Zone A", "B": "Zone B"}, ab) == "Zone A"
    assert _pair_name(("A", "B"), {}, ab) == "Zone A"
    assert _pair_name(("E",), {"E": "Patio"}, {"E"}) == "Patio"
    # A custom-named secondary only counts when an output is routed to it.
    assert (
        _pair_name(("A", "B"), {"A": "Kitchen Left", "B": "Old Patio"}, {"A"})
        == "Kitchen Left"
    )
