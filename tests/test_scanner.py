"""Full command tests via mock, bulk operations, and lifecycle."""

import csv
import io
import json
import logging
import threading
import time
from collections.abc import Callable
from unittest.mock import MagicMock, patch

import pytest

from uniden_scanner.exceptions import (
    CommandError,
    ConnectionLostError,
    ProgramModeError,
    TransportError,
    TransportTimeoutError,
    ValidationError,
)
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    ChannelGroup,
    CloseCallMode,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    PriorityMode,
    ScannerSnapshot,
    SearchSettings,
    ServiceSearchGroup,
)
from uniden_scanner.protocol import MAX_FRAME_BYTES
from uniden_scanner.scanner import PROBE_BAUDRATES, Scanner
from uniden_scanner.transport import MockTransport
from uniden_scanner.validators import MAX_IMPORT_TEXT_LEN

from .conftest import FakeSerial

# --- Lifecycle ---


class TestLifecycle:
    def test_context_manager_opens_and_closes(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        s = Scanner(mock_transport)
        with s:
            assert mock_transport.is_open
        assert not mock_transport.is_open

    def test_close_exits_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("EPG,OK")
        scanner.close()
        assert not mock_transport.is_open
        sent = mock_transport.get_sent()
        assert "EPG" in sent

    def test_close_when_not_in_prg(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        scanner.close()
        assert not mock_transport.is_open

    def test_close_suppresses_epg_exception(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("ERR")  # EPG will raise CommandError
        scanner.close()  # Must not raise
        assert not mock_transport.is_open

    def test_close_twice_is_idempotent(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("EPG,OK")
        scanner.close()
        scanner.close()  # Must not raise on second call
        assert not mock_transport.is_open

    def test_close_logs_warning_on_epg_failure(
        self,
        scanner: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("ERR")  # EPG will raise CommandError
        with caplog.at_level("WARNING", logger="uniden_scanner.scanner"):
            scanner.close()
        assert not mock_transport.is_open  # transport still closed despite EPG failure
        assert "Failed to exit program mode on close" in caplog.text

    def test_close_resets_pm_depth_when_epg_succeeds(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """close() must zero _pm_depth even when an open program_mode() context is abandoned."""
        mock_transport.queue_response("PRG,OK")
        with scanner.program_mode():
            assert scanner._pm_depth == 1
            mock_transport.queue_response("EPG,OK")
            scanner.close()
            assert scanner._pm_depth == 0
        # The abandoned context's own exit must not resurrect a nonzero depth.
        assert scanner._pm_depth == 0

    def test_close_swallows_epg_timeout_logs_traceback_and_resets_pm_depth(
        self,
        scanner: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An EPG timeout is wrapped as ProgramModeError by _exit_program_mode; close()

        must still swallow it (not raise), log the full traceback via
        exc_info=True, and reset _pm_depth to 0.
        """
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        scanner._pm_depth = 1
        timeout_exc = TransportTimeoutError("no response")
        mock_transport.queue_error(timeout_exc)
        with caplog.at_level("WARNING", logger="uniden_scanner.scanner"):
            scanner.close()  # must not raise despite the wrapped ProgramModeError
        assert not mock_transport.is_open
        assert scanner._pm_depth == 0
        [record] = [
            r for r in caplog.records if "Failed to exit program mode on close" in r.getMessage()
        ]
        assert record.exc_info is not None
        assert record.exc_info[0] is ProgramModeError

    def test_reopen_after_close_swallowed_epg_failure_resends_prg(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """After a close() that swallowed an EPG failure, reopening via __enter__ and

        issuing a program-mode getter must re-send PRG (the flag was already cleared
        by _exit_program_mode's own finally, not by close()).
        """
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_error(TransportTimeoutError("no response"))
        scanner.close()
        assert not scanner._in_program_mode

        with scanner:
            assert mock_transport.is_open
            mock_transport.queue_response("PRG,OK")
            mock_transport.queue_response("BLT,AF")
            scanner.get_backlight()
            assert "PRG" in mock_transport.get_sent()

    def test_enter_reopens_previously_closed_transport(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        scanner.close()
        assert not mock_transport.is_open
        with scanner as reopened:
            assert reopened is scanner
            assert mock_transport.is_open
        assert not mock_transport.is_open

    def test_enter_is_lock_guarded(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        """__enter__ takes _locked() for symmetry with close(); regression only."""
        scanner.close()
        assert not mock_transport.is_open
        result = scanner.__enter__()
        try:
            assert result is scanner
            assert mock_transport.is_open
        finally:
            scanner.close()


class TestProgramMode:
    def test_enter_exit(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        assert scanner._in_program_mode
        mock_transport.queue_response("EPG,OK")
        scanner._exit_program_mode()
        assert not scanner._in_program_mode

    def test_enter_program_mode_raises_on_ng(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,NG")
        with pytest.raises(ProgramModeError, match="Failed to enter program mode"):
            scanner._enter_program_mode()
        assert not scanner._in_program_mode

    def test_exit_program_mode_noop_when_not_in_prg(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        scanner._exit_program_mode()  # must not raise or send anything
        assert mock_transport.get_sent() == []

    def test_exit_program_mode_absorbs_epg_ng(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """EPG,NG means the device is provably already out of program mode."""
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("EPG,NG")
        scanner._exit_program_mode()  # must not raise
        assert not scanner._in_program_mode

    def test_exit_program_mode_raises_program_mode_error_on_timeout(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """An EPG timeout leaves state unknown, so it's wrapped as ProgramModeError.

        The flag must still be cleared via the finally, even though it raises.
        """
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        timeout_exc = TransportTimeoutError("no response")
        mock_transport.queue_error(timeout_exc)
        with pytest.raises(ProgramModeError, match="Failed to exit program mode") as exc_info:
            scanner._exit_program_mode()
        assert exc_info.value.__cause__ is timeout_exc
        assert not scanner._in_program_mode

    def test_context_manager(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")
        with scanner.program_mode():
            assert scanner._in_program_mode
        assert not scanner._in_program_mode

    def test_ensure_lazy(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("BLT,AF")
        scanner.get_backlight()
        assert scanner._in_program_mode
        # Second call should not send PRG again
        mock_transport.queue_response("BLT,AO")
        scanner.get_backlight()
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 1

    def test_nested_program_mode_sends_one_prg_one_epg(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")
        with scanner.program_mode():
            with scanner.program_mode():
                assert scanner._in_program_mode
            # Inner exit was a no-op — outer context is still active.
            assert scanner._in_program_mode
        assert not scanner._in_program_mode
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 1
        assert sent.count("EPG") == 1

    def test_public_exit_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("EPG,OK")
        scanner.exit_program_mode()
        assert not scanner._in_program_mode
        assert "EPG" in mock_transport.get_sent()

    def test_public_exit_program_mode_noop_when_not_in_prg(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        scanner.exit_program_mode()  # must not raise or send anything
        assert mock_transport.get_sent() == []

    def test_enter_failure_does_not_leak_pm_depth(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """A failed PRG must not leave _pm_depth incremented.

        Regression: the increment used to happen BEFORE _enter_program_mode(),
        so a raised ProgramModeError propagated before the matching `finally`
        decrement ever ran, leaking depth upward forever.
        """
        with (
            patch.object(scanner, "_enter_program_mode", side_effect=ProgramModeError("boom")),
            pytest.raises(ProgramModeError, match="boom"),
            scanner.program_mode(),
        ):
            pass
        assert scanner._pm_depth == 0

        # A subsequent fresh context must still work normally.
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")
        with scanner.program_mode():
            assert scanner._in_program_mode
        assert not scanner._in_program_mode
        assert scanner._pm_depth == 0
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 1
        assert sent.count("EPG") == 1

    def test_force_exit_inside_context_does_not_underflow_pm_depth(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """A concurrent force exit_program_mode() must not drive _pm_depth negative.

        Regression: the decrement was previously unclamped, so exit_program_mode()
        resetting _pm_depth to 0 while a program_mode() context was still open
        made the context's own decrement go negative, permanently disabling
        future EPG sends.
        """
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")
        with scanner.program_mode():
            assert scanner._in_program_mode
            scanner.exit_program_mode()
            assert not scanner._in_program_mode
        assert scanner._pm_depth == 0
        mock_transport.reset()

        # A subsequent fresh context must still re-enter and send EPG normally.
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")
        with scanner.program_mode():
            assert scanner._in_program_mode
        assert not scanner._in_program_mode
        assert scanner._pm_depth == 0
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 1
        assert sent.count("EPG") == 1

    def test_public_exit_program_mode_warns_when_context_still_open(
        self,
        scanner: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Force-exiting while a program_mode() context is open must warn."""
        mock_transport.queue_response("PRG,OK")
        with scanner.program_mode():
            assert scanner._pm_depth == 1
            mock_transport.queue_response("EPG,OK")
            with caplog.at_level("WARNING", logger="uniden_scanner.scanner"):
                scanner.exit_program_mode()
            assert "1 program_mode()" in caplog.text
            assert scanner._pm_depth == 0
        assert scanner._pm_depth == 0

    def test_public_exit_program_mode_no_warning_when_nothing_open(
        self,
        scanner: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.queue_response("EPG,OK")
        with caplog.at_level("WARNING", logger="uniden_scanner.scanner"):
            scanner.exit_program_mode()
        assert caplog.text == ""
        assert scanner._pm_depth == 0

    def test_public_exit_program_mode_propagates_error_but_resets_pm_depth(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """The try/finally must still reset _pm_depth even when the EPG raises."""
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        scanner._pm_depth = 1
        timeout_exc = TransportTimeoutError("no response")
        mock_transport.queue_error(timeout_exc)
        with pytest.raises(ProgramModeError, match="Failed to exit program mode"):
            scanner.exit_program_mode()
        assert scanner._pm_depth == 0

    def test_in_program_mode_property(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")
        with scanner.program_mode():
            assert scanner.in_program_mode is True
        assert scanner.in_program_mode is False


class TestProgramModeConcurrency:
    def test_concurrent_getters_send_single_prg(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
    ) -> None:
        """Two threads racing a program-mode getter must send exactly one PRG.

        The check-and-set in _enter_program_mode is lock-atomic, so the
        second thread blocks on the RLock until the first thread has
        finished entering program mode, then observes the flag already set
        and skips PRG entirely.
        """
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.read_gate = threading.Event()
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("BLT,AF")
        mock_transport.queue_response("BLT,AF")

        results: list[BacklightMode] = []
        errors: list[BaseException] = []

        def call() -> None:
            try:
                results.append(scanner.get_backlight())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=call)
        t1.start()
        assert wait_until(lambda: mock_transport.read_started.is_set(), timeout=2.0)

        t2 = threading.Thread(target=call)
        t2.start()
        time.sleep(0.05)  # give t2 a chance to block on the RLock
        assert not scanner._in_program_mode  # t1 still mid-PRG, flag not yet set

        mock_transport.read_gate.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)

        assert errors == []
        assert len(results) == 2
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 1

    def test_ensure_then_execute_is_atomic_against_concurrent_exit(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
    ) -> None:
        """A second thread's program_mode() exit cannot interleave between

        one thread's _ensure_program_mode() and its paired _execute() — the
        _program_execute() helper holds the lock across both, so BLT is
        guaranteed to complete (still inside program mode) before EPG is
        ever sent.
        """
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.reset()

        mock_transport.read_gate = threading.Event()
        mock_transport.queue_response("BLT,AF")
        mock_transport.queue_response("EPG,OK")

        results: list[BacklightMode] = []
        errors: list[BaseException] = []

        def getter() -> None:
            try:
                results.append(scanner.get_backlight())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t_get = threading.Thread(target=getter)
        t_get.start()
        assert wait_until(lambda: mock_transport.read_started.is_set(), timeout=2.0)

        t_exit = threading.Thread(target=scanner._exit_program_mode)
        t_exit.start()
        time.sleep(0.05)  # t_exit should be blocked on the RLock behind t_get
        assert "EPG" not in mock_transport.get_sent()

        mock_transport.read_gate.set()
        t_get.join(timeout=2.0)
        t_exit.join(timeout=2.0)

        assert errors == []
        assert results == [BacklightMode.ALWAYS_OFF]
        # BLT must complete in full before EPG is ever sent.
        assert mock_transport.get_sent() == ["BLT", "EPG"]

    def test_program_mode_refcount_survives_overlapping_contexts(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
    ) -> None:
        """Two threads with OVERLAPPING program_mode() contexts must send
        exactly one EPG, sent only once the LAST (not the first) context
        exits — a boolean `entered` flag would send EPG when T1 exits
        (stranding T2 mid-body) and then never send a final EPG at all
        when T2 exits, since T2's own `entered` was False.
        """
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_response("PRG,OK")

        t1_entered = threading.Event()
        t1_may_exit = threading.Event()
        t1_exited = threading.Event()
        errors: list[BaseException] = []

        def t1_run() -> None:
            try:
                with scanner.program_mode():
                    t1_entered.set()
                    t1_may_exit.wait(timeout=5.0)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                t1_exited.set()

        def t2_run() -> None:
            try:
                assert wait_until(lambda: t1_entered.is_set(), timeout=2.0)
                with scanner.program_mode():
                    # Refcount now 2 — release T1 and wait for its exit
                    # (refcount 2 -> 1) before doing anything else.
                    t1_may_exit.set()
                    assert wait_until(lambda: t1_exited.is_set(), timeout=2.0)
                    # T1's exit must NOT have sent EPG — depth is still 1.
                    assert "EPG" not in mock_transport.get_sent()
                    mock_transport.queue_response("CNT,8")
                    assert scanner.get_contrast() == 8
                    mock_transport.queue_response("EPG,OK")
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=t1_run)
        t2 = threading.Thread(target=t2_run)
        t1.start()
        assert wait_until(lambda: t1_entered.is_set(), timeout=2.0)
        t2.start()
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)

        assert errors == []
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 1
        assert sent.count("EPG") == 1
        assert scanner._in_program_mode is False

        mock_transport.queue_response("GLG,,,,,,,,,,,")
        status = scanner.get_status()
        assert status.is_scanning is True


# --- Non-program-mode commands ---


class TestNonProgramCommands:
    def test_get_model(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("MDL,BC125AT")
        assert scanner.get_model() == "BC125AT"

    def test_get_model_raises_on_empty_response(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("MDL")
        with pytest.raises(CommandError, match="Empty response for MDL"):
            scanner.get_model()

    def test_get_version(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("VER,Version 1.01.00")
        assert scanner.get_version() == "Version 1.01.00"

    def test_get_version_raises_on_empty_response(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("VER")
        with pytest.raises(CommandError, match="Empty response for VER"):
            scanner.get_version()

    def test_get_volume(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("VOL,8")
        assert scanner.get_volume() == 8

    def test_set_volume(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("VOL,OK")
        scanner.set_volume(5)
        assert "VOL,5" in mock_transport.get_sent()

    def test_set_volume_validates(self, scanner: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner.set_volume(16)

    def test_get_squelch(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("SQL,3")
        assert scanner.get_squelch() == 3

    def test_set_squelch(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("SQL,OK")
        scanner.set_squelch(5)
        assert "SQL,5" in mock_transport.get_sent()

    def test_set_squelch_validates(self, scanner: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner.set_squelch(-1)

    def test_set_volume_boundary_min(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("VOL,OK")
        scanner.set_volume(0)
        assert "VOL,0" in mock_transport.get_sent()

    def test_set_volume_boundary_max(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("VOL,OK")
        scanner.set_volume(15)
        assert "VOL,15" in mock_transport.get_sent()

    def test_get_volume_empty_response_raises_command_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("VOL")
        with pytest.raises(CommandError):
            scanner.get_volume()

    def test_get_volume_non_numeric_response_raises_command_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("VOL,NOTANUMBER")
        with pytest.raises(CommandError):
            scanner.get_volume()

    def test_get_squelch_non_numeric_response_raises_command_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SQL,NOTANUMBER")
        with pytest.raises(CommandError):
            scanner.get_squelch()

    def test_get_battery_level_garbled_response_returns_none_and_logs(
        self, scanner: Scanner, mock_transport: MockTransport, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_transport.queue_response("BAV,NOTANUMBER")
        with caplog.at_level("DEBUG", logger="uniden_scanner.scanner"):
            assert scanner.get_battery_level() is None
        assert "Unparseable BAV response" in caplog.text

    def test_get_battery_level_empty_field_returns_none(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("BAV,")
        assert scanner.get_battery_level() is None

    def test_get_signal_strength_garbled_response_returns_none_and_logs(
        self, scanner: Scanner, mock_transport: MockTransport, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_transport.queue_response("PWR,NOTANUMBER,ALSOBAD")
        with caplog.at_level("DEBUG", logger="uniden_scanner.scanner"):
            assert scanner.get_signal_strength() is None
        assert "Unparseable PWR response" in caplog.text

    def test_get_battery_level_timeout_propagates(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            scanner.get_battery_level()

    def test_get_battery_level_not_available_returns_none_and_logs(
        self, scanner: Scanner, mock_transport: MockTransport, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_transport.queue_response("BAV,NG")
        with caplog.at_level("DEBUG", logger="uniden_scanner.scanner"):
            assert scanner.get_battery_level() is None
        assert "BAV probe failed" in caplog.text

    def test_get_signal_strength_timeout_propagates(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            scanner.get_signal_strength()

    def test_get_signal_strength_not_available_returns_none_and_logs(
        self, scanner: Scanner, mock_transport: MockTransport, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_transport.queue_response("PWR,NG")
        with caplog.at_level("DEBUG", logger="uniden_scanner.scanner"):
            assert scanner.get_signal_strength() is None
        assert "PWR probe failed" in caplog.text


# --- Program-mode commands ---


class TestProgramCommands:
    def test_get_backlight(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("BLT,SQ")
        assert scanner_in_prg.get_backlight() == BacklightMode.SQUELCH

    def test_set_backlight(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("BLT,OK")
        scanner_in_prg.set_backlight(BacklightMode.KEYPRESS)
        assert "BLT,KY" in mock_transport.get_sent()

    def test_get_backlight_empty_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("BLT")
        with pytest.raises(CommandError):
            scanner_in_prg.get_backlight()

    def test_get_backlight_unknown_mode_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("BLT,ZZ")
        with pytest.raises(CommandError):
            scanner_in_prg.get_backlight()

    def test_get_charge_time(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("BSV,14")
        assert scanner_in_prg.get_charge_time() == 14

    def test_get_charge_time_non_numeric_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("BSV,NOTANUMBER")
        with pytest.raises(CommandError):
            scanner_in_prg.get_charge_time()

    def test_set_charge_time(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("BSV,OK")
        scanner_in_prg.set_charge_time(8)
        assert "BSV,8" in mock_transport.get_sent()

    def test_set_charge_time_validates(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.set_charge_time(0)

    def test_clear_all_memory(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CLR,OK")
        scanner_in_prg.clear_all_memory()
        assert "CLR" in mock_transport.get_sent()

    def test_get_keypad(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("KBP,99,1")
        kbp = scanner_in_prg.get_keypad()
        assert kbp.lock is True
        assert kbp.beep is False

    def test_set_keypad(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("KBP,OK")
        scanner_in_prg.set_keypad(KeypadSettings(lock=False, beep=True))
        assert "KBP,0,0" in mock_transport.get_sent()

    def test_get_priority(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("PRI,2")
        assert scanner_in_prg.get_priority() == PriorityMode.PLUS_ON

    def test_set_priority(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("PRI,OK")
        scanner_in_prg.set_priority(PriorityMode.ON)
        assert "PRI,1" in mock_transport.get_sent()

    def test_get_priority_non_numeric_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRI,NOTANUMBER")
        with pytest.raises(CommandError):
            scanner_in_prg.get_priority()

    def test_get_priority_out_of_range_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRI,99")
        with pytest.raises(CommandError):
            scanner_in_prg.get_priority()

    def test_get_channel_group(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SCG,0011001100")
        grp = scanner_in_prg.get_channel_group()
        assert grp.groups[0] is True
        assert grp.groups[2] is False

    def test_set_channel_group(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SCG,OK")
        grp = ChannelGroup(groups=[True, True, False, False, True, True, False, False, True, True])
        scanner_in_prg.set_channel_group(grp)
        assert "SCG,0011001100" in mock_transport.get_sent()

    def test_set_channel_group_wrong_length_rejected(self, scanner_in_prg: Scanner) -> None:
        grp = ChannelGroup(groups=[True, False, True])
        with pytest.raises(ValidationError, match="exactly 10"):
            scanner_in_prg.set_channel_group(grp)

    def test_delete_channel(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("DCH,OK")
        scanner_in_prg.delete_channel(42)
        assert "DCH,42" in mock_transport.get_sent()

    def test_delete_channel_validates(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.delete_channel(0)

    def test_get_channel(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CIN,1,Police,01553125,FM,0,2,0,1")
        ch = scanner_in_prg.get_channel(1)
        assert ch.name == "Police"
        assert ch.frequency.raw == 1553125
        assert ch.modulation == Modulation.FM
        assert ch.priority is True

    def test_set_channel(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CIN,OK")
        ch = Channel(
            index=1,
            name="Fire",
            frequency=Frequency.from_mhz("154.0000"),
            modulation=Modulation.NFM,
            delay=Delay.TWO,
        )
        scanner_in_prg.set_channel(ch)
        assert "CIN,1,Fire,01540000,NFM,0,2,0,0" in mock_transport.get_sent()

    def test_set_channel_validates_index(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.set_channel(Channel(index=501, frequency=Frequency.from_mhz("155.0")))

    def test_set_channel_rejects_cr_in_name_on_empty_channel(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """Security repro closure: a CR/comma in an EMPTY channel's name must

        be rejected before any wire write, not silently serialized into a
        second injected command (e.g. ``CIN,1,\\rCLR\\r,...``).
        """
        ch = Channel(index=1, name="\rCLR\r")
        with pytest.raises(ValidationError):
            scanner_in_prg.set_channel(ch)
        assert mock_transport.get_sent() == []

    def test_set_channel_rejects_comma_in_name_on_empty_channel(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        ch = Channel(index=1, name="a,b")
        with pytest.raises(ValidationError):
            scanner_in_prg.set_channel(ch)
        assert mock_transport.get_sent() == []

    def test_set_channel_validates_delay_on_empty_channel(self, scanner_in_prg: Scanner) -> None:
        ch = Channel(index=1)
        ch.delay = 6  # type: ignore[assignment]  # force invalid raw value
        with pytest.raises(ValidationError):
            scanner_in_prg.set_channel(ch)

    def test_set_channel_validates_ctcss_dcs(self, scanner_in_prg: Scanner) -> None:
        ch = Channel(
            index=1,
            name="Test",
            frequency=Frequency.from_mhz("155.0"),
            ctcss_dcs=999,
        )
        with pytest.raises(ValidationError):
            scanner_in_prg.set_channel(ch)

    def test_set_channel_validates_ctcss_dcs_on_empty_channel(
        self, scanner_in_prg: Scanner
    ) -> None:
        ch = Channel(index=1, ctcss_dcs=999)
        with pytest.raises(ValidationError):
            scanner_in_prg.set_channel(ch)

    def test_set_empty_channel_succeeds(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """Clearing a slot: an empty channel skips frequency validation and
        still writes to the wire successfully."""
        mock_transport.queue_response("CIN,OK")
        ch = Channel(index=1)
        assert ch.is_empty
        scanner_in_prg.set_channel(ch)
        assert "CIN,1,,00000000,AUTO,0,2,0,0" in mock_transport.get_sent()

    def test_get_search_settings(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SCO,3,1")
        settings = scanner_in_prg.get_search_settings()
        assert settings.delay == Delay.THREE
        assert settings.code_search is True

    def test_set_search_settings(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SCO,OK")
        scanner_in_prg.set_search_settings(SearchSettings(delay=Delay.TWO, code_search=False))
        assert "SCO,2,0" in mock_transport.get_sent()

    def test_set_search_settings_validates_delay(self, scanner_in_prg: Scanner) -> None:
        # Bypass the Delay enum to pass a raw invalid int
        settings = SearchSettings(delay=Delay.TWO, code_search=False)
        object.__setattr__(settings, "delay", 6)  # force invalid value
        with pytest.raises(ValidationError):
            scanner_in_prg.set_search_settings(settings)

    def test_get_custom_search_range_validates_index(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.get_custom_search_range(0)

    def test_get_custom_search_range_validates_index_high(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.get_custom_search_range(11)

    def test_set_custom_search_range_validates_index(self, scanner_in_prg: Scanner) -> None:
        csr = CustomSearchRange(
            index=0,
            lower=Frequency.from_mhz("25.0"),
            upper=Frequency.from_mhz("50.0"),
        )
        with pytest.raises(ValidationError):
            scanner_in_prg.set_custom_search_range(csr)

    def test_get_empty_channel(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CIN,42,,00000000,AUTO,0,2,0,0")
        ch = scanner_in_prg.get_channel(42)
        assert ch.index == 42
        assert ch.is_empty

    def test_get_global_lockout_frequencies(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("GLF,01553125")
        mock_transport.queue_response("GLF,01540000")
        mock_transport.queue_response("GLF,00000000")
        freqs = scanner_in_prg.get_global_lockout_frequencies()
        assert len(freqs) == 2
        assert freqs[0].raw == 1553125
        assert freqs[1].raw == 1540000

    def test_get_global_lockout_frequencies_empty(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("GLF,00000000")
        freqs = scanner_in_prg.get_global_lockout_frequencies()
        assert freqs == []

    def test_get_global_lockout_frequencies_garbled_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("GLF,NOTANUMBER")
        with pytest.raises(CommandError):
            scanner_in_prg.get_global_lockout_frequencies()

    def test_get_global_lockout_frequencies_stops_on_negative_raw(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """A malformed frame like `GLF,-5` parses but is <= 0 — treated as end-of-list."""
        mock_transport.queue_response("GLF,01553125")
        mock_transport.queue_response("GLF,-5")
        mock_transport.queue_response("GLF,00000000")
        freqs = scanner_in_prg.get_global_lockout_frequencies()
        assert len(freqs) == 1
        assert freqs[0].raw == 1553125

    def test_get_global_lockout_frequencies_drains_past_old_cap(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """15 entries must all come back — the old cap of 10 truncated at 11 reads."""
        raws = [1500000 + i for i in range(15)]
        for raw in raws:
            mock_transport.queue_response(f"GLF,{raw:08d}")
        mock_transport.queue_response("GLF,00000000")
        freqs = scanner_in_prg.get_global_lockout_frequencies()
        assert [f.raw for f in freqs] == raws

    def test_get_global_lockout_frequencies_ceiling_exhausted_raises_and_drains(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """If the sentinel is never seen, the ceiling exhausts and raises.

        202 non-sentinel frames are queued (one more than the loop bound of
        ``_MAX_LOCKOUT_FREQS + 1`` = 201) so the `for` loop never hits
        `break` and instead falls through to `else`, which must mark the
        protocol for drain and raise `CommandError`.
        """
        for i in range(202):
            mock_transport.queue_response(f"GLF,{1500000 + i:08d}")

        with pytest.raises(CommandError, match="safety ceiling"):
            scanner_in_prg.get_global_lockout_frequencies()

        assert mock_transport.reset_input_buffer_calls == 0

        mock_transport.queue_response("GLF,00000000")
        freqs = scanner_in_prg.get_global_lockout_frequencies()

        assert mock_transport.reset_input_buffer_calls == 1
        assert freqs == []

    def test_get_global_lockout_frequencies_two_calls_return_same_full_list(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """Proves the drain: two calls against identically-queued device state

        return the SAME full list rather than the second resuming mid-stream
        from wherever the first call's iterator was left.
        """
        raws = [1553125, 1540000, 1522500]
        for _ in range(2):
            for raw in raws:
                mock_transport.queue_response(f"GLF,{raw:08d}")
            mock_transport.queue_response("GLF,00000000")

        first = scanner_in_prg.get_global_lockout_frequencies()
        second = scanner_in_prg.get_global_lockout_frequencies()
        assert [f.raw for f in first] == raws
        assert [f.raw for f in second] == raws

    def test_get_global_lockout_frequencies_concurrent_calls_do_not_interleave(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
    ) -> None:
        """Two threads racing get_global_lockout_frequencies() must not interleave.

        The whole drain loop holds self._lock, so the second caller's first
        GLF read only happens after the first caller's entire drain (including
        the sentinel read) completes.
        """
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        mock_transport.reset()

        mock_transport.read_gate = threading.Event()
        first_raws = [1553125, 1540000]
        second_raws = [1600000]
        for raw in first_raws:
            mock_transport.queue_response(f"GLF,{raw:08d}")
        mock_transport.queue_response("GLF,00000000")
        for raw in second_raws:
            mock_transport.queue_response(f"GLF,{raw:08d}")
        mock_transport.queue_response("GLF,00000000")

        results: list[list[Frequency]] = []
        errors: list[BaseException] = []

        def call() -> None:
            try:
                results.append(scanner.get_global_lockout_frequencies())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=call)
        t1.start()
        assert wait_until(lambda: mock_transport.read_started.is_set(), timeout=2.0)

        t2 = threading.Thread(target=call)
        t2.start()
        time.sleep(0.05)  # give t2 a chance to block on the RLock
        assert mock_transport.get_sent() == ["GLF"]  # t1 mid-drain, t2 not through yet

        mock_transport.read_gate.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)

        assert errors == []
        assert len(results) == 2
        # Lock serializes the two drains, so results are appended in call order.
        assert [f.raw for f in results[0]] == first_raws
        assert [f.raw for f in results[1]] == second_raws
        sent = mock_transport.get_sent()
        # t1's full drain (3 GLF reads incl. sentinel) precedes t2's first GLF read.
        assert sent == ["GLF"] * 3 + ["GLF"] * 2

    def test_lock_frequency_validates(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.lock_frequency(Frequency(raw=100000))  # below 25 MHz min

    def test_unlock_frequency_validates(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.unlock_frequency(Frequency(raw=9999999))  # above 512 MHz max

    def test_lock_frequency_rejects_zero(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError, match="non-zero"):
            scanner_in_prg.lock_frequency(Frequency(raw=0))
        assert mock_transport.get_sent() == []

    def test_unlock_frequency_rejects_zero(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError, match="non-zero"):
            scanner_in_prg.unlock_frequency(Frequency(raw=0))
        assert mock_transport.get_sent() == []

    def test_lock_frequency(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("LOF,OK")
        scanner_in_prg.lock_frequency(Frequency.from_mhz("155.3125"))
        assert "LOF,01553125" in mock_transport.get_sent()

    def test_unlock_frequency(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("ULF,OK")
        scanner_in_prg.unlock_frequency(Frequency.from_mhz("155.3125"))
        assert "ULF,01553125" in mock_transport.get_sent()

    def test_get_close_call(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CLC,1,1,0,10110")
        cc = scanner_in_prg.get_close_call()
        assert cc.mode == CloseCallMode.PRIORITY
        assert cc.alert_beep is True
        assert cc.alert_light is False

    def test_get_close_call_wrong_length_bands_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CLC,1,1,0,1011")
        with pytest.raises(CommandError):
            scanner_in_prg.get_close_call()

    def test_get_close_call_non_binary_bands_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CLC,1,1,0,1X110")
        with pytest.raises(CommandError):
            scanner_in_prg.get_close_call()

    def test_set_close_call(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CLC,OK")
        cc = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=True,
            bands=[True, True, True, True, True],
        )
        scanner_in_prg.set_close_call(cc)
        assert "CLC,0,0,1,11111,0" in mock_transport.get_sent()

    def test_set_close_call_wrong_length_bands_rejected(self, scanner_in_prg: Scanner) -> None:
        cc = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=True,
            bands=[True, True, True],
        )
        with pytest.raises(ValidationError, match="exactly 5"):
            scanner_in_prg.set_close_call(cc)

    def test_get_service_search_group(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SSG,0101010101")
        ssg = scanner_in_prg.get_service_search_group()
        assert ssg.groups[0] is True
        assert ssg.groups[1] is False

    def test_set_service_search_group(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("SSG,OK")
        ssg = ServiceSearchGroup(
            groups=[True, False, True, False, True, False, True, False, True, False]
        )
        scanner_in_prg.set_service_search_group(ssg)
        assert "SSG,0101010101" in mock_transport.get_sent()

    def test_set_service_search_group_wrong_length_rejected(self, scanner_in_prg: Scanner) -> None:
        ssg = ServiceSearchGroup(groups=[True] * 11)
        with pytest.raises(ValidationError, match="exactly 10"):
            scanner_in_prg.set_service_search_group(ssg)

    def test_get_custom_search_group(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSG,0000011111")
        csg = scanner_in_prg.get_custom_search_group()
        assert csg.groups[:5] == [True, True, True, True, True]
        assert csg.groups[5:] == [False, False, False, False, False]

    def test_get_custom_search_group_empty_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSG")
        with pytest.raises(CommandError):
            scanner_in_prg.get_custom_search_group()

    def test_set_custom_search_group(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSG,OK")
        csg = CustomSearchGroup(
            groups=[True, True, True, True, True, False, False, False, False, False]
        )
        scanner_in_prg.set_custom_search_group(csg)
        assert "CSG,0000011111" in mock_transport.get_sent()

    def test_set_custom_search_group_wrong_length_rejected(self, scanner_in_prg: Scanner) -> None:
        csg = CustomSearchGroup(groups=[True])
        with pytest.raises(ValidationError, match="exactly 10"):
            scanner_in_prg.set_custom_search_group(csg)

    def test_get_custom_search_range(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSP,1,00250000,05120000")
        csr = scanner_in_prg.get_custom_search_range(1)
        assert csr.index == 1
        assert csr.lower.raw == 250000
        assert csr.upper.raw == 5120000

    def test_set_custom_search_range(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSP,OK")
        csr = CustomSearchRange(
            index=1,
            lower=Frequency.from_mhz("25.0000"),
            upper=Frequency.from_mhz("512.0000"),
        )
        scanner_in_prg.set_custom_search_range(csr)
        assert "CSP,1,00250000,05120000" in mock_transport.get_sent()

    def test_set_custom_search_range_rejects_lower_greater_than_upper(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        csr = CustomSearchRange(
            index=1,
            lower=Frequency.from_mhz("400.0000"),
            upper=Frequency.from_mhz("100.0000"),
        )
        with pytest.raises(ValidationError, match="lower must be <= upper"):
            scanner_in_prg.set_custom_search_range(csr)
        assert mock_transport.get_sent() == []

    def test_set_custom_search_range_rejects_out_of_band_bound(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        csr = CustomSearchRange(
            index=1,
            lower=Frequency.from_mhz("25.0000"),
            upper=Frequency(raw=9999999),
        )
        with pytest.raises(ValidationError):
            scanner_in_prg.set_custom_search_range(csr)
        assert mock_transport.get_sent() == []

    def test_get_weather_alert(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("WXS,1")
        assert scanner_in_prg.get_weather_alert() is True

    def test_set_weather_alert(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("WXS,OK")
        scanner_in_prg.set_weather_alert(False)
        assert "WXS,0" in mock_transport.get_sent()

    def test_get_weather_alert_empty_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("WXS")
        with pytest.raises(CommandError):
            scanner_in_prg.get_weather_alert()

    def test_get_contrast(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CNT,8")
        assert scanner_in_prg.get_contrast() == 8

    def test_get_contrast_non_numeric_response_raises_command_error(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CNT,NOTANUMBER")
        with pytest.raises(CommandError):
            scanner_in_prg.get_contrast()

    def test_set_contrast(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("CNT,OK")
        scanner_in_prg.set_contrast(10)
        assert "CNT,10" in mock_transport.get_sent()

    def test_set_contrast_validates(self, scanner_in_prg: Scanner) -> None:
        with pytest.raises(ValidationError):
            scanner_in_prg.set_contrast(0)


# --- Bulk operations ---


class TestBulkOperations:
    def test_download_all_channels(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        # Queue 500 channel responses
        for i in range(1, 501):
            mock_transport.queue_response(f"CIN,{i},,00000000,AUTO,0,2,0,0")
        channels = scanner_in_prg.download_all_channels()
        assert len(channels) == 500
        assert channels[0].index == 1
        assert channels[499].index == 500

    def test_download_with_progress(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        for i in range(1, 501):
            mock_transport.queue_response(f"CIN,{i},,00000000,AUTO,0,2,0,0")
        progress_calls: list[tuple[int, int]] = []
        scanner_in_prg.download_all_channels(
            progress_callback=lambda c, t: progress_calls.append((c, t))
        )
        assert len(progress_calls) == 500
        assert progress_calls[0] == (1, 500)
        assert progress_calls[-1] == (500, 500)

    def test_download_raising_progress_callback_aborts_operation(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        for i in range(1, 501):
            mock_transport.queue_response(f"CIN,{i},,00000000,AUTO,0,2,0,0")

        def progress(done: int, total: int) -> None:
            if done == 3:
                raise RuntimeError("cancelled")

        with pytest.raises(RuntimeError, match="cancelled"):
            scanner_in_prg.download_all_channels(progress_callback=progress)

    def test_download_all_channels_survives_mid_loop_exit_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """A concurrent (or callback-driven) exit_program_mode() mid-loop
        must not abort the download: each CIN now goes through
        _program_execute, which transparently re-enters program mode.

        With the old bare _execute("CIN", ...) loop, channel 2's CIN would
        return NG (CommandNotAvailableError) once program mode is exited
        after channel 1.
        """
        # Response order mirrors the real interleaving: PRG (initial entry),
        # CIN,1 (channel 1), then the progress callback's exit_program_mode()
        # fires EPG before channel 2's _program_execute re-enters with PRG.
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("CIN,1,,00000000,AUTO,0,2,0,0")
        mock_transport.queue_response("EPG,OK")
        mock_transport.queue_response("PRG,OK")
        for i in range(2, 501):
            mock_transport.queue_response(f"CIN,{i},,00000000,AUTO,0,2,0,0")

        def progress(done: int, total: int) -> None:
            if done == 1:
                scanner.exit_program_mode()

        channels = scanner.download_all_channels(progress_callback=progress)

        assert len(channels) == 500
        assert channels[0].index == 1
        assert channels[499].index == 500
        sent = mock_transport.get_sent()
        assert sent.count("PRG") == 2
        assert sent.count("EPG") == 1

    def test_upload_channels(self, scanner_in_prg: Scanner, mock_transport: MockTransport) -> None:
        channels = [
            Channel(
                index=1,
                name="Test",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            ),
            Channel(index=2),  # empty, should be skipped
        ]
        mock_transport.queue_response("CIN,OK")
        uploaded = scanner_in_prg.upload_channels(channels, skip_empty=True)
        sent = mock_transport.get_sent()
        assert len(sent) == 1
        assert "CIN,1,Test,01553125,FM,0,2,0,0" in sent
        assert uploaded == 1

    def test_upload_channels_validates_all_before_first_write(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=i,
                name=f"Ch{i}",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
            for i in (1, 2, 3)
        ]
        channels.append(
            Channel(
                index=4,
                name="bad,name",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
        )
        with pytest.raises(ValidationError, match="channel 4"):
            scanner_in_prg.upload_channels(channels)
        assert mock_transport.get_sent() == []

    def test_upload_channels_include_empty(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [Channel(index=1), Channel(index=2)]
        mock_transport.queue_response("CIN,OK", "CIN,OK")
        uploaded = scanner_in_prg.upload_channels(channels, skip_empty=False)
        assert len(mock_transport.get_sent()) == 2
        assert uploaded == 2

    def test_upload_channels_rejects_cr_in_empty_channel_name(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(index=1, name="\rCLR\r"),  # empty but malicious name, checked first
            Channel(
                index=2,
                name="Test",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            ),
        ]
        with pytest.raises(ValidationError):
            scanner_in_prg.upload_channels(channels, skip_empty=False)
        assert mock_transport.get_sent() == []

    def test_upload_channels_rejects_non_ascii_channel_name(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=1,
                name="Pölizei",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            ),
            Channel(
                index=2,
                name="Test",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            ),
        ]
        with pytest.raises(ValidationError):
            scanner_in_prg.upload_channels(channels, skip_empty=True)
        assert mock_transport.get_sent() == []

    def test_upload_channels_rejects_invalid_ctcss_dcs(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=1,
                name="Test",
                frequency=Frequency.from_mhz("155.3125"),
                ctcss_dcs=999,
            ),
        ]
        with pytest.raises(ValidationError):
            scanner_in_prg.upload_channels(channels, skip_empty=True)
        assert mock_transport.get_sent() == []

    def test_upload_channels_with_progress(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=i,
                name=f"Ch{i}",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
            for i in range(1, 4)
        ]
        for _ in channels:
            mock_transport.queue_response("CIN,OK")
        progress: list[tuple[int, int]] = []
        scanner_in_prg.upload_channels(
            channels, skip_empty=True, progress_callback=lambda c, t: progress.append((c, t))
        )
        assert len(progress) == 3
        assert progress[0] == (1, 3)
        assert progress[-1] == (3, 3)

    def test_upload_raising_progress_callback_aborts_operation(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=i,
                name=f"Ch{i}",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
            for i in range(1, 4)
        ]
        for _ in channels:
            mock_transport.queue_response("CIN,OK")

        def progress(uploaded: int, total: int) -> None:
            if uploaded == 2:
                raise RuntimeError("cancelled")

        with pytest.raises(RuntimeError, match="cancelled"):
            scanner_in_prg.upload_channels(channels, skip_empty=True, progress_callback=progress)

    def test_upload_empty_list(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        progress: list[tuple[int, int]] = []
        scanner_in_prg.upload_channels(
            [], skip_empty=True, progress_callback=lambda c, t: progress.append((c, t))
        )
        assert mock_transport.get_sent() == []

    def test_upload_channels_mid_sequence_device_failure_reports_extent(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=i,
                name=f"Ch{i}",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
            for i in range(1, 6)
        ]
        for _ in range(2):
            mock_transport.queue_response("CIN,OK")
        # 3rd channel's write fails on the wire (transient device error)
        mock_transport.raise_on_write(TransportError("write failed"), after=2)

        with pytest.raises(TransportError) as excinfo:
            scanner_in_prg.upload_channels(channels, skip_empty=True)

        assert "channel 3" in str(excinfo.value)
        assert "2 of 5 written" in str(excinfo.value)
        assert len(mock_transport.get_sent()) == 2

    def test_upload_channels_mid_sequence_command_error_preserves_type(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=i,
                name=f"Ch{i}",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
            for i in range(1, 4)
        ]
        mock_transport.queue_response("CIN,OK", "ERR")

        with pytest.raises(CommandError) as excinfo:
            scanner_in_prg.upload_channels(channels, skip_empty=True)

        assert type(excinfo.value) is CommandError
        assert "channel 2" in str(excinfo.value)
        assert "1 of 3 written" in str(excinfo.value)

    def test_upload_channels_fully_successful_unaffected(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [
            Channel(
                index=i,
                name=f"Ch{i}",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            )
            for i in range(1, 4)
        ]
        for _ in channels:
            mock_transport.queue_response("CIN,OK")
        uploaded = scanner_in_prg.upload_channels(channels, skip_empty=True)
        assert uploaded == 3
        assert len(mock_transport.get_sent()) == 3


class TestSnapshotRestore:
    """snapshot(include_channels=True)/restore() bulk round-trip.

    Settings getters/setters are individually tested elsewhere; here we only
    need to verify the include_channels orchestration, so they're mocked out
    (scanner_in_prg means program_mode() is a no-op — no wire traffic).
    """

    def test_snapshot_include_channels_and_restore_round_trip(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        """scanner_in_prg enters program mode directly via _enter_program_mode(),
        bypassing program_mode()'s depth counter (_pm_depth stays 0). Each of
        snapshot()/restore()'s own program_mode() context therefore owns its
        full enter/exit lifecycle independently — one EPG at the end of
        snapshot(), one PRG+EPG pair for restore() (which re-enters, since
        snapshot()'s exit already left program mode).
        """
        channels = [Channel(index=1, name="Test", frequency=Frequency.from_mhz("155.3125"))]
        mock_transport.queue_response("EPG,OK")
        with (
            patch.object(scanner_in_prg, "get_volume", return_value=8),
            patch.object(scanner_in_prg, "get_squelch", return_value=3),
            patch.object(scanner_in_prg, "get_backlight", return_value=BacklightMode.ALWAYS_OFF),
            patch.object(scanner_in_prg, "get_contrast", return_value=8),
            patch.object(scanner_in_prg, "get_charge_time", return_value=14),
            patch.object(scanner_in_prg, "get_keypad", return_value=KeypadSettings()),
            patch.object(scanner_in_prg, "get_priority", return_value=PriorityMode.OFF),
            patch.object(scanner_in_prg, "get_weather_alert", return_value=False),
            patch.object(scanner_in_prg, "get_search_settings", return_value=SearchSettings()),
            patch.object(scanner_in_prg, "get_close_call", return_value=CloseCallSettings()),
            patch.object(scanner_in_prg, "get_channel_group", return_value=ChannelGroup()),
            patch.object(
                scanner_in_prg, "get_service_search_group", return_value=ServiceSearchGroup()
            ),
            patch.object(
                scanner_in_prg, "get_custom_search_group", return_value=CustomSearchGroup()
            ),
            patch.object(
                scanner_in_prg, "get_custom_search_range", return_value=CustomSearchRange()
            ),
            patch.object(
                scanner_in_prg, "download_all_channels", return_value=channels
            ) as mock_download,
        ):
            snap = scanner_in_prg.snapshot(include_channels=True)

        assert snap.channels == channels
        assert len(snap.custom_search_ranges) == 10
        mock_download.assert_called_once_with(None)
        assert mock_transport.get_sent() == ["EPG"]
        mock_transport.reset()
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")

        with (
            patch.object(scanner_in_prg, "set_volume") as mock_set_volume,
            patch.object(scanner_in_prg, "set_squelch"),
            patch.object(scanner_in_prg, "set_backlight"),
            patch.object(scanner_in_prg, "set_contrast"),
            patch.object(scanner_in_prg, "set_charge_time"),
            patch.object(scanner_in_prg, "set_keypad"),
            patch.object(scanner_in_prg, "set_priority"),
            patch.object(scanner_in_prg, "set_weather_alert"),
            patch.object(scanner_in_prg, "set_search_settings"),
            patch.object(scanner_in_prg, "set_close_call"),
            patch.object(scanner_in_prg, "set_channel_group"),
            patch.object(scanner_in_prg, "set_service_search_group"),
            patch.object(scanner_in_prg, "set_custom_search_group"),
            patch.object(scanner_in_prg, "set_custom_search_range"),
            patch.object(scanner_in_prg, "upload_channels") as mock_upload,
        ):
            scanner_in_prg.restore(snap)

        mock_set_volume.assert_called_once_with(8)
        mock_upload.assert_called_once_with(channels, skip_empty=False, progress_callback=None)
        assert mock_transport.get_sent() == ["PRG", "EPG"]

    def test_snapshot_without_channels_skips_download_and_restore_skips_upload(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        # scanner_in_prg enters via _enter_program_mode() directly, bypassing
        # program_mode()'s depth counter — snapshot()'s own context therefore
        # exits program mode (EPG) at the end, and restore() re-enters (PRG)
        # then exits again (EPG). See test_snapshot_include_channels_and_restore_round_trip.
        mock_transport.queue_response("EPG,OK")
        with (
            patch.object(scanner_in_prg, "get_volume", return_value=8),
            patch.object(scanner_in_prg, "get_squelch", return_value=3),
            patch.object(scanner_in_prg, "get_backlight", return_value=BacklightMode.ALWAYS_OFF),
            patch.object(scanner_in_prg, "get_contrast", return_value=8),
            patch.object(scanner_in_prg, "get_charge_time", return_value=14),
            patch.object(scanner_in_prg, "get_keypad", return_value=KeypadSettings()),
            patch.object(scanner_in_prg, "get_priority", return_value=PriorityMode.OFF),
            patch.object(scanner_in_prg, "get_weather_alert", return_value=False),
            patch.object(scanner_in_prg, "get_search_settings", return_value=SearchSettings()),
            patch.object(scanner_in_prg, "get_close_call", return_value=CloseCallSettings()),
            patch.object(scanner_in_prg, "get_channel_group", return_value=ChannelGroup()),
            patch.object(
                scanner_in_prg, "get_service_search_group", return_value=ServiceSearchGroup()
            ),
            patch.object(
                scanner_in_prg, "get_custom_search_group", return_value=CustomSearchGroup()
            ),
            patch.object(
                scanner_in_prg, "get_custom_search_range", return_value=CustomSearchRange()
            ),
            patch.object(scanner_in_prg, "download_all_channels") as mock_download,
        ):
            snap = scanner_in_prg.snapshot(include_channels=False)

        assert snap.channels is None
        mock_download.assert_not_called()
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")

        with (
            patch.object(scanner_in_prg, "set_volume"),
            patch.object(scanner_in_prg, "set_squelch"),
            patch.object(scanner_in_prg, "set_backlight"),
            patch.object(scanner_in_prg, "set_contrast"),
            patch.object(scanner_in_prg, "set_charge_time"),
            patch.object(scanner_in_prg, "set_keypad"),
            patch.object(scanner_in_prg, "set_priority"),
            patch.object(scanner_in_prg, "set_weather_alert"),
            patch.object(scanner_in_prg, "set_search_settings"),
            patch.object(scanner_in_prg, "set_close_call"),
            patch.object(scanner_in_prg, "set_channel_group"),
            patch.object(scanner_in_prg, "set_service_search_group"),
            patch.object(scanner_in_prg, "set_custom_search_group"),
            patch.object(scanner_in_prg, "set_custom_search_range"),
            patch.object(scanner_in_prg, "upload_channels") as mock_upload,
        ):
            scanner_in_prg.restore(snap)

        mock_upload.assert_not_called()

    def test_snapshot_include_channels_enters_and_exits_program_mode_exactly_once(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """Regression for the bug where download ran after program_mode() had
        already exited: _ensure_program_mode() inside download_all_channels
        would silently re-enter PM with no matching exit, permanently
        stranding the scanner in program mode.
        """
        channels = [Channel(index=1, name="Test", frequency=Frequency.from_mhz("155.3125"))]

        def fake_download(
            progress_callback: Callable[[int, int], None] | None = None,
        ) -> list[Channel]:
            scanner._ensure_program_mode()
            return channels

        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")

        with (
            patch.object(scanner, "get_volume", return_value=8),
            patch.object(scanner, "get_squelch", return_value=3),
            patch.object(scanner, "get_backlight", return_value=BacklightMode.ALWAYS_OFF),
            patch.object(scanner, "get_contrast", return_value=8),
            patch.object(scanner, "get_charge_time", return_value=14),
            patch.object(scanner, "get_keypad", return_value=KeypadSettings()),
            patch.object(scanner, "get_priority", return_value=PriorityMode.OFF),
            patch.object(scanner, "get_weather_alert", return_value=False),
            patch.object(scanner, "get_search_settings", return_value=SearchSettings()),
            patch.object(scanner, "get_close_call", return_value=CloseCallSettings()),
            patch.object(scanner, "get_channel_group", return_value=ChannelGroup()),
            patch.object(scanner, "get_service_search_group", return_value=ServiceSearchGroup()),
            patch.object(scanner, "get_custom_search_group", return_value=CustomSearchGroup()),
            patch.object(scanner, "get_custom_search_range", return_value=CustomSearchRange()),
            patch.object(scanner, "download_all_channels", side_effect=fake_download),
        ):
            snap = scanner.snapshot(include_channels=True)

        assert snap.channels == channels
        sent = mock_transport.get_sent()
        assert sum(1 for cmd in sent if cmd.startswith("PRG")) == 1
        assert sum(1 for cmd in sent if cmd.startswith("EPG")) == 1
        assert scanner._in_program_mode is False

        # Regression: scanning actually resumed — a GLG right after succeeds
        # instead of the scanner being stuck in remote/program mode.
        mock_transport.queue_response("GLG,,,,,,,,,,,")
        status = scanner.get_status()
        assert status.is_scanning is True

    def test_restore_with_channels_enters_and_exits_program_mode_exactly_once(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = [Channel(index=1, name="Test", frequency=Frequency.from_mhz("155.3125"))]
        snap = ScannerSnapshot(
            volume=8,
            squelch=3,
            backlight=BacklightMode.ALWAYS_OFF,
            contrast=8,
            charge_time=14,
            keypad=KeypadSettings(),
            priority=PriorityMode.OFF,
            weather_alert=False,
            search_settings=SearchSettings(),
            close_call=CloseCallSettings(),
            channel_group=ChannelGroup(),
            service_search_group=ServiceSearchGroup(),
            custom_search_group=CustomSearchGroup(),
            custom_search_ranges=[CustomSearchRange() for _ in range(10)],
            channels=channels,
        )

        def fake_upload(
            uploaded_channels: list[Channel],
            skip_empty: bool = True,
            progress_callback: Callable[[int, int], None] | None = None,
        ) -> int:
            scanner._ensure_program_mode()
            return len(uploaded_channels)

        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("EPG,OK")

        with (
            patch.object(scanner, "set_volume"),
            patch.object(scanner, "set_squelch"),
            patch.object(scanner, "set_backlight"),
            patch.object(scanner, "set_contrast"),
            patch.object(scanner, "set_charge_time"),
            patch.object(scanner, "set_keypad"),
            patch.object(scanner, "set_priority"),
            patch.object(scanner, "set_weather_alert"),
            patch.object(scanner, "set_search_settings"),
            patch.object(scanner, "set_close_call"),
            patch.object(scanner, "set_channel_group"),
            patch.object(scanner, "set_service_search_group"),
            patch.object(scanner, "set_custom_search_group"),
            patch.object(scanner, "set_custom_search_range"),
            patch.object(scanner, "upload_channels", side_effect=fake_upload),
        ):
            scanner.restore(snap)

        sent = mock_transport.get_sent()
        assert sum(1 for cmd in sent if cmd.startswith("PRG")) == 1
        assert sum(1 for cmd in sent if cmd.startswith("EPG")) == 1
        assert scanner._in_program_mode is False

        mock_transport.queue_response("GLG,,,,,,,,,,,")
        status = scanner.get_status()
        assert status.is_scanning is True


# --- Import/Export ---


class TestImportExport:
    def test_csv_roundtrip(self, scanner: Scanner) -> None:
        channels = [
            Channel(
                index=1,
                name="Police",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                ctcss_dcs=76,
                delay=Delay.TWO,
                lockout=True,
                priority=False,
            ),
            Channel(index=2),
        ]
        csv_text = scanner.export_channels_csv(channels)
        restored = scanner.import_channels_csv(csv_text)
        assert len(restored) == 2
        assert restored[0].name == "Police"
        assert restored[0].frequency.raw == 1553125
        assert restored[0].lockout is True

    def test_csv_export_guards_formula_injection_name(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name='=HYPERLINK("http://evil","x")')]
        csv_text = scanner.export_channels_csv(channels)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert rows[1][1].startswith("'=")

    def test_csv_roundtrip_preserves_formula_trigger_name(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name="=cmd|calc")]
        csv_text = scanner.export_channels_csv(channels)
        restored = scanner.import_channels_csv(csv_text)
        assert restored[0].name == "=cmd|calc"

    def test_csv_roundtrip_ordinary_name_unchanged(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name="Police 1")]
        csv_text = scanner.export_channels_csv(channels)
        restored = scanner.import_channels_csv(csv_text)
        assert restored[0].name == "Police 1"
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert rows[1][1] == "Police 1"

    def test_csv_roundtrip_leading_dash_name(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name="-5m repeater")]
        csv_text = scanner.export_channels_csv(channels)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert rows[1][1] == "'-5m repeater"
        restored = scanner.import_channels_csv(csv_text)
        assert restored[0].name == "-5m repeater"

    def test_csv_roundtrip_literal_apostrophe_then_trigger(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name="'=SUM")]
        csv_text = scanner.export_channels_csv(channels)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert rows[1][1] == "''=SUM"
        restored = scanner.import_channels_csv(csv_text)
        assert restored[0].name == "'=SUM"

    def test_csv_roundtrip_literal_apostrophe_then_ordinary(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name="'hello")]
        csv_text = scanner.export_channels_csv(channels)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert rows[1][1] == "''hello"
        restored = scanner.import_channels_csv(csv_text)
        assert restored[0].name == "'hello"

    def test_csv_roundtrip_double_apostrophe_name(self, scanner: Scanner) -> None:
        channels = [Channel(index=1, name="''")]
        csv_text = scanner.export_channels_csv(channels)
        restored = scanner.import_channels_csv(csv_text)
        assert restored[0].name == "''"

    def test_csv_import_preserves_foreign_leading_apostrophe(self, scanner: Scanner) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,'Note,155.3125,1553125,FM,0,2,False,False\n"
        )
        channels = scanner.import_channels_csv(csv_text)
        assert channels[0].name == "'Note"

    _CSV_HDR = (
        "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
    )

    def test_csv_import_accepts_bare_cr_line_endings(self, scanner: Scanner) -> None:
        text = (self._CSV_HDR + "1,Test,155.3125,1553125,FM,0,2,False,False\n").replace("\n", "\r")
        channels = scanner.import_channels_csv(text)
        assert [c.name for c in channels] == ["Test"]

    def test_csv_import_strips_utf8_bom(self, scanner: Scanner) -> None:
        text = "\ufeff" + self._CSV_HDR + "1,Test,155.3125,1553125,FM,0,2,False,False\n"
        channels = scanner.import_channels_csv(text)
        assert [(c.index, c.name) for c in channels] == [(1, "Test")]

    def test_csv_import_oversize_field_raises_validation_error(self, scanner: Scanner) -> None:
        text = self._CSV_HDR + '1,"' + "x" * 140_000 + '",155.3125,1553125,FM,0,2,False,False\n'
        with pytest.raises(ValidationError, match="line"):
            scanner.import_channels_csv(text)

    def test_csv_import_empty_optional_fields(self, scanner: Scanner) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,155.3125,1553125,,,,,\n"
        )
        channels = scanner.import_channels_csv(csv_text)
        assert len(channels) == 1
        assert channels[0].name == "Test"
        assert channels[0].frequency.raw == 1553125
        assert channels[0].ctcss_dcs == 0
        assert channels[0].delay == Delay.TWO
        assert channels[0].lockout is False
        assert channels[0].priority is False

    def test_csv_import_display_ctcss_dcs(self, scanner: Scanner) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Police,155.3125,1553125,FM,CTCSS 110.9,2,True,False\n"
            "2,Fire,154.0000,1540000,FM,DCS 23,2,False,False\n"
            "3,EMS,155.0000,1550000,FM,None,2,False,False\n"
        )
        channels = scanner.import_channels_csv(csv_text)
        assert len(channels) == 3
        assert channels[0].ctcss_dcs == 79
        assert channels[1].ctcss_dcs == 128
        assert channels[2].ctcss_dcs == 0

    def test_csv_import_hz_frequency_raw(self, scanner: Scanner) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,FRS1,,467562500,FM,0,2,False,False\n"
        )
        channels = scanner.import_channels_csv(csv_text)
        assert channels[0].frequency.raw == 4675625

    def test_csv_import_rejects_non_multiple_of_100_hz_frequency(self, scanner: Scanner) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,FRS1,,155312550,FM,0,2,False,False\n"
        )
        with pytest.raises(ValidationError, match="CSV row 1"):
            scanner.import_channels_csv(csv_text)

    def test_csv_import_raw_range_frequency_no_conversion(self, scanner: Scanner) -> None:
        """frequency_raw already in raw range (<= FREQ_MAX_RAW) is used as-is,
        without the Hz->raw division (the no-conversion fallback branch)."""
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,FRS1,,1553125,FM,0,2,False,False\n"
        )
        channels = scanner.import_channels_csv(csv_text)
        assert channels[0].frequency.raw == 1553125

    def test_csv_import_mhz_preferred_over_raw(self, scanner: Scanner) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,FRS1,446.0062,wrong,FM,0,2,False,False\n"
        )
        channels = scanner.import_channels_csv(csv_text)
        assert channels[0].frequency.raw == 4460062

    def test_csv_import_rejects_out_of_range_index(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "9999,Test,155.3125,,FM,0,2,False,False\n"
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_rejects_overlong_name(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,ThisNameIsWayTooLong,155.3125,,FM,0,2,False,False\n"
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_rejects_invalid_ctcss_dcs(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,155.3125,,FM,999,2,False,False\n"
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_rejects_non_finite_frequency(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,Infinity,,FM,0,2,False,False\n"
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_rejects_out_of_range_frequency(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,999.0,,FM,0,2,False,False\n"
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_rejects_overflowing_exponent_frequency(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,1E+1000000,,FM,0,2,False,False\n"
        )
        with pytest.raises(ValidationError, match="CSV row 1"):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_short_row_raises_validation_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        csv_text = "name,index\nfoo\n"
        with pytest.raises(ValidationError, match="^CSV row 1:"):
            scanner.import_channels_csv(csv_text)
        assert mock_transport.get_sent() == []

    def test_csv_import_warns_on_duplicate_index(
        self, scanner: Scanner, caplog: pytest.LogCaptureFixture
    ) -> None:
        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,First,155.3125,,FM,0,2,False,False\n"
            "1,Second,154.0000,,FM,0,2,False,False\n"
        )
        with caplog.at_level(logging.WARNING):
            channels = scanner.import_channels_csv(csv_text)
        assert len(channels) == 2
        assert any("duplicate channel index" in r.message for r in caplog.records)

    def test_json_import_warns_on_duplicate_index(
        self, scanner: Scanner, caplog: pytest.LogCaptureFixture
    ) -> None:
        json_text = json.dumps(
            [
                {"index": 1, "name": "First", "frequency_raw": 1553125, "ctcss_dcs": 0},
                {"index": 1, "name": "Second", "frequency_raw": 1540000, "ctcss_dcs": 0},
            ]
        )
        with caplog.at_level(logging.WARNING):
            channels = scanner.import_channels_json(json_text)
        assert len(channels) == 2
        assert any("duplicate channel index" in r.message for r in caplog.records)

    def test_json_import_rejects_out_of_range_index(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        json_text = json.dumps(
            [{"index": 9999, "name": "Test", "frequency_raw": 1553125, "ctcss_dcs": 0}]
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_json(json_text)
        assert mock_transport.get_sent() == []

    def test_json_import_rejects_invalid_ctcss_dcs(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        json_text = json.dumps(
            [{"index": 1, "name": "Test", "frequency_raw": 1553125, "ctcss_dcs": 999}]
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_json(json_text)
        assert mock_transport.get_sent() == []

    def test_json_import_coerces_string_frequency_raw(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        json_text = json.dumps(
            [{"index": 1, "name": "Test", "frequency_raw": "1553125", "ctcss_dcs": 0}]
        )
        channels = scanner.import_channels_json(json_text)
        assert channels[0].frequency.raw == 1553125
        assert mock_transport.get_sent() == []

    def test_json_import_rejects_non_numeric_frequency_raw(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        json_text = json.dumps(
            [{"index": 1, "name": "Test", "frequency_raw": "not-a-number", "ctcss_dcs": 0}]
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_json(json_text)
        assert mock_transport.get_sent() == []

    def test_json_import_rejects_out_of_range_frequency(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        json_text = json.dumps(
            [{"index": 1, "name": "Test", "frequency_raw": 9999999, "ctcss_dcs": 0}]
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_json(json_text)
        assert mock_transport.get_sent() == []

    def test_json_import_rejects_non_numeric_index(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        json_text = json.dumps(
            [{"index": "not-a-number", "name": "Test", "frequency_raw": 1553125, "ctcss_dcs": 0}]
        )
        with pytest.raises(ValidationError):
            scanner.import_channels_json(json_text)
        assert mock_transport.get_sent() == []

    @pytest.mark.parametrize(
        "overrides",
        [
            '"index": 3.9',
            '"frequency_raw": 1553125.9',
            '"index": true',
            '"frequency_raw": 1e999',
            '"delay": 2.7',
            '"ctcss_dcs": 1e999',
            '"index": null',
        ],
    )
    def test_json_import_rejects_non_integral_numbers_and_bools(
        self, scanner: Scanner, mock_transport: MockTransport, overrides: str
    ) -> None:
        fields = {"index": "1", "frequency_raw": "1553125", "ctcss_dcs": "0", "delay": "2"}
        key, value = (part.strip() for part in overrides.split(":"))
        fields[key.strip('"')] = value
        body = ", ".join(f'"{k}": {v}' for k, v in fields.items())
        with pytest.raises(ValidationError, match="JSON entry 1"):
            scanner.import_channels_json(f'[{{"name": "Test", {body}}}]')
        assert mock_transport.get_sent() == []

    def test_json_import_rejects_huge_integer_literal(self, scanner: Scanner) -> None:
        with pytest.raises(ValidationError, match="Invalid JSON"):
            scanner.import_channels_json('[{"index": ' + "1" * 5000 + "}]")

    def test_json_import_strips_utf8_bom(self, scanner: Scanner) -> None:
        chs = [Channel(index=1, name="Bom", frequency=Frequency(raw=1553125))]
        text = "\ufeff" + scanner.export_channels_json(chs)
        assert [c.name for c in scanner.import_channels_json(text)] == ["Bom"]

    def test_json_import_accepts_integral_floats(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        channels = scanner.import_channels_json(
            '[{"index": 3.0, "name": "Test", "frequency_raw": 1553125.0}]'
        )
        assert channels[0].index == 3
        assert channels[0].frequency.raw == 1553125

    def test_json_import_rejects_malformed_json(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError, match="Invalid JSON"):
            scanner.import_channels_json("{not json")
        assert mock_transport.get_sent() == []

    def test_import_channels_json_deeply_nested_raises_validation_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        payload = "[" * 100_000 + "]" * 100_000
        with pytest.raises(ValidationError, match="too deeply nested"):
            scanner.import_channels_json(payload)
        assert mock_transport.get_sent() == []

    def test_json_import_empty_channel_succeeds(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """An empty (cleared) channel imports without tripping frequency
        validation (the is_empty skip branch)."""
        json_text = json.dumps([{"index": 5, "name": "", "frequency_raw": 0, "ctcss_dcs": 0}])
        channels = scanner.import_channels_json(json_text)
        assert len(channels) == 1
        assert channels[0].index == 5
        assert channels[0].is_empty
        assert mock_transport.get_sent() == []

    @pytest.mark.parametrize("json_text", ["42", "null"])
    def test_json_import_rejects_non_array_top_level(
        self, scanner: Scanner, mock_transport: MockTransport, json_text: str
    ) -> None:
        with pytest.raises(ValidationError, match="expects a top-level array"):
            scanner.import_channels_json(json_text)
        assert mock_transport.get_sent() == []

    def test_import_channels_csv_rejects_oversized_text(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        oversized = "x" * (MAX_IMPORT_TEXT_LEN + 1)
        with pytest.raises(ValidationError, match="exceeds"):
            scanner.import_channels_csv(oversized)
        assert mock_transport.get_sent() == []

    def test_import_channels_json_rejects_oversized_text(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        oversized = "x" * (MAX_IMPORT_TEXT_LEN + 1)
        with pytest.raises(ValidationError, match="exceeds"):
            scanner.import_channels_json(oversized)
        assert mock_transport.get_sent() == []

    def test_import_channels_chirp_csv_rejects_oversized_text(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        oversized = "x" * (MAX_IMPORT_TEXT_LEN + 1)
        with pytest.raises(ValidationError, match="exceeds"):
            scanner.import_channels_chirp_csv(oversized)
        assert mock_transport.get_sent() == []

    def test_csv_import_truncates_at_500_channel_cap(
        self, scanner: Scanner, caplog: pytest.LogCaptureFixture
    ) -> None:
        header = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
        )
        # Row 501 has an out-of-range index (501) — never parsed since the cap
        # break happens before the row is read, so it can't trip validation.
        rows = "".join(f"{i},Ch{i},155.3125,,FM,0,2,False,False\n" for i in range(1, 502))
        with caplog.at_level(logging.WARNING):
            channels = scanner.import_channels_csv(header + rows)
        assert len(channels) == 500
        assert channels[-1].index == 500
        truncation_warnings = [r for r in caplog.records if "truncated" in r.message]
        assert len(truncation_warnings) == 1

    def test_json_import_truncates_at_500_channel_cap(
        self, scanner: Scanner, caplog: pytest.LogCaptureFixture
    ) -> None:
        data = [
            {"index": i, "name": f"Ch{i}", "frequency_raw": 1553125, "ctcss_dcs": 0}
            for i in range(1, 502)
        ]
        with caplog.at_level(logging.WARNING):
            channels = scanner.import_channels_json(json.dumps(data))
        assert len(channels) == 500
        assert channels[-1].index == 500
        truncation_warnings = [r for r in caplog.records if "truncated" in r.message]
        assert len(truncation_warnings) == 1

    def test_chirp_csv_import(self, scanner: Scanner) -> None:
        chirp_csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,"
            "cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,"
            "Comment,URCALL,RPT1CALL,RPT2CALL\n"
            "0,TestCh,155.312500,,0.000000,TSQL,103.5,103.5,023,NN,"
            "FM,5.00,,,,,,\n"
        )
        channels = scanner.import_channels_chirp_csv(chirp_csv)
        assert len(channels) == 1
        assert channels[0].name == "TestCh"
        assert channels[0].frequency.raw == 1553125
        assert channels[0].ctcss_dcs == 77
        assert channels[0].modulation == Modulation.FM

    def test_json_roundtrip(self, scanner: Scanner) -> None:
        channels = [
            Channel(
                index=1,
                name="Fire",
                frequency=Frequency.from_mhz("154.0000"),
                modulation=Modulation.NFM,
                ctcss_dcs=0,
                delay=Delay.ZERO,
                lockout=False,
                priority=True,
            ),
        ]
        json_text = scanner.export_channels_json(channels)
        data = json.loads(json_text)
        assert len(data) == 1
        assert data[0]["name"] == "Fire"
        restored = scanner.import_channels_json(json_text)
        assert restored[0].name == "Fire"
        assert restored[0].frequency.raw == 1540000
        assert restored[0].priority is True


class TestAutoConnect:
    @patch("uniden_scanner.scanner.SerialTransport")
    def test_auto_connect_success_first_rate(self, mock_cls: MagicMock) -> None:
        """auto_connect should connect at 115200 if the first probe succeeds."""
        mock_probe_transport = MagicMock()
        mock_final_transport = MagicMock()
        mock_final_transport.baudrate = 115200
        mock_final_transport.is_open = True
        mock_cls.side_effect = [mock_probe_transport, mock_final_transport]

        mock_protocol = MagicMock()
        mock_protocol.execute.return_value = ["BC125AT"]
        with patch("uniden_scanner.scanner.ProtocolHandler", return_value=mock_protocol):
            scanner = Scanner.auto_connect("/dev/test")

        assert scanner.baudrate == 115200
        # First call: probe at 115200, second call: final connect at 115200
        assert mock_cls.call_count == 2
        assert mock_cls.call_args_list[0][0] == ("/dev/test", 115200, 0.5)
        assert mock_cls.call_args_list[1][0] == ("/dev/test", 115200, 2.0)
        mock_probe_transport.close.assert_called_once()

    @patch("uniden_scanner.scanner.SerialTransport")
    def test_auto_connect_falls_through_to_lower_rate(self, mock_cls: MagicMock) -> None:
        """auto_connect should try lower rates when higher ones fail."""
        from uniden_scanner.exceptions import CommandError

        probe_fail = MagicMock()
        probe_success = MagicMock()
        final_transport = MagicMock()
        final_transport.baudrate = 9600
        final_transport.is_open = True

        call_count = [0]

        def make_transport(*args: object, **kwargs: object) -> MagicMock:
            call_count[0] += 1
            if call_count[0] <= 4:  # first 4 probes fail (115200, 57600, 38400, 19200)
                return probe_fail
            if call_count[0] == 5:  # 9600 probe succeeds
                return probe_success
            return final_transport  # final connect

        mock_cls.side_effect = make_transport

        def proto_side_effect(transport: object) -> MagicMock:
            mock_proto = MagicMock()
            if transport is probe_fail:
                mock_proto.execute.side_effect = CommandError("ERR")
            else:
                mock_proto.execute.return_value = ["BC125AT"]
            return mock_proto

        with patch("uniden_scanner.scanner.ProtocolHandler", side_effect=proto_side_effect):
            scanner = Scanner.auto_connect("/dev/test")

        assert scanner.baudrate == 9600
        assert mock_cls.call_count == 6  # 5 probes + 1 final
        assert probe_fail.close.call_count == 4
        probe_success.close.assert_called_once()

    @patch("uniden_scanner.scanner.SerialTransport")
    def test_auto_connect_closes_transport_on_unexpected_exception(
        self, mock_cls: MagicMock
    ) -> None:
        """Any exception during a probe (not just the caught tuple) must still close the port."""
        mock_probe_transport = MagicMock()
        mock_cls.return_value = mock_probe_transport

        mock_protocol = MagicMock()
        mock_protocol.execute.side_effect = RuntimeError("unexpected")
        with (
            patch("uniden_scanner.scanner.ProtocolHandler", return_value=mock_protocol),
            pytest.raises(RuntimeError, match="unexpected"),
        ):
            Scanner.auto_connect("/dev/test")

        mock_probe_transport.close.assert_called_once()

    @patch("uniden_scanner.scanner.SerialTransport")
    def test_auto_connect_raises_when_all_fail(self, mock_cls: MagicMock) -> None:
        """auto_connect should raise TransportError when all rates fail."""
        from uniden_scanner.exceptions import CommandError

        mock_transport = MagicMock()
        mock_cls.return_value = mock_transport

        mock_proto = MagicMock()
        mock_proto.execute.side_effect = CommandError("ERR")
        with (
            patch("uniden_scanner.scanner.ProtocolHandler", return_value=mock_proto),
            pytest.raises(TransportError, match="Could not auto-detect baudrate"),
        ):
            Scanner.auto_connect("/dev/test")

    @patch("uniden_scanner.scanner.SerialTransport")
    def test_auto_connect_logs_each_probe_failure(
        self, mock_cls: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Each failed baudrate probe should emit a debug log before falling through."""
        from uniden_scanner.exceptions import CommandError

        mock_transport = MagicMock()
        mock_cls.return_value = mock_transport

        mock_proto = MagicMock()
        mock_proto.execute.side_effect = CommandError("ERR")
        with (
            patch("uniden_scanner.scanner.ProtocolHandler", return_value=mock_proto),
            caplog.at_level("DEBUG", logger="uniden_scanner.scanner"),
            pytest.raises(TransportError, match="Could not auto-detect baudrate"),
        ):
            Scanner.auto_connect("/dev/test")

        for rate in PROBE_BAUDRATES:
            assert f"Baudrate probe at {rate} failed" in caplog.text
        assert caplog.text.count("Baudrate probe at") == len(PROBE_BAUDRATES)

    @patch("uniden_scanner.scanner.SerialTransport")
    def test_auto_connect_raises_immediately_on_port_open_failure(
        self, mock_cls: MagicMock
    ) -> None:
        """auto_connect should raise immediately if port can't be opened."""
        mock_transport = MagicMock()
        mock_transport.open.side_effect = TransportError("Failed to open /dev/nope")
        mock_cls.return_value = mock_transport

        with pytest.raises(TransportError, match="Failed to open"):
            Scanner.auto_connect("/dev/nope")

        # Should only try once — no point trying other rates
        assert mock_cls.call_count == 1

    def test_probe_transport_closed_before_real_connect_opens(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The probe transport must be fully closed before connect() opens a new one.

        A regression here (closing after the real connect is opened) would mean two
        transports briefly held the same port open at once, which breaks exclusive-access
        ports (Windows COM, single-client socket:// bridges).
        """
        close_snapshots: list[int] = []
        original_close = FakeSerial.close

        def tracking_close(self: FakeSerial) -> None:
            close_snapshots.append(len(fake_serials))
            original_close(self)

        monkeypatch.setattr(FakeSerial, "close", tracking_close)

        scanner = Scanner.auto_connect("/dev/test")

        assert len(fake_serials) == 2
        # Only the probe transport existed when it was closed — the real connect's
        # transport had not been created (opened) yet.
        assert close_snapshots == [1]
        assert fake_serials[0].closed is True
        assert scanner.baudrate == PROBE_BAUDRATES[0]

    def test_all_baud_rates_fail_leaves_no_transport_open(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When every probe fails, TransportError lists all rates and nothing stays open."""
        import serial as serial_module

        created: list[FakeSerial] = []

        def factory(*args: object, **kwargs: object) -> FakeSerial:
            fs = FakeSerial()
            fs.write_exc = serial_module.SerialException("no device")
            created.append(fs)
            return fs

        monkeypatch.setattr("uniden_scanner.transport.serial_module.serial_for_url", factory)

        with pytest.raises(TransportError, match="Could not auto-detect baudrate") as exc_info:
            Scanner.auto_connect("/dev/test")

        for rate in PROBE_BAUDRATES:
            assert str(rate) in str(exc_info.value)
        assert len(created) == len(PROBE_BAUDRATES)
        assert all(fs.closed for fs in created)


class TestBaudrateProperty:
    def test_baudrate_property(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        assert scanner.baudrate == 9600


class TestConnectionLostCallback:
    def test_fires_once_after_lock_release(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_error(ConnectionLostError("unplugged"))
        seen: list[BaseException] = []
        scanner.on_connection_lost = seen.append
        with pytest.raises(ConnectionLostError):
            scanner.get_model()
        assert len(seen) == 1

    def test_callback_accepting_transport_error_receives_connection_lost_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_error(ConnectionLostError("unplugged"))
        seen: list[TransportError] = []

        def cb(err: TransportError) -> None:
            seen.append(err)

        scanner.on_connection_lost = cb
        with pytest.raises(ConnectionLostError):
            scanner.get_model()
        assert len(seen) == 1
        assert isinstance(seen[0], ConnectionLostError)

    def test_reentrant_callback_does_not_recurse(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        # Two connection-lost errors queued: one for the triggering call, one
        # for the re-entrant call the callback makes.
        mock_transport.queue_error(ConnectionLostError("unplugged"))
        mock_transport.queue_error(ConnectionLostError("still unplugged"))
        calls: list[BaseException] = []

        def on_lost(exc: TransportError) -> None:
            calls.append(exc)
            # Re-enter _execute on the same thread — must not re-fire this
            # callback (would recurse without the reentrancy guard).
            with pytest.raises(ConnectionLostError):
                scanner.get_version()

        scanner.on_connection_lost = on_lost
        with pytest.raises(ConnectionLostError):
            scanner.get_model()
        assert len(calls) == 1
        assert scanner._in_lost_callback is False

    def test_cross_thread_connection_lost_not_suppressed(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """A slow on_connection_lost running on one thread must not suppress

        another thread's independent ConnectionLostError — the reentrancy
        guard is per-thread (threading.local), not a shared instance flag.
        """
        mock_transport.queue_error(ConnectionLostError("unplugged on A"))
        mock_transport.queue_error(ConnectionLostError("unplugged on B"))

        a_started = threading.Event()
        release_a = threading.Event()
        calls: list[tuple[str, BaseException]] = []
        thread_a: list[threading.Thread] = []

        def on_lost(exc: TransportError) -> None:
            if threading.current_thread() is thread_a[0]:
                a_started.set()
                release_a.wait(timeout=5.0)
                calls.append(("A", exc))
            else:
                calls.append(("B", exc))

        scanner.on_connection_lost = on_lost
        a_result: list[BaseException] = []

        def call_a() -> None:
            try:
                scanner.get_model()
            except ConnectionLostError as exc:
                a_result.append(exc)

        t = threading.Thread(target=call_a)
        thread_a.append(t)
        t.start()

        assert a_started.wait(timeout=2.0)

        # Thread A's callback is blocked, but the scanner lock was already
        # released before it fired — a concurrent call from this (B) thread
        # must still record and fire its own ConnectionLostError.
        with pytest.raises(ConnectionLostError):
            scanner.get_version()

        release_a.set()
        t.join(timeout=2.0)
        assert not t.is_alive()

        assert len(a_result) == 1
        assert [name for name, _ in calls] == ["B", "A"]
        assert scanner._in_lost_callback is False

    def test_timeout_does_not_fire_connection_lost(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"")
        callback = MagicMock()
        scanner.on_connection_lost = callback
        with pytest.raises(TransportTimeoutError):
            scanner.get_model()
        callback.assert_not_called()

    def test_send_raw_fires_once_after_lock_release(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_error(ConnectionLostError("unplugged"))
        seen: list[BaseException] = []
        scanner.on_connection_lost = seen.append
        with pytest.raises(ConnectionLostError):
            scanner.send_raw("MDL\r")
        assert len(seen) == 1

    def test_nested_call_defers_callback_until_lock_fully_released(
        self,
        scanner_in_prg: Scanner,
        mock_transport: MockTransport,
        lock_probe: Callable[..., bool],
    ) -> None:
        """set_contrast goes through _program_execute, which holds the lock

        one frame deeper than the _execute call that raises. Pre-fix, the
        callback fired while _program_execute's outer frame still held the
        lock, so a fresh thread's probe would time out (False). Post-fix,
        the callback is deferred until the outermost _locked() releases the
        lock, so the probe succeeds (True).
        """
        mock_transport.queue_error(ConnectionLostError("unplugged"))
        probe_results: list[bool] = []

        def on_lost(exc: TransportError) -> None:
            probe_results.append(lock_probe(scanner_in_prg._lock, timeout=1.0))

        scanner_in_prg.on_connection_lost = on_lost
        with pytest.raises(ConnectionLostError):
            scanner_in_prg.set_contrast(5)
        assert probe_results == [True]
        assert scanner_in_prg._in_lost_callback is False

    def test_callback_exception_is_suppressed_and_original_error_propagates(
        self,
        scanner: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_transport.queue_error(ConnectionLostError("unplugged"))

        def on_lost(exc: TransportError) -> None:
            raise ValueError("callback blew up")

        scanner.on_connection_lost = on_lost
        with caplog.at_level(logging.ERROR), pytest.raises(ConnectionLostError):
            scanner.get_model()
        assert scanner._in_lost_callback is False
        assert any(
            "on_connection_lost callback raised" in record.message for record in caplog.records
        )

    def test_nested_callback_exception_is_suppressed(
        self,
        scanner_in_prg: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Same suppression contract, but via a nested (_program_execute) path."""
        mock_transport.queue_error(ConnectionLostError("unplugged"))

        def on_lost(exc: TransportError) -> None:
            raise ValueError("callback blew up")

        scanner_in_prg.on_connection_lost = on_lost
        with caplog.at_level(logging.ERROR), pytest.raises(ConnectionLostError):
            scanner_in_prg.set_contrast(5)
        assert scanner_in_prg._in_lost_callback is False
        assert any(
            "on_connection_lost callback raised" in record.message for record in caplog.records
        )


class TestRawAccessValidation:
    """v1.1.1 security-hardening validation for execute_raw/send_raw (scanner.py:478-524)."""

    def test_execute_raw_rejects_cr_in_command(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError):
            scanner.execute_raw("MDL\rCLR")
        assert mock_transport.get_sent() == []

    def test_execute_raw_rejects_lf_in_command(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError):
            scanner.execute_raw("MDL\nCLR")
        assert mock_transport.get_sent() == []

    def test_execute_raw_rejects_comma_in_param(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError):
            scanner.execute_raw("VOL", ["5,EXTRA"])
        assert mock_transport.get_sent() == []

    def test_execute_raw_rejects_cr_lf_in_param(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError):
            scanner.execute_raw("VOL", ["5\r"])
        assert mock_transport.get_sent() == []

    def test_execute_raw_valid_call_round_trips(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("MDL,BC125AT")
        fields = scanner.execute_raw("MDL")
        assert fields == ["BC125AT"]
        assert mock_transport.get_sent() == ["MDL"]

    def test_send_raw_rejects_payload_over_max_length(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError):
            scanner.send_raw("x" * 257)
        assert mock_transport.get_sent() == []

    def test_send_raw_accepts_payload_at_max_length(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("OK")
        resp = scanner.send_raw("x" * 256)
        assert resp == "OK"

    def test_send_raw_rejects_non_ascii(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        with pytest.raises(ValidationError):
            scanner.send_raw("café")
        assert mock_transport.get_sent() == []

    def test_send_raw_valid_call_round_trips(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("MDL,BC125AT")
        resp = scanner.send_raw("MDL\r")
        assert resp == "MDL,BC125AT"
        assert mock_transport.get_sent() == ["MDL"]

    def test_send_raw_incomplete_response_raises_timeout_and_marks_drain(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"MDL,BC125A")
        with pytest.raises(TransportTimeoutError, match="Incomplete send_raw"):
            scanner.send_raw("MDL\r")

        # The stale partial reply sits ahead of the next command's real response.
        mock_transport.queue_response("MDL,STALE")
        mock_transport.queue_response("VOL,05")
        resp = scanner.send_raw("VOL\r")
        assert resp == "VOL,05"
        assert mock_transport.reset_input_buffer_calls == 1

    def test_send_raw_non_ascii_response_raises_command_error(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"\xff\xfe\r")
        with pytest.raises(CommandError, match="Non-ASCII"):
            scanner.send_raw("MDL\r")

    def test_send_raw_non_ascii_reply_flags_drain(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"MDL,\xffBC\r")
        with pytest.raises(CommandError, match="Non-ASCII"):
            scanner.send_raw("MDL\r")
        assert scanner._protocol._needs_drain is True

    def test_send_raw_control_char_response_raises_command_error_and_marks_drain(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"MDL,BC125AT\x1b[2J\r")
        with pytest.raises(CommandError, match="control characters"):
            scanner.send_raw("MDL\r")
        assert mock_transport.reset_input_buffer_calls == 0

        # A late tainted reply is already sitting in the buffer ahead of
        # VOL's eventual real response.
        mock_transport.queue_response("MDL,STALE")
        mock_transport.queue_response("VOL,05")
        resp = scanner.send_raw("VOL\r")

        assert mock_transport.reset_input_buffer_calls == 1
        assert resp == "VOL,05"

    def test_send_raw_passes_max_bytes_to_transport(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("MDL,BC125AT")
        with patch.object(mock_transport, "read_until", wraps=mock_transport.read_until) as spy:
            scanner.send_raw("MDL\r")
        spy.assert_called_once_with(b"\r", MAX_FRAME_BYTES)

    def test_send_raw_oversized_unterminated_response_times_out_and_marks_drain(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"x" * (MAX_FRAME_BYTES + 1))
        with pytest.raises(TransportTimeoutError, match="Incomplete send_raw"):
            scanner.send_raw("MDL\r")

        # The oversized partial reply is drained ahead of the next real response.
        mock_transport.queue_response("MDL,STALE")
        mock_transport.queue_response("VOL,05")
        resp = scanner.send_raw("VOL\r")
        assert resp == "VOL,05"
        assert mock_transport.reset_input_buffer_calls == 1


class TestPackageExports:
    def test_channel_group_replaces_scanner_group(self) -> None:
        import uniden_scanner
        from uniden_scanner import ChannelGroup, ScannerSnapshot

        assert "ChannelGroup" in uniden_scanner.__all__
        assert not hasattr(uniden_scanner, "ScannerGroup")
        assert isinstance(ScannerSnapshot().channel_group, ChannelGroup)

    def test_transport_timeout_error_importable_from_package_root(self) -> None:
        from uniden_scanner import TransportTimeoutError as PackageTransportTimeoutError

        assert PackageTransportTimeoutError is TransportTimeoutError
        assert "TransportTimeoutError" in __import__("uniden_scanner").__all__

    def test_transport_protocol_importable_from_package_root(self) -> None:
        from uniden_scanner import SerialTransport, Transport

        assert "Transport" in __import__("uniden_scanner").__all__
        assert isinstance(SerialTransport("/dev/ttyUSB0"), Transport)

    def test_channel_dict_helpers_importable_from_package_root(self) -> None:
        from uniden_scanner import Channel, Frequency, channel_from_dict, channel_to_dict

        package_all = __import__("uniden_scanner").__all__
        assert "channel_to_dict" in package_all
        assert "channel_from_dict" in package_all

        original = Channel(index=5, name="TEST", frequency=Frequency.from_mhz("462.5625"))
        restored = channel_from_dict(channel_to_dict(original))
        assert restored == original


class TestEchoedIndexCheck:
    def test_get_channel_rejects_mismatched_index_and_drains(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CIN,5,,00000000,AUTO,0,2,0,0")
        with pytest.raises(CommandError, match="index 5, expected 6"):
            scanner_in_prg.get_channel(6)
        assert mock_transport.reset_input_buffer_calls == 0
        # The drain pops one stale frame, then the real response is read.
        mock_transport.queue_response("CIN,4,,00000000,AUTO,0,2,0,0")  # stale
        mock_transport.queue_response("CIN,6,,00000000,AUTO,0,2,0,0")
        assert scanner_in_prg.get_channel(6).index == 6
        assert mock_transport.reset_input_buffer_calls == 1

    def test_get_custom_search_range_rejects_mismatched_index(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSP,1,00250000,00512000")
        with pytest.raises(CommandError, match="index 1, expected 2"):
            scanner_in_prg.get_custom_search_range(2)

    def test_download_all_channels_rejects_mismatched_index_mid_download(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CIN,1,,00000000,AUTO,0,2,0,0")
        mock_transport.queue_response("CIN,2,,00000000,AUTO,0,2,0,0")
        mock_transport.queue_response("CIN,2,,00000000,AUTO,0,2,0,0")
        calls: list[tuple[int, int]] = []
        with pytest.raises(CommandError, match="index 2, expected 3"):
            scanner_in_prg.download_all_channels(
                progress_callback=lambda c, t: calls.append((c, t))
            )
        assert calls == [(1, 500), (2, 500)]

    def test_get_channel_malformed_reply_flags_drain(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CIN,7,NAME,01462000,XX,0,2,0,0")
        with pytest.raises(CommandError, match="Malformed CIN"):
            scanner_in_prg.get_channel(8)
        assert scanner_in_prg._protocol._needs_drain is True

    def test_get_custom_search_range_malformed_reply_flags_drain(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CSP,3,abc,def")
        with pytest.raises(CommandError, match="Malformed CSP"):
            scanner_in_prg.get_custom_search_range(3)
        assert scanner_in_prg._protocol._needs_drain is True

    def test_download_malformed_reply_flags_drain(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CIN,1,,00000000,AUTO,0,2,0,0")
        mock_transport.queue_response("CIN,2,NAME,01462000,XX,0,2,0,0")
        with pytest.raises(CommandError, match="Malformed CIN"):
            scanner_in_prg.download_all_channels()
        assert scanner_in_prg._protocol._needs_drain is True

    def test_matching_get_channel_sends_no_cin_write(
        self, scanner_in_prg: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("CIN,6,,00000000,AUTO,0,2,0,0")
        scanner_in_prg.get_channel(6)
        assert mock_transport.get_sent() == ["CIN,6"]


def test_execute_raw_non_ascii_raises_validation_error(
    scanner: Scanner, mock_transport: MockTransport
) -> None:
    with pytest.raises(ValidationError, match="non-ASCII"):
        scanner.execute_raw("MDL", ["\u00e9"])
    assert mock_transport.get_sent() == []
