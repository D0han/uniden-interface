"""Shared test fixtures."""

from __future__ import annotations

import pytest

from uniden_scanner.scanner import Scanner
from uniden_scanner.transport import MockTransport


@pytest.fixture
def mock_transport() -> MockTransport:
    return MockTransport()


@pytest.fixture
def scanner(mock_transport: MockTransport) -> Scanner:
    """Scanner with an opened mock transport."""
    mock_transport.open()
    return Scanner(mock_transport)


@pytest.fixture
def scanner_in_prg(scanner: Scanner, mock_transport: MockTransport) -> Scanner:
    """Scanner already in program mode."""
    mock_transport.queue_response("PRG,OK")
    scanner._enter_program_mode()
    mock_transport.reset()
    return scanner
