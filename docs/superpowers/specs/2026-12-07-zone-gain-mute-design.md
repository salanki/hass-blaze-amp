# Zone gain & mute — design

Status: approved 2026-12-07.

## Intent

Today the integration exposes gain and mute per **output** (`OUT-n.GAIN` /
`OUT-n.MUTE`), named by the zone each output is assigned to. The amplifier also
has the same controls at the **zone** level (`ZONE-x.GAIN` / `ZONE-x.MUTE`).
Expose those in Home Assistant so a whole zone, including a stereo-linked
left/right pair, can be turned down or muted in one action.

## Goals

- One zone-gain `number` and one zone-mute `switch` per in-use zone (or
  stereo-linked zone pair).
- Stereo-linked zones (very common: any left/right pair) appear as **one**
  combined entity, named `"<zone 1 name> + <zone 2 name>"`.
- Existing output entities stay exactly as they are (same unique IDs, same
  state, same enabled defaults).

## Non-goals

- Changing zone limits (`GAIN_MIN`/`GAIN_MAX`), `GPIO_VC`, `MUTE_ENABLE`,
  `STEREO`, sources, duckers, priorities, or compressors.
- Push updates via `SUBSCRIBE REG`. Zone state is polled like everything else
  (~10 s).
- Re-discovering on the fly when a zone's name or stereo link changes on the
  amp: like zone names today, picking that up needs an integration reload.

## Anti-goals

- Two entities that control the same stereo pair (one per zone).
- Being able to push zone gain outside what the amp itself allows.
- Breaking or renaming any existing entity.

## Protocol facts (from *Open API for Installers*, edition 2026.24.1)

| Register | Notes |
|---|---|
| `ZONE.COUNT` | Number of zones. The PDF lists A–D, but the 8-channel 1008D has A–H, so read this register. |
| `ZONE-x.NAME` | Display name; a default `Zone X` name means the zone is not in use (existing rule). |
| `ZONE-x.GAIN` | Get/Set/Inc, float dB, −80…0. The actual range is `[GAIN_MIN, GAIN_MAX]`. Read-only when `GPIO_VC` ≠ 0 (SET → `E126`). |
| `ZONE-x.GAIN_MIN` / `GAIN_MAX` | Float dB, −80…0. |
| `ZONE-x.MUTE` | Boolean. SET → `E128 Mute disabled` when `MUTE_ENABLE` = 0. |
| `ZONE-x.MUTE_ENABLE` | Boolean. |
| `ZONE-x.GPIO_VC` | Integer; 0 = no wall volume control. |
| `ZONE-x.STEREO` | Boolean. "Stereo link zone with next zone." Writes to the secondary zone may fail with `E100` (channel inactive, stereo) or `E126` (non-primary channel). |

## Approaches

1. **Extend the existing layers (chosen).** Add zone setters to the client,
   zone discovery and polling to the coordinator, and zone entities to the
   existing `number`/`switch` platforms. This follows the existing output
   pattern exactly.
2. *Push zone state via `SUBSCRIBE REG`.* Faster updates when a wall
   controller changes volume, but it means a second subscription parser and
   more reconnect logic. The 10 s poll is fine for now.
3. *A `media_player` per zone.* Rejected for the same reasons ARCHITECTURE.md
   gives for power: volume belongs to the upstream player, and these are
   hardware trims.

## Design

### Discovery (`async_discover`)

1. GET `ZONE.COUNT` (fallback: the letters referenced by outputs).
   Zone letters are `A`… up to the count.
2. Batch-GET `ZONE-x.NAME` and `ZONE-x.STEREO` for all zones.
3. Build **zone groups** walking the letters in order: if a zone has
   `STEREO` = 1 and the next zone exists and isn't already grouped, they form a
   pair `(primary, secondary)`; otherwise the zone stands alone.
4. A group is **exposed** when any active output's `SRC` is one of its letters.
5. Group name: the zone names joined with `" + "` (e.g. `Kitchen Left +
   Kitchen Right`), leaving out zones that still carry their default `Zone X`
   name; if all are default, the primary's name. *(Amended 2026-12-07 after the
   live check: the linked partner is dormant and default-named, so
   `Zone A (CA Room) + Zone B` became `Zone A (CA Room)` — user's choice.)*
   Names are disambiguated with `(zone X)` if two groups collide.
6. Model: `ZoneInfo(letter, letters, name)` (frozen), where `letter` is the
   primary and `letters` is `("A",)` or `("A", "B")`.

### Polling

For each exposed group, poll the **primary** zone's `GAIN`, `MUTE`,
`GAIN_MIN`, `GAIN_MAX`, `GPIO_VC`, `MUTE_ENABLE` into
`AmpStatus.zones[letter] = ZoneState(...)`.

### Writes

- Client: `async_set_zone_gain(letter, db)`, `async_set_zone_mute(letter, bool)`.
- Writes go to the **primary** zone only. *Verified live 2026-12-07:* the amp
  applies a primary write to the whole linked zone and rejects writes to the
  secondary with `E100`, so writing both is neither needed nor possible.
- Optimistic update after a successful write, like the output entities.

### Entities

| Entity | Domain | unique_id | Name | Category | Default |
|---|---|---|---|---|---|
| Zone gain | `number` (slider, dB, 0.5 step) | `{serial}_zone_{a}_gain` | `<group name> zone gain` | Configuration | enabled |
| Zone mute | `switch` | `{serial}_zone_{a}_mute` | `<group name> zone mute` | Controls | enabled |

*Amended 2026-12-07 after trying it in Home Assistant, at the user's request: zone mute moved to Controls; zone gain stays under Configuration.*

- Gain min/max = the zone's polled `GAIN_MIN`/`GAIN_MAX` (fallback −80/0).
  Values are clamped before writing.
- **Locked zones are shown but reject writes:** when `GPIO_VC` ≠ 0 the gain
  entity still shows the live value, and setting it raises `HomeAssistantError`
  ("controlled by a wall volume control"). Same for mute when `MUTE_ENABLE` = 0
  ("mute is disabled for this zone"). The amp's own `E126`/`E128` map to the
  same messages if the polled state is stale.
- unique_id is keyed on the primary letter, so it stays stable if a pair is
  later unlinked (the name changes on reload; the entity_id stays).

## Testing

- `tests/helpers.py`: add `ZONE.COUNT`, per-zone `GAIN`/`GAIN_MIN`/`GAIN_MAX`/
  `MUTE`/`MUTE_ENABLE`/`GPIO_VC`/`STEREO` to the Blaze and Origin snapshots,
  including at least one stereo-linked pair. `FakeClient` gets zone setters
  plus a way to make a SET fail with a given `Exx` code.
- `test_client.py`: zone SET wire format.
- `test_coordinator.py`: grouping (linked pair, standalone, link to an unused
  zone, last zone with `STEREO` = 1), naming, exposure, polled `ZoneState`.
- `test_number.py` / `test_switch.py`: value/state, set, clamping to
  zone limits, optimistic update, GPIO-locked and mute-disabled errors,
  amp-side `E126`/`E128` mapping, and that output entities are unchanged.
- `test_live_readonly.py`: GET the zone registers and assert their shapes.
- `make check` must pass.
- **Hardware check (needs the amp, and the user's OK for writes):** real
  `GAIN_MIN`/`GAIN_MAX` values; whether a primary-zone write mirrors to the
  secondary of a linked pair; that `E126`/`E128` are what the amp actually
  returns.

## Left to the builder

Internal helper names, test names, and exact error wording.
