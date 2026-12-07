# Zone Gain & Mute Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose `ZONE-x.GAIN` and `ZONE-x.MUTE` as Home Assistant entities. Stereo-linked zones become one combined entity named `"<name 1> + <name 2>"`.

**Architecture:** Follow the existing output pattern through every layer. The `pyblazeamp` client gets zone setters. A new `async_discover_zones` builds the zone groups (stereo pairs) once at setup. The coordinator polls each exposed group's primary zone into `AmpStatus.zones`. `number.py` / `switch.py` get one zone entity class each. Output entities stay as they are.

**Tech Stack:** Python 3.12, Home Assistant custom component, `pytest-homeassistant-custom-component`, ruff. Every command runs in Docker through the Makefile.

**Spec:** `docs/superpowers/specs/2026-12-07-zone-gain-mute-design.md`

## Global Constraints

- Existing output entities keep their unique IDs (`{serial}_out_{n}_gain` / `_mute`), names, category and enabled default.
- Zone unique IDs: `{serial}_zone_{letter_lower}_gain` and `{serial}_zone_{letter_lower}_mute`, keyed on the **primary** letter.
- Zone entity names: `"<group name> zone gain"` / `"<group name> zone mute"`. Group name = zone names joined with `" + "`, with default names kept as-is (`"Zone C + Zone D"`).
- Both zone entities: `EntityCategory.CONFIG`, enabled by default.
- Zone gain range: the zone's polled `GAIN_MIN`…`GAIN_MAX`, falling back to −80.0…0.0 dB. Step 0.5. Slider mode. Clamp before writing.
- Locked zones show their state but reject writes with `HomeAssistantError`: gain when `GPIO_VC` ≠ 0, mute when `MUTE_ENABLE` = 0. Amp errors `E126` → "controlled by a wall volume control", `E128` → "mute is disabled for this zone".
- Writes go to the primary zone only.
- The live test stays read-only (GET only).
- Run `make check` (ruff + full suite) before every commit.

## Review Focus

1. **The amp reports `STEREO=1` on both zones of a pair**: this must give one `A + B` group, not `A + B` and then `B + C`. *Pinned in Task 2 (`test_group_zones_both_flags_set`).*
2. **The last zone has `STEREO=1` with no next zone**: it must stay standalone without crashing. *Pinned in Task 2 (`test_group_zones_last_zone_linked`).*
3. **`ZONE.COUNT` is missing** (older or odd firmware): discovery falls back to probing `ZONE-A…H.NAME` and doesn't expose zero zones. *Pinned in Task 2 (`test_discover_zones_without_zone_count`).*
4. **`GAIN_MIN`/`GAIN_MAX` are missing from the poll**: the slider uses −80/0 and doesn't break on `None`. *Pinned in Task 3 (`test_zone_gain_limits_fallback`).*
5. **The polled state says unlocked, but the amp answers `E126`/`E128`** (a wall controller was assigned since the last poll): a friendly `HomeAssistantError`, and no optimistic state change. *Pinned in Task 3 (`test_zone_gain_amp_rejects_gpio`) and Task 4 (`test_zone_mute_amp_rejects_disabled`).*

---

### Task 1: Protocol layer — constants, models, client setters

**Files:**
- Modify: `custom_components/blaze_amp/const.py`
- Modify: `custom_components/blaze_amp/pyblazeamp/models.py`
- Modify: `custom_components/blaze_amp/pyblazeamp/__init__.py` (export new models)
- Modify: `custom_components/blaze_amp/pyblazeamp/client.py`
- Test: `tests/test_client.py`

**Interfaces:**
- Produces (const): `P_ZONE_COUNT = "ZONE.COUNT"`, `ZONE_LETTERS = "ABCDEFGH"`, `ZONE_GAIN_MIN = -80.0`, `ZONE_GAIN_MAX = 0.0`. Each of these takes `letter: str` and returns `f"ZONE-{letter}.<REG>"`: `zone_gain`, `zone_gain_min`, `zone_gain_max`, `zone_mute`, `zone_mute_enable`, `zone_gpio_vc`, `zone_stereo`.
- Produces (models):
  - `ZoneInfo(letter: str, letters: tuple[str, ...], name: str)`: frozen dataclass. `letter` is the primary; `letters` is `("A",)` or `("A", "B")`.
  - `ZoneState(letter: str, gain: float | None = None, mute: bool | None = None, gain_min: float | None = None, gain_max: float | None = None, gpio_vc: int | None = None, mute_enable: bool | None = None)`. Properties: `gain_locked -> bool` (`gpio_vc not in (None, 0)`) and `mute_locked -> bool` (`mute_enable is False`).
  - `AmpStatus.zones: dict[str, ZoneState] = field(default_factory=dict)`.
