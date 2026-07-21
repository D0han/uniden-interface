"""Scanner class — main entry point for all scanner operations."""

from __future__ import annotations

import csv
import io
import json
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

from uniden_scanner.chirp import import_chirp_csv
from uniden_scanner.ctcss_dcs import display_to_wire_code
from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    ConnectionLostError,
    ProgramModeError,
    TransportError,
    TransportTimeoutError,
    UnidenError,
    ValidationError,
)
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    PriorityMode,
    ScannerGroup,
    ScannerSnapshot,
    ScannerStatus,
    SearchSettings,
    ServiceSearchGroup,
    channel_from_dict,
    channel_to_dict,
)
from uniden_scanner.protocol import MAX_FRAME_BYTES, ProtocolHandler
from uniden_scanner.transport import SerialTransport, Transport
from uniden_scanner.validators import (
    FREQ_MAX_RAW,
    MAX_CHANNELS,
    contains_control_chars,
    validate_channel_index,
    validate_channel_name,
    validate_charge_time,
    validate_contrast,
    validate_ctcss_dcs,
    validate_custom_search_index,
    validate_delay,
    validate_frequency_range,
    validate_group_bitmask,
    validate_squelch,
    validate_volume,
)

PROBE_BAUDRATES = (115200, 57600, 38400, 19200, 9600, 4800)
PROBE_TIMEOUT = 0.5

_MAX_IMPORT_TEXT_LEN = 16 * 1024 * 1024

_log = logging.getLogger(__name__)

_T = TypeVar("_T")


def _first(fields: list[str], cmd: str) -> str:
    """Return the first response field, raising CommandError if empty."""
    if not fields:
        raise CommandError(f"Empty response for {cmd}")
    return fields[0]


def _parse_int(fields: list[str], cmd: str) -> int:
    """Return the first response field parsed as int, raising CommandError if malformed."""
    value = _first(fields, cmd)
    try:
        return int(value)
    except ValueError as exc:
        raise CommandError(f"Malformed {cmd} response: {fields!r}") from exc


