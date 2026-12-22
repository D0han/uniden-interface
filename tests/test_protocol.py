"""Tests for protocol framing and error handling."""

import pytest

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    TransportError,
    TransportTimeoutError,
    ValidationError,
)
from uniden_scanner.protocol import ProtocolHandler
from uniden_scanner.transport import MockTransport


@pytest.fixture
def transport() -> MockTransport:
    t = MockTransport()
    t.open()
    return t


@pytest.fixture
def protocol(transport: MockTransport) -> ProtocolHandler:
    return ProtocolHandler(transport)


class TestCommandFraming:
    def test_simple_command(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("MDL,BC125AT")
        protocol.execute("MDL")
        sent = transport.get_sent()
        assert sent == ["MDL"]

    def test_command_with_params(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("VOL,OK")
        protocol.execute("VOL", ["5"])
        sent = transport.get_sent()
        assert sent == ["VOL,5"]

    def test_multi_param_command(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("CIN,OK")
        protocol.execute("CIN", ["1", "Test", "01553125", "FM", "0", "2", "0", "0"])
        sent = transport.get_sent()
        assert sent == ["CIN,1,Test,01553125,FM,0,2,0,0"]


class TestFramingGuard:
    def test_param_with_comma_rejected(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        with pytest.raises(ValidationError, match="illegal framing character"):
            protocol.execute("CIN", ["1", "Bad,Name"])
        assert transport.get_sent() == []

    def test_param_with_cr_rejected(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        with pytest.raises(ValidationError, match="illegal framing character"):
            protocol.execute("CIN", ["1", "Bad\rName"])
        assert transport.get_sent() == []

    def test_param_with_lf_rejected(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        with pytest.raises(ValidationError, match="illegal framing character"):
            protocol.execute("CIN", ["1", "Bad\nName"])
        assert transport.get_sent() == []

    def test_command_with_cr_rejected(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        with pytest.raises(ValidationError, match="illegal framing character"):
            protocol.execute("VOL\r", ["5"])
        assert transport.get_sent() == []

    def test_non_ascii_param_rejected_without_writing(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        with pytest.raises(ValidationError, match="non-ASCII"):
            protocol.execute("MDL", ["\u00e9"])
        assert transport.get_sent() == []

    def test_non_ascii_rejection_does_not_consume_pending_drain(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        protocol.mark_drain()
        with pytest.raises(ValidationError, match="non-ASCII"):
            protocol.execute("MDL", ["\u00e9"])
        assert transport.reset_input_buffer_calls == 0

    def test_valid_command_round_trips_unchanged(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("CIN,OK")
        protocol.execute("CIN", ["1", "Test", "01553125", "FM", "0", "2", "0", "0"])
        assert transport.get_sent() == ["CIN,1,Test,01553125,FM,0,2,0,0"]

    def test_name_param_with_embedded_cr_rejected_at_protocol_layer(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # Mirrors the Aspect1/security finding-9 repro (CR-in-name framing
        # injection) at the protocol layer, as defense-in-depth even though
        # scanner.py-level name validation is a separate guard.
        with pytest.raises(ValidationError, match="illegal framing character"):
            protocol.execute("CIN", ["1", "Evil\rVOL,99", "01553125", "FM", "0", "2", "0", "0"])
        assert transport.get_sent() == []


class TestResponseParsing:
    def test_ok_response(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("VOL,OK")
        result = protocol.execute("VOL", ["5"])
        assert result == []

    def test_data_response(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("VOL,8")
        result = protocol.execute("VOL")
        assert result == ["8"]

    def test_multi_field_response(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("CIN,1,Police,01553125,FM,0,2,0,1")
        result = protocol.execute("CIN", ["1"])
        assert result == ["1", "Police", "01553125", "FM", "0", "2", "0", "1"]

    def test_model_response(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("MDL,BC125AT")
        result = protocol.execute("MDL")
        assert result == ["BC125AT"]

    def test_response_without_command_echo_raises_command_error(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # Response whose first field neither echoes the command nor looks like a
        # plausible 3-letter command code — this is a desync, not accepted data.
        transport.queue_response("UNEXPECTED,data,here")
        with pytest.raises(CommandError, match="does not echo command"):
            protocol.execute("MDL")

    def test_non_ascii_response_raises_command_error(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"MDL,\xffBAD\r")
        with pytest.raises(CommandError, match="Non-ASCII"):
            protocol.execute("MDL")

    def test_non_ascii_response_sets_drain_flag(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"\xff\xfe\r")
        with pytest.raises(CommandError, match="Non-ASCII"):
            protocol.execute("VOL")
        assert transport.reset_input_buffer_calls == 0

        # A late tainted reply is already sitting in the buffer ahead of the
        # next command's real response.
        transport.queue_response("VOL,STALE")
        transport.queue_response("SQL,03")
        result = protocol.execute("SQL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["03"]

    def test_stale_numeric_frame_raises_command_error_instead_of_being_accepted(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # A stale in-flight numeric frame (e.g. a late VOL reply) must never be
        # silently accepted as data for an unrelated getter like get_volume().
        transport.queue_response("0000015")
        with pytest.raises(CommandError, match="does not echo command"):
            protocol.execute("VOL")

    def test_stale_numeric_frame_sets_drain_flag(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("0000015")
        with pytest.raises(CommandError):
            protocol.execute("VOL")
        assert transport.reset_input_buffer_calls == 0

        transport.queue_response("0000015")
        transport.queue_response("VOL,7")
        result = protocol.execute("VOL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["7"]

    def test_normal_volume_response_still_parses_after_fix(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # Parity guard: the desync hardening must not break the happy path.
        transport.queue_response("VOL,7")
        result = protocol.execute("VOL")
        assert result == ["7"]


class TestEchoMismatchDesync:
    def test_plausible_echo_mismatch_raises_command_error(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("GLG,data,here")
        with pytest.raises(CommandError, match="echoes 'GLG'"):
            protocol.execute("MDL")

    def test_plausible_echo_mismatch_sets_drain_flag(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("GLG,data,here")
        with pytest.raises(CommandError):
            protocol.execute("MDL")
        assert transport.reset_input_buffer_calls == 0

        # A late GLG reply is already sitting in the buffer ahead of VOL's
        # eventual real response.
        transport.queue_response("GLG,STALE")
        transport.queue_response("VOL,05")
        result = protocol.execute("VOL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["05"]

    def test_non_command_shaped_echo_raises_command_error(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # First field isn't a plausible 3-letter uppercase command code either —
        # still a desync, never silently accepted as data.
        transport.queue_response("UNEXPECTED,data,here")
        with pytest.raises(CommandError, match="does not echo command"):
            protocol.execute("MDL")

    def test_non_command_shaped_echo_sets_drain_flag(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("UNEXPECTED,data,here")
        with pytest.raises(CommandError):
            protocol.execute("MDL")
        assert transport.reset_input_buffer_calls == 0

        # A late reply is already sitting in the buffer ahead of VOL's real response.
        transport.queue_response("UNEXPECTED,STALE")
        transport.queue_response("VOL,05")
        result = protocol.execute("VOL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["05"]


class TestControlCharRejection:
    def test_embedded_control_char_raises_command_error(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"MDL,BC125AT\x1b[2J\r")
        with pytest.raises(CommandError, match="control characters"):
            protocol.execute("MDL")

    def test_control_char_response_never_reaches_field_parsing(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"MDL,BC125AT\x1b[2J\r")
        with pytest.raises(CommandError):
            result = protocol.execute("MDL")
            assert result != ["BC125AT\x1b[2J"]

    def test_control_char_response_sets_drain_flag(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"MDL,BC125AT\x1b[2J\r")
        with pytest.raises(CommandError):
            protocol.execute("MDL")
        assert transport.reset_input_buffer_calls == 0

        # A late tainted reply is already sitting in the buffer ahead of
        # VOL's eventual real response.
        transport.queue_response("MDL,STALE")
        transport.queue_response("VOL,05")
        result = protocol.execute("VOL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["05"]

    def test_clean_response_unaffected(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("MDL,BC125AT")
        result = protocol.execute("MDL")
        assert result == ["BC125AT"]


class TestStaleInputDrain:
    def test_no_drain_when_no_prior_timeout(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("MDL,BC125AT")
        protocol.execute("MDL")
        assert transport.reset_input_buffer_calls == 0

    def test_drains_on_next_execute_after_timeout(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            protocol.execute("GLG")
        assert transport.reset_input_buffer_calls == 0

        # A late GLG reply is already sitting in the buffer ahead of VOL's
        # eventual real response.
        transport.queue_response("GLG,STALE")
        transport.queue_response("VOL,05")
        result = protocol.execute("VOL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["05"]

    def test_drain_flag_clears_after_one_drain(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            protocol.execute("GLG")

        transport.queue_response("GLG,STALE")
        transport.queue_response("VOL,05")
        protocol.execute("VOL")
        assert transport.reset_input_buffer_calls == 1

        transport.queue_response("SQL,03")
        protocol.execute("SQL")
        assert transport.reset_input_buffer_calls == 1  # no second drain — flag was cleared

    def test_stale_response_discarded_instead_of_poisoning_next_command(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError):
            protocol.execute("GLG")

        # A late reply to the timed-out GLG sits in the buffer when VOL is sent.
        transport.queue_response("GLG,STALE")
        with pytest.raises(TransportError, match="No queued responses"):
            protocol.execute("VOL")


class TestBoundedRead:
    def test_overflow_without_terminator_raises_timeout_and_drains(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # A hostile peer streaming CR-free bytes past the 4 KiB cap should be
        # capped, not read unbounded — the cap collapses into the existing
        # truncated-frame timeout/drain path.
        transport.queue_raw(b"X" * 8192)
        with pytest.raises(TransportTimeoutError):
            protocol.execute("MDL")

        transport.queue_response("MDL,STALE")
        transport.queue_response("VOL,05")
        result = protocol.execute("VOL")

        assert transport.reset_input_buffer_calls == 1
        assert result == ["05"]

    def test_response_under_cap_unaffected(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_response("MDL,BC125AT")
        result = protocol.execute("MDL")
        assert result == ["BC125AT"]


class TestErrorHandling:
    def test_err_response(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("ERR")
        with pytest.raises(CommandError, match="ERR"):
            protocol.execute("VOL", ["99"])

    def test_ng_response(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        transport.queue_response("CIN,NG")
        with pytest.raises(CommandNotAvailableError, match="not available"):
            protocol.execute("CIN", ["1"])

    def test_empty_response(self, transport: MockTransport, protocol: ProtocolHandler) -> None:
        # A truly empty read (dead peer, no terminator) is a timeout, not an
        # empty-but-terminated response.
        transport.queue_raw(b"")
        with pytest.raises(TransportTimeoutError, match="Incomplete"):
            protocol.execute("MDL")

    def test_unterminated_response(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        transport.queue_raw(b"MDL,BC125A")
        with pytest.raises(TransportTimeoutError, match="Incomplete"):
            protocol.execute("MDL")
