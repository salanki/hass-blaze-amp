# Blaze / Origin control protocol notes

Reverse-engineered and verified live against a Blaze PowerZone Connect 1008D
(firmware 1.8.2) and an Origin ProA1200.2D. Both report `API_VERSION "1.5"` and
share the same command set. Zone behaviour (below) was verified live on a
PowerZone Connect 4008 (firmware 2026.32.0) on 2026-12-07.

## Transport

- **TCP**, port **7621**. Send lines terminated with `\r\n`; the 4008 on
  firmware 2026.32.0 replies with bare `\n`, so read up to `\n`.
- **Batch limit:** the amp's transmit queue overflows when one batch needs more
  than ~33 replies (verified on the 4008: N=30 GETs fine, N=40 returns 33 acks
  then `#E0: TXQueue Overflow - Messages dropped`, and the rest never arrive).
  The client sends batched GETs in chunks of 20, holding its command lock across
  all chunks of one GET, and treats `#E0 … TXQueue Overflow` as a connection
  error.
- Also exposed over WebSocket (`ws://<ip>/ws`) and JSON-RPC (`http://<ip>/jrpc`,
  used by the official app for Wi-Fi/firmware). This integration uses raw TCP.
- The amp accepts **multiple simultaneous TCP clients** (verified: a long-lived
  `SUBSCRIBE` socket plus concurrent `GET` sockets all work). This integration
  keeps one command socket and one subscription socket per amp.

## Commands & responses

| Command | Response |
|---|---|
| `GET <param>` | `+<PARAM> <value>` (data) then `*GET <param>` (ack) |
| `SET <param> <value>` | `*SET <param> <value>` or `#SET …\|Exx: msg` |
| `<VERB>` (bare) | `*<VERB>` or `#<VERB>\|…` |
| `SUBSCRIBE <group>` | `*SUBSCRIBE <group>`, then async `+<PARAM> <value>` on change |
| `PING` | `PONG` then `*PING` |

- Data lines start with `+`, success acks with `*`, errors with `#…|Exx: msg`.
- Values may be quoted strings (`"…"`), bare integers, or bare floats.
- A batched send (`GET a\r\nGET b\r\n`) returns each command's data + ack in
  order; correlate by counting one terminating `*`/`#` per command.
- `GET *` dumps ~2371 parameters.

## Power

- `SYSTEM.STATUS.STATE` → `"ON"` / `"STANDBY"`. **Read-only** (`SET` → `E109 No
  setter`).
- Power is controlled by **bare command verbs**, not a settable parameter:
  - `POWER_ON` → `*POWER_ON`, STATE becomes `ON`.
  - `POWER_OFF` → `*POWER_OFF`, STATE becomes `STANDBY`.
- `SETUP.POWER.POWER_ON` is the *wake-source* mode enum (`AUDIO_DSP` / `AUDIO` /
  `TRIGGER` / `NETWORK`), **not** a live toggle. `SETUP.POWER.STANDBY_TIME` and
  `SETUP.POWER.MUTE_TIME` configure the auto-standby timers.
- **Caveat:** with the default `AUDIO_DSP` wake mode, `POWER_OFF` only *sticks*
  while no audio is present. If a signal is flowing, the amp re-wakes almost
  immediately (verified live: `STATE` returned to `ON` right after `POWER_OFF`
  while `SIGNAL_IN = SIGNAL`). Powering an amp off is therefore meaningful only
  when it is idle.

## Signal presence

- `SYSTEM.STATUS.SIGNAL_IN` / `SIGNAL_OUT` report `"SIGNAL"` when audio is present
  and `"OFF"` when not (verified live) — **not** `ON`/`OFF`. Treat any value other
  than `OFF`/`NONE`/empty as "signal present".

## Identity

- `SYSTEM.DEVICE.SERIAL`, `.MODEL_NAME`, `.VENDOR_NAME`, `.FIRMWARE`,
  `.FIRMWARE_DATE`, `.MAC`, `.WIFI_MAC`; `API_VERSION`; `SETUP.SYSTEM.DEVICE_NAME`.

## Outputs, zones, gain

- `OUT-n.GAIN` — final analog (post-DAC) gain in dB. Accepts a very wide range
  with no error (e.g. `+30`, `-120` all accepted), so callers must clamp.