class Scanner:
    """High-level interface to a Uniden BC125AT/UBC125XLT/UBC126AT scanner."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._protocol = ProtocolHandler(transport)
        self._in_program_mode = False
        self._pm_depth = 0
        self._lock = threading.RLock()
        self._lock_depth = 0
        self._pending_lost: (
            tuple[Callable[[ConnectionLostError], None], ConnectionLostError] | None
        ) = None
        self._lost_cb = threading.local()
        self.on_connection_lost: Callable[[TransportError], None] | None = None

    @property
    def _in_lost_callback(self) -> bool:
        """Per-thread re-entrancy guard for the connection-lost callback.

        Backed by ``threading.local`` so one thread's callback in flight
        doesn't suppress another thread's independent ``ConnectionLostError``.
        """
        return getattr(self._lost_cb, "active", False)

    @_in_lost_callback.setter
    def _in_lost_callback(self, value: bool) -> None:
        self._lost_cb.active = value

    @classmethod
    def connect(cls, port: str, baudrate: int = 9600, timeout: float = 2.0) -> Scanner:
        """Create a Scanner connected via serial port at a specific baud rate."""
        transport = SerialTransport(port, baudrate, timeout)
        transport.open()
        return cls(transport)

    @classmethod
    def auto_connect(cls, port: str, timeout: float = 2.0) -> Scanner:
        """Probe the scanner at multiple baud rates and connect at the fastest working rate."""
        found: int | None = None
        for baudrate in PROBE_BAUDRATES:
            transport = SerialTransport(port, baudrate, PROBE_TIMEOUT)
            try:
                transport.open()
            except TransportError:
                # Port doesn't exist or can't be opened — no point trying other rates
                raise
            try:
                ProtocolHandler(transport).execute("MDL")
            except (TransportError, CommandError, CommandNotAvailableError) as exc:
                _log.debug("Baudrate probe at %d failed: %s", baudrate, exc)
                continue
            else:
                found = baudrate
                break
            finally:
                transport.close()
        if found is not None:
            return cls.connect(port, found, timeout)
        rates = ", ".join(str(r) for r in PROBE_BAUDRATES)
        raise TransportError(f"Could not auto-detect baudrate on {port} (tried {rates})")

    @property
    def baudrate(self) -> int:
        """Return the baud rate of the underlying transport."""
        return self._transport.baudrate

    @property
    def in_program_mode(self) -> bool:
        """Whether the scanner is believed to be in program (remote) mode.

        Reflects the library's tracked state. After a swallowed close()/EPG
        failure this may be the only signal the device could still be in
        remote mode with a frozen display.
        """
        with self._locked():
            return self._in_program_mode

    def __enter__(self) -> Scanner:
        with self._locked():
            if not self._transport.is_open:
                self._transport.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the connection, exiting program mode if active.

        If a :class:`~uniden_scanner.monitor.ScannerMonitor` is running against
        this scanner, call ``monitor.stop()`` before ``close()``. The two are
        intentionally decoupled — closing here does not stop the monitor
        thread, and a poll in flight will instead surface as a broken
        connection via the monitor's ``on_monitor_stopped`` callback.
        """
        with self._locked():
            if self._in_program_mode:
                try:
                    self._exit_program_mode()
                except Exception:
                    _log.warning("Failed to exit program mode on close", exc_info=True)
            if self._transport.is_open:
                self._transport.close()
            self._pm_depth = 0

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Acquire the reentrant lock, tracking depth for deferred-callback firing.

        ``self._lock`` is an RLock, so nested acquisitions on the same thread
        (e.g. ``_program_execute`` calling into ``_execute``) don't actually
        free the lock until the outermost holder releases it. A pending
        ``on_connection_lost`` callback is deferred until lock depth returns
        to zero on this thread, and only fires AFTER the lock is fully
        released — never while any frame on this thread still holds it.
        """
        self._lock.acquire()
        self._lock_depth += 1
        try:
            yield
        finally:
            self._lock_depth -= 1
            fire = self._pending_lost if self._lock_depth == 0 else None
            if fire is not None:
                self._pending_lost = None
            self._lock.release()  # release BEFORE firing — lock fully free
            if fire is not None:
                cb, lost = fire
                try:
                    cb(lost)
                except Exception:
                    _log.exception(
                        "on_connection_lost callback raised; suppressing so the "
                        "original ConnectionLostError propagates to the caller"
                    )
                finally:
                    self._in_lost_callback = False

    def _with_connection_lost(self, action: Callable[[], _T]) -> _T:
        """Run *action* under the lock, deferring on_connection_lost until fully released.

        The callback is recorded via ``_pending_lost`` and fires only when
        ``_locked()`` unwinds to lock depth zero on this thread, after the
        lock is entirely released — see ``_locked()``. The reentrancy guard
        ensures a callback that re-enters ``_execute`` on the same thread
        doesn't re-fire itself.
        """
        with self._locked():
            try:
                return action()
            except ConnectionLostError as exc:
                if self.on_connection_lost is not None and not self._in_lost_callback:
                    self._in_lost_callback = True
                    self._pending_lost = (self.on_connection_lost, exc)
                raise

    def _execute(self, command: str, params: list[str] | None = None) -> list[str]:
        """Thread-safe command execution with connection-lost callback."""
        return self._with_connection_lost(lambda: self._protocol.execute(command, params))

    # --- Program mode management ---

    def _enter_program_mode(self) -> None:
        """Idempotent, lock-atomic: no-op if already in program mode."""
        with self._locked():
            if self._in_program_mode:
                return
            try:
                self._execute("PRG")
            except CommandNotAvailableError as exc:
                raise ProgramModeError("Failed to enter program mode") from exc
            self._in_program_mode = True

    def _exit_program_mode(self) -> None:
        """Idempotent, lock-atomic: no-op if not in program mode.

        Always clears ``_in_program_mode`` after an EPG attempt (via the
        ``finally``), so the library never trusts a stale "in program mode"
        flag when EPG fails — the safe direction (a wrongly-cleared flag just
        costs one idempotent PRG re-entry next command; a wrongly-retained
        flag causes NG failures).
        """
        with self._locked():
            if not self._in_program_mode:
                return
            try:
                self._execute("EPG")
            except CommandNotAvailableError:
                # EPG NG => device is provably already OUT of program mode;
                # absorb (not an error). finally still clears the flag.
                return
            except (CommandError, TransportError) as exc:
                # State unknown (ERR / timeout / connection loss): surface a
                # typed ProgramModeError, distinguishable from an ordinary
                # command failure. finally still clears the flag.
                raise ProgramModeError("Failed to exit program mode; state reset") from exc
            finally:
                self._in_program_mode = False

    def _ensure_program_mode(self) -> None:
        """Lazily enter program mode if not already in it, atomically."""
        with self._locked():
            if not self._in_program_mode:
                self._enter_program_mode()

    def _program_execute(self, command: str, params: list[str] | None = None) -> list[str]:
        """Ensure program mode and execute *command* under a single lock hold.

        Closes the TOCTOU window between a bare ``_ensure_program_mode()``
        call and the following ``_execute()`` — without this, a concurrent
        thread's ``program_mode()`` exit could interleave between the two
        and send the command outside program mode.
        """
        with self._locked():
            self._ensure_program_mode()
            return self._execute(command, params)

    @contextmanager
    def program_mode(self) -> Iterator[Scanner]:
        """Context manager for explicit program mode batching.

        Reentrant across overlapping callers via a depth counter: program
        mode is only exited (EPG sent) when the last overlapping
        ``program_mode()`` context exits. The counter is incremented only
        AFTER a successful ``_enter_program_mode()`` so a failed PRG never
        leaks depth, and the decrement is clamped at zero so a concurrent
        ``exit_program_mode()`` force-reset can't drive it negative.
        """
        with self._locked():
            self._enter_program_mode()  # may raise; _pm_depth untouched on failure
            self._pm_depth += 1
        try:
            yield self
        finally:
            with self._locked():
                self._pm_depth = max(0, self._pm_depth - 1)
                if self._pm_depth == 0:
                    self._exit_program_mode()

    def exit_program_mode(self) -> None:
        """Exit program mode if currently in it, resuming normal scanning.

        Unconditional force-exit: resets the ``program_mode()`` depth counter
        to zero, so it is incompatible with any currently open (overlapping)
        ``program_mode()`` context — such a context, on its own exit, will find
        program mode already gone and won't re-enter it.
        """
        with self._locked():
            if self._pm_depth > 0:
                _log.warning(
                    "exit_program_mode() force-exiting while %d program_mode() "
                    "context(s) are still open; those contexts will no longer be "
                    "in program mode",
                    self._pm_depth,
                )
            try:
                self._exit_program_mode()
            finally:
                self._pm_depth = 0

    # --- Non-program-mode commands ---

    def get_model(self) -> str:
        """MDL — Get scanner model name."""
        return _first(self._execute("MDL"), "MDL")

    def get_version(self) -> str:
        """VER — Get firmware version."""
        return _first(self._execute("VER"), "VER")

    def get_volume(self) -> int:
        """VOL — Get current volume level (0-15)."""
        fields = self._execute("VOL")
        return _parse_int(fields, "VOL")

    def set_volume(self, level: int) -> None:
        """VOL,level — Set volume level (0-15)."""
        validate_volume(level)
        self._execute("VOL", [str(level)])

    def get_squelch(self) -> int:
        """SQL — Get current squelch level (0-15)."""
        fields = self._execute("SQL")
        return _parse_int(fields, "SQL")

    def set_squelch(self, level: int) -> None:
        """SQL,level — Set squelch level (0-15)."""
        validate_squelch(level)
        self._execute("SQL", [str(level)])

    # --- Real-time status (undocumented commands) ---

    def get_status(self) -> ScannerStatus:
        """GLG — Get real-time scanner reception status.

        Returns the current scanner state: frequency, modulation, channel,
        squelch open/closed, CTCSS/DCS, and mute status.  When the scanner
        is actively scanning (no reception), the returned status will have an
        empty frequency and ``is_scanning`` will be True.

        This is an undocumented command confirmed working on UBC125XLT.
        It works **outside** program mode and does not interrupt scanning.
        """
        fields = self._execute("GLG")
        return ScannerStatus.from_glg_fields(fields)

    def get_battery_level(self) -> int | None:
        """BAV — Get battery voltage/level indicator (undocumented).

        Returns an integer value representing battery level (e.g. 13),
        or ``None`` if the command is not supported.  The exact scale
        is undocumented.

        A timeout propagates as :class:`TransportTimeoutError`; only a fast
        ERR/NG response is treated as "unsupported" and swallowed to ``None``.
        """
        try:
            fields = self._execute("BAV")
        except (CommandError, CommandNotAvailableError) as exc:
            _log.debug("BAV probe failed (unsupported?): %s", exc)
            return None
        # TransportTimeoutError now propagates: a no-response timeout is a comms
        # problem the monitor's consecutive-timeout heuristic must see, not a
        # silently-swallowed "unsupported".
        if not fields or not fields[0]:
            return None
        try:
            return int(fields[0])
        except ValueError:
            _log.debug("Unparseable BAV response: %r", fields)
            return None

    def get_signal_strength(self) -> tuple[int, Frequency] | None:
        """PWR — Get signal strength and frequency (undocumented).

        Returns ``(rssi, frequency)`` where rssi is a raw 0-1023 A/D value,
        or ``None`` if the command is not supported by this scanner.

        A timeout propagates as :class:`TransportTimeoutError`; only a fast
        ERR/NG response is treated as "unsupported" and swallowed to ``None``.
        On firmware where PWR times out rather than answering NG, a monitor
        with ``include_signal_strength=True`` will count those timeouts toward
        its disconnect heuristic — accepted tradeoff, see E4 fix-plan.
        """
        try:
            fields = self._execute("PWR")
        except (CommandError, CommandNotAvailableError) as exc:
            _log.debug("PWR probe failed (unsupported?): %s", exc)
            return None
        # TransportTimeoutError now propagates: a no-response timeout is a comms
        # problem the monitor's consecutive-timeout heuristic must see, not a
        # silently-swallowed "unsupported".
        if not fields or len(fields) < 2:
            return None
        try:
            rssi = int(fields[0])
            freq = Frequency(raw=int(fields[1])) if fields[1] else Frequency()
            return rssi, freq
        except (ValueError, IndexError):
            _log.debug("Unparseable PWR response: %r", fields)
            return None

    # --- Connection management ---

    def ping(self) -> bool:
        """Send MDL as a lightweight health check.

        Returns True if the scanner responds, False on any error.
        """
        try:
            self._execute("MDL")
            return True
        except (TransportError, CommandError, CommandNotAvailableError):
            return False

    def reconnect(self) -> None:
        """Close and reopen the transport, resetting program mode state.

        Useful after a connection drop in long-running monitoring sessions.

        Clears the tracked ``_in_program_mode`` flag but deliberately leaves
        the ``program_mode()`` depth counter untouched -- unlike :meth:`close`,
        which is terminal and zeroes it. The counter still equals the number
        of open ``program_mode()`` contexts, so if one is open across the
        reconnect, a later program-mode command inside it lazily re-sends PRG
        and the eventual outermost exit still sends EPG. The one gap: if such a
        block issues no further program-mode command before exiting, no EPG is
        sent for that session and the device could be left in remote mode with
        a frozen display (mirroring the caveat on :attr:`in_program_mode`).
        """
        with self._locked():
            if self._in_program_mode:
                self._in_program_mode = False
            if self._transport.is_open:
                self._transport.close()
            self._transport.open()

    # --- Raw protocol access ---

    def execute_raw(self, command: str, params: list[str] | None = None) -> list[str]:
        """Send an arbitrary command and return raw parsed response fields.

        Thread-safe but performs no program-mode management. Framing-character
        validation is enforced one layer down by ProtocolHandler.execute.
        """
        return self._execute(command, params)

    _SEND_RAW_MAX_LEN = 256

    def send_raw(self, data: str) -> str:
        """Write arbitrary bytes and read a raw response line.

        Bypasses the ProtocolHandler entirely.  The caller is responsible
        for framing (add ``\\r`` if needed) -- embedded ``\\r`` in the
        request is permitted (e.g. multi-command framing) and is not
        validated here.  Responses ARE validated: they must be ASCII,
        correctly framed, and free of control characters, or a
        ``CommandError``/``TransportTimeoutError`` is raised and the stale
        input is drained on the next call.  Returns the raw response string
        (stripped of the trailing ``\\r``).
        """
        if len(data) > self._SEND_RAW_MAX_LEN:
            raise ValidationError(
                f"send_raw payload too long: {len(data)} > {self._SEND_RAW_MAX_LEN}"
            )
        try:
            encoded = data.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValidationError(f"send_raw payload contains non-ASCII characters: {exc}") from exc

        def _op() -> str:
            self._protocol.drain_if_needed()  # layer 2: under lock, reads/clears _needs_drain
            self._transport.write(encoded)
            raw = self._transport.read_until(b"\r", MAX_FRAME_BYTES)
            if not raw.endswith(b"\r"):  # layer 1: partial/dead-peer read
                self._protocol.mark_drain()  # layer 2: under lock, sets _needs_drain
                raise TransportTimeoutError(f"Incomplete send_raw response: {raw!r}")
            try:  # layer 3: bare UnicodeDecodeError -> CommandError
                decoded = raw.decode("ascii")
            except UnicodeDecodeError as exc:
                raise CommandError(f"Non-ASCII send_raw response: {raw!r}") from exc
            stripped = decoded.strip()
            if contains_control_chars(stripped):
                self._protocol.mark_drain()  # layer 4: control-char frame, drain before next call
                raise CommandError(f"send_raw response contains control characters: {raw!r}")
            return stripped

        return self._with_connection_lost(_op)

    # --- Snapshot / restore ---

    def snapshot(
        self,
        include_channels: bool = False,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> ScannerSnapshot:
        """Capture a snapshot of configurable scanner state.

        When *include_channels* is True the 500-channel download is included
        (slow).  The optional *progress_callback* is forwarded to
        ``download_all_channels``. Global lockout frequencies (``GLF``) are
        NOT captured or restored — use ``get_global_lockout_frequencies()``/
        ``lock_frequency()``/``unlock_frequency()`` directly if needed.
        """
        with self.program_mode():
            snap = ScannerSnapshot(
                volume=self.get_volume(),
                squelch=self.get_squelch(),
                backlight=self.get_backlight(),
                contrast=self.get_contrast(),
                charge_time=self.get_charge_time(),
                keypad=self.get_keypad(),
                priority=self.get_priority(),
                weather_alert=self.get_weather_alert(),
                search_settings=self.get_search_settings(),
                close_call=self.get_close_call(),
                channel_group=self.get_channel_group(),
                service_search_group=self.get_service_search_group(),
                custom_search_group=self.get_custom_search_group(),
                custom_search_ranges=[self.get_custom_search_range(i) for i in range(1, 11)],
            )
            if include_channels:
                snap.channels = self.download_all_channels(progress_callback)
        return snap

    def restore(
        self,
        snap: ScannerSnapshot,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> None:
        """Restore scanner state from a previously captured snapshot."""
        with self.program_mode():
            self.set_volume(snap.volume)
            self.set_squelch(snap.squelch)
            self.set_backlight(snap.backlight)
            self.set_contrast(snap.contrast)
            self.set_charge_time(snap.charge_time)
            self.set_keypad(snap.keypad)
            self.set_priority(snap.priority)
            self.set_weather_alert(snap.weather_alert)
            self.set_search_settings(snap.search_settings)
            self.set_close_call(snap.close_call)
            self.set_channel_group(snap.channel_group)
            self.set_service_search_group(snap.service_search_group)
            self.set_custom_search_group(snap.custom_search_group)
            for sr in snap.custom_search_ranges:
                self.set_custom_search_range(sr)
            if snap.channels is not None:
                self.upload_channels(
                    snap.channels, skip_empty=False, progress_callback=progress_callback
                )

    @contextmanager
    def monitoring_session(self, include_channels: bool = False) -> Iterator[Scanner]:
        """Context manager that snapshots state on entry and restores on exit.

        Use this to reconfigure the scanner for a monitoring session while
        guaranteeing the original configuration is restored afterward.
        """
        snap = self.snapshot(include_channels=include_channels)
        try:
            yield self
        except BaseException as primary:
            try:
                self.restore(snap)
            except Exception as restore_exc:
                _log.warning(
                    "State restore failed during error unwind; scanner left in "
                    "session configuration",
                    exc_info=True,
                )
                primary.add_note(
                    f"uniden_scanner: monitoring_session restore() also failed "
                    f"({restore_exc!r}); device left in modified session config"
                )
            raise
        else:
            self.restore(snap)

    # --- Program-mode commands ---

    def get_backlight(self) -> BacklightMode:
        """BLT — Get backlight mode."""
        fields = self._program_execute("BLT")
        try:
            return BacklightMode(_first(fields, "BLT"))
        except ValueError as exc:
            raise CommandError(f"Malformed BLT response: {fields!r}") from exc

    def set_backlight(self, mode: BacklightMode) -> None:
        """BLT,mode — Set backlight mode."""
        self._program_execute("BLT", [mode.value])

    def get_charge_time(self) -> int:
        """BSV — Get battery charge time in hours (1-16)."""
        fields = self._program_execute("BSV")
        return _parse_int(fields, "BSV")

    def set_charge_time(self, hours: int) -> None:
        """BSV,hours — Set battery charge time (1-16)."""
        validate_charge_time(hours)
        self._program_execute("BSV", [str(hours)])

    def clear_all_memory(self) -> None:
        """CLR — Clear all channels in memory."""
        self._program_execute("CLR")

    def get_keypad(self) -> KeypadSettings:
        """KBP — Get keypad lock and beep settings."""
        fields = self._program_execute("KBP")
        return KeypadSettings.from_wire_fields(fields)

    def set_keypad(self, settings: KeypadSettings) -> None:
        """KBP,beep_level,lock — Set keypad settings."""
        self._program_execute("KBP", settings.to_wire_params())

    def get_priority(self) -> PriorityMode:
        """PRI — Get priority mode."""
        fields = self._program_execute("PRI")
        try:
            return PriorityMode(int(_first(fields, "PRI")))
        except ValueError as exc:
            raise CommandError(f"Malformed PRI response: {fields!r}") from exc

    def set_priority(self, mode: PriorityMode) -> None:
        """PRI,mode — Set priority mode."""
        self._program_execute("PRI", [str(mode.value)])

    def get_channel_group(self) -> ScannerGroup:
        """SCG — Get channel group enable/disable bitmask."""
        fields = self._program_execute("SCG")
        return ScannerGroup.from_wire(_first(fields, "SCG"))

    def set_channel_group(self, group: ScannerGroup) -> None:
        """SCG,bitmask — Set channel group enable/disable."""
        validate_group_bitmask(group.groups, expected_len=10)
        self._program_execute("SCG", [group.to_wire()])

    def delete_channel(self, index: int) -> None:
        """DCH,index — Delete a channel."""
        validate_channel_index(index)
        self._program_execute("DCH", [str(index)])

    def get_channel(self, index: int) -> Channel:
        """CIN,index — Get channel settings."""
        validate_channel_index(index)
        fields = self._program_execute("CIN", [str(index)])
        return Channel.from_wire_fields(fields)

    def set_channel(self, channel: Channel) -> None:
        """CIN,params... — Set channel settings.

        Name/delay/ctcss_dcs are validated unconditionally, even for an
        empty channel — ``to_wire_params()`` always serializes the name
        onto the wire regardless of emptiness, so an unvalidated name could
        otherwise inject a comma/CR into the wire frame.
        """
        validate_channel_index(channel.index)
        validate_channel_name(channel.name)
        validate_delay(channel.delay)
        validate_ctcss_dcs(channel.ctcss_dcs)
        if not channel.is_empty:
            validate_frequency_range(channel.frequency.raw)
        self._program_execute("CIN", channel.to_wire_params())

    def get_search_settings(self) -> SearchSettings:
        """SCO — Get search/close call settings."""
        fields = self._program_execute("SCO")
        return SearchSettings.from_wire_fields(fields)

    def set_search_settings(self, settings: SearchSettings) -> None:
        """SCO,delay,code_search — Set search settings."""
        validate_delay(settings.delay)
        self._program_execute("SCO", settings.to_wire_params())

    _MAX_LOCKOUT_FREQS = 200

    def get_global_lockout_frequencies(self) -> list[Frequency]:
        """GLF — Get all global lockout frequencies (iterative).

        Holds ``self._lock`` across the entire drain so the multi-``GLF`` read
        is atomic against concurrent callers and reliably reaches the sentinel,
        leaving the device's GLF cursor clean for the next caller.
        ``_MAX_LOCKOUT_FREQS`` is the device max (200); the loop bound is a
        safety ceiling only.

        Because the lock is held across the full drain (seconds for a full
        200-entry list), a concurrent ``monitor.stop()`` may exceed its 5s join
        budget and briefly leave the poll thread referenced; a subsequent
        ``monitor.start()`` cleanly replaces it (see ``ScannerMonitor.start``).
        """
        with self._locked():
            self._ensure_program_mode()
            frequencies: list[Frequency] = []
            for _ in range(self._MAX_LOCKOUT_FREQS + 1):
                fields = self._execute("GLF")
                if not fields or fields[0] in ("", "00000000", "-1"):
                    break
                try:
                    raw = int(fields[0])
                except ValueError as exc:
                    raise CommandError(f"Malformed GLF response: {fields!r}") from exc
                if raw <= 0:
                    break
                frequencies.append(Frequency(raw=raw))
            else:
                self._protocol.mark_drain()
                raise CommandError(
                    "GLF did not reach its sentinel within the safety ceiling "
                    f"({self._MAX_LOCKOUT_FREQS}) — possible desync"
                )
            return frequencies

    def lock_frequency(self, freq: Frequency) -> None:
        """LOF,freq — Add a frequency to the global lockout list."""
        if freq.raw == 0:
            raise ValidationError("lock/unlock frequency must be non-zero")
        validate_frequency_range(freq.raw)
        self._program_execute("LOF", [freq.wire_format])

    def unlock_frequency(self, freq: Frequency) -> None:
        """ULF,freq — Remove a frequency from the global lockout list."""
        if freq.raw == 0:
            raise ValidationError("lock/unlock frequency must be non-zero")
        validate_frequency_range(freq.raw)
        self._program_execute("ULF", [freq.wire_format])

    def get_close_call(self) -> CloseCallSettings:
        """CLC — Get Close Call settings."""
        fields = self._program_execute("CLC")
        return CloseCallSettings.from_wire_fields(fields)

    def set_close_call(self, settings: CloseCallSettings) -> None:
        """CLC,params... — Set Close Call settings."""
        validate_group_bitmask(settings.bands, expected_len=5)
        self._program_execute("CLC", settings.to_wire_params())

    def get_service_search_group(self) -> ServiceSearchGroup:
        """SSG — Get service search group bitmask."""
        fields = self._program_execute("SSG")
        return ServiceSearchGroup.from_wire(_first(fields, "SSG"))

    def set_service_search_group(self, group: ServiceSearchGroup) -> None:
        """SSG,bitmask — Set service search group."""
        validate_group_bitmask(group.groups, expected_len=10)
        self._program_execute("SSG", [group.to_wire()])

    def get_custom_search_group(self) -> CustomSearchGroup:
        """CSG — Get custom search group bitmask."""
        fields = self._program_execute("CSG")
        return CustomSearchGroup.from_wire(_first(fields, "CSG"))

    def set_custom_search_group(self, group: CustomSearchGroup) -> None:
        """CSG,bitmask — Set custom search group."""
        validate_group_bitmask(group.groups, expected_len=10)
        self._program_execute("CSG", [group.to_wire()])

    def get_custom_search_range(self, index: int) -> CustomSearchRange:
        """CSP,index — Get custom search range."""
        validate_custom_search_index(index)
        fields = self._program_execute("CSP", [str(index)])
        return CustomSearchRange.from_wire_fields(fields)

    def set_custom_search_range(self, search_range: CustomSearchRange) -> None:
        """CSP,index,lower,upper — Set custom search range."""
        validate_custom_search_index(search_range.index)
        validate_frequency_range(search_range.lower.raw)
        validate_frequency_range(search_range.upper.raw)
        if search_range.lower.raw > search_range.upper.raw:
            raise ValidationError("lower must be <= upper")
        self._program_execute("CSP", search_range.to_wire_params())

    def get_weather_alert(self) -> bool:
        """WXS — Get weather alert priority setting."""
        fields = self._program_execute("WXS")
        return _first(fields, "WXS") == "1"

    def set_weather_alert(self, enabled: bool) -> None:
        """WXS,flag — Set weather alert priority."""
        self._program_execute("WXS", ["1" if enabled else "0"])

    def get_contrast(self) -> int:
        """CNT — Get display contrast (1-15)."""
        fields = self._program_execute("CNT")
        return _parse_int(fields, "CNT")

    def set_contrast(self, level: int) -> None:
        """CNT,level — Set display contrast (1-15)."""
        validate_contrast(level)
        self._program_execute("CNT", [str(level)])

    # --- Bulk operations ---

    def download_all_channels(
        self, progress_callback: Callable[[int, int], None] | None = None
    ) -> list[Channel]:
        """Download all 500 channels from the scanner.

        A raising progress_callback aborts the operation; channels already
        written stay written.
        """
        channels: list[Channel] = []
        for i in range(1, 501):
            fields = self._program_execute("CIN", [str(i)])
            ch = Channel.from_wire_fields(fields)
            channels.append(ch)
            if progress_callback:
                progress_callback(i, 500)
        return channels

    def upload_channels(
        self,
        channels: list[Channel],
        skip_empty: bool = True,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> int:
        """Upload channels to the scanner. Returns the number of channels written.

        A raising progress_callback aborts the operation; channels already
        written stay written.
        """
        total = sum(1 for ch in channels if not ch.is_empty) if skip_empty else len(channels)
        uploaded = 0
        for ch in channels:
            if skip_empty and ch.is_empty:
                continue
            validate_channel_index(ch.index)
            validate_channel_name(ch.name)
            validate_delay(ch.delay)
            validate_ctcss_dcs(ch.ctcss_dcs)
            if not ch.is_empty:
                validate_frequency_range(ch.frequency.raw)
            try:
                self._program_execute("CIN", ch.to_wire_params())
            except UnidenError as exc:
                raise type(exc)(
                    f"channel {ch.index} ({uploaded} of {total} written): {exc}"
                ) from exc
            uploaded += 1
            if progress_callback:
                progress_callback(uploaded, total)
        return uploaded

    # --- Import/Export ---

    _CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")

    @staticmethod
    def _csv_safe_name(name: str) -> str:
        # OWASP CSV-injection guard: prefix a formula-triggering leading char
        # with an apostrophe so spreadsheets treat the cell as text. Reversed
        # on import.
        if name and name[0] in Scanner._CSV_FORMULA_TRIGGERS:
            return "'" + name
        return name

    @staticmethod
    def export_channels_csv(channels: list[Channel]) -> str:
        """Export channels to CSV string."""
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "index",
                "name",
                "frequency_mhz",
                "frequency_raw",
                "modulation",
                "ctcss_dcs",
                "delay",
                "lockout",
                "priority",
            ]
        )
        for ch in channels:
            writer.writerow(
                [
                    ch.index,
                    Scanner._csv_safe_name(ch.name),
                    str(ch.frequency.mhz) if not ch.frequency.is_empty else "0",
                    ch.frequency.raw,
                    ch.modulation.value,
                    ch.ctcss_dcs,
                    ch.delay.value,
                    ch.lockout,
                    ch.priority,
                ]
            )
        return output.getvalue()

    @staticmethod
    def _parse_csv_frequency(row: dict[str, str]) -> Frequency:
        """Parse frequency from a CSV row, accepting multiple formats.

        Prefers frequency_mhz (unambiguous). Falls back to frequency_raw,
        auto-detecting Hz values (> FREQ_MAX_RAW) and converting them.
        """
        mhz = row.get("frequency_mhz") or ""
        raw = row.get("frequency_raw") or ""

        if mhz and mhz != "0":
            return Frequency.from_mhz(mhz)

        if not raw or raw == "0":
            return Frequency()

        raw_int = int(raw)

        # If the value exceeds the max raw range, it's likely Hz — convert
        if raw_int > FREQ_MAX_RAW:
            raw_int = raw_int // 100

        return Frequency(raw=raw_int)

    _MAX_CHANNELS = MAX_CHANNELS

    @staticmethod
    def import_channels_csv(csv_text: str) -> list[Channel]:
        """Import channels from CSV string.

        Validates index/name/delay/ctcss_dcs per row at import time so a bad
        row is rejected before any channel is written to the device, rather
        than failing mid-upload with a partially-written bank. A repeated
        channel index is logged as a warning, not a hard failure.
        """
        if len(csv_text) > _MAX_IMPORT_TEXT_LEN:
            raise ValidationError(
                f"CSV import rejected: input exceeds {_MAX_IMPORT_TEXT_LEN} bytes"
            )
        import decimal

        reader = csv.DictReader(io.StringIO(csv_text))
        channels: list[Channel] = []
        seen_indices: set[int] = set()
        for i, row in enumerate(reader, start=1):
            if len(channels) >= Scanner._MAX_CHANNELS:
                _log.warning("CSV import: truncated to %d channels (max)", Scanner._MAX_CHANNELS)
                break
            _raw_name = row.get("name") or ""
            if _raw_name[:1] == "'" and _raw_name[1:2] in Scanner._CSV_FORMULA_TRIGGERS:
                _raw_name = _raw_name[1:]
            try:
                ch = Channel(
                    index=int(row["index"]),
                    name=_raw_name,
                    frequency=Scanner._parse_csv_frequency(row),
                    modulation=Modulation(row.get("modulation") or "AUTO"),
                    ctcss_dcs=display_to_wire_code(row.get("ctcss_dcs") or "0"),
                    delay=Delay(int(row.get("delay") or "2")),
                    lockout=(row.get("lockout") or "").lower() in ("true", "1", "yes"),
                    priority=(row.get("priority") or "").lower() in ("true", "1", "yes"),
                )
                validate_channel_index(ch.index)
                validate_channel_name(ch.name)
                validate_delay(ch.delay)
                validate_ctcss_dcs(ch.ctcss_dcs)
                if not ch.is_empty:
                    validate_frequency_range(ch.frequency.raw)
            except (
                KeyError,
                TypeError,
                ValueError,
                decimal.InvalidOperation,
                ValidationError,
            ) as exc:
                raise ValidationError(f"CSV row {i}: {exc}") from exc
            if ch.index in seen_indices:
                _log.warning("CSV row %d: duplicate channel index %d", i, ch.index)
            seen_indices.add(ch.index)
            channels.append(ch)
        return channels

    @staticmethod
    def export_channels_json(channels: list[Channel]) -> str:
        """Export channels to JSON string."""
        data = [channel_to_dict(ch) for ch in channels]
        return json.dumps(data, indent=2)

    @staticmethod
    def import_channels_json(json_text: str) -> list[Channel]:
        """Import channels from JSON string.

        Validates index/name/delay/ctcss_dcs per entry at import time — see
        ``import_channels_csv`` for why. A repeated channel index is logged
        as a warning, not a hard failure.
        """
        if len(json_text) > _MAX_IMPORT_TEXT_LEN:
            raise ValidationError(
                f"JSON import rejected: input exceeds {_MAX_IMPORT_TEXT_LEN} bytes"
            )
        try:
            data = json.loads(json_text)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Invalid JSON: {exc}") from exc
        except RecursionError as exc:
            raise ValidationError("JSON import rejected: structure too deeply nested") from exc
        if not isinstance(data, list):
            raise ValidationError(
                f"JSON import expects a top-level array, got {type(data).__name__}"
            )
        if len(data) > Scanner._MAX_CHANNELS:
            _log.warning("JSON import: truncated to %d channels (max)", Scanner._MAX_CHANNELS)
            data = data[: Scanner._MAX_CHANNELS]
        channels: list[Channel] = []
        seen_indices: set[int] = set()
        for i, d in enumerate(data, start=1):
            try:
                ch = channel_from_dict(d)
                validate_channel_index(ch.index)
                validate_channel_name(ch.name)
                validate_delay(ch.delay)
                validate_ctcss_dcs(ch.ctcss_dcs)
                if not ch.is_empty:
                    validate_frequency_range(ch.frequency.raw)
            except (KeyError, TypeError, ValueError, ValidationError) as exc:
                raise ValidationError(f"JSON entry {i}: {exc}") from exc
            if ch.index in seen_indices:
                _log.warning("JSON entry %d: duplicate channel index %d", i, ch.index)
            seen_indices.add(ch.index)
            channels.append(ch)
        return channels

    @staticmethod
    def import_channels_chirp_csv(csv_text: str) -> list[Channel]:
        """Import channels from a CHIRP CSV export."""
        return import_chirp_csv(csv_text)
