"""Async client for the Blaze (PowerZone Connect) / Origin (ProA) TCP protocol.

The amplifiers expose a line-based control protocol on TCP port 7621
(``\\r\\n`` terminated). Both vendors share the same firmware API (verified
``API_VERSION "1.5"``).

Wire format
-----------
* ``GET <param>``      -> ``+<PARAM> <value>`` (data) then ``*GET <param>`` (ack)
* ``SET <param> <v>``  -> ``*SET <param> <v>`` (ack) or ``#SET ...|Exx: msg`` (error)
* bare verb (e.g. ``POWER_ON``/``POWER_OFF``) -> ``*<VERB>`` or ``#<VERB>|...``
* ``PING``             -> ``PONG`` then ``*PING``
* ``SUBSCRIBE <grp>``  -> ``*SUBSCRIBE <grp>`` then async ``+<PARAM> <value>``
  pushes on change. Targets are groups/prefixes, not leaves: ``OUT-1.DYN`` is
  accepted, ``OUT-1.DYN.CLIP`` is rejected (E119); ``*.DYN.CLIP`` is accepted.

This client keeps one persistent command socket (serialized through a lock) and
an optional second socket dedicated to the clip subscription. The amp accepts
multiple simultaneous TCP clients (verified).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable

from .exceptions import BlazeAmpCommandError, BlazeAmpConnectionError

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 7621
DEFAULT_TIMEOUT = 6.0
CLIP_SUBSCRIBE_TARGET = "*.DYN.CLIP"

# The amp's transmit queue overflows when one batch needs more than ~33 replies
# (verified live on a PZC 4008, fw 2026.32.0: it answers
# ``#E0: TXQueue Overflow - Messages dropped`` and silently drops the rest), so
# batched GETs are sent in chunks well under that.
MAX_BATCH = 20


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def to_float(value: str | None) -> float | None:
    """Coerce a raw protocol value to float, or None if not numeric."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_int(value: str | None) -> int | None:
    """Coerce a raw protocol value to int, or None if not numeric."""
    f = to_float(value)
    return int(f) if f is not None else None


def to_bool(value: str | None) -> bool | None:
    """Coerce a raw protocol value to bool. ``1``/``0`` and ``ON``/``OFF``."""
    if value is None:
        return None
    v = _strip_quotes(value).strip().upper()
    if v in ("1", "ON", "TRUE", "YES"):
        return True
    if v in ("0", "OFF", "FALSE", "NO"):
        return False
    return None


async def _close_writer(writer: asyncio.StreamWriter | None) -> None:
    """Close a writer and await transport teardown, suppressing errors."""
    if writer is None:
        return
    try:
        writer.close()
        await writer.wait_closed()
    except Exception:  # noqa: BLE001 - best-effort teardown
        pass


def _parse_error(line: str) -> BlazeAmpCommandError:
    # ``#SET OUT-1.GAIN x|E104: Invalid Parameter Value`` -> code E104
    body = line[1:]
    msg = body.split("|", 1)[1] if "|" in body else body
    code = None
    if ":" in msg:
        token = msg.split(":", 1)[0].strip()
        if token and token[0] in ("E", "e") and token[1:].isdigit():
            code = token.upper()
    return BlazeAmpCommandError(msg.strip(), code=code)


