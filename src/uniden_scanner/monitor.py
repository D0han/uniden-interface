"""Scanner monitor — polls GLG to detect transmissions and state changes."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from uniden_scanner.exceptions import TransportError
from uniden_scanner.models import Frequency, Modulation, ScannerStatus

if TYPE_CHECKING:
    from uniden_scanner.scanner import Scanner


@dataclass(frozen=True)
class MonitorConfig:
    """Configuration for :class:`ScannerMonitor`."""

    poll_interval: float = 0.2
    """Seconds between GLG polls (default 200 ms)."""

    include_signal_strength: bool = False
    """Also poll PWR each cycle for RSSI data."""

    squelch_debounce: float = 0.0
    """Seconds to wait before declaring a transmission ended.

    Helps ignore brief squelch flutter at the edges of transmissions.
    While debouncing, if squelch reopens on the same frequency the
    transmission is considered to have continued without interruption.
    """


@dataclass
class TransmissionEvent:
    """Complete record of a detected transmission."""

    started_at: datetime
    ended_at: datetime | None = None
    duration_seconds: float = 0.0
    frequency: Frequency = field(default_factory=Frequency)
    modulation: Modulation = Modulation.AUTO
    ctcss_dcs: int = 0
    channel_name: str = ""
    channel_number: int = 0
    peak_signal_strength: int | None = None
    mean_signal_strength: float | None = None

    @property
    def is_active(self) -> bool:
        """True while the transmission is still in progress."""
        return self.ended_at is None


class ScannerMonitor:
    """Polls scanner via GLG to detect transmissions and fire callbacks.

    Usage::

        monitor = ScannerMonitor(scanner)
        monitor.on_transmission_start = lambda e: print("TX", e.frequency)
        monitor.on_transmission_end = lambda e: print("done", e.duration_seconds)
        monitor.start()
        # ... main thread does other work ...
        monitor.stop()

    Or as a context manager::

        with ScannerMonitor(scanner) as mon:
            mon.on_transmission_start = handler
            time.sleep(60)
    """

    def __init__(self, scanner: Scanner, config: MonitorConfig | None = None) -> None:
        self._scanner = scanner
        self._config = config or MonitorConfig()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_status: ScannerStatus | None = None
        self._current_tx: TransmissionEvent | None = None
        self._debounce_since: float | None = None
        self._rssi_samples: list[int] = []

        # User-assignable callbacks
        self.on_transmission_start: Callable[[TransmissionEvent], None] | None = None
        self.on_transmission_end: Callable[[TransmissionEvent], None] | None = None
        self.on_status_change: Callable[[ScannerStatus], None] | None = None

    def start(self) -> None:
        """Start the polling thread.  Non-blocking."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run, name="uniden-monitor", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop the polling thread and wait for it to finish."""
        self._stop_event.set()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)
            with self._lock:
                self._thread = None

    def __enter__(self) -> ScannerMonitor:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    @property
    def status(self) -> ScannerStatus | None:
        """The most recently polled scanner status."""
        with self._lock:
            return self._last_status

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def is_receiving(self) -> bool:
        """Convenience: True if the scanner is currently receiving."""
        with self._lock:
            return self._last_status is not None and self._last_status.is_receiving

    @property
    def current_transmission(self) -> TransmissionEvent | None:
        """The in-progress transmission event, or None."""
        with self._lock:
            return self._current_tx

    # --- Internal polling loop ---

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                status = self._scanner.get_status()
            except TransportError:
                # Connection lost — stop cleanly rather than crash the thread
                break
            except Exception:
                # Unexpected error — skip this cycle
                self._stop_event.wait(self._config.poll_interval)
                continue

            with self._lock:
                prev = self._last_status
                self._last_status = status

            # Signal strength
            rssi: int | None = None
            if self._config.include_signal_strength and status.is_receiving:
                result = self._scanner.get_signal_strength()
                if result is not None:
                    rssi = result[0]

            self._process_status(status, prev, rssi)
            self._stop_event.wait(self._config.poll_interval)

        # If we exit while a transmission is active, finalize it
        with self._lock:
            if self._current_tx is not None:
                self._finalize_transmission()

    def _process_status(
        self,
        status: ScannerStatus,
        prev: ScannerStatus | None,
        rssi: int | None,
    ) -> None:
        changed = prev is None or status != prev
        if changed and self.on_status_change is not None:
            self.on_status_change(status)

        now_receiving = status.is_receiving
        was_receiving = prev is not None and prev.is_receiving

        with self._lock:
            # Transmission started
            if now_receiving and not was_receiving and self._current_tx is None:
                self._debounce_since = None
                self._start_transmission(status)
                if rssi is not None:
                    self._rssi_samples.append(rssi)
                return

            # Transmission continues
            if now_receiving and self._current_tx is not None:
                self._debounce_since = None
                if rssi is not None:
                    self._rssi_samples.append(rssi)
                return

            # Squelch just closed — start debounce
            if not now_receiving and self._current_tx is not None:
                if self._config.squelch_debounce > 0:
                    if self._debounce_since is None:
                        self._debounce_since = time.monotonic()
                    elif time.monotonic() - self._debounce_since >= self._config.squelch_debounce:
                        self._finalize_transmission()
                else:
                    self._finalize_transmission()

    def _start_transmission(self, status: ScannerStatus) -> None:
        """Begin tracking a new transmission (called under lock)."""
        self._rssi_samples = []
        tx = TransmissionEvent(
            started_at=datetime.now(tz=timezone.utc),
            frequency=status.frequency,
            modulation=status.modulation,
            ctcss_dcs=status.ctcss_dcs,
            channel_name=status.channel_name,
            channel_number=status.channel_number,
        )
        self._current_tx = tx
        if self.on_transmission_start is not None:
            self.on_transmission_start(tx)

    def _finalize_transmission(self) -> None:
        """End the current transmission and fire callback (called under lock)."""
        tx = self._current_tx
        if tx is None:
            return
        now = datetime.now(tz=timezone.utc)
        tx.ended_at = now
        tx.duration_seconds = (now - tx.started_at).total_seconds()
        if self._rssi_samples:
            tx.peak_signal_strength = max(self._rssi_samples)
            tx.mean_signal_strength = sum(self._rssi_samples) / len(self._rssi_samples)
        self._current_tx = None
        self._debounce_since = None
        self._rssi_samples = []
        if self.on_transmission_end is not None:
            self.on_transmission_end(tx)
