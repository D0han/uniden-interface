# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/); this project does not yet publish to
PyPI, so version numbers track git tags rather than package releases.

Reconstructed from git history — commit messages are the source of truth for exact detail; this
file groups them by release and theme rather than reproducing every commit.

## [3.0.0] - 2026-12-22

Breaking cleanup release. No wire-protocol or device behaviour changes.
See "Upgrading from 2.x to 3.0" in the README.

### Changed (breaking)
- `ScannerGroup` renamed to `ChannelGroup`, matching the SCG command's methods
  (`get_channel_group`/`set_channel_group`), the `ScannerSnapshot.channel_group` field and the
  `channel-groups` CLI command. No alias.
- `CloseCallSettings.cc_override` renamed to `override`, consistent with the unprefixed
  `alert_beep`/`alert_light`.
- The package now installs a `logging.NullHandler` on the `uniden_scanner` logger. Library
  warnings no longer reach stderr through `logging.lastResort` unless the application configures
  logging. The CLI still prints them as `Warning:`/`Error:` lines.
- `Scanner.on_connection_lost` is typed `Callable[[ConnectionLostError], None]`, which is what
  it has always received. Callbacks accepting `TransportError` still type-check.
- CLI: `channel` prints `Lockout`/`Priority` as `on`/`off` instead of `True`/`False`.
- CLI: argument values are validated before connecting, and all usage errors exit 2:
  group masks, `--bands` (including an all-zero value), `--baudrate` (must be positive), MHz frequencies (25–512 MHz, non-zero for `lockout`), channel and
  custom-search indexes, volume/squelch/contrast/charge-time levels, `--name`, `--ctcss-dcs`,
  `custom-search` LOW > HIGH, and a directory passed to `upload`. Exit 1 now means an error found
  while running (transport, scanner, local file I/O, invalid upload content). Mask errors name the
  argument.
- CLI: `lockout add/remove` and `custom-search` echo frequencies normalised to four decimals.

## [2.3.6] - 2026-12-22

### Fixed
- CSV and CHIRP upload no longer crash with a raw `_csv.Error` traceback on files with bare-CR (classic
  Mac) line endings, a regression in 2.3.5. Any CSV parsing error (for example a field over 128 KiB) is now a
  clean validation error. CSV, CHIRP and JSON import also accept a leading UTF-8 BOM, as written by Excel's
  "CSV UTF-8" and Windows Notepad.
- JSON import reports an integer literal longer than 4300 digits as a validation error instead of
  a bare `ValueError`.
- CSV `ctcss_dcs` parsing strips the `Hz` suffix in linear time. A crafted 128 KiB field could previously
  cost about two minutes of CPU (regression in 2.3.5).
- `Frequency.from_mhz` rejects values that would otherwise be silently rounded (more than 28 significant
  digits) or underflow to an empty frequency (`1e-999999999`), instead of accepting them.
- The CLI's warning printer can no longer turn a warning into a fatal error when stderr is unwritable
  (closed pipe, full disk), and error-level library messages are labelled `Error:`, not `Warning:`.
- CHIRP import warnings show parsed values rather than raw field text, so control characters in a crafted
  file cannot reach the terminal. `NaN`/`sNaN` frequencies give a plain "Invalid frequency" error.
- `ScannerMonitor.stop()` now also waits for a monitor thread that ended on its own (for example after
  a lost connection), including its `on_monitor_stopped` callback, so nothing is still running against the
  scanner when `stop()` returns.
- A malformed CIN/CSP reply, and a non-ASCII `send_raw` reply, now flag the input buffer for draining, as a
  mismatched index already did, so one garbled frame does not desync the next command.
- `download` to a directory fails immediately, before connecting. Write failures on the output file and
  read failures on the upload file name the user's file and no longer carry the port/baud-rate suffix.

### Changed
- Development: pre-commit-hooks bumped to v6.0.0.

### Documentation
- Corrected the stdin upload cap unit (bytes), `execute_raw`'s non-ASCII `ValidationError`, the
  meaning of `CommandError`, `stop()`'s join semantics, and the CIN/CSP desync and upload pre-validation
  behaviour.

