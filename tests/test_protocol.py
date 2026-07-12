"""Tests for protocol framing and error handling."""

import pytest

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    TransportTimeoutError,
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

    def test_response_without_command_echo(
        self, transport: MockTransport, protocol: ProtocolHandler
    ) -> None:
        # Response whose first field doesn't match the command — fields returned as-is
        transport.queue_response("UNEXPECTED,data,here")
        result = protocol.execute("MDL")
        assert result == ["UNEXPECTED", "data", "here"]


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
