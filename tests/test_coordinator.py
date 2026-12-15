from __future__ import annotations

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.blaze_amp.const import DOMAIN
from custom_components.blaze_amp.coordinator import (
    _group_zones,
    async_discover,
    async_discover_zones,
    async_zones_lost_to_bridges,
)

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
    assert by_num[3].takes_over == 4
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
    kinds = (("number", "gain"), ("switch", "mute"), ("binary_sensor", "clip"))
    stale_ids: set[str] = set()
    removed: set[str] = set()

    def _on_registry_update(event):
        if event.data["action"] == "remove":
            removed.add(event.data["entity_id"])

    def _preregister(entry):
        # Entities created before output 4 was bridged into output 3.
        for platform, suffix in kinds:
            stale_ids.add(
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_out_4_{suffix}", config_entry=entry
                ).entity_id
            )
        # Neighbours that must not be touched: the bridge's primary, an
        # unrelated output, and an amp-level entity. Platform setup would
        # recreate a removed one (current HA even reuses its registry id), so
        # watch for removals rather than checking what exists afterwards.
        for platform, uid in (
            *((p, f"{SERIAL}_out_3_{s}") for p, s in kinds),
            ("number", f"{SERIAL}_out_5_gain"),
            ("switch", f"{SERIAL}_power"),
        ):
            ent_reg.async_get_or_create(platform, DOMAIN, uid, config_entry=entry)
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_registry_update)

    await setup_integration(params, before_setup=_preregister)

    assert removed == stale_ids
    for platform, suffix in kinds:
        assert ent_reg.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_out_4_{suffix}") is None


def test_bridged_partners_rule():
    from custom_components.blaze_amp.coordinator import _bridged_partners

    channels = list(range(1, 9))
    modes = {
        "OUT-1.OUTPUT_MODE": "8R",
        "OUT-3.OUTPUT_MODE": "btl",
        "OUT-4.OUTPUT_MODE": "BTL",  # even channel: never a primary
        "OUT-5.OUTPUT_MODE": "70V",
        "OUT-7.OUTPUT_MODE": "100V",
    }
    assert _bridged_partners(channels, modes) == {4: 3, 6: 5, 8: 7}
    # The primary's mode confirms the partner even if the partner's own gain
    # probe got no reply (so it isn't in the channel list).
    assert _bridged_partners([1, 2, 3], {"OUT-3.OUTPUT_MODE": "BTL"}) == {4: 3}
    assert _bridged_partners(channels, {}) == {}


async def test_bridged_partner_does_not_make_its_zone_used():
    # A bridged partner plays its primary's audio, not its own zone's: its
    # stale SRC must not expose that zone or add that zone's label to a pair.
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = "BTL"  # takes over OUT-4, routed to B
    params["OUT-5.OUTPUT_MODE"] = "BTL"  # takes over OUT-6
    params["OUT-6.SRC"] = "C"
    params["ZONE-C.NAME"] = "Patio"  # only the bridged OUT-6 points at C
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert [(z.letters, z.name) for z in zones] == [
        (("A", "B"), "Kitchen Left"),
        (("E",), "Kitchen SS Spkr"),
        (("G",), "Wine Room"),
    ]


def _watch_removals(hass, removed: set[str]):
    def _on_registry_update(event):
        if event.data["action"] == "remove":
            removed.add(event.data["entity_id"])

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_registry_update)


async def test_reload_removes_partner_entities_when_partner_probe_is_missing(
    hass, setup_integration
):
    # OUT-3 in BTL confirms OUT-4 as its partner, even when OUT-4 doesn't
    # answer the gain probe and so drops out of discovery altogether.
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = "BTL"
    del params["OUT-4.GAIN"]
    ent_reg = er.async_get(hass)
    stale: set[str] = set()
    removed: set[str] = set()

    def _preregister(entry):
        for platform, suffix in (("number", "gain"), ("switch", "mute"), ("binary_sensor", "clip")):
            stale.add(
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_out_4_{suffix}", config_entry=entry
                ).entity_id
            )
        _watch_removals(hass, removed)

    await setup_integration(params, before_setup=_preregister)
    assert removed == stale


