"""Shared test fixtures."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from uniden_scanner.monitor import MonitorConfig, ScannerMonitor
from uniden_scanner.scanner import Scanner
from uniden_scanner.transport import MockTransport


class FakeSerial:
    """Stand-in for a pyserial `Serial` instance, injected via `fake_serials`."""

    def __init__(self) -> None:
        self.closed = False
        self.write_exc: Exception | None = None
        self.read_exc: Exception | None = None
        self.close_exc: Exception | None = None
        self.written: list[bytes] = []
        self.read_until_sizes: list[int | None] = []
        self.reset_input_buffer_calls = 0
        self.reset_input_buffer_exc: Exception | None = None

    def write(self, data: bytes) -> None:
        if self.write_exc:
            raise self.write_exc
        self.written.append(data)

    def read_until(self, terminator: bytes, size: int | None = None) -> bytes:
        self.read_until_sizes.append(size)
        if self.read_exc:
            raise self.read_exc
        return b"MDL,BC125AT\r"

    def reset_input_buffer(self) -> None:
        if self.reset_input_buffer_exc:
            raise self.reset_input_buffer_exc
        self.reset_input_buffer_calls += 1

    def close(self) -> None:
        if self.close_exc:
            raise self.close_exc
        self.closed = True


@pytest.fixture
def fake_serials(monkeypatch: pytest.MonkeyPatch) -> list[FakeSerial]:
    """Track every FakeSerial created via `SerialTransport.open()`.

    A list-factory so double-open tests can inspect each instance created.
    """
    created: list[FakeSerial] = []

    def factory(*args: Any, **kwargs: Any) -> FakeSerial:
        fs = FakeSerial()
        created.append(fs)
        return fs

    monkeypatch.setattr("uniden_scanner.transport.serial_module.serial_for_url", factory)
    return created


@pytest.fixture
def wait_until() -> Callable[..., bool]:
    """Poll `predicate` until it returns truthy or `timeout` elapses."""

    def _wait(predicate: Callable[[], bool], timeout: float = 2.0, interval: float = 0.005) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(interval)
        return predicate()

    return _wait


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


@pytest.fixture
def monitor(scanner: Scanner) -> Iterator[ScannerMonitor]:
    """ScannerMonitor with a fast poll interval; guaranteed stopped on teardown."""
    m = ScannerMonitor(scanner, config=MonitorConfig(poll_interval=0.01))
    try:
        yield m
    finally:
        m.stop()


@pytest.fixture
def lock_probe() -> Callable[..., bool]:
    """True iff *lock* is acquirable from a fresh thread within *timeout*."""

    def _probe(lock: Any, timeout: float = 1.0) -> bool:
        result: dict[str, bool] = {}

        def run() -> None:
            got = lock.acquire(timeout=timeout)
            result["acquired"] = got
            if got:
                lock.release()

        t = threading.Thread(target=run)
        t.start()
        t.join(timeout + 1.0)
        return result.get("acquired", False)

    return _probe


@pytest.fixture(autouse=True)
def _monitor_thread_leak_guard() -> Iterator[None]:
    """Fail the test that leaks a uniden-monitor thread, not a later victim."""
    before = {t for t in threading.enumerate() if t.name == "uniden-monitor"}
    yield
    survivors = []
    for t in threading.enumerate():
        if t.name == "uniden-monitor" and t not in before:
            t.join(timeout=2.0)
            if t.is_alive():
                survivors.append(t)
    if survivors:
        pytest.fail(f"{len(survivors)} uniden-monitor thread(s) leaked by this test", pytrace=False)
