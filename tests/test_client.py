from __future__ import annotations

import asyncio

import pytest

from custom_components.blaze_amp.pyblazeamp import (
    BlazeAmpClient,
    BlazeAmpCommandError,
    to_bool,
    to_float,
    to_int,
)


class FakeReader:
    def __init__(self, lines: list[str]) -> None:
        self._lines = [f"{line}\r\n".encode() for line in lines]

    async def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        return b""


class FakeWriter:
    def __init__(self) -> None:
        self.written = b""
        self.writes: list[bytes] = []
        self._closing = False

    def write(self, data: bytes) -> None:
        self.written += data
        self.writes.append(data)

    async def drain(self) -> None:
        pass

    def is_closing(self) -> bool:
        return self._closing

    def close(self) -> None:
        self._closing = True

    async def wait_closed(self) -> None:
        pass


def _patch_conn(monkeypatch, lines: list[str]) -> FakeWriter:
    writer = FakeWriter()
    reader = FakeReader(lines)

    async def _open(host, port):
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", _open)
    return writer


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1", True), ("0", False), ('"ON"', True), ("OFF", False), ("x", None)],
)
def test_to_bool(raw, expected):
    assert to_bool(raw) is expected


def test_to_float_and_int():
    assert to_float("-8.00") == -8.0
    assert to_float("nope") is None
    assert to_int("48000") == 48000
    assert to_int("") is None


async def test_get_parses_data_and_strips_quotes(monkeypatch):
    _patch_conn(
        monkeypatch,
        [
            '+SYSTEM.DEVICE.MODEL_NAME "PowerZone Connect 1008D"',
            "*GET SYSTEM.DEVICE.MODEL_NAME",
        ],
    )
    client = BlazeAmpClient("host")
    data = await client.async_get(["SYSTEM.DEVICE.MODEL_NAME"])
    assert data == {"SYSTEM.DEVICE.MODEL_NAME": "PowerZone Connect 1008D"}


async def test_batched_get_correlates_multiple_acks(monkeypatch):
    writer = _patch_conn(
        monkeypatch,
        [
            "+OUT-1.GAIN -8.00",
            "*GET OUT-1.GAIN",
            "+OUT-1.MUTE 0",
            "*GET OUT-1.MUTE",
        ],
    )
    client = BlazeAmpClient("host")
    data = await client.async_get(["OUT-1.GAIN", "OUT-1.MUTE"])
    assert data == {"OUT-1.GAIN": "-8.00", "OUT-1.MUTE": "0"}
    assert b"GET OUT-1.GAIN\r\nGET OUT-1.MUTE\r\n" == writer.written


async def test_missing_param_absent_from_result(monkeypatch):
    # Failed GET yields only the error ack, no +data line.
    _patch_conn(monkeypatch, ["#GET SYSTEM.DEVICE.MODEL|Command Failed"])
    client = BlazeAmpClient("host")
    data = await client.async_get(["SYSTEM.DEVICE.MODEL"])
    assert data == {}


async def test_set_error_raises_with_code(monkeypatch):
    _patch_conn(
        monkeypatch,
        ["#SET OUT-1.GAIN 999|E104: Invalid Parameter Value"],
    )
    client = BlazeAmpClient("host")
    with pytest.raises(BlazeAmpCommandError) as exc:
        await client.async_set("OUT-1.GAIN", "999")
    assert exc.value.code == "E104"


async def test_power_verbs_write_bare_command(monkeypatch):
    writer = _patch_conn(monkeypatch, ["*POWER_ON"])
    client = BlazeAmpClient("host")
    await client.async_power_on()
    assert writer.written == b"POWER_ON\r\n"


async def test_ping_ignores_pong_data_line(monkeypatch):
    _patch_conn(monkeypatch, ["PONG", "*PING"])
    client = BlazeAmpClient("host")
    await client.async_ping()  # should not raise


async def test_eof_drops_connection_and_reconnects(monkeypatch):
    # First connection returns EOF mid-exchange; the client must discard it and
    # open a fresh connection on the next call.
    opened = []

    def make_conn(lines):
        reader = FakeReader(lines)
        writer = FakeWriter()

        async def _open(host, port):
            opened.append(writer)
            return reader, writer

        return _open

    client = BlazeAmpClient("host")

    monkeypatch.setattr(asyncio, "open_connection", make_conn([]))  # immediate EOF
    with pytest.raises(Exception):
        await client.async_get(["SYSTEM.STATUS.STATE"])
    assert opened[0].is_closing() is True  # poisoned socket was dropped

    monkeypatch.setattr(
        asyncio,
        "open_connection",
        make_conn(["+SYSTEM.STATUS.STATE STANDBY", "*GET SYSTEM.STATUS.STATE"]),
    )
    data = await client.async_get(["SYSTEM.STATUS.STATE"])
    assert data == {"SYSTEM.STATUS.STATE": "STANDBY"}
    assert len(opened) == 2  # a brand-new connection was opened


