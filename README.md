# Blaze / Origin Amplifier — Home Assistant integration

A local-control Home Assistant integration for **Blaze Audio PowerZone Connect**
and **Origin ProA** networked amplifiers. Both lines run the same firmware
control API (verified `API_VERSION 1.5`) over a TCP line protocol on port 7621,
so one integration drives both.

These amplifiers are typically fed audio from an upstream source (Dante, a
streamer, Music Assistant, etc.) where playback volume lives. This integration
controls the **amplifier hardware itself** — power, final per-output gain trim,
mute, and signal/clip monitoring — not the upstream playback.

## Features

- **Auto power state** — see whether each amp is awake or in auto-standby.
- **Power on/off** — wake an amp or drop it to standby (`POWER_ON`/`POWER_OFF`).
- **Per-output gain** — adjust the final analog output gain (dB) for each active
  output, named by its zone (e.g. *Kitchen Left*, *Wine Room*).
- **Per-output mute.**
- **Per-zone gain and mute** — the zone volume (`ZONE-x.GAIN`, −80…0 dB) and
  mute. Stereo-linked zones (a left/right pair) are combined into one entity,
  e.g. *Kitchen Left + Kitchen Right zone gain*.
- **Signal presence** — input/output signal sensors confirm audio is flowing.
- **Clip detection** — per-output "recent clip" sensor, latched from the live
  metering stream (clip flags are momentary and push-only).
- **Diagnostics** — power state, Dante clock, sample rate, Dante IP; firmware,
  model, serial, and MAC on the device.

## Entities (per amplifier)

| Entity | Domain | Notes |
|---|---|---|
| Power | `switch` | Amp-level `POWER_ON`/`POWER_OFF` |
| `<zone>` gain | `number` | `OUT-n.GAIN`, dB, slider (config) |
| `<zone>` mute | `switch` | `OUT-n.MUTE` |
| `<zone>` zone gain | `number` | `ZONE-x.GAIN`, dB, slider bounded by the zone's `GAIN_MIN`/`GAIN_MAX` (config) |
| `<zone>` zone mute | `switch` | `ZONE-x.MUTE` (control) |
| Input/Output signal | `binary_sensor` | `SYSTEM.STATUS.SIGNAL_IN/OUT` |
| `<zone>` recent clip | `binary_sensor` | latched from `DYN.CLIP` subscription |
| Power state / Dante clock / Sample rate / Dante IP | `sensor` | diagnostic |

Power is an amplifier-level capability, so it is a single **switch**, while gain,
mute, and clip are per output. Only outputs assigned to a *named* zone are
exposed; Origin (ProA) amplifiers are bridge-tied, so only odd output channels
are exposed. On a Blaze amp, an output set to a two-channel mode (**Bridge**,
**Hi-Z 70V** or **Hi-Z 100V**) takes over the next channel, so that partner
output gets no entities; ones created before it was bridged are removed when the
integration loads, along with the zone controls of a zone that output was the
last one feeding. Changing an output mode on the amp needs an integration
reload to show up.

Zone gain/mute are created for each zone that an exposed output is assigned to.
When a zone is stereo-linked to the next one (`ZONE-x.STEREO`), the pair gets a
single gain and a single mute that read and write the first zone of the pair
(the amp applies it to the whole linked zone). The name joins the zones' names
with `" + "`, leaving out any zone that still has its default `Zone X` name and
any second zone that no output is routed to (it is dormant, and may carry an
old label), so a linked *Zone A (CA Room)* + *Zone B* pair is just
*Zone A (CA Room) zone gain*.

## Installation

### HACS (recommended)
1. HACS → Integrations → ⋮ → *Custom repositories*.
2. Add `https://github.com/salanki/hass-blaze-amp` as an *Integration*.
3. Install **Blaze / Origin Amplifier**, restart Home Assistant.

### Manual
Copy `custom_components/blaze_amp` into your Home Assistant `config/custom_components/`
directory and restart.

## Configuration

Settings → Devices & Services → **Add Integration** → *Blaze / Origin Amplifier*.
Enter the amplifier's IP address (control port defaults to 7621). Add one entry
per amplifier. If an amp's IP later changes (e.g. DHCP), use **Reconfigure** on
its entry — the serial number is matched so you can't point it at the wrong unit.

Discovery is manual: the amps are typically on a management/AV VLAN, and the
mDNS service type for the control API is not yet confirmed. The serial number is
used as the unique ID, so re-adding by IP is safe.

## Notes & limitations

- `OUT-n.GAIN` accepts an unclamped range on the wire; the slider is bounded to a
  safe musical range (−80…+12 dB) and values are clamped before writing.
- Clip flags are only available via the live subscription stream (not pollable)
  and are momentary, so the "recent clip" sensor latches for ~30 s.
- With the amp's default auto-wake mode, turning **off** an amp only sticks while
  no audio is present — if a signal is flowing it re-wakes immediately. Power-off
  is meaningful for idle amps.
- If a zone's volume is assigned to a GPIO wall volume control, the amp makes
  its gain read-only: the zone gain entity still shows the value but rejects
  changes. Likewise zone mute rejects changes when mute is disabled for the zone
  on the amp.
- Zone names and stereo links are read at setup. After changing them on the amp,
  reload the integration.
- EQ, limiters, speaker presets, Wi-Fi, firmware, and source routing are out of
  scope.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and
[API_NOTES.md](API_NOTES.md) for the reverse-engineered protocol reference.

## License

MIT — see [LICENSE](LICENSE).
