"""Transport layer for scanner communication."""

from __future__ import annotations

import contextlib
import threading
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from urllib.parse import parse_qs, urlsplit

import serial as serial_module

from uniden_scanner.exceptions import ConnectionLostError, TransportError

if TYPE_CHECKING:
    import serial

# Schemes pyserial's serial_for_url dispatches on that this project actually
# documents/uses (README: direct TCP, RFC 2217, spy debugging wrapper).
# Anything else (e.g. spy's own arbitrary-file-write sink, see below) is
# rejected by default since serial_for_url treats the port string as code,
# not just an address.
_ALLOWED_URL_SCHEMES = frozenset({"socket", "rfc2217", "spy"})


@runtime_checkable
class Transport(Protocol):
    """Abstract transport protocol for scanner communication."""

    def open(self) -> None: ...
    def close(self) -> None: ...
    def write(self, data: bytes) -> None: ...
    def read_until(self, terminator: bytes, max_bytes: int | None = None) -> bytes: ...
    def reset_input_buffer(self) -> None: ...

    @property
    def is_open(self) -> bool: ...

    @property
    def baudrate(self) -> int: ...


class SerialTransport:
    """Transport using pyserial for real scanner communication.

    Security: `port` is a trust boundary, not just a device identifier.
    pyserial's serial_for_url dispatches on URL scheme (socket://, rfc2217://,
    spy://, ...); some handlers are powerful sinks (e.g. spy://...?file=PATH
    writes to an arbitrary file, socket://host:port connects to an arbitrary
    host). `open()` enforces an allow-list of schemes this project documents
    and additionally blocks spy://'s `file=` option. Even so, `port` should
    only ever come from a trusted caller (CLI flag, local config) — never
    from untrusted/remote input, allow-list notwithstanding.
    """

    def __init__(self, port: str, baudrate: int = 9600, timeout: float = 2.0) -> None:
        self._port = port
        self._baudrate = baudrate
        self._timeout = timeout
        self._serial: serial.Serial | None = None

    def open(self) -> None:
        if self._serial is not None:
            self.close()
        self._check_url_scheme()
        try:
            self._serial = serial_module.serial_for_url(
                self._port, self._baudrate, timeout=self._timeout
            )
        except (serial_module.SerialException, ValueError, OSError) as e:
            raise TransportError(f"Failed to open {self._port}: {e}") from e

    def _check_url_scheme(self) -> None:
        """Reject undocumented serial URL schemes and spy://'s file= sink."""
        if "://" not in self._port:
            return  # plain OS device path (e.g. /dev/ttyUSB0, COM3)
        scheme = self._port.split("://", 1)[0].lower()
        if scheme not in _ALLOWED_URL_SCHEMES:
            raise TransportError(
                f"Disallowed serial URL scheme {scheme!r}; allowed: "
                f"{sorted(_ALLOWED_URL_SCHEMES)} or a plain device path"
            )
        if scheme == "spy" and "file" in parse_qs(
            urlsplit(self._port).query, keep_blank_values=True
        ):
            raise TransportError(
                "spy:// URLs with a 'file' option are disallowed "
                "(arbitrary file write); omit 'file' to log to stderr instead"
            )

    def close(self) -> None:
        if self._serial is not None:
            try:
                with contextlib.suppress(serial_module.SerialException):
                    self._serial.close()
            finally:
                self._serial = None

    def write(self, data: bytes) -> None:
        ser = self._serial
        if ser is None:
            raise TransportError("Transport not open")
        try:
            ser.write(data)
        except serial_module.SerialException as e:
            raise ConnectionLostError(f"Write failed on {self._port}: {e}") from e

    def read_until(self, terminator: bytes, max_bytes: int | None = None) -> bytes:
        ser = self._serial
        if ser is None:
            raise TransportError("Transport not open")
        try:
            result: bytes = ser.read_until(terminator, max_bytes)
            return result
        except serial_module.SerialException as e:
            raise ConnectionLostError(f"Read failed on {self._port}: {e}") from e

    def reset_input_buffer(self) -> None:
        """Discard any unread bytes buffered by the OS/driver. Best-effort."""
        ser = self._serial
        if ser is None:
            return
        with contextlib.suppress(serial_module.SerialException):
            ser.reset_input_buffer()

    @property
    def is_open(self) -> bool:
        return self._serial is not None

    @property
    def baudrate(self) -> int:
        return self._baudrate


class MockTransport:
    """In-memory transport for testing — queues responses and records sent data."""

    def __init__(self) -> None:
        self._responses: list[bytes | Exception] = []
        self._sent: list[bytes] = []
        self._is_open: bool = False
        self._lock = threading.Lock()
        self._write_exc: Exception | None = None
        self._write_after: int = 0
        self.read_gate: threading.Event | None = None
        self.read_started = threading.Event()
        self.reset_input_buffer_calls: int = 0

    def open(self) -> None:
        with self._lock:
            self._is_open = True

    def close(self) -> None:
        with self._lock:
            self._is_open = False

    def write(self, data: bytes) -> None:
        with self._lock:
            if not self._is_open:
                raise TransportError("Transport not open")
            if self._write_exc is not None:
                if self._write_after <= 0:
                    exc, self._write_exc = self._write_exc, None
                    raise exc
                self._write_after -= 1
            self._sent.append(data)

    def read_until(self, terminator: bytes, max_bytes: int | None = None) -> bytes:
        gate = self.read_gate
        if gate is not None:
            self.read_started.set()
            gate.wait(timeout=5.0)
        with self._lock:
            if not self._is_open:
                raise TransportError("Transport not open")
            if not self._responses:
                raise TransportError("No queued responses")
            item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if max_bytes is not None:
            return item[:max_bytes]
        return item

    def reset_input_buffer(self) -> None:
        """Discard one buffered stale response, mirroring real hardware semantics.

        Only pops the head of the queue (rather than clearing it) so tests can
        queue a stale frame followed by the next command's real response and
        assert the stale one alone gets discarded.
        """
        with self._lock:
            if self._responses:
                self._responses.pop(0)
            self.reset_input_buffer_calls += 1

    @property
    def is_open(self) -> bool:
        return self._is_open

    @property
    def baudrate(self) -> int:
        return 9600

    def queue_response(self, *responses: str) -> None:
        """Queue one or more responses (as strings, will be CR-terminated)."""
        for r in responses:
            with self._lock:
                self._responses.append(r.encode("ascii") + b"\r")

    def queue_error(self, exc: Exception) -> None:
        """Queue an exception to be raised on the next read_until call."""
        with self._lock:
            self._responses.append(exc)

    def queue_raw(self, data: bytes) -> None:
        """Queue exact bytes with no auto-CR and no ASCII encoding.

        For testing unterminated, non-ASCII, or true-empty (b"") frames.
        """
        with self._lock:
            self._responses.append(data)

    def raise_on_write(self, exc: Exception, after: int = 0) -> None:
        """Arm `write` to raise `exc` after `after` further successful writes."""
        with self._lock:
            self._write_exc = exc
            self._write_after = after

    def get_sent(self) -> list[str]:
        """Return all sent commands as decoded strings (without CR)."""
        with self._lock:
            return [b.rstrip(b"\r").decode("ascii") for b in self._sent]

    def reset(self) -> None:
        """Clear all queued responses and sent history."""
        with self._lock:
            self._responses.clear()
            self._sent.clear()
            self._write_exc = None
            self._write_after = 0
            self.read_gate = None
            self.read_started.clear()
            self.reset_input_buffer_calls = 0