### Tests
- Fixed an intermittent failure in `test_start_while_already_running_is_idempotent`, and added a
  suite-wide guard that fails the test that leaks a monitor thread.

## [2.3.5] - 2026-12-22

### Fixed
- `make check` is green again on a fresh install with Click 8.5: `upload` reads stdin through
  `sys.stdin.buffer` instead of the deprecated `click.get_text_stream`, and the tests no longer
  use the deprecated `CliRunner.isolated_filesystem`.
- `upload`'s size cap now counts bytes, as its message says, instead of decoded characters. A
  non-UTF-8 input file reports a plain encoding error.
- `Frequency.from_mhz` rejects absurd magnitudes (e.g. `1e999990`) before scaling. Previously one
  short string could cost seconds of CPU, and a crafted CHIRP file could cost hours.
- CHIRP import no longer aborts on channels on a 6.25 kHz or 8.33 kHz raster (e.g. PMR446
  `446.006250`). The frequency is truncated to the scanner's 100 Hz resolution with a warning,
  matching how the scanner itself stores it.
- JSON import rejects non-integral numbers and booleans for `index`, `frequency_raw`,
  `ctcss_dcs` and `delay`, instead of silently truncating them. `1e999` gives a clean
  validation error instead of an `OverflowError` traceback.
- CSV `ctcss_dcs` display strings accept `CTCSS 100` and a case-insensitive `Hz` suffix.
- `get_channel`, `get_custom_search_range` and `download_all_channels` reject a response for a
  different index than the one requested (a sign of response desync) instead of returning it.
  This prevents `set-channel` from editing the wrong slot.
- `upload_channels` validates every channel before writing any, so a bad channel late in the
  list no longer leaves a partial upload. The error names the channel.
- `execute_raw` with non-ASCII input raises `ValidationError` instead of `UnicodeEncodeError`.
- `spy://` URLs with a blank `file` option are rejected by the guard. OS errors while opening a
  port are wrapped in `TransportError`.
- The CLI prints library warnings as one-line `Warning:` messages. A dropped connection no longer
  dumps a multi-page traceback.
- A closed stdout pipe now exits 1 instead of 120, with no "Exception ignored" noise.
- Local file errors (`download` to a missing directory, `upload` of a directory) name the user's
  path and no longer carry an irrelevant port/baud-rate suffix.

### Documentation
- The `monitoring_session()` example no longer leaves the scanner in program mode (not
  scanning). The Program Mode section explains when program mode persists.
- Corrected the BC125AT frequency coverage (band gaps), the `on_monitor_stopped` firing rule, and
  the `download_all_channels` docstring. Added an RFC 2217 trust note.

## [2.3.4] - 2026-08-05

### Fixed
- `upload` now bounds its local-file read the same way the stdin branch already did, instead of
  gating on a one-time `os.path.getsize()` check that a file could outgrow before the read. Dropping
  the now-redundant pre-flight stat also removes the last `upload` code that ran outside
  `_handle_errors`, so a file that disappears mid-invocation produces a clean CLI error rather than
  a raw traceback. A missing path still yields Click's usage error.
- A broken stdout pipe (`download - | head`) now reports the closed pipe instead of an unrelated
  hint about the serial port and baud rate.

## [2.3.3] - 2026-08-05

### Fixed
- `download` now writes through a temporary file in the destination's directory and `os.replace()`s
  it into place, instead of reopening the destination path after the download finishes. The
  previous probe-then-write pair left a window spanning the entire 500-command download in which
  the destination could be replaced with a symlink, redirecting the final write to another file;
  `os.replace()` swaps the destination's directory entry rather than following it, so that window
  is closed. An unwritable destination still fails before the download starts, and a failed
  download now leaves no file behind at all. The written file has mode `0600`.

## [2.3.2] - 2026-08-05