async def test_reload_removes_zone_entities_lost_to_a_bridge(hass, setup_integration):
    # Zone C was served only by OUT-6. Once OUT-5 bridges OUT-6, zone C has
    # no active output: its zone controls go. Zone A+B is still served by
    # OUT-1..3 (OUT-3 bridging OUT-4, which was routed to B) and must stay.
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = "BTL"
    params["OUT-5.OUTPUT_MODE"] = "BTL"
    params["OUT-6.SRC"] = "C"
    params["ZONE-C.NAME"] = "Patio"
    ent_reg = er.async_get(hass)
    expected: set[str] = set()
    removed: set[str] = set()

    def _preregister(entry):
        for platform, suffix in (("number", "gain"), ("switch", "mute"), ("binary_sensor", "clip")):
            for n in (4, 6):
                expected.add(
                    ent_reg.async_get_or_create(
                        platform, DOMAIN, f"{SERIAL}_out_{n}_{suffix}", config_entry=entry
                    ).entity_id
                )
        for platform, suffix in (("number", "gain"), ("switch", "mute")):
            expected.add(
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_zone_c_{suffix}", config_entry=entry
                ).entity_id
            )
            for letter in ("a", "e"):
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_zone_{letter}_{suffix}", config_entry=entry
                )
        _watch_removals(hass, removed)

    entry, _ = await setup_integration(params, before_setup=_preregister)
    assert removed == expected
    assert {z.letter for z in entry.runtime_data.coordinator.exposed_zones} == {"A", "E", "G"}


def _unprobed_partner_params(**overrides: str) -> dict[str, str]:
    """OUT-3 in BTL takes over OUT-4, which doesn't answer its gain probe but
    whose route is still readable. OUT-4 is the only output on zone D."""
    params = dict(FakeClient().params)
    params["OUT-3.OUTPUT_MODE"] = "BTL"
    del params["OUT-4.GAIN"]
    params["OUT-4.SRC"] = "D"
    params["ZONE-D.NAME"] = "Patio"
    params.update(overrides)
    return params


async def _lost_zones(params: dict[str, str]) -> list[str]:
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    return await async_zones_lost_to_bridges(client, outputs, zones)


async def test_reload_removes_zone_of_unprobed_partner(hass, setup_integration):
    # Review case: both reload conditions at once. The partner missed the gain
    # probe AND was the last output on a named zone; that zone's controls go.
    ent_reg = er.async_get(hass)
    expected: set[str] = set()
    removed: set[str] = set()

    def _preregister(entry):
        for platform, suffix in (("number", "gain"), ("switch", "mute"), ("binary_sensor", "clip")):
            expected.add(
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_out_4_{suffix}", config_entry=entry
                ).entity_id
            )
        for platform, suffix in (("number", "gain"), ("switch", "mute")):
            expected.add(
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_zone_d_{suffix}", config_entry=entry
                ).entity_id
            )
            # Zones still served by other outputs must be left alone.
            for letter in ("a", "e", "g"):
                ent_reg.async_get_or_create(
                    platform, DOMAIN, f"{SERIAL}_zone_{letter}_{suffix}", config_entry=entry
                )
        _watch_removals(hass, removed)

    entry, _ = await setup_integration(_unprobed_partner_params(), before_setup=_preregister)
    assert removed == expected
    assert {z.letter for z in entry.runtime_data.coordinator.exposed_zones} == {"A", "E", "G"}


async def test_lost_zone_found_via_unprobed_partner_route():
    assert await _lost_zones(_unprobed_partner_params()) == ["D"]


async def test_lost_zones_from_probed_and_unprobed_partners_together():
    # OUT-5 bridges OUT-6 (probed, only output on zone C) while OUT-3 bridges
    # the unprobed OUT-4 (only output on zone D): both zones are lost.
    params = _unprobed_partner_params(
        **{"OUT-5.OUTPUT_MODE": "BTL", "OUT-6.SRC": "C", "ZONE-C.NAME": "Garden"}
    )
    assert await _lost_zones(params) == ["C", "D"]


async def test_unprobed_partner_with_unreadable_route_loses_nothing():
    # No readable SRC: nothing identifies the zone, so nothing is guessed.
    params = _unprobed_partner_params()
    del params["OUT-4.SRC"]
    assert await _lost_zones(params) == []


async def test_unprobed_partner_on_default_named_zone_loses_nothing():
    # A factory-named zone never had zone controls to begin with.
    assert await _lost_zones(_unprobed_partner_params(**{"ZONE-D.NAME": "Zone D"})) == []


async def test_unprobed_partner_on_zone_still_served_loses_nothing():
    # Zone E is still fed by OUT-5 and OUT-6, so it keeps its controls.
    assert await _lost_zones(_unprobed_partner_params(**{"OUT-4.SRC": "E"})) == []
