"""Tests for MockTransport behavior."""

import threading
from collections.abc import Callable

import pytest
import serial as serial_module

from uniden_scanner.exceptions import ConnectionLostError, TransportError
from uniden_scanner.transport import MockTransport, SerialTransport, Transport

from .conftest import FakeSerial


class TestMockTransport:
    def test_initially_closed(self) -> None:
        t = MockTransport()
        assert not t.is_open

    def test_open_close(self) -> None:
        t = MockTransport()
        t.open()
        assert t.is_open
        t.close()
        assert not t.is_open

    def test_write_when_closed_raises(self) -> None:
        t = MockTransport()
        with pytest.raises(TransportError, match="not open"):
            t.write(b"MDL\r")

    def test_read_when_closed_raises(self) -> None:
        t = MockTransport()
        with pytest.raises(TransportError, match="not open"):
            t.read_until(b"\r")

    def test_read_no_responses_raises(self) -> None:
        t = MockTransport()
        t.open()
        with pytest.raises(TransportError, match="No queued"):
            t.read_until(b"\r")

    def test_queue_and_read(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_response("MDL,BC125AT")
        data = t.read_until(b"\r")
        assert data == b"MDL,BC125AT\r"

    def test_multiple_responses_fifo(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_response("VOL,5", "SQL,3")
        assert t.read_until(b"\r") == b"VOL,5\r"
        assert t.read_until(b"\r") == b"SQL,3\r"

    def test_get_sent(self) -> None:
        t = MockTransport()
        t.open()
        t.write(b"MDL\r")
        t.write(b"VOL,5\r")
        assert t.get_sent() == ["MDL", "VOL,5"]

    def test_reset(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_response("MDL,BC125AT")
        t.write(b"MDL\r")
        t.reset()
        assert t.get_sent() == []
        with pytest.raises(TransportError, match="No queued"):
            t.read_until(b"\r")

    def test_read_until_truncates_to_max_bytes(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_raw(b"X" * 8192)
        assert t.read_until(b"\r", 4096) == b"X" * 4096

    def test_read_until_max_bytes_none_returns_full_item(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_raw(b"X" * 8192)
        assert t.read_until(b"\r") == b"X" * 8192

    def test_reset_input_buffer_on_empty_queue_is_noop(self) -> None:
        t = MockTransport()
        t.open()
        t.reset_input_buffer()  # empty queue: no exception, nothing to discard
        assert t.reset_input_buffer_calls == 1
        with pytest.raises(TransportError, match="No queued"):
            t.read_until(b"\r")


class TestMockTransportInjectionHooks:
    def test_queue_error_raised_on_read(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_error(TransportError("boom"))
        with pytest.raises(TransportError, match="boom"):
            t.read_until(b"\r")

    def test_queue_raw_returns_exact_bytes(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_raw(b"")
        assert t.read_until(b"\r") == b""

    def test_queue_raw_no_auto_terminator_or_encoding(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_raw(b"\xff\xfe garbage, no CR")
        assert t.read_until(b"\r") == b"\xff\xfe garbage, no CR"

    def test_raise_on_write_fires_immediately_by_default(self) -> None:
        t = MockTransport()
        t.open()
        t.raise_on_write(TransportError("write failed"))
        with pytest.raises(TransportError, match="write failed"):
            t.write(b"MDL\r")

    def test_raise_on_write_fires_after_n_writes(self) -> None:
        t = MockTransport()
        t.open()
        t.raise_on_write(TransportError("write failed"), after=2)
        t.write(b"MDL\r")
        t.write(b"VOL\r")
        with pytest.raises(TransportError, match="write failed"):
            t.write(b"SQL\r")
        assert t.get_sent() == ["MDL", "VOL"]

    def test_read_gate_blocks_until_released(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_response("MDL,BC125AT")
        t.read_gate = threading.Event()
        result: list[bytes] = []

        def reader() -> None:
            result.append(t.read_until(b"\r"))

        thread = threading.Thread(target=reader)
        thread.start()
        assert t.read_started.wait(timeout=2.0)
        assert result == []
        t.read_gate.set()
        thread.join(timeout=2.0)
        assert result == [b"MDL,BC125AT\r"]

    def test_reset_during_read_gate_wait_does_not_raise_attribute_error(self) -> None:
        t = MockTransport()
        t.open()
        t.queue_response("MDL,BC125AT")
        gate = threading.Event()
        t.read_gate = gate
        errors: list[BaseException] = []

        def reader() -> None:
            try:
                t.read_until(b"\r")
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=reader)
        thread.start()
        assert t.read_started.wait(timeout=2.0)
        t.reset()
        assert t.read_gate is None
        gate.set()
        thread.join(timeout=2.0)
        assert not thread.is_alive()
        assert not any(isinstance(e, AttributeError) for e in errors)

    def test_reset_clears_injection_hooks(self) -> None:
        t = MockTransport()
        t.open()
        t.raise_on_write(TransportError("boom"))
        t.read_gate = threading.Event()
        t.reset()
        assert t.read_gate is None
        assert not t.read_started.is_set()
        t.write(b"MDL\r")
        assert t.get_sent() == ["MDL"]


class TestFakeSerialFixture:
    def test_fake_serials_tracks_instances(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        assert len(fake_serials) == 1
        assert transport.is_open

    def test_read_until_without_size_is_backward_compatible(self) -> None:
        fs = FakeSerial()
        assert fs.read_until(b"\r") == b"MDL,BC125AT\r"
        assert fs.read_until_sizes == [None]

    def test_read_until_records_size(self) -> None:
        fs = FakeSerial()
        fs.read_until(b"\r", 64)
        assert fs.read_until_sizes == [64]

    def test_reset_input_buffer_increments_counter(self) -> None:
        fs = FakeSerial()
        assert fs.reset_input_buffer_calls == 0
        fs.reset_input_buffer()
        fs.reset_input_buffer()
        assert fs.reset_input_buffer_calls == 2


class TestSerialTransportConnectionLost:
    def test_write_serial_exception_becomes_connection_lost(
        self, fake_serials: list[object]
    ) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        fake_serials[0].write_exc = serial_module.SerialException("unplugged")  # type: ignore[attr-defined]
        with pytest.raises(ConnectionLostError, match="unplugged"):
            transport.write(b"MDL\r")

    def test_read_serial_exception_becomes_connection_lost(
        self, fake_serials: list[object]
    ) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        fake_serials[0].read_exc = serial_module.SerialException("unplugged")  # type: ignore[attr-defined]
        with pytest.raises(ConnectionLostError, match="unplugged"):
            transport.read_until(b"\r")


class TestSerialTransportOpenErrors:
    def test_malformed_url_value_error_becomes_transport_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def raise_value_error(*args: object, **kwargs: object) -> None:
            raise ValueError("unknown protocol")

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", raise_value_error
        )
        transport = SerialTransport("socket://bad-url", 9600, 1.0)
        with pytest.raises(TransportError, match="unknown protocol"):
            transport.open()
        assert not transport.is_open

    def test_serial_exception_on_open_still_becomes_transport_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def raise_serial_exception(*args: object, **kwargs: object) -> None:
            raise serial_module.SerialException("no such device")

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", raise_serial_exception
        )
        transport = SerialTransport("/dev/nonexistent", 9600, 1.0)
        with pytest.raises(TransportError, match="no such device"):
            transport.open()
        assert not transport.is_open

    def test_successful_open_unaffected(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        assert transport.is_open
        assert len(fake_serials) == 1


class TestSerialTransportUrlSchemeAllowList:
    def test_hwgrep_scheme_is_rejected(self) -> None:
        transport = SerialTransport("hwgrep://VID:PID", 9600, 1.0)
        with pytest.raises(TransportError, match="Disallowed serial URL scheme 'hwgrep'"):
            transport.open()

    def test_spy_file_option_is_rejected(self) -> None:
        transport = SerialTransport("spy:///dev/ttyACM0?file=/tmp/x", 9600, 1.0)
        with pytest.raises(TransportError, match="arbitrary file write"):
            transport.open()

    @pytest.mark.parametrize("url", ["spy:///dev/null?file", "spy:///dev/null?file="])
    def test_spy_blank_file_option_is_rejected(self, url: str) -> None:
        transport = SerialTransport(url, 9600, 1.0)
        with pytest.raises(TransportError, match="disallowed"):
            transport.open()

    def test_oserror_on_open_becomes_transport_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*args: object, **kwargs: object) -> object:
            raise FileNotFoundError(2, "No such file or directory")

        monkeypatch.setattr("uniden_scanner.transport.serial_module.serial_for_url", boom)
        transport = SerialTransport("/dev/ttyNOPE", 9600, 1.0)
        with pytest.raises(TransportError, match="Failed to open"):
            transport.open()

    def test_spy_wrapping_socket_with_file_option_is_rejected(self) -> None:
        transport = SerialTransport("spy://socket://192.168.1.10:54321?file=/tmp/x", 9600, 1.0)
        with pytest.raises(TransportError, match="arbitrary file write"):
            transport.open()
        assert not transport.is_open

    def test_spy_without_file_option_passes_gate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: list[str] = []

        def fake_serial_for_url(port: str, *args: object, **kwargs: object) -> object:
            seen.append(port)
            return object()

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", fake_serial_for_url
        )
        transport = SerialTransport("spy:///dev/ttyACM0", 9600, 1.0)
        transport.open()
        assert seen == ["spy:///dev/ttyACM0"]

    def test_spy_wrapping_socket_without_file_option_passes_gate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_serial_for_url(port: str, *args: object, **kwargs: object) -> object:
            return object()

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", fake_serial_for_url
        )
        transport = SerialTransport("spy://socket://192.168.1.10:54321", 9600, 1.0)
        transport.open()
        assert transport.is_open

    def test_socket_scheme_passes_gate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_serial_for_url(port: str, *args: object, **kwargs: object) -> object:
            return object()

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", fake_serial_for_url
        )
        transport = SerialTransport("socket://127.0.0.1:54321", 9600, 1.0)
        transport.open()
        assert transport.is_open

    def test_rfc2217_scheme_passes_gate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_serial_for_url(port: str, *args: object, **kwargs: object) -> object:
            return object()

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", fake_serial_for_url
        )
        transport = SerialTransport("rfc2217://192.168.1.10:2217", 9600, 1.0)
        transport.open()
        assert transport.is_open

    def test_plain_device_path_passes_gate(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/ttyUSB0", 9600, 1.0)
        transport.open()
        assert transport.is_open


class TestSerialTransportCloseOpen:
    def test_close_raising_still_clears_serial(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        fake_serials[0].close_exc = OSError("already gone")  # type: ignore[attr-defined]
        with pytest.raises(OSError, match="already gone"):
            transport.close()
        assert not transport.is_open

    def test_close_after_failed_close_is_noop(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        fake_serials[0].close_exc = OSError("already gone")  # type: ignore[attr-defined]
        with pytest.raises(OSError, match="already gone"):
            transport.close()
        transport.close()  # No-op now that _serial is None; must not raise

    def test_close_suppresses_serial_exception_and_clears_serial(
        self, fake_serials: list[object]
    ) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        fake_serials[0].close_exc = serial_module.SerialException("unplugged")  # type: ignore[attr-defined]
        transport.close()  # must not raise
        assert not transport.is_open

    def test_open_on_already_open_transport_closes_prior_handle(
        self, fake_serials: list[object]
    ) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        first = fake_serials[0]
        assert not first.closed  # type: ignore[attr-defined]
        transport.open()
        assert first.closed  # type: ignore[attr-defined]
        assert len(fake_serials) == 2
        assert fake_serials[1] is not first
        assert transport.is_open


class TestSerialTransportHappyPath:
    def test_write_appends_to_fake_serial_written(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        transport.write(b"MDL\r")
        assert fake_serials[0].written == [b"MDL\r"]  # type: ignore[attr-defined]

    def test_read_until_returns_fake_serial_frame(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        assert transport.read_until(b"\r") == b"MDL,BC125AT\r"

    def test_read_until_forwards_max_bytes(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        transport.read_until(b"\r", 4096)
        assert fake_serials[0].read_until_sizes == [4096]  # type: ignore[attr-defined]

    def test_read_until_without_max_bytes_forwards_none(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        transport.read_until(b"\r")
        assert fake_serials[0].read_until_sizes == [None]  # type: ignore[attr-defined]

    def test_is_open_true_after_open(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        assert transport.is_open

    def test_is_open_false_after_close(self, fake_serials: list[object]) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        transport.close()
        assert not transport.is_open

    def test_write_before_open_raises_transport_error(self) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        with pytest.raises(TransportError, match="not open"):
            transport.write(b"MDL\r")

    def test_read_until_before_open_raises_transport_error(self) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        with pytest.raises(TransportError, match="not open"):
            transport.read_until(b"\r")

    def test_reset_input_buffer_before_open_is_noop(self) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.reset_input_buffer()  # no exception, no-op when never opened

    def test_reset_input_buffer_suppresses_serial_exception(
        self, fake_serials: list[object]
    ) -> None:
        transport = SerialTransport("/dev/fake", 9600, 1.0)
        transport.open()
        fake_serials[0].reset_input_buffer_exc = serial_module.SerialException(  # type: ignore[attr-defined]
            "unplugged"
        )
        transport.reset_input_buffer()  # suppressed, does not raise


class TestWaitUntilFixture:
    def test_wait_until_returns_true_once_predicate_satisfied(
        self, wait_until: Callable[..., bool]
    ) -> None:
        flag = {"ready": False}
        threading.Timer(0.02, lambda: flag.__setitem__("ready", True)).start()
        assert wait_until(lambda: flag["ready"], timeout=1.0)

    def test_wait_until_returns_false_on_timeout(self, wait_until: Callable[..., bool]) -> None:
        assert not wait_until(lambda: False, timeout=0.05, interval=0.01)


class TestProtocolCompliance:
    def test_mock_transport_satisfies_protocol(self) -> None:
        assert isinstance(MockTransport(), Transport)

    def test_serial_transport_satisfies_protocol(self) -> None:
        assert isinstance(SerialTransport("/dev/null", 9600, 1.0), Transport)