- Produces (client):
  - `BlazeAmpClient.async_set_zone_gain(zone: str, gain_db: float) -> None` sends `SET ZONE-{zone}.GAIN {gain_db:.2f}`.
  - `BlazeAmpClient.async_set_zone_mute(zone: str, mute: bool) -> None` sends `SET ZONE-{zone}.MUTE 1|0`.

- [ ] **Step 1: Write failing tests in `tests/test_client.py`**

```python
async def test_set_zone_gain_and_mute_wire_format(monkeypatch):
    writer = _patch_conn(monkeypatch, ["*SET ZONE-A.GAIN -12.50", "*SET ZONE-A.MUTE 1"])
    client = BlazeAmpClient("h")
    await client.async_set_zone_gain("A", -12.5)
    await client.async_set_zone_mute("A", True)
    assert writer.written == b"SET ZONE-A.GAIN -12.50\r\nSET ZONE-A.MUTE 1\r\n"

async def test_set_zone_gain_gpio_locked_raises_e126(monkeypatch):
    _patch_conn(monkeypatch, ["#SET ZONE-A.GAIN -3.00|E126: Volume is controlled by GPIO volume control."])
    with pytest.raises(BlazeAmpCommandError) as exc:
        await BlazeAmpClient("h").async_set_zone_gain("A", -3.0)
    assert exc.value.code == "E126"

def test_zone_state_lock_flags():
    from custom_components.blaze_amp.pyblazeamp import ZoneState
    assert ZoneState("A", gpio_vc=1).gain_locked is True
    assert ZoneState("A", gpio_vc=0).gain_locked is False
    assert ZoneState("A").gain_locked is False
    assert ZoneState("A", mute_enable=False).mute_locked is True
    assert ZoneState("A").mute_locked is False
```

- [ ] **Step 2: Run them and confirm they fail**
  Run `make test-one TEST=tests/test_client.py`. Expected: the three new tests FAIL (`AttributeError` / `ImportError`).
- [ ] **Step 3: Implement** the constants, models, exports and the two client methods listed in Interfaces. Mirror `async_set_output_gain` / `async_set_output_mute`.
- [ ] **Step 4: Run** `make test-one TEST=tests/test_client.py`. Expected: all PASS.
- [ ] **Step 5: Run `make check`**, then commit: `feat(client): zone gain/mute setters and zone models`.

---

### Task 2: Zone discovery, stereo grouping, polling

**Files:**
- Modify: `custom_components/blaze_amp/coordinator.py`
- Modify: `custom_components/blaze_amp/__init__.py` (call `async_discover_zones` and pass `zones` to the coordinator)
- Modify: `tests/helpers.py` (fixture data and `FakeClient`)
- Test: `tests/test_coordinator.py`

**Interfaces:**
- Consumes: Task 1's constants, `ZoneInfo`, `ZoneState` and `AmpStatus.zones`.
- Produces:
  - `_group_zones(letters: list[str], stereo: dict[str, bool]) -> list[tuple[str, ...]]`: a pure function. Walk `letters` in order. A zone with `stereo[l]` true whose next letter exists and isn't yet consumed forms a pair, and both get consumed. Everything else is a 1-tuple.
  - `async_discover_zones(client, outputs: list[OutputInfo]) -> list[ZoneInfo]` returns the exposed groups only, in letter order. Steps:
    1. `GET ZONE.COUNT`, which gives letters `ZONE_LETTERS[:count]`. If it's missing, use the letters in A–H whose `NAME` responds.
    2. Batch-GET `NAME` + `STEREO`.
    3. Group the zones.
    4. Keep the groups that contain the `zone` of any `active` output.
    5. Name each kept group `" + ".join(names)`. A name that's missing falls back to `f"Zone {l}"`.
  - `BlazeAmpCoordinator(hass, client, info, outputs, zones: list[ZoneInfo])` with `exposed_zones -> list[ZoneInfo]` and `apply_optimistic_zone(letter: str, **fields) -> None`. The latter mirrors `apply_optimistic_output`.
  - In `_async_update_data`, each exposed zone adds its primary's `GAIN`, `MUTE`, `GAIN_MIN`, `GAIN_MAX`, `GPIO_VC` and `MUTE_ENABLE` to the existing batch GET. That fills `AmpStatus.zones[letter]`.