### Fixed
- `ScannerMonitor` now ignores polls from a superseded generation. A thread abandoned by
  `stop()`'s join timeout could return from its blocked poll after `start()` had installed a new
  generation, then finalize or split the live generation's transmission — firing a phantom
  `on_transmission_end` and an extra `on_transmission_start` that cut one continuous transmission
  in two. A superseded generation still reports its own shutdown via `on_monitor_stopped`.
- `download` no longer truncates its destination file before the download succeeds. A
  mid-download transport failure previously left an existing backup at that path destroyed; the
  file is now written only once all 500 channels are in memory. Writability is still probed up
  front, in a non-truncating mode, so an unwritable destination still fails before the slow
  download starts rather than after it.

## [2.3.1] - 2026-07-28

### Changed
- Corrected README/CLI documentation to match actual behavior throughout (wrong CSV sample
  output, undocumented public API, two copy-paste-broken examples, an unpublishable install
  command, an inaccurate CTCSS/DCS range, `make test` now actually excludes hardware tests).
- `tests/test_docs.py` gained a second check: every name in `uniden_scanner.__all__` must appear
  in README.md, to catch this class of drift going forward.
- `Makefile`'s `test` target now runs `pytest -m "not hardware"`, matching what the README always
  claimed and what the pre-commit hook already did.
- `tests/test_hardware.py`'s socat fallback target is now overridable via `$VMODEM_TARGET`.

## [2.3.0] - 2026-07-21

### Added
- `channel` CLI command now displays CTCSS/DCS tone info (`CTCSS 100.0 Hz`, `DCS 023`, `Search`,
  `No Tone`, etc.) instead of a bare wire code.

### Fixed
- CHIRP import imports reversed receive-polarity DCS channels (`DtcsPolarity` ending in `R`)
  without a tone, with a warning, instead of silently mis-programming them with the
  normal-polarity code.
- CSV-injection escaping made bijective (round-trips correctly); malformed Hz-range
  `frequency_raw` values are now rejected instead of silently truncated.

### Changed
- CHIRP import diagnostics now go through `logging.warning` for parity with `channels_io.py`.
- `channels_io.py` extracted from `scanner.py` to keep the latter under the project's file-size
  guideline; CHIRP import size capped like CSV/JSON.

## [2.2.0] - 2026-07-21

### Fixed
- CHIRP `Tone` mode is now treated as transmit-only (no RX squelch tone programmed) instead of
  being mapped as if it were a receive tone; unsupported tone modes now warn instead of failing
  silently.
- `ScannerMonitor` status-change detection no longer treats a `signal_strength`-only change as a
  status change, avoiding a flood of spurious `on_status_change` callbacks during RSSI polling.
- `reconnect()`'s program-mode interaction documented and covered.

## [2.1.0] - 2026-07-21

### Fixed
- Bounded `send_raw` response reads at `MAX_FRAME_BYTES`; guarded against `RecursionError` on
  deeply nested JSON import; capped import file/text size before parsing.
- Bounded `ScannerMonitor`'s RSSI memory with running aggregates instead of unbounded accumulation.
- Closed a race between the monitor's poll-loop self-finalization and a concurrent `start()`.
- CHIRP import distinguishes malformed tone values from merely unsupported ones.
- Hardware test fixture no longer leaks a `socat`/`vmodem0` process when hardware is unavailable.

## [2.0.0] - 2026-07-18

Breaking release — the largest single hardening pass in the project's history, covering security,
concurrency, and input validation across the library.

### Added
- `TransportTimeoutError` (subclass of `TransportError`), exported at the package root.
- `on_monitor_stopped` lifecycle callback so consumers learn why background polling stopped.
- `ConnectionLostError` wrapping for transport-level `SerialException`s, with a deferred
  `on_connection_lost` callback fired outside the scanner lock.

### Changed (breaking)
- `SearchSettings.direction` renamed to `code_search`; `SearchDirection` enum removed.
- `SCG`/`SSG`/`CSG` bitmask polarity inverted to match the BC125AT spec (hardware-unverified,
  isolated/revertible if a real device disagrees).
- `KBP` (keypad) field order and beep-level encoding corrected per spec (same caveat).
- `BacklightMode` `AO`/`AF` wire values swapped to match reference implementations
  (bc125at-perl, bc125py) — also hardware-unverified pending confirmation.
