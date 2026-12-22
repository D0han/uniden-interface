"""Tests for ScannerMonitor, ScannerStatus, TransmissionEvent, and related features."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from uniden_scanner.exceptions import (
    CommandError,
    ConnectionLostError,
    TransportError,
    TransportTimeoutError,
)
from uniden_scanner.models import (
    Modulation,
    ScannerStatus,
)
from uniden_scanner.monitor import (
    MonitorConfig,
    ScannerMonitor,
    TransmissionEvent,
)
from uniden_scanner.scanner import Scanner
from uniden_scanner.transport import MockTransport

# ---------------------------------------------------------------------------
# ScannerStatus.from_glg_fields
# ---------------------------------------------------------------------------


class TestScannerStatusParsing:
    def test_all_empty_means_scanning(self) -> None:
        status = ScannerStatus.from_glg_fields([])
        assert status.is_scanning
        assert not status.is_receiving
        assert status.frequency.is_empty

    def test_all_empty_strings_means_scanning(self) -> None:
        fields = ["", "", "", "", "", "", "", "", "", "", ""]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.is_scanning
        assert not status.squelch_open

    def test_receiving_transmission(self) -> None:
        fields = [
            "1553125",  # frequency raw
            "FM",  # modulation
            "0",  # attenuation
            "79",  # ctcss_dcs
            "",  # empty (system name)
            "",  # empty (group name)
            "Police",  # channel name
            "1",  # squelch open
            "0",  # not muted
            "",  # empty
            "42",  # channel number
        ]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.is_receiving
        assert not status.is_scanning
        assert status.frequency.raw == 1553125
        assert status.modulation == Modulation.FM
        assert not status.attenuation
        assert status.ctcss_dcs == 79
        assert status.channel_name == "Police"
        assert status.squelch_open
        assert not status.muted
        assert status.channel_number == 42

    def test_squelch_closed_with_frequency(self) -> None:
        """Scanner stopped on a channel but squelch is closed."""
        fields = ["1553125", "FM", "0", "0", "", "", "Police", "0", "0", "", "42"]
        status = ScannerStatus.from_glg_fields(fields)
        assert not status.is_receiving
        assert not status.is_scanning  # frequency present
        assert not status.squelch_open

    def test_squelch_open_with_empty_frequency(self) -> None:
        """Squelch reported open but frequency field empty: not a real reception."""
        fields = ["", "FM", "0", "0", "", "", "Police", "1", "0", "", "42"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.squelch_open
        assert not status.is_receiving

    def test_attenuation_on(self) -> None:
        fields = ["1553125", "FM", "1", "0", "", "", "CH1", "1", "0", "", "1"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.attenuation

    def test_muted(self) -> None:
        fields = ["1553125", "FM", "0", "0", "", "", "CH1", "1", "1", "", "1"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.muted

    def test_am_modulation(self) -> None:
        fields = ["3000000", "AM", "0", "0", "", "", "Air", "1", "0", "", "5"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.modulation == Modulation.AM
        assert status.frequency.raw == 3000000

    def test_nfm_modulation(self) -> None:
        fields = ["4500000", "NFM", "0", "0", "", "", "FRS", "1", "0", "", "10"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.modulation == Modulation.NFM

    def test_unknown_modulation_defaults_to_auto(self) -> None:
        fields = ["1553125", "WFM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.modulation == Modulation.AUTO

    def test_short_field_list(self) -> None:
        """Gracefully handle fewer fields than expected."""
        fields = ["1553125", "FM"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.frequency.raw == 1553125
        assert status.modulation == Modulation.FM
        assert not status.squelch_open
        assert status.channel_number == 0

    def test_signal_strength_not_set_by_default(self) -> None:
        fields = ["1553125", "FM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        status = ScannerStatus.from_glg_fields(fields)
        assert status.signal_strength is None

    def test_frozen_dataclass(self) -> None:
        status = ScannerStatus()
        with pytest.raises(AttributeError):
            status.squelch_open = True  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Scanner.get_status / get_signal_strength
# ---------------------------------------------------------------------------


class TestGetStatus:
    def test_get_status_scanning(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("GLG,,,,,,,,,,,")
        status = scanner.get_status()
        assert status.is_scanning
        assert "GLG" in mock_transport.get_sent()[0]

    def test_get_status_receiving(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("GLG,1553125,FM,0,79,,,Police,1,0,,42")
        status = scanner.get_status()
        assert status.is_receiving
        assert status.frequency.raw == 1553125
        assert status.channel_name == "Police"

    def test_get_status_does_not_enter_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("GLG,,,,,,,,,,,")
        scanner.get_status()
        sent = mock_transport.get_sent()
        assert all("PRG" not in cmd for cmd in sent)

    def test_get_signal_strength_supported(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PWR,512,1553125")
        result = scanner.get_signal_strength()
        assert result is not None
        rssi, freq = result
        assert rssi == 512
        assert freq.raw == 1553125

    def test_get_battery_level(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("BAV,13")
        result = scanner.get_battery_level()
        assert result == 13

    def test_get_battery_level_not_supported(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("ERR")
        result = scanner.get_battery_level()
        assert result is None

    def test_get_signal_strength_not_supported(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("ERR")
        result = scanner.get_signal_strength()
        assert result is None

    def test_get_signal_strength_empty_response(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PWR,OK")
        result = scanner.get_signal_strength()
        assert result is None

    def test_get_signal_strength_timeout_propagates(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            scanner.get_signal_strength()

    def test_get_battery_level_timeout_propagates(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            scanner.get_battery_level()


# ---------------------------------------------------------------------------
# Scanner.ping / reconnect
# ---------------------------------------------------------------------------


class TestPingReconnect:
    def test_ping_success(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("MDL,UBC125XLT")
        assert scanner.ping()

    def test_ping_failure(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        # No response queued → TransportError
        assert not scanner.ping()

    def test_reconnect_resets_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        scanner._enter_program_mode()
        assert scanner._in_program_mode
        scanner.reconnect()
        assert not scanner._in_program_mode
        assert mock_transport.is_open

    def test_reconnect_when_not_in_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        # Idle reconnect: not in program mode, transport already open.
        assert not scanner._in_program_mode
        assert mock_transport.is_open
        scanner.reconnect()
        assert not scanner._in_program_mode
        assert mock_transport.is_open
        assert scanner._pm_depth == 0

    def test_reconnect_when_transport_already_closed(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        # The common real-world case: recover after a dropped connection.
        mock_transport.close()
        assert not mock_transport.is_open
        scanner.reconnect()
        assert mock_transport.is_open
        assert not scanner._in_program_mode

    def test_reconnect_preserves_program_mode_depth(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        mock_transport.queue_response("PRG,OK")
        with scanner.program_mode():
            assert scanner._pm_depth == 1
            scanner.reconnect()
            # Depth intentionally preserved (not zeroed like close()), so the
            # counter still balances on the eventual context exit.
            assert scanner._pm_depth == 1
            assert not scanner._in_program_mode
        assert scanner._pm_depth == 0

    def test_on_connection_lost_callback(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        callback = MagicMock()
        scanner.on_connection_lost = callback
        mock_transport.queue_error(ConnectionLostError("disconnected"))
        with pytest.raises(ConnectionLostError):
            scanner.get_model()
        callback.assert_called_once()
        assert isinstance(callback.call_args[0][0], ConnectionLostError)

    def test_generic_transport_error_does_not_fire_connection_lost(
        self, mock_transport: MockTransport
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        callback = MagicMock()
        scanner.on_connection_lost = callback
        # No response queued → plain TransportError, not a disconnect.
        with pytest.raises(TransportError):
            scanner.get_model()
        callback.assert_not_called()


# ---------------------------------------------------------------------------
# Scanner.execute_raw / send_raw
# ---------------------------------------------------------------------------


class TestRawAccess:
    def test_execute_raw(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("GLG,1553125,FM,0,0,,,CH1,1,0,,1")
        fields = scanner.execute_raw("GLG")
        assert fields[0] == "1553125"

    def test_send_raw(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        mock_transport.queue_response("GLG,1553125,FM,0,0,,,CH1,1,0,,1")
        resp = scanner.send_raw("GLG\r")
        assert "GLG" in resp

    def test_execute_raw_is_thread_safe(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """Verify lock is acquired during execute_raw."""
        for _ in range(10):
            mock_transport.queue_response("MDL,UBC125XLT")
        results: list[list[str]] = []
        errors: list[Exception] = []

        def call() -> None:
            try:
                r = scanner.execute_raw("MDL")
                results.append(r)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=call) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 0
        assert len(results) == 10


# ---------------------------------------------------------------------------
# Scanner.snapshot / restore
# ---------------------------------------------------------------------------


class TestSnapshotRestore:
    def _queue_snapshot_responses(self, mock: MockTransport) -> None:
        """Queue responses for a full snapshot (no channels)."""
        mock.queue_response("PRG,OK")  # snapshot() enters program mode up front
        mock.queue_response("VOL,8")  # volume
        mock.queue_response("SQL,3")  # squelch
        mock.queue_response("BLT,AF")  # backlight
        mock.queue_response("CNT,8")  # contrast
        mock.queue_response("BSV,14")  # charge time
        mock.queue_response("KBP,0,1")  # keypad
        mock.queue_response("PRI,0")  # priority
        mock.queue_response("WXS,0")  # weather alert
        mock.queue_response("SCO,2,0")  # search settings
        mock.queue_response("CLC,0,0,0,11111,0")  # close call
        mock.queue_response("SCG,0000000000")  # channel group (all enabled)
        mock.queue_response("SSG,0000000000")  # service search group (all enabled)
        mock.queue_response("CSG,0000000000")  # custom search group (all enabled)
        for i in range(1, 11):
            mock.queue_response(f"CSP,{i},00250000,00512000")  # custom search range
        mock.queue_response("EPG,OK")  # snapshot() exits program mode on exit

    def _queue_restore_responses(self, mock: MockTransport) -> None:
        """Queue responses for a full restore (no channels)."""
        mock.queue_response("PRG,OK")  # restore() re-enters program mode up front
        mock.queue_response("VOL,OK")  # set volume
        mock.queue_response("SQL,OK")  # set squelch
        mock.queue_response("BLT,OK")  # set backlight
        mock.queue_response("CNT,OK")  # set contrast
        mock.queue_response("BSV,OK")  # set charge time
        mock.queue_response("KBP,OK")  # set keypad
        mock.queue_response("PRI,OK")  # set priority
        mock.queue_response("WXS,OK")  # set weather alert
        mock.queue_response("SCO,OK")  # set search settings
        mock.queue_response("CLC,OK")  # set close call
        mock.queue_response("SCG,OK")  # set channel group
        mock.queue_response("SSG,OK")  # set service search
        mock.queue_response("CSG,OK")  # set custom search group
        for _ in range(10):
            mock.queue_response("CSP,OK")  # set custom search range
        mock.queue_response("EPG,OK")  # restore() exits program mode on exit

    def test_snapshot_captures_state(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        self._queue_snapshot_responses(mock_transport)
        snap = scanner.snapshot()
        assert snap.volume == 8
        assert snap.squelch == 3
        assert snap.channels is None

    def test_restore_writes_state(self, scanner: Scanner, mock_transport: MockTransport) -> None:
        self._queue_snapshot_responses(mock_transport)
        snap = scanner.snapshot()
        mock_transport.reset()
        self._queue_restore_responses(mock_transport)
        scanner.restore(snap)
        sent = mock_transport.get_sent()
        assert any("VOL" in cmd for cmd in sent)
        assert any("SQL" in cmd for cmd in sent)

    def test_monitoring_session_restores_on_exit(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        self._queue_snapshot_responses(mock_transport)
        self._queue_restore_responses(mock_transport)
        with scanner.monitoring_session():
            pass  # Would reconfigure scanner here
        # Verify restore commands were sent
        sent = mock_transport.get_sent()
        # Should have both get and set commands
        vol_cmds = [c for c in sent if "VOL" in c]
        assert len(vol_cmds) >= 2  # get + set

    def test_snapshot_exits_program_mode_afterward(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        self._queue_snapshot_responses(mock_transport)
        scanner.snapshot()
        assert not scanner._in_program_mode
        sent = mock_transport.get_sent()
        assert sent[0] == "PRG"
        assert sent[-1] == "EPG"

    def test_monitoring_session_exits_program_mode_before_yielding(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        self._queue_snapshot_responses(mock_transport)
        self._queue_restore_responses(mock_transport)
        with scanner.monitoring_session():
            assert not scanner._in_program_mode

    def test_readme_monitoring_session_example_leaves_program_mode(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """The README example: settings written inside program_mode(), then back to scanning."""
        from uniden_scanner.models import CloseCallSettings

        self._queue_snapshot_responses(mock_transport)
        mock_transport.queue_response("PRG,OK")
        mock_transport.queue_response("CLC,OK")
        mock_transport.queue_response("EPG,OK")
        mock_transport.queue_response("SQL,OK")
        self._queue_restore_responses(mock_transport)
        with scanner.monitoring_session():
            with scanner.program_mode():
                scanner.set_close_call(CloseCallSettings())
            scanner.set_squelch(2)
            assert not scanner.in_program_mode

    def test_body_exception_preserved_when_restore_also_fails(
        self,
        scanner: Scanner,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The body's original exception must win over a restore failure during unwind."""
        self._queue_snapshot_responses(mock_transport)
        mock_transport.queue_error(ConnectionLostError("disconnected"))
        mock_transport.queue_error(ConnectionLostError("restore also failed"))

        with (
            caplog.at_level(logging.WARNING, logger="uniden_scanner.scanner"),
            pytest.raises(ConnectionLostError, match="disconnected") as exc_info,
            scanner.monitoring_session(),
        ):
            scanner.get_model()

        warning_records = [rec for rec in caplog.records if "State restore failed" in rec.message]
        assert len(warning_records) == 1
        assert warning_records[0].exc_info is not None
        assert "restore also failed" in caplog.text  # traceback rendered via exc_info

        notes = exc_info.value.__notes__
        assert any("restore() also failed" in note for note in notes)

    def test_clean_exit_restore_failure_propagates(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """With no body exception, a restore failure is a normal (unhandled) error."""
        self._queue_snapshot_responses(mock_transport)
        mock_transport.queue_error(ConnectionLostError("restore failed"))

        with (
            pytest.raises(ConnectionLostError, match="restore failed"),
            scanner.monitoring_session(),
        ):
            pass

    def test_body_exception_propagates_when_restore_succeeds(
        self, scanner: Scanner, mock_transport: MockTransport
    ) -> None:
        """Regression: the original error path still works when restore succeeds."""
        self._queue_snapshot_responses(mock_transport)
        mock_transport.queue_error(ConnectionLostError("disconnected"))
        self._queue_restore_responses(mock_transport)

        with (
            pytest.raises(ConnectionLostError, match="disconnected"),
            scanner.monitoring_session(),
        ):
            scanner.get_model()


# ---------------------------------------------------------------------------
# TransmissionEvent
# ---------------------------------------------------------------------------


class TestTransmissionEvent:
    def test_is_active(self) -> None:
        tx = TransmissionEvent(started_at=datetime.now(tz=UTC))
        assert tx.is_active
        tx.ended_at = datetime.now(tz=UTC)
        assert not tx.is_active

    def test_default_values(self) -> None:
        tx = TransmissionEvent(started_at=datetime.now(tz=UTC))
        assert tx.frequency.is_empty
        assert tx.duration_seconds == 0.0
        assert tx.peak_signal_strength is None


# ---------------------------------------------------------------------------
# ScannerMonitor
# ---------------------------------------------------------------------------


def _make_glg_response(
    freq: str = "",
    mod: str = "",
    sql: str = "0",
    name: str = "",
    chan: str = "",
    ctcss: str = "0",
) -> str:
    return f"GLG,{freq},{mod},0,{ctcss},,,{name},{sql},0,,{chan}"


class TestScannerMonitor:
    def test_start_and_stop(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # Queue enough responses for several poll cycles
        for _ in range(50):
            mock_transport.queue_response(_make_glg_response())
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        assert monitor.is_running
        time.sleep(0.1)
        monitor.stop()
        assert not monitor.is_running

    def test_context_manager(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(50):
            mock_transport.queue_response(_make_glg_response())
        with ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01)) as mon:
            assert mon.is_running
            time.sleep(0.05)
        assert not mon.is_running

    def test_detects_transmission_start(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        events: list[TransmissionEvent] = []

        # Scanning → receiving
        mock_transport.queue_response(_make_glg_response())  # scanning
        mock_transport.queue_response(
            _make_glg_response(
                freq="1553125", mod="FM", sql="1", name="Police", chan="42", ctcss="79"
            )
        )
        for _ in range(20):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="Police", chan="42")
            )

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_start = lambda e: events.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(events) >= 1, timeout=2.0)
        finally:
            monitor.stop()

        assert len(events) >= 1
        tx = events[0]
        assert tx.frequency.raw == 1553125
        assert tx.channel_name == "Police"
        assert tx.channel_number == 42
        assert tx.modulation == Modulation.FM
        assert tx.ctcss_dcs == 79

    def test_on_transmission_start_receives_independent_snapshot(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """on_transmission_start must not hand out the live, still-mutating object."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        started: list[TransmissionEvent] = []

        # scanning → receiving → scanning, long enough for finalize to run
        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(20):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())  # back to scanning

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_start = lambda e: started.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(started) >= 1, timeout=2.0)
            # let the monitor continue polling until it finalizes (mutates)
            # the live _current_tx that produced this start event
            assert wait_until(lambda: monitor.current_transmission is None, timeout=2.0)
        finally:
            monitor.stop()

        start_event = started[0]
        assert start_event.ended_at is None
        assert start_event.duration_seconds == 0.0
        assert start_event.is_active

    def test_detects_transmission_end(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        ended: list[TransmissionEvent] = []

        # scanning → receiving → scanning
        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        for _ in range(5):
            mock_transport.queue_response(_make_glg_response())  # scanning again

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(ended) >= 1, timeout=2.0)
        finally:
            monitor.stop()

        assert len(ended) >= 1
        tx = ended[0]
        assert not tx.is_active
        assert tx.ended_at is not None
        assert tx.duration_seconds > 0

    def test_status_change_callback(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        statuses: list[ScannerStatus] = []

        mock_transport.queue_response(_make_glg_response())
        mock_transport.queue_response(
            _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        )
        for _ in range(10):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_status_change = lambda s: statuses.append(s)
        monitor.start()
        try:
            assert wait_until(lambda: len(statuses) >= 2, timeout=2.0)
        finally:
            monitor.stop()

        assert len(statuses) >= 2  # at least scanning + receiving

    def test_status_change_ignores_rssi_jitter(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """RSSI jitter across receiving polls must NOT fire on_status_change.

        signal_strength is a raw ADC reading that changes almost every poll; it
        is excluded from change detection so the callback keeps its
        "meaningful transition" semantics.
        """
        mock_transport.open()
        scanner = Scanner(mock_transport)
        statuses: list[ScannerStatus] = []

        recv = _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        # scanning (first poll) → receiving, then several MORE receiving polls
        # with a different RSSI each cycle but identical GLG state (no real
        # transition). Queue drains → TransportError → monitor stops cleanly,
        # giving a deterministic event count independent of poll timing.
        mock_transport.queue_response(_make_glg_response())  # scanning
        for rssi in (500, 512, 498, 505):
            mock_transport.queue_response(recv)
            mock_transport.queue_response(f"PWR,{rssi},1553125")

        monitor = ScannerMonitor(
            scanner, MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        )
        monitor.on_status_change = lambda s: statuses.append(s)
        monitor.start()
        try:
            assert wait_until(lambda: not monitor.is_running, timeout=2.0)
        finally:
            monitor.stop()

        # Exactly 2: the initial scanning state, then the single
        # scanning→receiving transition — NOT one event per jittering poll.
        assert len(statuses) == 2

    def test_status_change_still_fires_on_real_transition_with_rssi(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """Genuine squelch transitions must still fire even with RSSI enabled."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        statuses: list[ScannerStatus] = []

        recv = _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(3):  # receiving
            mock_transport.queue_response(recv)
            mock_transport.queue_response("PWR,512,1553125")
        for _ in range(3):  # back to scanning
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(
            scanner, MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        )
        monitor.on_status_change = lambda s: statuses.append(s)
        monitor.start()
        try:
            assert wait_until(lambda: not monitor.is_running, timeout=2.0)
        finally:
            monitor.stop()

        # scanning → receiving → scanning: real transitions still fire (the fix
        # excludes RSSI from the comparison, it does not over-suppress).
        assert len(statuses) >= 2

    def test_status_change_callback_receives_populated_rssi(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """The comparison excludes signal_strength, but delivery still includes it."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        statuses: list[ScannerStatus] = []

        recv = _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        mock_transport.queue_response(_make_glg_response())  # scanning
        mock_transport.queue_response(recv)  # receiving transition
        mock_transport.queue_response("PWR,777,1553125")
        for _ in range(3):
            mock_transport.queue_response(recv)
            mock_transport.queue_response("PWR,512,1553125")

        monitor = ScannerMonitor(
            scanner, MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        )
        monitor.on_status_change = lambda s: statuses.append(s)
        monitor.start()
        try:
            assert wait_until(lambda: not monitor.is_running, timeout=2.0)
        finally:
            monitor.stop()

        receiving = [s for s in statuses if s.is_receiving]
        assert receiving  # a receiving transition was delivered
        assert receiving[0].signal_strength == 777

    def test_debounce_prevents_false_end(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """Squelch flutter during the debounce window must not end the
        transmission, and it must only finalize once the debounce window
        genuinely elapses — not immediately on squelch close."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        started: list[TransmissionEvent] = []
        ended: list[TransmissionEvent] = []

        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(5):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        # Brief squelch close — well inside the debounce window (2 * 10ms = 20ms < 50ms)
        for _ in range(2):
            mock_transport.queue_response(_make_glg_response())
        # Squelch reopens on the same frequency — must be a continuation, not a new tx
        for _ in range(5):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        # Squelch closes for good, long enough to clear the debounce window
        for _ in range(30):
            mock_transport.queue_response(_make_glg_response())

        config = MonitorConfig(poll_interval=0.01, squelch_debounce=0.05)
        monitor = ScannerMonitor(scanner, config)
        monitor.on_transmission_start = lambda e: started.append(e)
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(ended) >= 1, timeout=2.0)
        finally:
            monitor.stop()

        # The blip must not have produced a spurious end+restart pair.
        assert len(started) == 1
        assert len(ended) == 1
        # Duration spans the receiving period, the debounced blip, and the
        # debounce window itself — proof the end wasn't fired immediately.
        assert ended[0].duration_seconds >= config.squelch_debounce

    def test_transport_error_stops_monitor(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # Queue only 2 responses, then it will fail
        mock_transport.queue_response(_make_glg_response())
        mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        # Monitor should stop due to transport error once responses are exhausted
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

    def test_transient_timeouts_then_success_keeps_running(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # Two transient (non-empty-slot) timeouts, below the 3-consecutive
        # escalation threshold, followed by plenty of good polls.
        mock_transport.queue_raw(b"")
        mock_transport.queue_raw(b"")
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        try:
            assert wait_until(lambda: len(mock_transport.get_sent()) >= 5, timeout=2.0)
            assert monitor.is_running
        finally:
            monitor.stop()

    def test_three_consecutive_timeouts_breaks_monitor(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(3):
            mock_transport.queue_raw(b"")
        # Extra responses queued so a bug that doesn't break would keep polling.
        for _ in range(5):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

    def test_connection_lost_from_glg_breaks_monitor_immediately(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_error(ConnectionLostError("unplugged"))

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

    def test_connection_lost_from_pwr_breaks_monitor_immediately(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # Receiving status so the PWR poll is issued, then it disconnects.
        mock_transport.queue_response(
            _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        )
        mock_transport.queue_error(ConnectionLostError("unplugged"))

        monitor = ScannerMonitor(
            scanner, MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        )
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

    def test_pwr_timeouts_count_toward_consecutive_timeout_disconnect(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """A PWR timeout must reach the monitor's disconnect heuristic, not be
        swallowed to None by get_signal_strength() (E4 unblinding fix)."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
            mock_transport.queue_raw(b"")  # PWR times out
        # Extra good cycles queued so a bug that fails to disconnect would keep polling.
        for _ in range(5):
            mock_transport.queue_response(_make_glg_response())
            mock_transport.queue_response("PWR,512,1553125")

        monitor = ScannerMonitor(
            scanner, MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        )
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

    def test_is_receiving_property(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        assert not monitor.is_receiving  # before start

    def test_status_property(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        assert monitor.status is None  # before start

    def test_current_transmission_property(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        assert monitor.current_transmission is None

    def test_current_transmission_returns_independent_snapshot(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """current_transmission must not hand out the live, still-mutating object."""
        mock_transport.open()
        scanner = Scanner(mock_transport)

        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(20):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())  # back to scanning

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        try:
            assert wait_until(lambda: monitor.current_transmission is not None, timeout=2.0)
            snapshot_a = monitor.current_transmission
            snapshot_b = monitor.current_transmission
            assert snapshot_a is not None
            assert snapshot_b is not None
            assert snapshot_a is not snapshot_b  # distinct objects
            assert snapshot_a == snapshot_b  # equal fields at this instant

            assert wait_until(lambda: monitor.current_transmission is None, timeout=2.0)
        finally:
            monitor.stop()

        # The earlier snapshot must remain untouched by the monitor's later
        # finalize-in-place mutation of the real TransmissionEvent.
        assert snapshot_a.ended_at is None
        assert snapshot_a.duration_seconds == 0.0
        assert snapshot_a.is_active

    def test_multiple_transmissions(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """Detects separate transmissions on different frequencies."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        started: list[TransmissionEvent] = []
        ended: list[TransmissionEvent] = []

        # TX1 on freq A
        mock_transport.queue_response(_make_glg_response())
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        # Gap
        for _ in range(3):
            mock_transport.queue_response(_make_glg_response())
        # TX2 on freq B
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="4620000", mod="NFM", sql="1", name="CH2", chan="2")
            )
        for _ in range(10):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_start = lambda e: started.append(e)
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(started) >= 2 and len(ended) >= 2, timeout=2.0)
        finally:
            monitor.stop()

        assert len(started) >= 2
        assert len(ended) >= 2
        freqs = [e.frequency.raw for e in started]
        assert 1553125 in freqs
        assert 4620000 in freqs

    def test_frequency_hop_while_receiving_produces_two_events(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """Squelch reopening on a different frequency (no gap) is a new
        transmission, not a continuation of the old one."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        events: list[tuple[str, TransmissionEvent]] = []

        mock_transport.queue_response(_make_glg_response())  # scanning
        # TX on freq A, still receiving when it hops straight to freq B
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="4620000", mod="NFM", sql="1", name="CH2", chan="2")
            )
        for _ in range(10):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_start = lambda e: events.append(("start", e))
        monitor.on_transmission_end = lambda e: events.append(("end", e))
        monitor.start()
        try:
            assert wait_until(lambda: len(events) >= 4, timeout=2.0)
        finally:
            monitor.stop()

        starts = [e for kind, e in events if kind == "start"]
        ends = [e for kind, e in events if kind == "end"]
        assert len(starts) == 2
        assert len(ends) == 2
        assert starts[0].frequency.raw == 1553125
        assert starts[0].channel_number == 1
        assert starts[1].frequency.raw == 4620000
        assert starts[1].channel_number == 2
        # The old (freq A) transmission must be finalized before the new one starts.
        assert ends[0].frequency.raw == 1553125
        end_a_index = events.index(("end", ends[0]))
        start_b_index = events.index(("start", starts[1]))
        assert end_a_index < start_b_index

    def test_frequency_hop_with_signal_strength_samples_new_frequency(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """A hop mid-reception must sample RSSI on the hop-start path too, not
        just the initial-transmission-start and same-frequency-continuation paths."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        ended: list[TransmissionEvent] = []

        mock_transport.queue_response(_make_glg_response())  # scanning
        mock_transport.queue_response(
            _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        )
        mock_transport.queue_response("PWR,200,1553125")
        mock_transport.queue_response(
            _make_glg_response(freq="4620000", mod="NFM", sql="1", name="CH2", chan="2")
        )
        mock_transport.queue_response("PWR,400,4620000")
        for _ in range(10):
            mock_transport.queue_response(_make_glg_response())

        config = MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        monitor = ScannerMonitor(scanner, config)
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(ended) >= 2, timeout=2.0)
        finally:
            monitor.stop()

        assert len(ended) == 2
        assert ended[0].frequency.raw == 1553125
        assert ended[0].peak_signal_strength == 200
        assert ended[1].frequency.raw == 4620000
        assert ended[1].peak_signal_strength == 400

    def test_same_frequency_continuation_produces_one_event(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """Regression: reception on the same frequency/channel throughout
        must still be treated as a single continuous transmission."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        started: list[TransmissionEvent] = []
        ended: list[TransmissionEvent] = []

        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(15):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        for _ in range(5):
            mock_transport.queue_response(_make_glg_response())  # scanning again

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_start = lambda e: started.append(e)
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(ended) >= 1, timeout=2.0)
        finally:
            monitor.stop()

        assert len(started) == 1
        assert len(ended) == 1
        assert started[0].frequency.raw == 1553125

    def test_signal_strength_tracking(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        ended: list[TransmissionEvent] = []

        # Interleave GLG and PWR responses
        mock_transport.queue_response(_make_glg_response())
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
            mock_transport.queue_response("PWR,400,1553125")
        for _ in range(5):
            mock_transport.queue_response(_make_glg_response())

        config = MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        monitor = ScannerMonitor(scanner, config)
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(ended) >= 1, timeout=2.0)
        finally:
            monitor.stop()

        assert ended and ended[0].peak_signal_strength == 400
        # All three samples were 400, so the running mean must equal 400 exactly.
        assert ended[0].mean_signal_strength == 400

    def test_pwr_unsupported_proceeds_with_none_rssi(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """PWR unsupported (older hardware): get_signal_strength() returns None
        while include_signal_strength=True — the poll loop must proceed cleanly
        with rssi=None and still produce the transmission event."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        ended: list[TransmissionEvent] = []

        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
            mock_transport.queue_response("ERR")  # PWR unsupported -> None
        for _ in range(5):
            mock_transport.queue_response(_make_glg_response())  # scanning again

        config = MonitorConfig(poll_interval=0.01, include_signal_strength=True)
        monitor = ScannerMonitor(scanner, config)
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.start()
        try:
            assert wait_until(lambda: len(ended) >= 1, timeout=2.0)
        finally:
            monitor.stop()

        assert ended
        assert ended[0].frequency.raw == 1553125
        assert ended[0].peak_signal_strength is None
        assert ended[0].mean_signal_strength is None

    def test_monitor_rssi_memory_bounded_during_long_transmission(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """A transmission that never closes squelch must keep RSSI state O(1):
        only the three running scalars, never an unbounded per-sample list."""
        mock_transport.open()
        scanner = Scanner(mock_transport)

        # Many receive polls at the same freq/channel, squelch never closes.
        mock_transport.queue_response(_make_glg_response())
        for i in range(500):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
            mock_transport.queue_response(f"PWR,{100 + i},1553125")

        config = MonitorConfig(poll_interval=0.001, include_signal_strength=True)
        monitor = ScannerMonitor(scanner, config)
        monitor.start()
        try:
            assert wait_until(lambda: monitor._rssi_count >= 50, timeout=2.0)
            # No unbounded list state survives the refactor.
            assert not hasattr(monitor, "_rssi_samples")
            # Only the three O(1) aggregates track RSSI, and they stay scalar.
            assert isinstance(monitor._rssi_peak, int)
            assert isinstance(monitor._rssi_sum, int)
            assert isinstance(monitor._rssi_count, int)
        finally:
            monitor.stop()


# ---------------------------------------------------------------------------
# Monitor thread robustness: join/zombie handling, fresh-Event start(),
# callback isolation
# ---------------------------------------------------------------------------


class TestMonitorRobustness:
    def test_stop_timeout_leaves_thread_referenced_but_start_replaces_it(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """C4: start() must replace a thread whose stop_event is set, even
        while that thread is still technically alive (blocked winding down),
        instead of silently no-op'ing against it forever."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.read_gate = threading.Event()
        gate = mock_transport.read_gate
        mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        assert wait_until(lambda: mock_transport.read_started.is_set(), timeout=2.0)

        stuck_thread = monitor._thread
        assert stuck_thread is not None
        # Fake the join hitting its 5s timeout without a real 5s sleep: the
        # underlying thread is still genuinely blocked on the gated read.
        monkeypatch.setattr(stuck_thread, "join", lambda timeout=None: None)

        monitor.stop()
        assert stuck_thread.is_alive()
        assert monitor._thread is stuck_thread  # not nulled while still alive

        # Clear the transport-level gate for future reads (the new generation);
        # the stuck thread already captured its own reference to `gate` inside
        # read_until and keeps waiting on that specific Event, unaffected.
        mock_transport.read_gate = None
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        started = monitor.start()
        assert started is True
        assert monitor._thread is not stuck_thread
        new_thread = monitor._thread
        assert new_thread is not None
        assert stuck_thread.is_alive()  # still stuck — replaced, not waited-on

        # Release the old stuck thread so it can finish its in-flight read
        # (and the Scanner-level command lock it holds while inside that
        # call) — only then can the new generation actually acquire the
        # transport and start polling; the two generations are never meant
        # to issue commands concurrently, only the bookkeeping-level
        # replacement above is immediate.
        gate.set()
        assert wait_until(lambda: not stuck_thread.is_alive(), timeout=2.0)

        sent_before = len(mock_transport.get_sent())
        assert wait_until(lambda: len(mock_transport.get_sent()) > sent_before + 3, timeout=2.0)
        assert monitor._thread is new_thread
        monitor.stop()

    def test_superseded_thread_does_not_inject_stale_poll_into_new_generation(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A zombie generation's belated poll must not mutate the live
        generation's state: no phantom on_transmission_end, and no second
        on_transmission_start splitting one continuous transmission in two."""
        mock_transport.open()
        scanner = Scanner(mock_transport)

        # Gen 1 gets one squelch-closed frame; gen 2 then sees an unbroken run
        # of receiving frames on a single frequency.
        mock_transport.queue_response(_make_glg_response())
        for _ in range(400):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )

        real_get_status = scanner.get_status
        first_poll_returned = threading.Event()
        release_zombie = threading.Event()
        call_lock = threading.Lock()
        calls = [0]

        def gated_get_status() -> ScannerStatus:
            # Park the FIRST poll *after* the real call returned, so the
            # scanner lock is already released and gen 2 can poll freely while
            # gen 1 sits holding a now-stale status.
            status = real_get_status()
            with call_lock:
                n = calls[0]
                calls[0] += 1
            if n == 0:
                first_poll_returned.set()
                assert release_zombie.wait(timeout=5.0)
            return status

        monkeypatch.setattr(scanner, "get_status", gated_get_status)

        started: list[TransmissionEvent] = []
        ended: list[TransmissionEvent] = []
        stopped: list[Exception | None] = []
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_start = lambda evt: started.append(evt)
        monitor.on_transmission_end = lambda evt: ended.append(evt)
        monitor.on_monitor_stopped = lambda reason: stopped.append(reason)

        monitor.start()
        assert wait_until(lambda: first_poll_returned.is_set(), timeout=2.0)
        zombie = monitor._thread
        assert zombie is not None

        # Simulate stop()'s 5s join expiring without really waiting 5s.
        monkeypatch.setattr(zombie, "join", lambda timeout=None: None)
        monitor.stop()
        assert zombie.is_alive()

        assert monitor.start() is True
        live = monitor._thread
        assert live is not None
        assert live is not zombie
        assert wait_until(lambda: len(started) == 1, timeout=2.0)

        # The zombie's stale squelch-closed poll now lands in the middle of the
        # live generation's ongoing transmission.
        release_zombie.set()
        assert wait_until(lambda: not zombie.is_alive(), timeout=2.0)
        sent_before = len(mock_transport.get_sent())
        assert wait_until(lambda: len(mock_transport.get_sent()) > sent_before + 3, timeout=2.0)

        assert ended == [], "zombie generation finalized the live generation's transmission"
        assert len(started) == 1, "continuous transmission was split by a stale poll"
        current = monitor.current_transmission
        assert current is not None
        assert current.started_at == started[0].started_at
        assert monitor._thread is live
        # The zombie still reports its own shutdown — deliberate, mirrors
        # test_start_during_winding_down_window_replaces_thread.
        assert stopped == [None]

        monitor.stop()

    def test_stop_from_within_callback_on_monitor_thread_does_not_raise(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_response(_make_glg_response())  # scanning
        for _ in range(3):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
            )
        mock_transport.queue_response(_make_glg_response())  # squelch closes -> tx ends
        for _ in range(10):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        errors: list[BaseException] = []

        def on_end(evt: TransmissionEvent) -> None:
            try:
                monitor.stop()
            except BaseException as e:  # pragma: no cover - would fail the test below
                errors.append(e)

        monitor.on_transmission_end = on_end
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)
        assert errors == []

    def test_callback_exception_does_not_kill_monitor(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_response(_make_glg_response())
        mock_transport.queue_response(
            _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        )
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        calls = {"n": 0}

        def bad_cb(status: ScannerStatus) -> None:
            calls["n"] += 1
            raise RuntimeError("boom")

        monitor.on_status_change = bad_cb
        monitor.start()
        assert wait_until(lambda: calls["n"] >= 2, timeout=2.0)
        assert monitor.is_running
        monitor.stop()


# ---------------------------------------------------------------------------
# C4: start() return value, dying-thread replacement, and state-reset on
# restart (the latter absorbs the dropped "M3" state-reset fix)
# ---------------------------------------------------------------------------


class TestStartReplacesDyingThreadAndResetsState:
    def test_start_on_fresh_monitor_returns_true_and_starts_a_thread(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        try:
            started = monitor.start()
            assert started is True
            assert wait_until(lambda: monitor.is_running, timeout=2.0)
        finally:
            monitor.stop()

    def test_start_resets_stale_state_fields(self, mock_transport: MockTransport) -> None:
        """A fresh start() must not let state from a prior/abandoned
        generation leak into the new one — this absorbs the dropped "M3"
        fix (five state fields reset unconditionally on every start())."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor._last_status = ScannerStatus.from_glg_fields(
            ["1553125", "FM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        )
        monitor._current_tx = TransmissionEvent(started_at=datetime.now(tz=UTC))
        monitor._debounce_since = time.monotonic()
        monitor._debounce_closed_at = datetime.now(tz=UTC)
        monitor._rssi_peak = 30
        monitor._rssi_sum = 60
        monitor._rssi_count = 3

        try:
            assert monitor.start() is True
            assert monitor._last_status is None
            assert monitor._current_tx is None
            assert monitor._debounce_since is None
            assert monitor._debounce_closed_at is None
            assert monitor._rssi_peak is None
            assert monitor._rssi_sum == 0
            assert monitor._rssi_count == 0
        finally:
            monitor.stop()

    def test_start_during_winding_down_window_replaces_thread(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """The core C4 fix: after a connection-loss exit, _run self-marks its
        stop_event (Part A) before it can reach a lengthy on_transmission_end
        callback. A concurrent start() called during that callback — while
        the dying thread is still alive and self._thread still references it
        — must replace it rather than no-op, and the dying thread's own
        cleanup and on_monitor_stopped must still fire without clobbering the
        new generation's reference."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # First poll reports an active transmission (so there's a tx to
        # finalize); the second read raises, forcing _run to break via the
        # TransportError path with the transmission still open.
        mock_transport.queue_response(
            _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        )
        mock_transport.queue_error(TransportError("connection lost"))
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        entered_callback = threading.Event()
        release_callback = threading.Event()
        ended: list[TransmissionEvent] = []
        stopped_reasons: list[Exception | None] = []

        def gated_on_end(evt: TransmissionEvent) -> None:
            ended.append(evt)
            entered_callback.set()
            assert release_callback.wait(timeout=5.0)

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_end = gated_on_end
        monitor.on_monitor_stopped = lambda reason: stopped_reasons.append(reason)
        monitor.start()
        assert wait_until(lambda: entered_callback.is_set(), timeout=2.0)

        old_thread = monitor._thread
        assert old_thread is not None
        # Dying thread has self-marked (Part A) but is still parked in the
        # gated callback — it hasn't reached the "null self._thread" cleanup.
        assert old_thread.is_alive()
        assert monitor._stop_event.is_set()

        started = monitor.start()
        assert started is True
        new_thread = monitor._thread
        assert new_thread is not None
        assert new_thread is not old_thread
        assert wait_until(lambda: monitor.is_running, timeout=2.0)

        # The new generation is genuinely polling, not just alive.
        sent_before = len(mock_transport.get_sent())
        assert wait_until(lambda: len(mock_transport.get_sent()) > sent_before, timeout=2.0)

        # Release the dying thread; its cleanup must not clobber the new ref,
        # and its own on_monitor_stopped must still fire for itself.
        release_callback.set()
        assert wait_until(lambda: not old_thread.is_alive(), timeout=2.0)
        assert wait_until(lambda: len(stopped_reasons) == 1, timeout=2.0)
        assert isinstance(stopped_reasons[0], TransportError)
        assert monitor._thread is new_thread
        assert ended and ended[0].frequency.raw == 1553125

        monitor.stop()


# ---------------------------------------------------------------------------
# stop()/start() atomicity: event-set and thread-capture under one lock hold
# ---------------------------------------------------------------------------


class _StopEventInterposer:
    """Wraps a real Event; `set()` runs a hook on its first call before delegating.

    Lets a test observe/act at the exact instant `stop()` sets the event,
    without the monitor thread itself needing to know anything changed.
    """

    def __init__(self, event: threading.Event, on_first_set: Callable[[], None]) -> None:
        self._event = event
        self._on_first_set = on_first_set
        self._fired = False

    def set(self) -> None:
        if not self._fired:
            self._fired = True
            self._on_first_set()
        self._event.set()

    def is_set(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    def clear(self) -> None:
        self._event.clear()


class _PostSetInterposer:
    """Like _StopEventInterposer but delegates ``set()`` FIRST, then runs the hook.

    This models _run's self-mark completing before the race window opens: the
    real event is already set when the hook fires, so a racing start() checking
    ``is_set()`` sees it set — the exact condition that reproduces the C1 bug
    when the self-mark happened outside the lock.
    """

    def __init__(self, event: threading.Event, on_first_set: Callable[[], None]) -> None:
        self._event = event
        self._on_first_set = on_first_set
        self._fired = False

    def set(self) -> None:
        self._event.set()
        if not self._fired:
            self._fired = True
            self._on_first_set()

    def is_set(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    def clear(self) -> None:
        self._event.clear()


class TestStopStartRace:
    def test_racing_start_blocks_until_stop_finishes_its_critical_section(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A start() racing in while stop() is mid-flight must not observe a
        torn state: it has to wait for stop()'s event-set + thread-capture to
        finish (both under one lock hold) before it can run at all."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(200):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        assert wait_until(lambda: monitor.is_running, timeout=2.0)
        original_thread = monitor._thread
        assert original_thread is not None

        racer_started = threading.Event()
        racer_returned = threading.Event()
        racer_threads: list[threading.Thread] = []

        def racer() -> None:
            racer_started.set()
            monitor.start()  # should block on self._lock until stop() releases it
            racer_returned.set()

        def on_first_set() -> None:
            t = threading.Thread(target=racer)
            racer_threads.append(t)
            t.start()
            assert racer_started.wait(timeout=1.0)
            # Bounded grace period, not a wait for start() to complete: start()
            # blocks on the same lock stop() is holding here, so waiting for
            # completion would deadlock the test.
            time.sleep(0.2)
            assert not racer_returned.is_set(), (
                "racing start() must not proceed until stop()'s critical "
                "section (event-set + thread-capture) has released the lock"
            )
            t.join(timeout=5.0)

        monitor._stop_event = _StopEventInterposer(monitor._stop_event, on_first_set)  # type: ignore[assignment]

        with caplog.at_level(logging.WARNING, logger="uniden_scanner.monitor"):
            monitor.stop()

        assert not any("did not stop" in rec.message for rec in caplog.records)
        assert monitor.is_running == (monitor._thread is not None and monitor._thread.is_alive())
        # The racer's start() may not have run yet; let it finish before the final stop().
        for t in racer_threads:
            t.join(timeout=5.0)
        monitor.stop()

    def test_start_stop_stress_never_logs_did_not_stop(
        self,
        mock_transport: MockTransport,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Stress-test fallback: hammer start()/stop() from two threads and
        assert the 5s-stall warning never fires. Complements the deterministic
        interleave test above with a probabilistic guard across many races."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(4000):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.001))
        iterations = 50

        def starter() -> None:
            for _ in range(iterations):
                monitor.start()
                time.sleep(0.001)

        def stopper() -> None:
            for _ in range(iterations):
                monitor.stop()
                time.sleep(0.001)

        with caplog.at_level(logging.WARNING, logger="uniden_scanner.monitor"):
            t1 = threading.Thread(target=starter)
            t2 = threading.Thread(target=stopper)
            t1.start()
            t2.start()
            t1.join(timeout=30.0)
            t2.join(timeout=30.0)
            monitor.stop()

        assert not t1.is_alive()
        assert not t2.is_alive()
        assert not any("did not stop" in rec.message for rec in caplog.records)

    def test_run_natural_death_finalize_is_atomic_with_racing_start(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When _run dies naturally mid-transmission, its self-mark and finalize
        must be atomic against a racing start(): the start() must not be able to
        null _current_tx between the two, which would silently drop the active
        transmission's on_transmission_end callback."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_response(
            _make_glg_response(freq="1553125", mod="FM", sql="1", name="CH1", chan="1")
        )
        mock_transport.queue_error(TransportError("connection lost"))
        for _ in range(50):
            mock_transport.queue_response(_make_glg_response())

        ended: list[TransmissionEvent] = []
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_end = lambda evt: ended.append(evt)

        racer_started = threading.Event()
        racer_done = threading.Event()

        def racer() -> None:
            racer_started.set()
            monitor.start()
            racer_done.set()

        def on_internal_set() -> None:
            threading.Thread(target=racer, name="racer", daemon=True).start()
            assert racer_started.wait(timeout=1.0)
            # Bounded grace, NOT a join — post-fix racer.start() blocks on the
            # lock _run holds here, so joining would deadlock. Pre-fix the lock
            # is free, so the racer completes and racer_done sets within 0.5s.
            racer_done.wait(timeout=0.5)

        original_run = monitor._run
        wrapped = {"done": False}

        def run_with_interposer(stop_event: threading.Event) -> None:
            if not wrapped["done"]:
                wrapped["done"] = True
                stop_event = _PostSetInterposer(stop_event, on_internal_set)  # type: ignore[assignment]
            original_run(stop_event)

        monkeypatch.setattr(monitor, "_run", run_with_interposer)

        monitor.start()
        assert wait_until(lambda: monitor.is_running, timeout=2.0)
        assert wait_until(lambda: len(ended) == 1, timeout=2.0)
        assert ended[0].frequency.raw == 1553125
        monitor.stop()


# ---------------------------------------------------------------------------
# on_monitor_stopped lifecycle callback
# ---------------------------------------------------------------------------


class TestOnMonitorStopped:
    def test_connection_lost_fires_with_exception(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_error(ConnectionLostError("unplugged"))

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        callback = MagicMock()
        monitor.on_monitor_stopped = callback
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

        monitor.stop()  # joins the self-terminated thread, so the callback has run
        callback.assert_called_once()
        reason = callback.call_args[0][0]
        assert isinstance(reason, ConnectionLostError)

    def test_stop_waits_for_self_terminated_thread_callback(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_error(ConnectionLostError("unplugged"))

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        done = threading.Event()

        def slow_callback(_exc: Exception | None) -> None:
            time.sleep(0.3)
            done.set()

        monitor.on_monitor_stopped = slow_callback
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)
        monitor.stop()

        assert done.is_set()
        assert monitor._last_thread is not None
        assert not monitor._last_thread.is_alive()

    def test_stop_on_never_started_monitor_is_noop(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        monitor = ScannerMonitor(Scanner(mock_transport))
        monitor.stop()
        assert monitor._last_thread is None

    def test_three_consecutive_timeouts_fires_with_connection_lost(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # Each timeout sets _needs_drain, which pops one extra queued item on
        # the next call's reset_input_buffer() before the real read — queue 5
        # so 3 genuine consecutive timeouts land (drain, timeout, drain, timeout...).
        for _ in range(5):
            mock_transport.queue_raw(b"")

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        callback = MagicMock()
        monitor.on_monitor_stopped = callback
        monitor.start()
        assert wait_until(lambda: not monitor.is_running, timeout=2.0)

        monitor.stop()  # joins the self-terminated thread, so the callback has run
        callback.assert_called_once()
        reason = callback.call_args[0][0]
        assert isinstance(reason, ConnectionLostError)

    def test_clean_stop_fires_with_none(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(50):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        callback = MagicMock()
        monitor.on_monitor_stopped = callback
        monitor.start()
        assert wait_until(lambda: monitor.is_running, timeout=2.0)
        monitor.stop()

        callback.assert_called_once()
        reason = callback.call_args[0][0]
        assert reason is None

    def test_stop_mid_transmission_finalizes_and_reports_clean_stop(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(300):
            mock_transport.queue_response(
                _make_glg_response(freq="1553125", mod="FM", sql="1", name="Police", chan="42")
            )
        ended: list[TransmissionEvent] = []
        stopped_reason: list[Exception | None] = []
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.on_transmission_end = lambda e: ended.append(e)
        monitor.on_monitor_stopped = lambda r: stopped_reason.append(r)
        monitor.start()
        try:
            assert wait_until(lambda: monitor.current_transmission is not None, timeout=2.0)
            monitor.stop()
        finally:
            monitor.stop()
        assert len(ended) == 1
        assert ended[0].ended_at is not None
        assert ended[0].is_active is False
        assert monitor.current_transmission is None
        assert stopped_reason == [None]

    def test_unset_callback_does_not_break_shutdown(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        assert monitor.on_monitor_stopped is None
        monitor.start()
        assert wait_until(lambda: monitor.is_running, timeout=2.0)
        monitor.stop()
        assert not monitor.is_running

    def test_callback_driven_restart_spawns_new_thread(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        """A callback that calls monitor.start() must actually restart polling.

        Regression test: _run used to fire on_monitor_stopped while still
        referencing itself as the live thread, so start()'s is-alive guard
        silently no-op'd the callback-driven restart.
        """
        mock_transport.open()
        scanner = Scanner(mock_transport)
        # First poll breaks immediately; the rest are for the restarted thread.
        mock_transport.queue_error(ConnectionLostError("initial disconnect"))
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        old_ident: list[int] = []
        restarted = threading.Event()
        has_restarted = False

        def on_stopped(reason: Exception | None) -> None:
            nonlocal has_restarted
            old_ident.append(threading.get_ident())
            if not has_restarted:
                has_restarted = True
                monitor.start()
                restarted.set()

        monitor.on_monitor_stopped = on_stopped
        monitor.start()
        try:
            assert restarted.wait(timeout=2.0)
            assert wait_until(lambda: monitor.is_running, timeout=2.0)
            assert monitor._thread is not None
            assert monitor._thread.ident != old_ident[0]
            # Restarted thread is actually polling, not just alive.
            assert wait_until(lambda: len(mock_transport.get_sent()) >= 2, timeout=2.0)
        finally:
            monitor.stop()


# ---------------------------------------------------------------------------
# Consecutive unexpected-error cap (Commit E1)
# ---------------------------------------------------------------------------


class TestConsecutiveErrorCap:
    def test_persistent_command_errors_break_monitor_after_cap(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(15):
            mock_transport.queue_error(CommandError("desynced"))

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        callback = MagicMock()
        monitor.on_monitor_stopped = callback
        with caplog.at_level(logging.ERROR, logger="uniden_scanner.monitor"):
            monitor.start()
            assert wait_until(lambda: not monitor.is_running, timeout=2.0)

        monitor.stop()  # joins the self-terminated thread, so the callback has run
        callback.assert_called_once()
        reason = callback.call_args[0][0]
        assert isinstance(reason, CommandError)

        exception_logs = [
            rec for rec in caplog.records if "Unexpected error in monitor poll cycle" in rec.message
        ]
        # Capped at _MAX_CONSECUTIVE_ERRORS (10), not unbounded despite 15 queued.
        assert len(exception_logs) == 10

    def test_transient_command_error_then_success_keeps_running(
        self, mock_transport: MockTransport, wait_until: Callable[..., bool]
    ) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_error(CommandError("blip"))
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        try:
            assert wait_until(lambda: len(mock_transport.get_sent()) >= 10, timeout=2.0)
            assert monitor.is_running
        finally:
            monitor.stop()


# ---------------------------------------------------------------------------
# Branch coverage: idempotent start(), generic-exception resilience,
# debounce-expiry finalize, and finalize-with-no-active-tx
# ---------------------------------------------------------------------------


class TestMonitorBranchCoverage:
    def test_start_while_already_running_is_idempotent(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        created: list[threading.Thread] = []
        real_thread = threading.Thread

        def counting_thread(*args: Any, **kwargs: Any) -> threading.Thread:
            t = real_thread(*args, **kwargs)
            created.append(t)
            return t

        monkeypatch.setattr("uniden_scanner.monitor.threading.Thread", counting_thread)
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(50):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        monitor.start()
        try:
            assert wait_until(lambda: monitor.is_running, timeout=2.0)
            first_thread = monitor._thread

            result = monitor.start()  # already running — must be a no-op

            assert result is False
            assert monitor._thread is first_thread
            assert len(created) == 1
        finally:
            monitor.stop()

    def test_generic_exception_in_poll_keeps_monitor_running(
        self,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A poll raising an exception outside the Transport* hierarchy
        (e.g. a bug elsewhere) must be logged and skipped, not crash the
        monitor thread."""
        mock_transport.open()
        scanner = Scanner(mock_transport)
        mock_transport.queue_error(ValueError("boom"))
        for _ in range(20):
            mock_transport.queue_response(_make_glg_response())

        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        with caplog.at_level(logging.ERROR, logger="uniden_scanner.monitor"):
            monitor.start()
            try:
                assert wait_until(lambda: len(mock_transport.get_sent()) >= 5, timeout=2.0)
                assert monitor.is_running
            finally:
                monitor.stop()

        assert any(
            "Unexpected error in monitor poll cycle" in rec.message for rec in caplog.records
        )

    def test_debounce_expiry_finalizes_transmission(
        self, scanner: Scanner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Direct branch test for the debounce-expiry finalize path, with
        simulated time so it doesn't depend on real wall-clock delays."""
        config = MonitorConfig(poll_interval=0.01, squelch_debounce=1.0)
        monitor = ScannerMonitor(scanner, config)
        ended: list[TransmissionEvent] = []
        monitor.on_transmission_end = lambda e: ended.append(e)

        receiving = ScannerStatus.from_glg_fields(
            ["1553125", "FM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        )
        scanning = ScannerStatus.from_glg_fields([])

        fake_now = [1000.0]
        monkeypatch.setattr(time, "monotonic", lambda: fake_now[0])

        monitor._process_status(receiving, None)
        assert monitor.current_transmission is not None

        # Squelch closes — still well inside the debounce window.
        fake_now[0] += 0.1
        monitor._process_status(scanning, None)
        assert ended == []
        assert monitor.current_transmission is not None

        # Time advances past the debounce window before the next poll.
        fake_now[0] += 1.0
        monitor._process_status(scanning, None)

        assert len(ended) == 1
        assert monitor.current_transmission is None

    def test_debounce_close_time_used_for_duration_not_expiry_time(
        self, scanner: Scanner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ended_at/duration_seconds must reflect when squelch actually
        closed, not when the debounce window subsequently expired
        (Finding 15 — debounce duration overstatement)."""
        config = MonitorConfig(poll_interval=0.01, squelch_debounce=1.0)
        monitor = ScannerMonitor(scanner, config)
        ended: list[TransmissionEvent] = []
        monitor.on_transmission_end = lambda e: ended.append(e)

        receiving = ScannerStatus.from_glg_fields(
            ["1553125", "FM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        )
        scanning = ScannerStatus.from_glg_fields([])

        fake_monotonic = [1000.0]
        monkeypatch.setattr(time, "monotonic", lambda: fake_monotonic[0])

        start_wall = datetime(2026, 1, 1, tzinfo=UTC)
        close_wall = start_wall + timedelta(seconds=0.3)
        fake_wall = [start_wall]

        class FakeDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fake_wall[0]

        monkeypatch.setattr("uniden_scanner.monitor.datetime", FakeDateTime)

        monitor._process_status(receiving, None)
        assert monitor.current_transmission is not None

        # Squelch closes — this wall-clock moment is the true close time.
        fake_monotonic[0] += 0.3
        fake_wall[0] = close_wall
        monitor._process_status(scanning, None)
        assert ended == []

        # Both clocks advance well past the debounce window before the next
        # poll — expiry is detected much later than the actual close.
        fake_monotonic[0] += 1.0
        fake_wall[0] = close_wall + timedelta(seconds=1.0)
        monitor._process_status(scanning, None)

        assert len(ended) == 1
        tx = ended[0]
        assert tx.ended_at == close_wall
        assert tx.duration_seconds == pytest.approx(0.3, abs=1e-6)

    def test_finalize_transmission_with_no_active_tx_is_noop(self, scanner: Scanner) -> None:
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        tx, cb = monitor._finalize_transmission()
        assert tx is None
        assert cb is None


# ---------------------------------------------------------------------------
# Thread safety
# ---------------------------------------------------------------------------


class TestThreadSafety:
    def test_concurrent_get_status(self, mock_transport: MockTransport) -> None:
        mock_transport.open()
        scanner = Scanner(mock_transport)
        for _ in range(100):
            mock_transport.queue_response("GLG,1553125,FM,0,0,,,CH1,1,0,,1")
        results: list[ScannerStatus] = []
        errors: list[Exception] = []

        def poll() -> None:
            for _ in range(10):
                try:
                    results.append(scanner.get_status())
                except Exception as e:
                    errors.append(e)

        threads = [threading.Thread(target=poll) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 0
        assert len(results) == 100

    def test_process_status_publishes_last_status_and_current_tx_under_one_lock_hold(
        self, scanner: Scanner
    ) -> None:
        """Structural regression test for Finding 5 (C5): _last_status and
        _current_tx must update within a single lock acquisition, not two
        separate ones — otherwise a reader could observe is_receiving True
        with current_transmission still None (or stale) mid-transition."""
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        real_lock = monitor._lock
        acquire_count = 0

        class CountingLock:
            def __enter__(self) -> CountingLock:
                nonlocal acquire_count
                acquire_count += 1
                real_lock.acquire()
                return self

            def __exit__(self, *exc: object) -> None:
                real_lock.release()

        monitor._lock = CountingLock()  # type: ignore[assignment]

        receiving = ScannerStatus.from_glg_fields(
            ["1553125", "FM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        )
        monitor._process_status(receiving, None)

        assert acquire_count == 1
        assert monitor._last_status == receiving
        assert monitor.current_transmission is not None

    def test_reader_never_observes_receiving_without_current_transmission(
        self, scanner: Scanner
    ) -> None:
        """Best-effort timing check for Finding 5 (C5): a reader thread
        polling is_receiving then current_transmission in a tight loop must
        never see a genuinely-receiving status paired with no transmission,
        across the single write that flips both fields.

        Note: this deliberately drives only ONE scanning->receiving
        transition per reader lifetime (rather than alternating rapidly).
        is_receiving and current_transmission are read via two separate
        lock acquisitions, so hammering alternating transitions would let
        the reader's two reads straddle a *later*, unrelated write (e.g. a
        receiving->scanning finalize) and report a stale-True/fresh-None
        pair that isn't the race this fix addresses. The structural
        single-lock-acquisition test above is the primary assurance; this
        is a secondary sanity check confined to one transition, observed
        many times while the resulting state is held stable."""
        monitor = ScannerMonitor(scanner, MonitorConfig(poll_interval=0.01))
        scanning = ScannerStatus.from_glg_fields([])
        receiving = ScannerStatus.from_glg_fields(
            ["1553125", "FM", "0", "0", "", "", "CH1", "1", "0", "", "1"]
        )

        monitor._process_status(scanning, None)

        inconsistent = []
        stop = threading.Event()
        reader_ready = threading.Event()

        def reader() -> None:
            reader_ready.set()
            while not stop.is_set():
                if monitor.is_receiving and monitor.current_transmission is None:
                    inconsistent.append(True)

        reader_thread = threading.Thread(target=reader)
        reader_thread.start()
        reader_ready.wait()
        try:
            monitor._process_status(receiving, None)
            time.sleep(0.05)
        finally:
            stop.set()
            reader_thread.join()

        assert inconsistent == []
        assert monitor.is_receiving
        assert monitor.current_transmission is not None


# ---------------------------------------------------------------------------
# `monitor` fixture (tests/conftest.py)
# ---------------------------------------------------------------------------


class TestMonitorFixture:
    def test_starts_and_polls(
        self,
        monitor: ScannerMonitor,
        mock_transport: MockTransport,
        wait_until: Callable[..., bool],
    ) -> None:
        for _ in range(200):
            mock_transport.queue_response(_make_glg_response())
        monitor.start()
        assert wait_until(lambda: monitor.is_running, timeout=1.0)
        # No explicit stop() here — the fixture's try/finally teardown must
        # stop the thread even though this test never calls monitor.stop().