- Produces (`tests/helpers.py`):
  - `BLAZE_PARAMS` gains `ZONE.COUNT "8"`. For every zone A–H: `GAIN "-20.00"`, `GAIN_MIN "-80.00"`, `GAIN_MAX "0.00"`, `MUTE "0"`, `MUTE_ENABLE "1"`, `GPIO_VC "0"`, `STEREO "0"`.
  - Re-map so A+B is a real L/R pair: `ZONE-A.STEREO "1"`, `ZONE-B.NAME "Kitchen Right"`, `ZONE-C.NAME "Zone C"`, `OUT-4.SRC "B"`. Output names don't change.
  - `ORIGIN_PARAMS` gains `ZONE.COUNT "2"` and the same per-zone registers for A and B.
  - `FakeClient` gains `async_set_zone_gain` / `async_set_zone_mute` (recorded in `sets`), plus `fail_sets: dict[str, str]` (param → `"E126"`). A SET to a listed param raises `BlazeAmpCommandError("rejected", code=code)` and does not mutate.

- [ ] **Step 1: Write failing tests in `tests/test_coordinator.py`**

```python
from custom_components.blaze_amp.coordinator import _group_zones, async_discover_zones

def test_group_zones_pairs_and_singles():
    assert _group_zones(list("ABCD"), {"A": True, "C": False}) == [("A", "B"), ("C",), ("D",)]

def test_group_zones_both_flags_set():
    assert _group_zones(list("ABCD"), {"A": True, "B": True}) == [("A", "B"), ("C",), ("D",)]

def test_group_zones_last_zone_linked():
    assert _group_zones(list("AB"), {"B": True}) == [("A",), ("B",)]

async def test_discover_zones_blaze_groups_and_names():
    client = FakeClient()
    _, outputs = await async_discover(client)
    zones = await async_discover_zones(client, outputs)
    assert [(z.letter, z.letters, z.name) for z in zones] == [
        ("A", ("A", "B"), "Kitchen Left + Kitchen Right"),
        ("E", ("E",), "Kitchen SS Spkr"),
        ("G", ("G",), "Wine Room"),
    ]

async def test_discover_zones_without_zone_count():
    params = dict(FakeClient().params); del params["ZONE.COUNT"]
    client = FakeClient(params)
    _, outputs = await async_discover(client)
    assert [z.letter for z in await async_discover_zones(client, outputs)] == ["A", "E", "G"]

async def test_discover_zones_origin():
    client = FakeClient(ORIGIN_PARAMS)
    _, outputs = await async_discover(client)
    assert [(z.letters, z.name) for z in await async_discover_zones(client, outputs)] == [(("A",), "Backyard")]

async def test_poll_includes_zone_state(setup_integration):
    entry, _ = await setup_integration()
    zones = entry.runtime_data.coordinator.data.zones
    assert set(zones) == {"A", "E", "G"}
    assert zones["A"].gain == -20.0 and zones["A"].mute is False
    assert zones["A"].gain_min == -80.0 and zones["A"].gain_max == 0.0
    assert zones["A"].gain_locked is False and zones["A"].mute_locked is False
```

- [ ] **Step 2: Run them and confirm they fail**
  Run `make test-one TEST=tests/test_coordinator.py`. Expected: the new tests FAIL with `ImportError`.
- [ ] **Step 3: Implement** the helper data, `FakeClient` additions, `_group_zones`, `async_discover_zones`, the coordinator changes and the `__init__.py` wiring listed in Interfaces. Discovery errors are `BlazeAmpConnectionError`, so the existing `ConfigEntryNotReady` path covers them.
- [ ] **Step 4: Run** `make test`. Expected: all PASS, including the existing output tests unchanged.
- [ ] **Step 5: Run `make check`**, then commit: `feat(coordinator): discover stereo-grouped zones and poll zone state`.

---

### Task 3: Zone gain `number` entity

**Files:**
- Modify: `custom_components/blaze_amp/number.py`
- Test: `tests/test_number.py`

