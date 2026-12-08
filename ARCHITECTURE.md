# Architecture

## Layers

```
custom_components/blaze_amp/
  pyblazeamp/            # standalone async client (no Home Assistant imports)
    client.py            # TCP command socket + clip-subscription socket
    models.py            # AmpInfo / OutputInfo / OutputState / AmpStatus
    exceptions.py        # BlazeAmpError / ConnectionError / CommandError
  coordinator.py         # discovery + DataUpdateCoordinator (one per amp)
  __init__.py            # setup/unload, runtime_data, clip-push wiring
  entity.py              # shared device wiring (DeviceInfo, unique_id)
  config_flow.py         # manual host entry + reconfigure
  switch.py / number.py / binary_sensor.py / sensor.py
```

`pyblazeamp` is a clean, importable client with no HA dependency (published as a
package via `pyproject.toml`), mirroring the project's other integrations.

## Client (`pyblazeamp.client.BlazeAmpClient`)

- **Command socket** — one persistent `asyncio` connection, serialized through a
  lock. `_send_and_collect` writes one or more commands and reads until it has
  seen one terminating ack (`*`/`#`) per command, collecting `+PARAM value` data.
  A single failed command surfaces as `BlazeAmpCommandError` (with the `Exx`
  code); connection loss surfaces as `BlazeAmpConnectionError`. The socket
  reconnects lazily on the next call.
- **Subscription socket** — a separate connection running a background task that
  subscribes to `*.DYN.CLIP`, parses momentary clip flags, latches them per
  output (~30 s), and invokes a callback so HA updates immediately. It
  auto-reconnects with backoff. The command socket never carries unsolicited
  data, keeping its parser simple.
- Both sockets and the task are torn down in `async_close()`.

## Discovery (`coordinator.async_discover`)

Run once at setup:
1. Batch-read identity (`SERIAL`, `MODEL_NAME`, `VENDOR_NAME`, firmware, MACs,
   `API_VERSION`, `DEVICE_NAME`).
2. Probe channels by batch-reading `OUT-1..8.GAIN`; keep those that respond.
   Origin amps keep only odd channels (bridge-tied).
3. Read `OUT-n.SRC` and the referenced `ZONE-<letter>.NAME`. An output is
   *active* when its zone has a customized (non-`Zone X`) name. Active outputs
   get gain/mute/clip entities; names come from the zone, disambiguated by
   channel when several outputs share a zone.
4. Read `OUT-n.OUTPUT_MODE` for odd channels. `BTL`, `70V` or `100V` takes over
   channel n+1: output n records `takes_over=n+1` (confirmed by its own mode,
   even if n+1 didn't answer the gain probe), and n+1, if discovered, is marked
   `bridged_to=n` and is never active. Before the platforms set up, the
   registry drops any gain/mute/clip entities of n+1, plus the zone gain/mute
   of any zone whose last active output was such a partner
   (`async_zones_lost_to_bridges`; zones still served elsewhere are kept).
   Partners always come from `takes_over`: one that missed the gain probe has
   its `SRC` and zone name read just for this check, and if its `SRC` can't
   be read nothing is removed for it.
5. `async_discover_zones` reads `ZONE.COUNT` (falling back to probing
   `ZONE-A…H.NAME`), plus each zone's `NAME` and `STEREO`, and groups zones into
   the fixed hardware pairs A/B, C/D, E/F, G/H when the pair's first zone has
   `STEREO=1`. In the fallback, pairs are resolved before dropping zones the
   probe missed, so a missing B never pairs A with C. Groups used by an active
   (so never a bridged) output become `ZoneInfo`s keyed on the primary (first)
   zone, named by joining with `" + "` the custom (non-default) names of the
   primary and of any partner an active output is routed to (falling back to
   the primary's name). Duplicate names get a `(zone X)` suffix.
6. Batched GETs are chunked (20 per exchange) because the amp's TX queue
   overflows beyond ~33 replies. `async_get` holds the command lock across all
   chunks, so a SET can't land mid-poll and be overwritten by a stale value.

## Coordinator

`local_polling`, ~10 s. Each cycle batch-reads `STATE`, `SIGNAL_IN/OUT`, Dante
diagnostics, per active output `GAIN`/`MUTE`, and per exposed zone (primary)
`GAIN`/`MUTE`/`GAIN_MIN`/`GAIN_MAX`/`GPIO_VC`/`MUTE_ENABLE` into an `AmpStatus`. Connection
errors map to `UpdateFailed`. Clip state is **not** in the polled snapshot — it's
read live from the client's latch; the clip callback calls
`async_set_updated_data` to push, and the regular poll clears expired latches.

## Entities

- One device per amp (`identifiers={(DOMAIN, serial)}`, MAC connection).
- Stable unique IDs: `{serial}_{key}` (e.g. `…_power`, `…_out_4_gain`).
- Power is an amp-level `switch`. Gain is a per-output `number` (config category,
  clamped). Mute is a per-output `switch`.
- Zone gain (`number`, config category) and zone mute (`switch`, a primary
  control with no entity category) per zone group,
  unique IDs `…_zone_<primary>_gain` / `…_zone_<primary>_mute`. The gain range
  follows the zone's own limits. Locked zones (GPIO volume control, mute
  disabled) still show state but reject writes; the amp's `E126`/`E128` map to
  the same errors. Signal/clip are `binary_sensor`s;
  diagnostics are `sensor`s. Static identity lives in `DeviceInfo`, not sensors.
- Control calls raise `HomeAssistantError` on failure (service-facing), distinct
  from polling's `UpdateFailed`.

## Why a switch, not a media_player

Power is the only amp-wide control; gain/mute/signal are per output. A
media_player would either be a thin power-only entity or, per output, fight over
the single shared power state. A power `switch` plus per-output entities models
the hardware honestly and keeps the upstream player (which owns real playback
volume) as the source of truth for volume.
