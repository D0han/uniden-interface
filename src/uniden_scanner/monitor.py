"""Scanner monitor — polls GLG to detect transmissions and state changes."""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from uniden_scanner.exceptions import ConnectionLostError, TransportError, TransportTimeoutError
from uniden_scanner.models import Frequency, Modulation, ScannerStatus

if TYPE_CHECKING:
    from uniden_scanner.scanner import Scanner

_log = logging.getLogger(__name__)

_MAX_CONSECUTIVE_TIMEOUTS = 3
_MAX_CONSECUTIVE_ERRORS = 10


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
    """Complete record of a detected transmission.

    Instances returned by :attr:`ScannerMonitor.current_transmission` are
    point-in-time snapshots — do not retain and re-read one expecting it to
    reflect later state. (The instance passed to ``on_transmission_end`` is
    already final when delivered and needs no such caveat.)
    """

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

    Call :meth:`stop` before closing the underlying :class:`Scanner`
    (``scanner.close()``). The monitor and scanner are intentionally
    decoupled — closing the scanner does not stop the monitor thread for
    you, and a poll in flight during a close will surface as a broken
    connection to ``on_monitor_stopped`` rather than a clean shutdown.
    """

    def __init__(self, scanner: Scanner, config: MonitorConfig | None = None) -> None:
        self._scanner = scanner
        self._config = config or MonitorConfig()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_status: ScannerStatus | None = None
        self._current_tx: TransmissionEvent | None = None
        self._debounce_since: float | None = None
        self._debounce_closed_at: datetime | None = None
        self._rssi_peak: int | None = None
        self._rssi_sum: int = 0
        self._rssi_count: int = 0

        # User-assignable callbacks
        self.on_transmission_start: Callable[[TransmissionEvent], None] | None = None
        self.on_transmission_end: Callable[[TransmissionEvent], None] | None = None
        self.on_status_change: Callable[[ScannerStatus], None] | None = None
        self.on_monitor_stopped: Callable[[Exception | None], None] | None = None

    def start(self) -> bool:
        """Start the polling thread. Non-blocking.

        Returns True if a new polling thread was started, False if a healthy one
        was already running.
        """
        with self._lock:
            if (
                self._thread is not None
                and self._thread.is_alive()
                and not self._stop_event.is_set()
            ):
                return False
            # A winding-down thread (its stop_event set) is abandoned here; its
            # own final `if self._thread is threading.current_thread()` cleanup
            # no-ops because we reassign self._thread below.
            self._last_status = None
            self._current_tx = None
            self._debounce_since = None
            self._debounce_closed_at = None
            self._reset_rssi()
            self._stop_event = threading.Event()
            self._thread = self._last_thread = threading.Thread(
                target=self._run, args=(self._stop_event,), name="uniden-monitor", daemon=True
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        """Stop the polling thread and wait for it to finish.

        The join is bounded at 5s. A long-running holder of the scanner lock
        (notably :meth:`Scanner.get_global_lockout_frequencies`, which holds the
        lock across a full GLF drain — seconds for a large list) can delay the
        poll thread past that budget; if so, the thread is left referenced and a
        subsequent :meth:`start` cleanly replaces it.

        Also waits (within the same bound) for a thread that already ended on
        its own, for example after a lost connection, including its
        ``on_monitor_stopped`` callback. So once ``stop()`` returns, no monitor
        thread or callback is still running against the scanner, unless the 5 s
        bound was hit. A generation that itself called :meth:`start` from
        ``on_monitor_stopped`` is not joined (only the newest generation is).
        """
        with self._lock:
            self._stop_event.set()
            # _run nulls self._thread *before* on_monitor_stopped (so a callback
            # can restart), so after a self-terminated loop fall back to the most
            # recent generation.
            thread = self._thread or self._last_thread
        if thread is None:
            return
        if thread is threading.current_thread():
            # Called from within a monitor callback running on this thread;
            # joining ourselves would deadlock/raise RuntimeError.
            return
        thread.join(timeout=5.0)
        with self._lock:
            if thread.is_alive():
                _log.warning("Monitor thread did not stop within 5s; leaving it referenced")
            # Currently unreachable: a naturally-exiting _run self-nulls
            # self._thread before join() returns. Kept as a generation guard so
            # that if a racing start() has already swapped in a different live
            # thread (the C1-class race), we never null out that other thread's
            # reference.
            elif self._thread is thread:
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
        """The in-progress transmission event, or None.

        Returns a point-in-time snapshot (see :class:`TransmissionEvent`),
        not the live object the monitor thread continues to mutate.
        """
        with self._lock:
            return dataclasses.replace(self._current_tx) if self._current_tx is not None else None

    # --- Internal polling loop ---

    def _run(self, stop_event: threading.Event) -> None:
        consecutive_timeouts = 0
        consecutive_errors = 0
        reason: Exception | None = None
        while not stop_event.is_set():
            try:
                status = self._scanner.get_status()
                rssi: int | None = None
                if self._config.include_signal_strength and status.is_receiving:
                    result = self._scanner.get_signal_strength()
                    if result is not None:
                        rssi = result[0]
            except TransportTimeoutError:
                consecutive_timeouts += 1
                _log.warning("Monitor poll timed out (%d consecutive)", consecutive_timeouts)
                if consecutive_timeouts >= _MAX_CONSECUTIVE_TIMEOUTS:
                    reason = ConnectionLostError(
                        f"Monitor: {consecutive_timeouts} consecutive timeouts — "
                        "connection presumed lost"
                    )
                    break
                stop_event.wait(self._config.poll_interval)
                continue
            except TransportError as exc:
                # Connection lost (GLG or PWR) — stop cleanly rather than crash the thread
                reason = exc
                break
            except Exception as exc:
                consecutive_errors += 1
                _log.exception("Unexpected error in monitor poll cycle; skipping")
                if consecutive_errors >= _MAX_CONSECUTIVE_ERRORS:
                    reason = exc
                    break
                stop_event.wait(self._config.poll_interval)
                continue

            consecutive_timeouts = 0
            consecutive_errors = 0
            if rssi is not None:
                status = dataclasses.replace(status, signal_strength=rssi)

            self._process_status(status, rssi)
            stop_event.wait(self._config.poll_interval)

        # Loop exited: self-mark this generation as terminating so a concurrent
        # start() can replace it without waiting on the join. The set() must
        # happen inside self._lock, atomically with the finalize check below, so
        # a racing start() cannot win the lock, see the event set, take the
        # replace branch and null _current_tx before we finalize the active
        # transmission — that would silently drop its on_transmission_end.
        # A superseded generation skips the finalize entirely: by then
        # self._current_tx belongs to the thread that replaced us (or start()
        # already reset it to None), and its loss is the accepted cost of the
        # abandoned-thread recovery path start() documents.
        end_tx: TransmissionEvent | None = None
        end_cb: Callable[[TransmissionEvent], None] | None = None
        with self._lock:
            stop_event.set()
            if not self._is_superseded() and self._current_tx is not None:
                end_tx, end_cb = self._finalize_transmission()
        if end_cb is not None and end_tx is not None:
            self._safe_callback(end_cb, end_tx)

        with self._lock:
            if self._thread is threading.current_thread():
                self._thread = None
        self._safe_callback(self.on_monitor_stopped, reason)

    def _safe_callback(self, cb: Callable[..., None] | None, arg: object) -> None:
        """Invoke a user callback, isolating the monitor thread from its exceptions."""
        if cb is None:
            return
        try:
            cb(arg)
        except Exception:
            _log.exception("Monitor callback raised; continuing")

    def _is_superseded(self) -> bool:
        """True if a newer generation has taken over (call under ``self._lock``).

        ``start()`` reassigns ``self._thread`` atomically with resetting the
        status/transmission state, so a thread abandoned by ``start()`` — after
        ``stop()``'s join timed out on it — must not touch that state once its
        blocked poll finally returns. ``self._thread is None`` means no
        generation owns the monitor, so there is nothing to be superseded by.
        """
        return self._thread is not None and self._thread is not threading.current_thread()

    def _process_status(
        self,
        status: ScannerStatus,
        rssi: int | None,
    ) -> None:
        start_cb: Callable[[TransmissionEvent], None] | None = None
        start_tx: TransmissionEvent | None = None
        end_cb: Callable[[TransmissionEvent], None] | None = None
        end_tx: TransmissionEvent | None = None
        hop_end_cb: Callable[[TransmissionEvent], None] | None = None
        hop_end_tx: TransmissionEvent | None = None

        with self._lock:
            if self._is_superseded():
                return
            prev = self._last_status
            self._last_status = status
            changed = prev is None or (
                dataclasses.replace(status, signal_strength=None)
                != dataclasses.replace(prev, signal_strength=None)
            )
            # Snapshot callback outside lock to avoid holding lock during call
            status_cb = self.on_status_change if changed else None

            now_receiving = status.is_receiving
            was_receiving = prev is not None and prev.is_receiving

            # Transmission started
            if now_receiving and not was_receiving and self._current_tx is None:
                self._debounce_since = None
                self._debounce_closed_at = None
                start_tx, start_cb = self._start_transmission(status)
                if rssi is not None:
                    self._record_rssi(rssi)

            # Transmission continues, or hops to a different frequency/channel
            elif now_receiving and self._current_tx is not None:
                if (
                    status.frequency.raw != self._current_tx.frequency.raw
                    or status.channel_number != self._current_tx.channel_number
                ):
                    # Squelch reopened on a different frequency/channel within the same
                    # poll interval — finalize the old transmission and start a new one
                    # rather than merging them into one event.
                    hop_end_tx, hop_end_cb = self._finalize_transmission()
                    self._debounce_since = None
                    self._debounce_closed_at = None
                    start_tx, start_cb = self._start_transmission(status)
                    if rssi is not None:
                        self._record_rssi(rssi)
                else:
                    self._debounce_since = None
                    self._debounce_closed_at = None
                    if rssi is not None:
                        self._record_rssi(rssi)

            # Squelch just closed — start debounce
            elif not now_receiving and self._current_tx is not None:
                if self._config.squelch_debounce > 0:
                    if self._debounce_since is None:
                        self._debounce_since = time.monotonic()
                        self._debounce_closed_at = datetime.now(tz=UTC)
                    elif time.monotonic() - self._debounce_since >= self._config.squelch_debounce:
                        end_tx, end_cb = self._finalize_transmission()
                else:
                    end_tx, end_cb = self._finalize_transmission()

        # Fire callbacks after releasing the lock to prevent deadlocks.
        # On a frequency/channel hop, the old transmission's end callback must
        # fire before the new transmission's start callback.
        if status_cb is not None:
            self._safe_callback(status_cb, status)
        if hop_end_cb is not None and hop_end_tx is not None:
            self._safe_callback(hop_end_cb, hop_end_tx)
        if start_cb is not None and start_tx is not None:
            self._safe_callback(start_cb, start_tx)
        if end_cb is not None and end_tx is not None:
            self._safe_callback(end_cb, end_tx)

    def _start_transmission(
        self, status: ScannerStatus
    ) -> tuple[TransmissionEvent, Callable[[TransmissionEvent], None] | None]:
        """Begin tracking a new transmission (called under lock).

        Returns a snapshot of the new event and the callback to fire (after
        releasing lock). ``self._current_tx`` stays the live object that
        ``_finalize_transmission`` later mutates in place, so the callback
        gets an independent copy rather than a reference to a value the
        monitor thread will change out from under it.
        """
        self._reset_rssi()
        tx = TransmissionEvent(
            started_at=datetime.now(tz=UTC),
            frequency=status.frequency,
            modulation=status.modulation,
            ctcss_dcs=status.ctcss_dcs,
            channel_name=status.channel_name,
            channel_number=status.channel_number,
        )
        self._current_tx = tx
        return dataclasses.replace(tx), self.on_transmission_start

    def _finalize_transmission(
        self,
    ) -> tuple[TransmissionEvent | None, Callable[[TransmissionEvent], None] | None]:
        """End the current transmission (called under lock).

        Returns the finalized event and callback to fire (after releasing lock).
        """
        tx = self._current_tx
        if tx is None:
            return None, None
        now = datetime.now(tz=UTC)
        ended = self._debounce_closed_at or now
        tx.ended_at = ended
        tx.duration_seconds = (ended - tx.started_at).total_seconds()
        if self._rssi_count:
            tx.peak_signal_strength = self._rssi_peak
            tx.mean_signal_strength = self._rssi_sum / self._rssi_count
        self._current_tx = None
        self._debounce_since = None
        self._debounce_closed_at = None
        self._reset_rssi()
        return tx, self.on_transmission_end

    def _record_rssi(self, rssi: int) -> None:
        """Fold one RSSI sample into the running aggregates (called under lock)."""
        self._rssi_peak = rssi if self._rssi_peak is None else max(self._rssi_peak, rssi)
        self._rssi_sum += rssi
        self._rssi_count += 1

    def _reset_rssi(self) -> None:
        """Clear the running RSSI aggregates (called under lock)."""
        self._rssi_peak = None
        self._rssi_sum = 0
        self._rssi_count = 0