**Interfaces:**
- Consumes: `coordinator.exposed_zones`, `coordinator.data.zones[letter]`, `coordinator.apply_optimistic_zone(letter, gain=...)`, `client.async_set_zone_gain`, plus `ZONE_GAIN_MIN` / `ZONE_GAIN_MAX`.
- Produces: `BlazeAmpZoneGainNumber(coordinator, zone: ZoneInfo)`:
  - Identity: key `f"zone_{zone.letter.lower()}_gain"`, name `f"{zone.name} zone gain"`.
  - Attributes: `NumberMode.SLIDER`, step 0.5, unit dB, `EntityCategory.CONFIG`, icon `mdi:volume-high`.
  - `native_min_value` / `native_max_value` are properties: the zone state's `gain_min` / `gain_max`, falling back to the constants.
  - `async_set_native_value` raises `HomeAssistantError` when the polled zone state is `gain_locked`, without sending anything. Otherwise it clamps to the current min/max and sends.
  - It maps `BlazeAmpCommandError` code `E126` to `"... is controlled by a wall volume control"` and any other `BlazeAmpError` to `"Failed to set zone gain: ..."`.
  - The optimistic update happens only after the write succeeds.
- `async_setup_entry` adds one per `exposed_zones` alongside the existing output gains.

- [ ] **Step 1: Write failing tests in `tests/test_number.py`**

```python
def _zone_gain_eid(hass, letter): return er.async_get(hass).async_get_entity_id("number", "blaze_amp", f"{SERIAL}_zone_{letter}_gain")

async def test_zone_gain_entity_name_value_and_set(hass, setup_integration):
    _, client = await setup_integration()
    eid = _zone_gain_eid(hass, "a")
    st = hass.states.get(eid)
    assert st.attributes["friendly_name"].endswith("Kitchen Left + Kitchen Right zone gain")
    assert float(st.state) == -20.0
    await hass.services.async_call("number", "set_value", {"entity_id": eid, "value": -10.0}, blocking=True)
    assert ("ZONE-A.GAIN", "-10.00") in client.sets
    assert float(hass.states.get(eid).state) == -10.0
    assert er.async_get(hass).async_get(eid).entity_category == EntityCategory.CONFIG
    assert _zone_gain_eid(hass, "b") is None  # secondary of the pair has no entity

async def test_zone_gain_uses_zone_limits(hass, setup_integration, blaze_params):
    blaze_params["ZONE-G.GAIN_MAX"] = "-6.00"; blaze_params["ZONE-G.GAIN_MIN"] = "-40.00"
    await setup_integration(blaze_params)
    st = hass.states.get(_zone_gain_eid(hass, "g"))
    assert st.attributes["min"] == -40.0 and st.attributes["max"] == -6.0

async def test_zone_gain_limits_fallback(hass, setup_integration, blaze_params):
    del blaze_params["ZONE-G.GAIN_MAX"]; del blaze_params["ZONE-G.GAIN_MIN"]
    await setup_integration(blaze_params)
    st = hass.states.get(_zone_gain_eid(hass, "g"))
    assert st.attributes["min"] == -80.0 and st.attributes["max"] == 0.0

async def test_zone_gain_gpio_locked_rejects_without_sending(hass, setup_integration, blaze_params):
    blaze_params["ZONE-E.GPIO_VC"] = "1"
    _, client = await setup_integration(blaze_params)
    eid = _zone_gain_eid(hass, "e")
    assert float(hass.states.get(eid).state) == -20.0  # still shown
    with pytest.raises(HomeAssistantError, match="wall volume control"):
        await hass.services.async_call("number", "set_value", {"entity_id": eid, "value": -5.0}, blocking=True)
    assert "ZONE-E.GAIN" not in dict(client.sets)

async def test_zone_gain_amp_rejects_gpio(hass, setup_integration):
    _, client = await setup_integration()
    client.fail_sets["ZONE-E.GAIN"] = "E126"
    eid = _zone_gain_eid(hass, "e")
    with pytest.raises(HomeAssistantError, match="wall volume control"):
        await hass.services.async_call("number", "set_value", {"entity_id": eid, "value": -5.0}, blocking=True)
    assert float(hass.states.get(eid).state) == -20.0  # no optimistic change

async def test_output_gain_entities_unchanged(hass, setup_integration):
    await setup_integration()
    assert _gain_eid(hass, 4) is not None
    assert hass.states.get(_gain_eid(hass, 4)).attributes["max"] == 12.0
```

- [ ] **Step 2: Run them and confirm they fail**
  Run `make test-one TEST=tests/test_number.py`. Expected: the new tests FAIL (entity id is `None`).
- [ ] **Step 3: Implement** `BlazeAmpZoneGainNumber` and register it in `async_setup_entry`.
- [ ] **Step 4: Run** `make test-one TEST=tests/test_number.py`. Expected: all PASS.
- [ ] **Step 5: Run `make check`**, then commit: `feat(number): zone gain entity with stereo-pair naming and lock handling`.

---

### Task 4: Zone mute `switch` entity