- `SerialTransport.reconnect()` removed (not part of the `Transport` protocol).
- `upload_channels()` now returns the actual count of channels written.

### Fixed — security and robustness
- Rejected CR/LF/comma in protocol command and param framing as defense-in-depth against wire
  injection; rejected non-ASCII and control characters in channel names and device responses.
- Added a scheme allow-list to `SerialTransport` (blocks `spy://` file writes); capped
  `read_until` at 4 KiB to bound memory growth from a hostile `socket://` peer.
- Guarded CSV export against spreadsheet formula injection (OWASP CSV-injection pattern).
- Made program-mode enter/exit idempotent and lock-atomic, closing TOCTOU races between
  concurrent callers; tracked program-mode entry with a depth counter instead of a boolean.
- Fixed several monitor thread-safety issues: join/zombie handling, atomic stop-event + thread
  capture, lock-held publication of `_last_status`/`_current_tx`, and defensive snapshotting of
  `current_transmission` and transmission-start events to prevent torn cross-thread reads.
- Reclassified malformed device responses (`IndexError`/`UnicodeDecodeError`/raw `ValueError`) as
  `CommandError` throughout; capped consecutive unexpected-exception retries in the monitor loop.
- Validated channel name/delay/CTCSS unconditionally and at import time (CSV, JSON, and CHIRP);
  enforced exact bitmask lengths at the validation boundary.
- Raised the global lockout cap to the device max and made the GLF drain atomic under one lock,
  fixing cross-call cursor corruption.

### Testing
- Added MockTransport injection hooks, `FakeSerial` fixture, CLI-to-Scanner integration tests,
  and a full CTCSS/DCS table roundtrip sweep; de-flaked several monitor and CLI tests.

## [1.1.1] - 2026-04-03

### Fixed
- QA pass: security hardening, concurrency fixes, and input validation ahead of the 2.0.0 rewrite.
- Documented WIN/STS/POF/RST/BAV/EMG undocumented-command hardware test findings.
- Added `get_battery_level()` (`BAV` command).

## [1.1.0] - 2026-03-28

### Added
- Real-time scanner monitoring via the undocumented `GLG` command (`ScannerMonitor`,
  `MonitorConfig`, `TransmissionEvent`, `ScannerStatus`).

## [1.0.1] - 2026-03-22

### Fixed
- CSV import no longer crashes on empty optional fields.
- CSV import accepts human-readable CTCSS/DCS values (e.g. `"CTCSS 100.0"`), not just raw codes.
- CSV import auto-detects Hz-scale `frequency_raw` values and prefers `frequency_mhz` when present.

## [1.0.0] - 2026-03-21

First stable release.

### Added
- `status` CLI command showing every scanner setting in one view.
- Baud-rate auto-detection (`Scanner.auto_connect`), with baud rate shown in error messages.
- Hardware testing documentation and the `test-hw` Makefile target.

## [0.4.0] - 2026-03-21

### Added
- Remote serial port support (pyserial URL schemes: `socket://`, `rfc2217://`, `spy://`); port
  shown in CLI error messages.
- Hardware validation against a real UBC125XLT, fixing several wire-format bugs found in the
  process.

## [0.3.0] - 2026-03-21

### Added
- `Delay` enum and full CLI coverage for scanner settings commands (keypad, search settings,
  Close Call, channel/service/custom search groups, custom search ranges, weather alert, etc.).
- Comprehensive CLI documentation and a docs-verification test (the ancestor of
  `tests/test_docs.py`).

### Changed
- Broad pass on Pythonic patterns, typing, and CLI usability.

## [0.2.0] - 2026-03-17

### Added
- Hardware integration tests and edge-case coverage; fixed a `PRG` (program mode) bug.
- User-friendly CLI error handling.
- CHIRP CSV import for Baofeng UV-5R (and compatible) channel lists.

## [0.1.0] - 2026-03-16

Initial release: core `Scanner` class, CLI, and CSV/JSON channel import/export replacing an
earlier proof-of-concept.