class BlazeAmpClient:
    """Persistent async client for a single amplifier."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        clip_latch_seconds: float = 30.0,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._clip_latch_seconds = clip_latch_seconds

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

        self._sub_task: asyncio.Task | None = None
        self._sub_writer: asyncio.StreamWriter | None = None
        self._clip_deadline: dict[int, float] = {}
        self._clip_callback: Callable[[], None] | None = None

    @property
    def host(self) -> str:
        return self._host

    # -- command socket --------------------------------------------------

    async def _ensure_connection(self) -> None:
        if self._writer is not None and not self._writer.is_closing():
            return
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port),
                timeout=self._timeout,
            )
        except (OSError, asyncio.TimeoutError) as err:
            self._reader = self._writer = None
            raise BlazeAmpConnectionError(
                f"cannot connect to {self._host}:{self._port}: {err}"
            ) from err

    async def _drop_connection(self) -> None:
        writer, self._writer, self._reader = self._writer, None, None
        await _close_writer(writer)

    async def _exchange(
        self, commands: list[str]
    ) -> tuple[dict[str, str], list[BlazeAmpCommandError]]:
        """Send commands and read until one ack (``*`` / ``#``) per command.

        Returns the collected ``{PARAM: value}`` data (quotes stripped) and any
        per-command errors, in send order. Callers decide whether errors matter
        (GET ignores them; SET / verbs raise).
        """
        async with self._lock:
            return await self._exchange_locked(commands)

    async def _exchange_locked(
        self, commands: list[str]
    ) -> tuple[dict[str, str], list[BlazeAmpCommandError]]:
        """:meth:`_exchange` body; the caller must hold ``self._lock``."""
        await self._ensure_connection()
        assert self._reader is not None and self._writer is not None
        payload = "".join(f"{c}\r\n" for c in commands).encode()
        try:
            self._writer.write(payload)
            await asyncio.wait_for(self._writer.drain(), timeout=self._timeout)
            data: dict[str, str] = {}
            errors: list[BlazeAmpCommandError] = []
            acks = 0
            while acks < len(commands):
                raw = await asyncio.wait_for(
                    self._reader.readline(), timeout=self._timeout
                )
                if not raw:
                    raise BlazeAmpConnectionError("connection closed by peer")
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                if line[0] == "+":
                    param, _, value = line[1:].partition(" ")
                    data[param] = _strip_quotes(value)
                elif line[0] == "*":
                    acks += 1
                elif line[0] == "#":
                    if "TXQueue Overflow" in line:
                        # Not a per-command ack: replies were dropped, so the
                        # exchange can never complete. Treat as I/O failure.
                        raise BlazeAmpConnectionError(f"amp dropped replies: {line[1:]}")
                    acks += 1
                    errors.append(_parse_error(line))
                # any other line (e.g. PONG) is ignored
        except (OSError, asyncio.TimeoutError) as err:
            await self._drop_connection()
            raise BlazeAmpConnectionError(f"I/O error: {err}") from err
        except (BlazeAmpConnectionError, asyncio.CancelledError):
            # EOF mid-exchange or a cancelled read leaves the socket in an
            # indeterminate state — discard it so the next call reconnects
            # cleanly instead of consuming a stale reply.
            await self._drop_connection()
            raise
        return data, errors

    async def async_get(self, params: Iterable[str]) -> dict[str, str]:
        """Batch-GET parameters; returns ``{param: value}`` for those that exist.

        Unknown parameters simply fail their GET and are absent from the result.
        The command lock is held across every batch, so a SET can never land
        between batches and be overwritten by the earlier batch's stale value.
        """
        param_list = list(params)
        if not param_list:
            return {}
        data: dict[str, str] = {}
        async with self._lock:
            for i in range(0, len(param_list), MAX_BATCH):
                chunk, _ = await self._exchange_locked(
                    [f"GET {p}" for p in param_list[i : i + MAX_BATCH]]
                )
                data.update(chunk)
        return data

    async def async_get_one(self, param: str) -> str | None:
        return (await self.async_get([param])).get(param)

    async def async_set(self, param: str, value: str) -> None:
        """Set a parameter; raises :class:`BlazeAmpCommandError` on rejection."""
        _, errors = await self._exchange([f"SET {param} {value}"])
        if errors:
            raise errors[0]

    async def async_command(self, verb: str) -> None:
        """Send a bare command verb (e.g. ``POWER_ON``); raises on rejection."""
        _, errors = await self._exchange([verb])
        if errors:
            raise errors[0]

    async def async_ping(self) -> None:
        _, errors = await self._exchange(["PING"])
        if errors:
            raise errors[0]

    # -- power / gain convenience ---------------------------------------

    async def async_power_on(self) -> None:
        await self.async_command("POWER_ON")

    async def async_power_off(self) -> None:
        await self.async_command("POWER_OFF")

    async def async_set_output_gain(self, output: int, gain_db: float) -> None:
        await self.async_set(f"OUT-{output}.GAIN", f"{gain_db:.2f}")

    async def async_set_output_mute(self, output: int, mute: bool) -> None:
        await self.async_set(f"OUT-{output}.MUTE", "1" if mute else "0")

    async def async_set_zone_gain(self, zone: str, gain_db: float) -> None:
        await self.async_set(f"ZONE-{zone}.GAIN", f"{gain_db:.2f}")

    async def async_set_zone_mute(self, zone: str, mute: bool) -> None:
        await self.async_set(f"ZONE-{zone}.MUTE", "1" if mute else "0")

    # -- clip subscription ----------------------------------------------

    def clip_active(self, output: int) -> bool:
        """Whether ``output`` clipped within the latch window."""
        deadline = self._clip_deadline.get(output)
        if deadline is None:
            return False
        return time.monotonic() < deadline

    async def async_start_clip_subscription(
        self, callback: Callable[[], None]
    ) -> None:
        """Open the dedicated subscription socket and watch for clip events."""
        self._clip_callback = callback
        if self._sub_task is None or self._sub_task.done():
            self._sub_task = asyncio.create_task(self._subscribe_loop())

    async def _subscribe_loop(self) -> None:
        backoff = 1.0
        while True:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self._host, self._port),
                    timeout=self._timeout,
                )
                self._sub_writer = writer
                writer.write(f"SUBSCRIBE {CLIP_SUBSCRIBE_TARGET}\r\n".encode())
                await writer.drain()
                backoff = 1.0
                while True:
                    raw = await reader.readline()
                    if not raw:
                        raise BlazeAmpConnectionError("subscription closed")
                    self._handle_sub_line(raw.decode(errors="replace").strip())
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - keep the watcher alive
                _LOGGER.debug("clip subscription for %s dropped: %s", self._host, err)
                await self._close_sub_writer()
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    def _handle_sub_line(self, line: str) -> None:
        # Expect ``+OUT-<n>.DYN.CLIP <0|1>``. Ignore everything else (acks,
        # input clips, signal lines if the amp ignores the narrow filter).
        if not line.startswith("+OUT-"):
            return
        param, _, value = line[1:].partition(" ")
        if not param.endswith(".DYN.CLIP"):
            return
        try:
            output = int(param.split(".", 1)[0].split("-", 1)[1])
        except (ValueError, IndexError):
            return
        if to_bool(value):
            self._clip_deadline[output] = time.monotonic() + self._clip_latch_seconds
            if self._clip_callback is not None:
                self._clip_callback()

    async def _close_sub_writer(self) -> None:
        writer, self._sub_writer = self._sub_writer, None
        await _close_writer(writer)

    async def async_close(self) -> None:
        """Tear down both sockets and the subscription task."""
        if self._sub_task is not None:
            self._sub_task.cancel()
            try:
                await self._sub_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._sub_task = None
        await self._close_sub_writer()
        async with self._lock:
            await self._drop_connection()