**Files:**
- Modify: `custom_components/blaze_amp/switch.py`
- Test: `tests/test_switch.py`

**Interfaces:**
- Consumes: the same coordinator interface as Task 3, plus `client.async_set_zone_mute`.
- Produces: `BlazeAmpZoneMuteSwitch(coordinator, zone: ZoneInfo)`:
  - Identity: key `f"zone_{zone.letter.lower()}_mute"`, name `f"{zone.name} zone mute"`.
  - Attributes: `EntityCategory.CONFIG`, icon `mdi:volume-mute`; `is_on` = the zone is muted.
  - If the zone is `mute_locked`, raise `HomeAssistantError("... mute is disabled for this zone")` without sending. Amp error `E128` maps to the same message.
  - The optimistic update happens only after the write succeeds.

- [ ] **Step 1: Write failing tests in `tests/test_switch.py`**
  - `test_zone_mute_switch_toggles`:
    - `switch.zone_…a…` for the `{SERIAL}_zone_a_mute` unique id starts `off`.
    - `turn_on` → `("ZONE-A.MUTE", "1")` in `client.sets` and the state is `on`.
    - `turn_off` → `("ZONE-A.MUTE", "0")`.
    - The entity category is `CONFIG`.
  - `test_zone_mute_disabled_rejects_without_sending`:
    - `blaze_params["ZONE-G.MUTE_ENABLE"] = "0"`.
    - `turn_on` raises `HomeAssistantError` matching `"mute is disabled"`.
    - No `ZONE-G.MUTE` in `client.sets`.
  - `test_zone_mute_amp_rejects_disabled`:
    - `client.fail_sets["ZONE-G.MUTE"] = "E128"`.
    - `turn_on` raises `HomeAssistantError` matching `"mute is disabled"`.
    - The state stays `off`.
- [ ] **Step 2: Run them and confirm they fail**
  Run `make test-one TEST=tests/test_switch.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `BlazeAmpZoneMuteSwitch` and add it in `async_setup_entry`.
- [ ] **Step 4: Run** `make test-one TEST=tests/test_switch.py`. Expected: all PASS.
- [ ] **Step 5: Run `make check`**, then commit: `feat(switch): zone mute entity with mute-disabled handling`.

---

### Task 5: Live read-only test and docs

**Files:**
- Modify: `tests/test_live_readonly.py`
- Modify: `README.md` (features, entities table, notes on stereo pairs, locked zones and reload-on-relink)
- Modify: `API_NOTES.md` (Zones section: registers, `ZONE.COUNT` vs the PDF's A–D, `E100`/`E126`/`E128`, `STEREO` semantics)
- Modify: `ARCHITECTURE.md` (discovery step for zone groups, `AmpStatus.zones`, the zone entities)
- Modify: `TESTING.md` (what the new tests cover)

**Interfaces:**
- Consumes: `async_discover`, `async_discover_zones`, and the Task 1 constants.

- [ ] **Step 1: Add `test_zone_registers_readable`** (live, GET only):
  1. Run `async_discover` + `async_discover_zones`.
  2. Assert `len(zones) >= 1`.
  3. For each zone, GET its primary's `GAIN`/`GAIN_MIN`/`GAIN_MAX`/`MUTE`/`MUTE_ENABLE`/`GPIO_VC`.
  4. Assert gain parses as a float in [−80, 0], `GAIN_MIN <= GAIN_MAX`, and `MUTE` parses as a bool.
- [ ] **Step 2: Run** `make test`. Expected: PASS, with the live test deselected.
- [ ] **Step 3: Update the four docs** as listed.
- [ ] **Step 4: Run `make check`**, then commit: `docs+test: zone gain/mute live check and documentation`.

---

### Task 6: Hardware verification (manual, needs the user's OK for writes)

This task has no code unless a finding requires it.

- [ ] **Step 1:** Run `make test-live` with `BLAZE_AMP_HOST` set. Expected: PASS. Note the real `GAIN_MIN`/`GAIN_MAX` and `STEREO` values per zone.
- [ ] **Step 2 (ask the user before running any SET):**
  1. Write `ZONE-<primary>.GAIN` on a linked pair to its current value −1 dB.
  2. GET both zones' `GAIN` and see whether the secondary mirrors it.
  3. Restore the original value.
  4. If it doesn't mirror, add writing the secondary to the zone gain and mute entities (ignoring `E100`/`E126` from the secondary), with a test using `fail_sets`. Commit: `fix: write both zones of a stereo pair`.
- [ ] **Step 3:** Record the findings in `API_NOTES.md` and commit.