- `OUT-n.MUTE` — `0`/`1`. `OUT-n.SRC` — assigned zone letter `A`–`H`.
- `ZONE-<letter>.NAME` — display name. Unused zones keep a default `Zone <letter>`
  name; a customized name means the zone (and its outputs) is in use. Several
  outputs can share one zone (paralleled channels).
- **Origin (ProA)** amps are bridge-tied: only **odd** outputs carry gain; even
  outputs read `0.00` and must not be written.
- `OUT-n.OUTPUT_MODE` — `OFF`, `4R` (read-only), `8R`, `70V`, `100V`, `BTL`. The
  two-channel modes (`70V`, `100V`, `BTL`) are set on the odd (primary) channel
  and take over the next one. Verified live on a PZC 4008 (fw 2026.32.0) with
  `OUT-3` in `BTL`: `OUT-4` still reports its own stale settings (`8R`, gain,
  mute, `SRC`) and the web UI greys it out as controlled by output 3. Changing
  them has no audible effect.

## Zones

From the *Open API for Installers* (edition 2026.24.1), checked live on a
PowerZone Connect 4008 (fw 2026.32.0) where noted.

- `ZONE.COUNT` — number of zones. The PDF lists A–D (4-channel models); the
  4008 reports `8` (A–H), so read this rather than assume. *(live)*
- `ZONE-x.GAIN` — float dB, Get/Set/Inc, documented range −80…0 (attenuation
  only, unlike `OUT-n.GAIN`). Effective range is `[ZONE-x.GAIN_MIN,
  ZONE-x.GAIN_MAX]` (both −80…0).
- `ZONE-x.MUTE` — `0`/`1`. `ZONE-x.MUTE_ENABLE` — when `0`, a mute SET fails
  with `E128 Mute disabled`.
- `ZONE-x.GPIO_VC` — wall volume control assignment (`0` = none). When set,
  `ZONE-x.GAIN` is read-only and a SET fails with `E126 Volume is controlled by
  GPIO volume control`.
- `ZONE-x.STEREO` — "stereo link zone with next zone". *(live)* Only odd zones
  (A, C, E, G) have it; `GET ZONE-B.STEREO` → `E107 Unknown Parameter`. So pairs
  are A+B, C+D, E+F, G+H.
- **Linked pairs** *(live)*: every output of a linked pair has `OUT-n.SRC` set to
  the **primary** letter (e.g. outputs 1–4 all `"A"`); nothing points at the
  secondary. The secondary keeps stale registers (gain `-40.00`, its old source,
  default `Zone B` name) and rejects writes: `SET ZONE-B.GAIN` / `SET
  ZONE-B.MUTE` → `E100 Channel is inactive (stereo)`. Writing the primary
  (`SET ZONE-A.GAIN -6.00`, `SET ZONE-A.MUTE 1`) is applied to the whole linked
  zone, as confirmed in the amp's web interface. The secondary's registers do
  not follow (`ZONE-B.GAIN` stayed `-40.00`).
- `ZONE-x.DYN.SIGNAL` — subscription only (DYN topic).

## Metering (subscription only)

- `<…>.DYN.SIGNAL` (dBFS) and `<…>.DYN.CLIP` (`0`/`1`) are **not pollable**
  (`GET …DYN…` → `Command Failed`); they only arrive via `SUBSCRIBE` and push on
  change.
- `SUBSCRIBE` targets a **group/prefix, not a leaf**: `OUT-1.DYN` is accepted,
  `OUT-1.DYN.CLIP` is rejected (`E119`), and `*.DYN.CLIP` is accepted. `SUBSCRIBE *`
  floods (~4900 lines / 4 s) — avoid it.
- This integration subscribes to `*.DYN.CLIP`, parses `+OUT-n.DYN.CLIP 1`, and
  latches a per-output "recent clip" for ~30 s (clips are momentary).

## Known error codes

| Code | Meaning |
|---|---|
| `E104` | Invalid parameter value |
| `E109` | No setter for parameter (read-only) |
| `E100` | Channel is inactive (stereo) |
| `E119` | String too long / invalid subscribe leaf |
| `E126` | Volume controlled by GPIO / not supported for non-primary channel |
| `E128` | Mute disabled |
| `Command Failed` | Unknown/unsupported parameter for `GET` |
| `Command Not Recognized` | Unknown command verb |
