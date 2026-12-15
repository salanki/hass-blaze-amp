# Testing

All targets run in a disposable Docker container (`python:3.12-slim`), so no
local Python setup is needed — just Docker.

```bash
make test         # full suite (live tests excluded)
make test-verbose # verbose
make test-fast    # -x --tb=short, fail-fast loop
make test-cov     # coverage report
make test-one TEST=tests/test_client.py::test_get_parses_data_and_strips_quotes
make lint         # ruff (read-only)
make fix          # ruff --fix
make check        # lint + test (CI gate)
```

## What's covered

- `test_client.py` — protocol parser: GET data/quote stripping, batched-GET ack
  correlation, `SET` error → `BlazeAmpCommandError(code=…)`, power verbs, PING,
  and clip-subscription latching/filtering. Uses a fake `asyncio` stream.
- `test_coordinator.py` — discovery (active-output detection, zone naming +
  disambiguation, Origin odd-only, bridged / Hi-Z partner outputs and removal
  of their stale entities), zone grouping (stereo pairs, both-flags,
  last-zone link, missing `ZONE.COUNT`), and the polled `AmpStatus` snapshot
  including zone state.
- `test_config_flow.py` — user flow, `cannot_connect`, duplicate-serial abort.
- `test_switch.py` / `test_number.py` / `test_binary_sensor.py` /
  `test_sensor.py` — entity state + actions against an in-memory `FakeClient`,
  gain-range rejection, clip push, and unload closing the client; zone gain/mute
  naming, zone limits and fallback, and GPIO-locked / mute-disabled rejection
  (both from polled state and from the amp's `E126`/`E128`, injected via
  `FakeClient.fail_sets`).

The in-memory `FakeClient` (in `conftest.py`) serves GETs from a realistic
parameter snapshot and mutates on SET, so `async_discover` and the coordinator
run for real against it.

## Live tests (opt-in, read-only)

`tests/test_live_readonly.py` talks to a real amplifier. They are **read-only**
(only GET/SUBSCRIBE — never SET/POWER) and excluded by default.

```bash
export BLAZE_AMP_HOST=192.168.30.248   # amplifier IP
export BLAZE_AMP_PORT=7621             # optional
make test-live
```

They skip cleanly if `BLAZE_AMP_HOST` is unset.