def test_clip_subscription_latches_output():
    client = BlazeAmpClient("host", clip_latch_seconds=30)
    fired = []
    client._clip_callback = lambda: fired.append(True)
    assert client.clip_active(3) is False
    client._handle_sub_line("+OUT-3.DYN.CLIP 1")
    assert client.clip_active(3) is True
    assert fired == [True]


def test_clip_subscription_ignores_signal_and_inputs():
    client = BlazeAmpClient("host")
    client._handle_sub_line("+OUT-3.DYN.SIGNAL -42.1")
    client._handle_sub_line("+IN-100.DYN.CLIP 1")
    assert client.clip_active(3) is False


async def test_set_zone_gain_and_mute_wire_format(monkeypatch):
    writer = _patch_conn(
        monkeypatch, ["*SET ZONE-A.GAIN -12.50", "*SET ZONE-A.MUTE 1"]
    )
    client = BlazeAmpClient("h")
    await client.async_set_zone_gain("A", -12.5)
    await client.async_set_zone_mute("A", True)
    assert writer.written == b"SET ZONE-A.GAIN -12.50\r\nSET ZONE-A.MUTE 1\r\n"


async def test_set_zone_gain_gpio_locked_raises_e126(monkeypatch):
    _patch_conn(
        monkeypatch,
        ["#SET ZONE-A.GAIN -3.00|E126: Volume is controlled by GPIO volume control."],
    )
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


async def test_large_get_is_split_into_small_batches(monkeypatch):
    # A live 4008 drops replies once one batch needs more than ~33 answers
    # ("#E0: TXQueue Overflow"), so big GETs must go out in smaller batches.
    params = [f"ZONE-A.P{i}" for i in range(45)]
    lines: list[str] = []
    for p in params:
        lines += [f"+{p} {p[-2:]}", f"*GET {p}"]
    writer = _patch_conn(monkeypatch, lines)
    data = await BlazeAmpClient("h").async_get(params)
    assert len(data) == 45
    assert len(writer.writes) >= 3
    assert all(w.count(b"GET ") <= 20 for w in writer.writes)


async def test_tx_queue_overflow_raises_connection_error(monkeypatch):
    from custom_components.blaze_amp.pyblazeamp import BlazeAmpConnectionError

    _patch_conn(
        monkeypatch,
        ["+ZONE-A.GAIN -5.00", "*GET ZONE-A.GAIN", "#E0: TXQueue Overflow - Messages dropped"],
    )
    with pytest.raises(BlazeAmpConnectionError, match="TXQueue"):
        await BlazeAmpClient("h").async_get(["ZONE-A.GAIN", "ZONE-A.MUTE"])


async def test_set_waits_for_every_batch_of_a_get(monkeypatch):
    # A poll that spans several batches must hold the command lock throughout:
    # a SET acknowledged between batches would be overwritten in HA by the
    # poll's stale value from the first batch.
    params = [f"OUT-1.P{i}" for i in range(21)]
    lines: list[str] = []
    for p in params:
        lines += [f"+{p} 0", f"*GET {p}"]
    lines.append("*SET OUT-1.MUTE 1")
    writer = _patch_conn(monkeypatch, lines)

    real_readline = FakeReader.readline

    async def _yielding_readline(self):
        await asyncio.sleep(0)  # let the queued SET contend for the lock
        return await real_readline(self)

    monkeypatch.setattr(FakeReader, "readline", _yielding_readline)

    client = BlazeAmpClient("h")
    get_task = asyncio.create_task(client.async_get(params))
    await asyncio.sleep(0)
    await asyncio.sleep(0)  # the GET now holds the lock, mid first batch
    set_task = asyncio.create_task(client.async_set("OUT-1.MUTE", "1"))
    data, _ = await asyncio.gather(get_task, set_task)

    assert len(data) == 21
    assert [w.split(b" ", 1)[0] for w in writer.writes] == [b"GET", b"GET", b"SET"]
