# uniden-scanner

Control your Uniden BC125AT / UBC125XLT / UBC126AT scanner from the terminal — back up
channels, tweak settings, and watch live traffic with a single command. A Python library
is also included for building your own scanner applications on top of the same protocol.

## Contents

- [Supported Models](#supported-models)
- [Getting Started](#getting-started)
- [CLI Reference](#cli-reference)
- [Remote & Virtual Serial Ports](#remote--virtual-serial-ports)
- [Python Library](#python-library)
- [Upgrading from 2.x to 3.0](#upgrading-from-2x-to-30)
- [Development](#development)
- [Requirements](#requirements)
- [License](#license)

## Supported Models

- **BC125AT** — Uniden Bearcat 125AT (North America)
- **UBC125XLT** — Uniden UBC125XLT (Europe/international)
- **UBC126AT** — Uniden UBC126AT (Australia)

All three models share the same serial protocol and are fully interchangeable from this
library's perspective.

## Getting Started

Not yet published to PyPI — install from a checkout (Python 3.11+):

```bash
git clone <this-repository-url>
cd uniden_interface
pip install -e .
```

Plug your scanner into USB, then try one of the examples below.

### Find your port

```bash
# Linux
ls /dev/ttyACM* /dev/ttyUSB*

# macOS
ls /dev/tty.usbmodem*

# Windows (PowerShell)
Get-PnpDevice -Class Ports
```

The default port is `/dev/ttyACM0`. Pass `-p PORT` to any command if yours differs.

### Example 1 — Verify the connection

```bash
uniden-scanner info
```
```
Model: BC125AT
Version: Version 1.01.00
```

### Example 2 — Back up and restore channels

```bash
# Download all 500 channels to a CSV file
uniden-scanner download backup.csv

# Edit backup.csv in a spreadsheet or text editor, then upload
uniden-scanner upload backup.csv
```

You can also import from [CHIRP](https://chirp.danplanet.com/) (Baofeng UV-5R and others):

```bash
uniden-scanner upload uv5r.csv --format chirp
```

### Example 3 — Check what's on air

```bash
uniden-scanner status
```

Shows every current scanner setting in one organised view. Add `--extended` to also
include all 10 custom search ranges.

---

## CLI Reference

`uniden-scanner [--port PORT] [--baudrate RATE] COMMAND`

| Option | Default | Description |
|--------|---------|-------------|
| `-p, --port` | `/dev/ttyACM0` | Serial port or URL (e.g. `socket://host:port`) |
| `-b, --baudrate` | auto-detect | Baud rate (probed from 115200 down to 4800 if omitted) |
| `-h, --help` | — | Show help and exit |

The `--port` option also accepts pyserial URL schemes for remote and virtual connections
(see [Remote & Virtual Serial Ports](#remote--virtual-serial-ports)):

```bash
uniden-scanner -p socket://192.168.1.10:54321 info
```

**Exit codes:** `0` on success. `2` for usage errors, reported by Click before the CLI
connects: a missing or malformed argument (including a nonexistent or directory `upload` input
path, or a non-positive `--baudrate`), or a value outside what the scanner accepts (for example
`volume 16`, `channel 501`, a group mask that isn't ten `0`/`1` characters, an all-zero
`close-call --bands`, or a frequency outside 25–512 MHz). `1` for errors found while the command
runs: transport and
scanner-reported errors, local file read/write failures, and invalid content in an `upload` file.
The message, and for device errors a `Hint:` line, go to stderr.

### `info` — Show model and firmware version

```bash
uniden-scanner info
uniden-scanner --port /dev/ttyACM0 info
```
```
Model: BC125AT
Version: Version 1.01.00
```

### `status` — Show all scanner settings

Displays every device setting in a single organized view.

```bash
# Show all settings
uniden-scanner status

# Include custom search ranges (10 additional queries)
uniden-scanner status --extended
```
```
=== Scanner Info ===
Model:    BC125AT
Firmware: Version 1.01.00
Volume:   8
Squelch:  3

=== Display & Power ===
Backlight:    off
Contrast:     8
Charge time:  14 hours

=== Keypad ===
Lock: off
Beep: on

=== Scanning ===
Priority:      off
Weather alert: off
Search delay:  2
Code search:   off

=== Close Call ===
Mode:        off
Alert beep:  off
Alert light: off
Bands:       11111

=== Groups ===
Channel groups: [1=on, 2=on, ..., 10=on]
Service groups: [1=on, 2=on, ..., 10=on]
Custom groups:  [1=on, 2=on, ..., 10=on]

=== Global Lockout ===
(none)
```

`--extended` inserts a `=== Custom Search Ranges ===` section (10 lines, one per range)
before `=== Global Lockout ===`. Note the Close Call `override` field
(`CloseCallSettings.override`) is not shown by `status` — see the `close-call` command below.

| Option | Description |
|--------|-------------|
| `-e, --extended` | Also show all 10 custom search ranges |

### `volume` — Get or set volume (0–15)

```bash
uniden-scanner volume
uniden-scanner volume 8
```

### `squelch` — Get or set squelch (0–15)

```bash
uniden-scanner squelch
uniden-scanner squelch 3
```

### `channel` — Show a channel's settings

```bash
uniden-scanner channel 1
```
```
Channel 1: Police Dispatch
  Frequency: 155.3125 MHz
  Modulation: FM
  CTCSS/DCS: None
  Delay: 2
  Lockout: off
  Priority: off
```

`CTCSS/DCS` renders one of: `None`, `CTCSS 100.0 Hz`, `DCS 23`, `Search`, `No Tone`, or
`Unknown(N)` for an out-of-table wire code. An empty channel prints `Channel N: empty`;
a channel with no name prints `Channel N: (no name)` in place of the name.

### `download` — Download all 500 channels to a file

```bash
# CSV (default)
uniden-scanner download channels.csv

# JSON
uniden-scanner download channels.json --format json

# Write to stdout instead of a file
uniden-scanner download - --format json > channels.json
```

| Option | Description |
|--------|-------------|
| `-f, --format` | `csv` (default) or `json` |

Progress is printed as channels are read (to stdout normally, or to stderr when `OUTPUT` is
`-` so it doesn't mix with the piped data). The file can be edited and re-uploaded.

### `upload` — Upload channels from a file

```bash
# From CSV
uniden-scanner upload channels.csv

# From JSON
uniden-scanner upload channels.json --format json

# From CHIRP export (Baofeng UV-5R, etc.)
uniden-scanner upload uv5r.csv --format chirp

# Read from stdin instead of a file
cat channels.csv | uniden-scanner upload -
```

| Format | `--format` value | Description |
|--------|-----------------|-------------|
| Native CSV | `csv` (default) | CSV produced by the `download` command |
| Native JSON | `json` | JSON produced by the `download` command |
| CHIRP export | `chirp` | CHIRP "common CSV" export |

| Option | Description |
|--------|-------------|
| `-f, --format` | `csv` (default), `json`, or `chirp` |
| `--skip-empty / --no-skip-empty` | Skip empty channels when uploading (default: skip) |

Use the file you downloaded, edit it, then upload. Files are capped at 8 MiB (see
[CSV Format](#csv-format) below); this applies to `-` (stdin) too, measured in bytes.

### `set-channel INDEX [OPTIONS]` — Modify a channel's settings

Reads the channel, applies the specified changes, and writes it back. Only the options you provide are changed.

```bash
# Set frequency and name
uniden-scanner set-channel 1 --frequency 155.3125 --name "Police Dispatch"

# Change modulation and enable priority
uniden-scanner set-channel 5 --modulation NFM --priority

# Disable lockout
uniden-scanner set-channel 10 --no-lockout
```

| Option | Description |
|--------|-------------|
| `--frequency MHZ` | Frequency in MHz |
| `--name TEXT` | Channel name (max 16 characters) |
| `--modulation` | `AUTO`, `AM`, `FM`, or `NFM` |
| `--ctcss-dcs CODE` | CTCSS/DCS wire code as a raw integer — `0` (none), `64`-`113` (CTCSS), `127` (search), `128`-`231` (DCS), or `240` (no tone). Display strings like `"CTCSS 100.0"` are accepted by CSV import (see [CSV Format](#csv-format)) but not by this flag. |
| `--delay` | `-10`, `-5`, `0`, `1`, `2`, `3`, `4`, or `5` seconds |
| `--lockout / --no-lockout` | Lock out channel from scanning |
| `--priority / --no-priority` | Mark channel as priority |

### `delete-channel INDEX` — Delete a channel

```bash
uniden-scanner delete-channel 42
```

### `clear-memory` — Clear all 500 channels

```bash
# Prompts for confirmation
uniden-scanner clear-memory

# Skip confirmation
uniden-scanner clear-memory --yes
```

### `backlight [MODE]` — Get or set backlight mode

```bash
uniden-scanner backlight
uniden-scanner backlight keypress
```

Modes: `off`, `on`, `keypress`, `squelch`, `key-squelch`

> **⚠ Unverified on hardware:** the wire values for `off`/`on` (`AF`/`AO`)
> were swapped to match two independent reference implementations
> (bc125at-perl, bc125py), which define `AO` = Always On and `AF` = Always
> oFf — the opposite of this library's original mapping. This has **not**
> yet been confirmed against a real scanner. If `backlight off` turns the
> backlight on (or vice versa) on your device, please open an issue —
> the fix is a one-line revert in `models.py`'s `BacklightMode` enum.

### `contrast [LEVEL]` — Get or set display contrast (1–15)

```bash
uniden-scanner contrast
uniden-scanner contrast 10
```

### `charge-time [HOURS]` — Get or set battery charge time (1–16)

```bash
uniden-scanner charge-time
uniden-scanner charge-time 14
```

### `priority [MODE]` — Get or set priority mode

```bash
uniden-scanner priority
uniden-scanner priority plus-on
```

Modes: `off`, `on`, `plus-on`, `do-not-disturb`

### `weather-alert [STATE]` — Get or set weather alert priority

```bash
uniden-scanner weather-alert
uniden-scanner weather-alert on
```

States: `on`, `off`

### `keypad [OPTIONS]` — Get or set keypad lock and beep

```bash
uniden-scanner keypad
uniden-scanner keypad --lock --no-beep
```

| Option | Description |
|--------|-------------|
| `--lock / --no-lock` | Enable or disable keypad lock |
| `--beep / --no-beep` | Enable or disable keypad beep |

### `search-settings [OPTIONS]` — Get or set search settings

```bash
uniden-scanner search-settings
uniden-scanner search-settings --delay 2 --code-search
```

| Option | Description |
|--------|-------------|
| `--delay` | `-10`, `-5`, `0`, `1`, `2`, `3`, `4`, or `5` seconds |
| `--code-search / --no-code-search` | Enable or disable CTCSS/DCS tone search |

### `close-call [OPTIONS]` — Get or set Close Call settings

```bash
uniden-scanner close-call
uniden-scanner close-call --mode priority --beep
uniden-scanner close-call --bands 11111
```

| Option | Description |
|--------|-------------|
| `--mode` | `off`, `priority`, or `do-not-disturb` |
| `--beep / --no-beep` | Enable or disable alert beep |
| `--light / --no-light` | Enable or disable alert light |
| `--bands` | 5-char bitmask (e.g. `11111`) |

There is no `--override` flag for `CloseCallSettings.override` (the device-side Close Call
override bit). The CLI always preserves its current value when writing other fields. Set it
through the Python library (`CloseCallSettings(override=...)`) if needed.

### `channel-groups [MASK]` — Get or set channel group bitmask

```bash
uniden-scanner channel-groups
uniden-scanner channel-groups 1111100000
```

The mask is a 10-character string of `0` and `1`. At least one group must be
enabled. A malformed mask is rejected before connecting, with exit code 2.

### `service-groups [MASK]` — Get or set service search group bitmask

```bash
uniden-scanner service-groups
uniden-scanner service-groups 1111111111
```

Same format as `channel-groups`.

### `custom-groups [MASK]` — Get or set custom search group bitmask

```bash
uniden-scanner custom-groups
uniden-scanner custom-groups 1100000000
```

Same format as `channel-groups`.

### `custom-search INDEX [LOW HIGH]` — Get or set custom search frequency range

```bash
# Show range 1
uniden-scanner custom-search 1

# Set range 1 to 144-148 MHz
uniden-scanner custom-search 1 144.0000 148.0000
```

`INDEX` must be 1-10. Both `LOW` and `HIGH` must be provided together (in MHz), or omitted to
show the current range. `LOW` must not exceed `HIGH`. Values are checked before connecting.

### `lockout` — Manage global frequency lockout list

```bash
uniden-scanner lockout list
uniden-scanner lockout add 155.0000
uniden-scanner lockout remove 155.0000
```

| Sub-command | Description |
|-------------|-------------|
| `lockout list` | Show all locked-out frequencies |
| `lockout add FREQ` | Add a frequency (MHz) to the lockout list |
| `lockout remove FREQ` | Remove a frequency (MHz) from the lockout list |

`FREQ` must be 25–512 MHz. The confirmation echoes it normalised to four decimals (e.g.
`155.0000`).

### Importing from CHIRP (Baofeng UV-5R)

[CHIRP](https://chirp.danplanet.com/) is a popular open-source radio programming tool. You can
export channel lists from a Baofeng UV-5R (or other compatible radio) and upload them directly to
your BC125AT scanner.

**Step 1 — Export from CHIRP:**

In CHIRP, go to **File → Export Data → Export to common CSV format** and save the file (e.g. `uv5r.csv`).

**Step 2 — Upload to scanner:**

```bash
uniden-scanner upload uv5r.csv --format chirp
```

**What gets mapped:**

| CHIRP field | Scanner field | Notes |
|-------------|--------------|-------|
| `Name` | Name | Truncated to 16 characters |
| `Frequency` | Frequency | MHz → scanner format. Values finer than 100 Hz (6.25/8.33 kHz rasters) are truncated to 100 Hz with a warning |
| `Mode` | Modulation | FM→FM, NFM→NFM, AM→AM, other→AUTO |
| `TSQL`/`cToneFreq` | CTCSS/DCS | "TSQL" decode/squelch tones mapped to wire codes |
| `Tone`/`rToneFreq` | *(none)* | Transmit-only encode tone — no RX squelch programmed; `rToneFreq` ignored, imported without tone |
| `DTCS`/`DtcsCode`/`DtcsPolarity` | CTCSS/DCS | Normal-polarity codes mapped to wire codes; reversed RX polarity (i.e. `DtcsPolarity`'s second character is `R`, as in `NR`/`RR`) unsupported, imported without tone |
| `Skip` | Lockout | `"S"` → locked out of scan |

Any other `Tone` mode value (`Cross`, `TSQL-R`, etc.) — or a malformed `cToneFreq`/`DtcsCode` —
is logged as a warning and the channel is imported with no tone rather than rejected.

**What gets dropped:** TX offset, duplex, TX power, tuning step, `Location`, comments, and digital
call fields — these have no equivalent on the BC125AT receive-only scanner. Imported channels are
renumbered sequentially starting at 1 (CHIRP's `Location` index is not preserved), `delay` is
always set to 2 seconds, and `priority` is always `False` — set these afterward with
`set-channel` if needed.

**Out-of-range frequencies:** The UV-5R covers 136–174 MHz and 400–520 MHz; the BC125AT/UBC125XLT
receive 25–54, 108–174, 225–380 and 400–512 MHz (Uniden spec). Import validation checks only the
outer 25–512 MHz bounds, so channels in the band gaps are accepted. How the device handles them is
unverified. Any CHIRP channel outside 25–512 MHz is skipped with a logged warning (printed by the CLI as a `Warning: ...`
line; in your own code it is visible only if you configure logging, see [Logging](#logging)).
A summary line (`"CHIRP import: N imported, M skipped"`) is logged if any rows were skipped.
Import is capped at 500 channels, with excess rows dropped and a warning logged.

### CSV Format

```csv
index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority
1,Police,155.3125,1553125,FM,0,2,False,False
2,Fire,154,1540000,NFM,76,2,False,True
```

`frequency_mhz` is written by `Decimal` division and drops trailing zeros (`154.0000` exports
as `154`, not `154.0000`) — both are accepted on import. `ctcss_dcs` accepts either a raw wire
code (`76`) or a display string like `"CTCSS 100.0"` / `"DCS 023"` / `"None"` on import (`CTCSS 100`,
`CTCSS 100.0` and `CTCSS 100.0 Hz` are all accepted, with a case-insensitive `Hz` suffix) (see
[`ctcss_dcs.py`](src/uniden_scanner/ctcss_dcs.py)); export always writes the raw code.
`lockout`/`priority` accept `true`/`1`/`yes` case-insensitively as well as `True`/`False` on
import. On import, `frequency_mhz` takes precedence over `frequency_raw` when both are present;
`frequency_raw` values above the normal raw range are auto-detected as Hz and converted (must be
a multiple of 100, or the row is rejected). Rows beyond 500 channels are dropped with a warning,
and a duplicate `index` is logged as a warning rather than a hard failure. CSV and CHIRP import
accept LF, CRLF or bare-CR line endings and a leading UTF-8 BOM (as written by Excel's "CSV UTF-8");
JSON import accepts a leading BOM too.

Channel names starting with `=`, `+`, `-`, `@`, a tab, or a carriage return are exported with a
leading apostrophe (undone on import) as a CSV-injection guard, per OWASP recommendations — most
spreadsheet apps treat a leading `'` as a text marker and hide it in the cell display, so this is
invisible in normal use, but the raw CSV bytes (and this library's own re-import) do see it.

Import files are capped at 8 MiB via the CLI (`upload`) and 16 MiB when calling the library's
`import_channels_csv()` / `import_channels_json()` / `import_channels_chirp_csv()` directly —
far more than a full 500-channel list requires, but a guard against pathological input.

---

## Remote & Virtual Serial Ports

The `--port` option accepts any [pyserial URL handler](https://pyserial.readthedocs.io/en/latest/url_handlers.html) in addition to local device paths. This enables remote scanner access without installing extra tools on the client.

### Direct TCP socket (simplest)

Expose the scanner's serial port as a TCP socket on the server, then connect from any machine on the network.

**Server** (machine with the scanner connected via USB):

```bash
socat tcp-l:54321,reuseaddr /dev/ttyACM0,b9600,raw,echo=0
```

**Client** (any machine on the network):

```bash
uniden-scanner -p socket://192.168.1.10:54321 info
```

No socat or other tools needed on the client — pyserial's `socket://` handler connects directly.

To keep the server running after a client disconnects, wrap it in a restart loop or a systemd unit. Do **not** use socat's `fork` option — the serial port is single-client and `fork` causes races.

### Secure remote access (SSH tunnel)

For access over the internet or untrusted networks, wrap the TCP socket in an SSH tunnel.

**Server** — run the same socat command as above (listening on localhost only):

```bash
socat tcp-l:54321,reuseaddr,bind=127.0.0.1 /dev/ttyACM0,b9600,raw,echo=0
```

**Client** — open an SSH tunnel, then connect through it:

```bash
ssh -L 54321:127.0.0.1:54321 user@server -N &
uniden-scanner -p socket://127.0.0.1:54321 info
```

### RFC 2217 with ser2net

[ser2net](https://github.com/cminyard/ser2net) is a purpose-built serial-to-network proxy that supports RFC 2217 baud rate negotiation.

**Server** — install ser2net and configure:

```yaml
# /etc/ser2net.yaml
connection: &scanner
  accepter: tcp,2217
  connector: serialdev,/dev/ttyACM0,9600n81,local
  options:
    kickolduser: true
```

```bash
sudo systemctl start ser2net
```

**Client:**

```bash
uniden-scanner -p rfc2217://192.168.1.10:2217 info
```

RFC 2217 negotiates serial parameters (baud rate, data bits, parity) over the network, so the client's `--baudrate` flag is forwarded to the remote serial port.

pyserial's RFC 2217 client buffers inbound data in an unbounded queue, so connect only to trusted
RFC 2217 servers. `socket://` does not have this issue.

### Debugging serial traffic

Use pyserial's `spy://` wrapper to log all bytes sent and received:

```bash
# Log traffic to stderr while using a local port
uniden-scanner -p spy:///dev/ttyACM0 info

# Log traffic through a remote connection
uniden-scanner -p spy://socket://192.168.1.10:54321 info
```

For verbose remote debugging, add socat's debug flags on the **server** side only:

```bash
socat -d -d -v -x tcp-l:54321,reuseaddr /dev/ttyACM0,b9600,raw,echo=0
```

This logs hex dumps of all traffic on the server. Remove `-d -d -v -x` for production use.

---

## Python Library

The library exposes the full BC125AT protocol (24 commands) plus real-time monitoring via
the undocumented GLG command. Use it to build custom scanner tools, logging systems, or
integrations.

### Quick Start

```python
from uniden_scanner import Scanner

with Scanner.connect("/dev/ttyACM0") as s:
    print(s.get_model())      # "BC125AT"
    print(s.get_version())     # "Version 1.01.00"

    # Volume and squelch (no program mode needed)
    s.set_volume(8)
    s.set_squelch(3)

    # Channel operations (auto-enters program mode)
    ch = s.get_channel(1)
    print(f"{ch.name}: {ch.frequency} MHz")

    # Bulk download
    channels = s.download_all_channels()

    # Export to CSV or JSON
    csv_text = s.export_channels_csv(channels)
    json_text = s.export_channels_json(channels)
```

### Real-Time Monitoring

The library supports real-time scanner monitoring via the undocumented GLG command
(confirmed working on UBC125XLT firmware v1.00.06). This lets you detect
transmissions, read the current frequency, and get channel info — all without
interrupting scanning.

#### One-off status check

```python
from uniden_scanner import Scanner

with Scanner.auto_connect("/dev/ttyACM0") as s:
    status = s.get_status()
    if status.is_receiving:
        print(f"Receiving on {status.frequency} MHz")
        print(f"Channel: {status.channel_number} ({status.channel_name})")
        print(f"Modulation: {status.modulation}")
    else:
        print("Scanning...")
```

#### Continuous monitoring with callbacks

```python
from uniden_scanner import Scanner, ScannerMonitor, MonitorConfig

scanner = Scanner.auto_connect("/dev/ttyACM0")

def on_start(event):
    print(f"TX started: {event.frequency} MHz CH{event.channel_number}")

def on_end(event):
    print(f"TX ended after {event.duration_seconds:.1f}s")

config = MonitorConfig(poll_interval=0.1)
monitor = ScannerMonitor(scanner, config)
# Assign callbacks BEFORE start()/__enter__ — the polling thread begins
# immediately on entry, so callbacks assigned afterward can miss early events.
monitor.on_transmission_start = on_start
monitor.on_transmission_end = on_end
with monitor:
    # Main thread does other work while monitor polls in background
    import time; time.sleep(60)

# monitor.stop() (called by __exit__ above) must happen before scanner.close() —
# a poll still in flight when the scanner closes surfaces as a broken connection
# via on_monitor_stopped rather than a clean shutdown.
scanner.close()
```

#### ScannerStatus fields

`ScannerStatus` is a frozen (immutable) dataclass. Fields marked *(property)* are derived, not
stored.

| Field | Type | Description |
|-------|------|-------------|
| `frequency` | `Frequency` | Current RX frequency (empty if scanning) |
| `modulation` | `Modulation` | AM / FM / NFM |
| `attenuation` | `bool` | RF attenuation on/off |
| `ctcss_dcs` | `int` | CTCSS/DCS wire code — `0` (none), `64`-`113` (CTCSS), `127` (search), `128`-`231` (DCS), or `240` (no tone) |
| `channel_name` | `str` | Channel display name |
| `squelch_open` | `bool` | True = receiving a transmission |
| `muted` | `bool` | True = audio muted |
| `channel_number` | `int` | Channel index |
| `signal_strength` | `int \| None` | RSSI 0-1023. Always `None` from `get_status()` — only populated when a `ScannerMonitor` is running with `include_signal_strength=True` |
| `is_receiving` *(property)* | `bool` | `squelch_open and not frequency.is_empty` |
| `is_scanning` *(property)* | `bool` | `frequency.is_empty` — **not** the logical complement of `is_receiving`; a closed squelch on a non-empty frequency is neither |

#### TransmissionEvent fields

`TransmissionEvent` is a mutable dataclass — the object handed to `current_transmission` is a
point-in-time snapshot, but the instance passed to `on_transmission_end` is already final.

| Field | Type | Description |
|-------|------|-------------|
| `started_at` | `datetime` | UTC timestamp of transmission start |
| `ended_at` | `datetime \| None` | UTC timestamp of end (None while active) |
| `duration_seconds` | `float` | Total transmission duration |
| `frequency` | `Frequency` | Frequency of the transmission |
| `modulation` | `Modulation` | Modulation type |
| `ctcss_dcs` | `int` | CTCSS/DCS code |
| `channel_name` | `str` | Channel name |
| `channel_number` | `int` | Channel index |
| `peak_signal_strength` | `int \| None` | Peak RSSI during transmission |
| `mean_signal_strength` | `float \| None` | Mean RSSI during transmission |
| `is_active` *(property)* | `bool` | `ended_at is None` |

#### MonitorConfig fields

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `poll_interval` | `float` | `0.2` | Seconds between GLG polls |
| `include_signal_strength` | `bool` | `False` | Also poll PWR each cycle for RSSI data |
| `squelch_debounce` | `float` | `0.0` | Seconds to wait before declaring a transmission ended, to ignore brief squelch flutter at transmission edges |

#### Connection resilience

```python
scanner = Scanner.auto_connect("/dev/ttyACM0")

# Health check
if not scanner.ping():
    scanner.reconnect()

# Connection-lost callback
scanner.on_connection_lost = lambda err: print(f"Lost connection: {err}")
```

`on_connection_lost` is typed `Callable[[ConnectionLostError], None]` and fires only
for `ConnectionLostError`. A plain timeout does not trigger it. A callback written to accept
`TransportError` still type-checks. It fires after the internal scanner lock is fully
released, not synchronously at the point of failure, so it can run slightly after the call
that detected the loss has already raised.

#### Snapshot and restore

```python
# Save/restore scanner config around a monitoring session
with scanner.monitoring_session():
    with scanner.program_mode():
        scanner.set_close_call(aggressive_settings)
    scanner.set_squelch(2)  # VOL/SQL don't need program mode
    # ... monitor ...
# Original settings restored automatically
```

`monitoring_session(include_channels=False)` wraps `snapshot()`/`restore()`. By default
`snapshot()` captures every setting *except* the 500 channels (pass `include_channels=True` to
include them — this issues 500 additional read commands) and never captures the global lockout
frequency list (`GLF`), so restoring a snapshot does not undo `lock_frequency()`/
`unlock_frequency()` calls made during the session. Both `snapshot(progress_callback=None)` and
`restore(snap, progress_callback=None)` accept a `Callable[[int, int], None]` for progress
reporting when channels are included, same shape as `download_all_channels`/`upload_channels`
below.

#### Channel lookup utilities

```python
from uniden_scanner import (
    Frequency,
    find_channels_by_frequency,
    find_channels_in_range,
    build_frequency_index,
)

channels = scanner.download_all_channels()

# Exact-match lookup by frequency
matches = find_channels_by_frequency(channels, status.frequency)

# Range lookup
low = Frequency.from_mhz("144.0")
high = Frequency.from_mhz("148.0")
in_band = find_channels_in_range(channels, low, high)

# O(1) lookup by frequency raw value
index = build_frequency_index(channels)
ch = index.get(status.frequency.raw)
```

#### Raw protocol access

```python
# Try undocumented commands
fields = scanner.execute_raw("GLG")

# send_raw requires an ASCII response with no control characters — STS's binary
# reply does not qualify (see the STS section below for how to read it instead)
response = scanner.send_raw("BAV\r")
```

`execute_raw(command, params)` rejects `\r`/`\n` in the command and `\r`/`\n`/`,` in each
param, and any non-ASCII character in the command or a param, with `ValidationError` — a comma is
only illegal in a *param*, not the command itself.
`send_raw(data)` writes raw ASCII bytes (max 256 chars) and decodes the response as ASCII,
raising `CommandError` on non-ASCII or control-character bytes in the reply.

#### Undocumented commands — hardware test results

The following undocumented commands have been tested on a real UBC125XLT
(firmware v1.00.06) connected via TCP socket:

| Command | Status | Response | Notes |
|---------|--------|----------|-------|
| **GLG** | Working | `GLG,<freq>,<mod>,<att>,<ctcss>,,,<name>,<sql>,<mute>,,<chan>` | Real-time scanner status. Returns empty fields while scanning, populated fields when stopped on a frequency. Frequency uses the same 8-digit raw format as CIN. ~75 ms round-trip over TCP. |
| **PWR** | Working | `PWR,<rssi>,<freq>` | Signal strength (0-1023 uncalibrated A/D) and current frequency. Returns data even when squelch is closed. |
| **WIN** | **DANGEROUS** | `WIN,<level>,<freq>` (continuous stream) | Starts a **permanent continuous stream** of signal level + frequency data. Once sent, the scanner ignores all other commands until power-cycled or the serial connection is physically reset. Signal level ranges ~86-89 (noise floor) to 96-100+ (active signal). **Do not use** — it will lock up the serial port. |
| **STS** | Working | Binary (134 bytes) | LCD display dump: 6 rows × 16 chars of display content including channel name, frequency, icons (non-ASCII), and status flags. See detailed analysis below. |
| **BAV** | Working | `BAV,<value>` | Battery/power level indicator. Returns 13-14 on USB power (no batteries). Safe to poll. |
| **POF** | **DANGEROUS** | `POF,OK` | **Power-off command** (confirmed). Scanner plays a shutdown beep and turns off. Requires physical power button to restart. |
| **EMG** | Not supported | `ERR` | Returns ERR over direct USB. Earlier TCP test that caused a shutdown was likely a coincidence (POF in the same batch). |
| **RST** | Not supported | `ERR` | Returns ERR over both USB and TCP. |
| **MSI** | Not supported | `ERR` | Command not recognized by this scanner. |

##### GLG field layout (confirmed on UBC125XLT)

```
GLG,<FRQ>,<MOD>,<ATT>,<CTCSS_DCS>,<NAME1>,<NAME2>,<NAME3>,<SQL>,<MUT>,<TAG>,<CHAN>
     │      │     │       │           │       │       │       │     │     │     │
     │      │     │       │           │       │       │       │     │     │     └─ Channel number
     │      │     │       │           │       │       │       │     │     └─ (empty on BC125AT)
     │      │     │       │           │       │       │       │     └─ Mute: 0=off, 1=muted
     │      │     │       │           │       │       │       └─ Squelch: 0=closed, 1=open
     │      │     │       │           │       │       └─ Channel name
     │      │     │       │           │       └─ (empty on BC125AT)
     │      │     │       │           └─ (empty on BC125AT)
     │      │     │       └─ CTCSS/DCS wire code (0, 64-113, 127, 128-231, or 240)
     │      │     └─ Attenuation (empty or "1")
     │      └─ Modulation: AM, FM, NFM
     └─ Frequency in raw format (8-digit, same as CIN: 04460062 = 446.0062 MHz)
```

When the scanner is actively scanning (no signal detected), all fields are empty:
`GLG,,,,,,,,,,,`

##### Polling performance

Measured on UBC125XLT via TCP socket (`socket://`):

- Single GLG round-trip: ~75 ms
- 100 consecutive GLG calls: 0 errors
- Recommended `poll_interval`: 0.1–0.2 seconds (allows margin above the ~75 ms floor)

##### WIN command — warning

The WIN command starts an **unstoppable continuous stream** of signal level readings.
Once sent, the scanner outputs `WIN,<level>,<freq>\n` repeatedly at high speed and
**ignores all subsequent commands**. The only recovery is to power-cycle the scanner
or physically reset the serial connection. This command should not be used in normal
operation. It was tested and confirmed dangerous on UBC125XLT firmware v1.00.06.

Observed signal levels:
- **86-89**: Noise floor (scanning, no signal)
- **90-95**: Weak signal / squelch threshold area
- **96-100+**: Active reception (stopped on a transmission)

##### STS command — display content dump

STS returns a 134-byte response containing the scanner's current LCD display content.
The response is structured as 6 display rows of 16 characters each (matching the
UBC125XLT's dot-matrix LCD), separated by paired comma delimiters, plus trailing
status flags.

```
STS,<mode>,<row1>,,<row2>,,<row3>,,<row4>,,<row5>,,<row6>,,<flags...>\r
```

| Field | Content | Example |
|-------|---------|---------|
| `[0]` | Echo | `STS` |
| `[1]` | Mode/state flags (6 chars) | `011000` |
| `[2]` | Row 1: top icon bar (16 bytes, non-ASCII) | Signal/mode icons |
| `[4]` | Row 2: channel name (16 chars, padded) | `PMR01 Simplex   ` |
| `[6]` | Row 3: channel + frequency (16 chars) | `CH001  446.0062 ` |
| `[8]` | Row 4: bottom icon bar (16 bytes, mixed) | CTCSS/delay/lockout icons |
| `[10]` | Row 5: additional icons (16 bytes) | Mostly spaces + 2 icon bytes |
| `[12]` | Row 6: icons + group number (16 bytes) | Icon bytes + `1` + spaces |
| `[14-22]` | Status flags | `0,1,0,0,,,0,,0` |

The status flags at the end correspond to GLG fields: `[14]`=squelch (0=closed,
1=open), `[15]`=mute (0=off, 1=muted). Non-ASCII bytes (0x80-0xFF) in the display
rows represent custom LCD characters for icons like signal bars, battery level, lock,
and mode indicators.

Because STS contains non-ASCII bytes, it cannot be used with `execute_raw()` (which
uses ASCII decoding). Access it via a raw socket connection instead.

##### BAV command — battery/power level

BAV returns a single integer representing power level (e.g. `BAV,13`). On USB
power with no batteries installed, the value fluctuates between 13-14. Safe to
poll. May be useful for monitoring battery state in portable setups.

### Logging

The library logs through the standard `logging` module, under the `uniden_scanner` logger (one
child logger per module, such as `uniden_scanner.chirp`). As recommended for libraries, the
package attaches a `logging.NullHandler`, so nothing is printed unless your application
configures logging. To see import warnings (skipped CHIRP rows, duplicate CSV indexes, rows
past 500) and monitor or connection errors, configure logging, for example
`logging.basicConfig(level=logging.WARNING)`, or attach a handler to
`logging.getLogger("uniden_scanner")`. Monitor failures are also reported through
`on_monitor_stopped`. The `uniden-scanner` CLI installs its own handler and prints these
records as `Warning: ...` lines (`Error: ...` for error-level records) on stderr.

### API Reference

#### Scanner

| Method | Description |
|--------|-------------|
| `Scanner.connect(port, baudrate=9600, timeout=2.0)` | Connect via serial port at a specific baud rate |
| `Scanner.auto_connect(port, timeout=2.0)` | Auto-detect baud rate and connect |
| `close()` | Close connection (exits program mode if active) |
| `program_mode()` | Context manager for explicit program mode batching |
| `exit_program_mode()` | Force-exit program mode unconditionally; logs a warning if any `program_mode()` context is still open |
| `in_program_mode` | Property — whether the library believes the scanner is currently in program mode |
| `baudrate` | Property — the connected baud rate |
| `get_model()` / `get_version()` | Scanner info |
| `get_volume()` / `set_volume(0-15)` | Volume control |
| `get_squelch()` / `set_squelch(0-15)` | Squelch control |
| `get_status()` | Real-time scanner status via GLG (undocumented). `signal_strength` is always `None` here |
| `get_signal_strength()` | Returns `tuple[int, Frequency] \| None` via PWR (undocumented, may not be supported). Propagates `TransportTimeoutError` rather than returning `None` on timeout |
| `get_battery_level()` | Returns `int \| None` via BAV (undocumented). Also propagates `TransportTimeoutError` rather than returning `None` |
| `ping()` | Health check — returns True if scanner responds |
| `reconnect()` | Close and reopen connection |
| `snapshot(include_channels=False, progress_callback=None)` / `restore(snap, progress_callback=None)` | Capture/restore scanner configuration. Channels excluded by default; global lockout frequencies (`GLF`) are never captured |
| `monitoring_session(include_channels=False)` | Context manager: snapshot on enter, restore on exit |
| `execute_raw(cmd, params)` | Send arbitrary command, return parsed fields. Raises `ValidationError` if the command contains `\r`/`\n`, if any param contains `\r`/`\n`/`,`, or if the command or any param contains non-ASCII characters |
| `send_raw(data)` | Write raw bytes (ASCII, max 256 chars), return raw response (raises `CommandError` if the response isn't clean ASCII) |
| `get_channel(index)` / `set_channel(ch)` | Channel read/write. `get_channel` raises `CommandError` if the reply is for a different index or malformed (input is drained before the next command) |
| `delete_channel(index)` | Delete a channel |
| `get_backlight()` / `set_backlight(mode)` | Backlight mode |
| `get_charge_time()` / `set_charge_time(hrs)` | Battery charge time |
| `get_contrast()` / `set_contrast(1-15)` | Display contrast |
| `get_keypad()` / `set_keypad(settings)` | Keypad lock/beep |
| `get_priority()` / `set_priority(mode)` | Priority mode |
| `get_channel_group()` / `set_channel_group(g)` | Channel groups |
| `get_search_settings()` / `set_search_settings(s)` | Search settings |
| `get_close_call()` / `set_close_call(settings)` | Close Call |
| `get_service_search_group()` / `set_service_search_group(g)` | Service search |
| `get_custom_search_group()` / `set_custom_search_group(g)` | Custom search groups |
| `get_custom_search_range(i)` / `set_custom_search_range(r)` | Custom search ranges. `get_custom_search_range` raises `CommandError` if the reply is for a different index or malformed (input is drained before the next command) |
| `get_weather_alert()` / `set_weather_alert(bool)` | Weather alert |
| `get_global_lockout_frequencies()` | List locked frequencies |
| `lock_frequency(freq)` / `unlock_frequency(freq)` | Frequency lockout |
| `clear_all_memory()` | Erase all channels |
| `download_all_channels(progress_callback=None)` | Bulk download 500 channels. `progress_callback` is `Callable[[int, int], None]` (current, total). Raises `CommandError` if a reply is for a different index or malformed (input is drained before the next command) |
| `upload_channels(channels, skip_empty=True, progress_callback=None)` | Bulk upload channels, returns the `int` count actually written. Validates all channels before the first write |
| `export_channels_csv(channels)` | Export to CSV string — `@staticmethod`, no connection needed |
| `export_channels_json(channels)` | Export to JSON string — `@staticmethod`, no connection needed |
| `import_channels_csv(text)` | Import from CSV — `@staticmethod`, no connection needed |
| `import_channels_json(text)` | Import from JSON — `@staticmethod`, no connection needed |
| `import_channels_chirp_csv(text)` | Import from CHIRP CSV export — `@staticmethod`, no connection needed |

The five `*_channels_*` import/export methods are `@staticmethod` — call them as
`Scanner.export_channels_csv(channels)` without a live connection, e.g. to convert files
offline.

Also on `Scanner`: `on_connection_lost` — a `Callable[[ConnectionLostError], None] | None` callback
(see [Connection resilience](#connection-resilience) above).

#### Exceptions

All exceptions inherit from `UnidenError`, so `except UnidenError:` catches everything the library raises.

| Exception | Raised when |
|-----------|-------------|
| `CommandError` | Scanner returned `ERR`, or the response was malformed or out of step (desync: wrong echoed command/index, non-ASCII or control characters) |
| `CommandNotAvailableError` | Scanner returned `NG` — command not available in the current mode |
| `ProgramModeError` | Entering or exiting program mode failed |
| `ValidationError` | Input failed validation before being sent to the scanner (bad frequency, oversized import file, malformed channel name, etc.) |
| `TransportError` | Communication transport failure |
| `ConnectionLostError` | Connection was lost (e.g. USB disconnect) — subclass of `TransportError` |
| `TransportTimeoutError` | Read timed out with no response — subclass of `TransportError` |

#### ScannerMonitor

| Method/Property | Description |
|----------------|-------------|
| `ScannerMonitor(scanner, config)` | Create monitor with optional `MonitorConfig` |
| `start()` | Start background polling thread. Returns `True` if a new thread was started, `False` if a healthy one was already running |
| `stop()` | Stop polling and wait (5 s bound) for the thread, including one that already ended on its own and its `on_monitor_stopped` callback |
| `on_transmission_start` | Callback: `(TransmissionEvent) -> None` |
| `on_transmission_end` | Callback: `(TransmissionEvent) -> None` |
| `on_status_change` | Callback: `(ScannerStatus) -> None`, fired whenever polled status changes (`signal_strength` excluded from the comparison) |
| `on_monitor_stopped` | Callback: `(Exception \| None) -> None`, fired once per poll thread when it exits (a thread superseded by a later `start()` also reports) — the only signal that the background thread died. Argument is `None` for a clean `stop()`, or the exception that ended the loop |
| `status` | Last polled `ScannerStatus`, or `None` before the first poll |
| `is_running` | True if polling thread is active |
| `is_receiving` | True if scanner is receiving |
| `current_transmission` | In-progress `TransmissionEvent` snapshot, or `None` |

#### Program Mode

Commands that modify scanner settings auto-enter program mode. For batching:

```python
with scanner.program_mode():
    scanner.set_channel(ch1)
    scanner.set_channel(ch2)
    scanner.set_channel(ch3)
# Exits program mode automatically
```

Program-mode getters and setters called outside a `program_mode()` block leave the scanner in
program mode (the display shows "Remote Mode" and scanning stops) until `exit_program_mode()`,
`close()`, or the end of a `program_mode()` block. Wrap them in `program_mode()` when scanning
should resume.

#### Frequency

```python
from uniden_scanner import Frequency

f = Frequency.from_mhz("155.3125")
print(f.raw)           # 1553125 — raw wire value (Hz / 100)
print(f.mhz)            # Decimal('155.3125')
print(f.wire_format)    # '01553125' — 8-digit zero-padded wire string
print(f.is_empty)       # False
print(str(f))            # '155.3125' — __str__ always pads to 4 decimal places
print(str(Frequency.from_mhz("154")))  # '154.0000' — unlike str(f.mhz), which gives '154'
```

`Frequency` is a frozen dataclass wrapping a single `raw: int` field; the constructor accepts
`Frequency(raw=1553125)` directly as well as `Frequency.from_mhz(...)`. Note the asymmetry: CSV
export uses `str(f.mhz)` (bare `Decimal`, trailing zeros dropped — see [CSV Format](#csv-format)),
while `__str__`/`print(f)` always shows 4 decimals.

#### Channel and setting dataclasses

Most `get_*`/`set_*` methods above exchange one of these dataclasses. All are regular
(mutable) `@dataclass`es unless noted.

`Channel` — passed to `get_channel()`/`set_channel()` and every import/export function:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `index` | `int` | required | 1-500 |
| `name` | `str` | `""` | Max 16 ASCII chars, no commas/control chars |
| `frequency` | `Frequency` | empty | See [Frequency](#frequency) above |
| `modulation` | `Modulation` | `AUTO` | |
| `ctcss_dcs` | `int` | `0` | Wire code — see [CTCSS/DCS](#set-channel-index-options--modify-a-channels-settings) |
| `delay` | `Delay` | `TWO` | |
| `lockout` | `bool` | `False` | |
| `priority` | `bool` | `False` | |
| `is_empty` *(property)* | `bool` | — | `frequency.is_empty` |

`CloseCallSettings` — `get_close_call()`/`set_close_call()`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mode` | `CloseCallMode` | `OFF` | |
| `alert_beep` | `bool` | `False` | |
| `alert_light` | `bool` | `False` | |
| `bands` | `list[bool]` | 5 × `True` | Band enable flags |
| `override` | `bool` | `False` | Device-side override bit; no CLI flag (see [`close-call`](#close-call-options--get-or-set-close-call-settings) above) |

`SearchSettings` — `get_search_settings()`/`set_search_settings()`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `delay` | `Delay` | `TWO` | |
| `code_search` | `bool` | `False` | CTCSS/DCS tone search on/off |

`KeypadSettings` — `get_keypad()`/`set_keypad()`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `lock` | `bool` | `False` | |
| `beep` | `bool` | `True` | |

`CustomSearchRange` — `get_custom_search_range()`/`set_custom_search_range()`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `index` | `int` | `1` | 1-10 |
| `lower` | `Frequency` | empty | |
| `upper` | `Frequency` | empty | |

`ChannelGroup`, `ServiceSearchGroup`, `CustomSearchGroup` — each a single field,
`groups: list[bool]` (10 × `True` default), for `get_channel_group()`/`get_service_search_group()`/
`get_custom_search_group()` and their `set_*` counterparts.

`ScannerSnapshot` — returned by `snapshot()`, consumed by `restore()`. Mirrors every setting
above (`volume`, `squelch`, `backlight`, `contrast`, `charge_time`, `keypad`, `priority`,
`weather_alert`, `search_settings`, `close_call`, `channel_group`, `service_search_group`,
`custom_search_group`, `custom_search_ranges`) plus `channels: list[Channel] | None` (populated
only when `snapshot(include_channels=True)` was used). Not exported as a public field table
above because it's rarely constructed by hand — see [Snapshot and restore](#snapshot-and-restore).

#### Enums

| Enum | Members |
|------|---------|
| `Modulation` (str) | `AUTO`, `AM`, `FM`, `NFM` |
| `BacklightMode` (str) | `ALWAYS_OFF`, `ALWAYS_ON`, `KEYPRESS`, `SQUELCH`, `KEY_AND_SQUELCH` |
| `PriorityMode` (int) | `OFF`, `ON`, `PLUS_ON`, `DO_NOT_DISTURB` |
| `Delay` (int) | `NEG_10`, `NEG_5`, `ZERO`, `ONE`, `TWO`, `THREE`, `FOUR`, `FIVE` (values `-10`, `-5`, `0`..`5`) |
| `CloseCallMode` (int) | `OFF`, `PRIORITY`, `DO_NOT_DISTURB` |

#### Transports

`Scanner.connect()`/`auto_connect()` build a `SerialTransport` internally; construct one of these
directly only if you need to inject a custom transport (e.g. in tests).

| Class | Description |
|-------|-------------|
| `Transport` | Abstract base — the interface `Scanner` depends on |
| `SerialTransport` | pyserial-backed transport, used by `Scanner.connect`/`auto_connect` |
| `MockTransport` | In-memory transport for tests — queue canned responses, no real I/O |

#### Module-level helpers

Beyond `channel_to_dict`/`channel_from_dict` and the lookup functions above, `__version__`
(`str`) exposes the installed package version, read from distribution metadata at import time.

---

## Upgrading from 2.x to 3.0

3.0 is a cleanup release: no wire-protocol or device behaviour changed. Check these places.

**Python library**

| 2.x | 3.0 |
|-----|-----|
| `ScannerGroup` (`uniden_scanner` / `uniden_scanner.models`) | `ChannelGroup`. `get_channel_group()`, `set_channel_group()` and `ScannerSnapshot.channel_group` are unchanged |
| `CloseCallSettings.cc_override` / `CloseCallSettings(cc_override=...)` | `CloseCallSettings.override` / `CloseCallSettings(override=...)` |
| `on_connection_lost: Callable[[TransportError], None]` | `Callable[[ConnectionLostError], None]`. Existing callbacks keep working |
| Library warnings printed to stderr even without logging configured | Silent until you configure logging (see [Logging](#logging)) |

There are no deprecation aliases. The old names fail at import time, and mypy flags them. A
mechanical rename covers most code:

    sed -i 's/\bScannerGroup\b/ChannelGroup/g; s/\bcc_override\b/override/g' your_files.py

Check that each match really refers to this library before running it.

**CLI**

- `channel` prints `Lockout: on|off` and `Priority: on|off` (was `True`/`False`).
- Malformed or out-of-range argument values (`volume 16`, `channel 0`, a bad group mask,
  `lockout add 600`, `set-channel --name` with a comma, and so on) and `upload DIR` now exit
  with code **2** before connecting (several were 1, some only after connecting). Exit code 1
  is now reserved for errors found while running. See the exit-code rule under
  [CLI Reference](#cli-reference).
- `lockout add/remove` and `custom-search` echo the frequency normalised to four decimals
  (`155.0000`).
- A mask error names the argument (`Invalid value for '[MASK]'`; `--bands` errors name
  `'--bands'`).

## Development

```bash
pip install -e ".[dev]"
```

### Makefile targets

| Target | Description |
|--------|-------------|
| `make test` | Run all non-hardware tests (`pytest -m "not hardware"`) |
| `make test-cov` | Run non-hardware tests with a coverage report |
| `make lint` | Lint with `ruff` |
| `make typecheck` | Type-check with `mypy --strict` |
| `make format` | Auto-format code (`ruff format` + `ruff check --fix`) |
| `make check-docs` | Run `tests/test_docs.py` — verifies README documents every CLI command and every name in `uniden_scanner.__all__` |
| `make test-hw` | Run hardware integration tests (requires `SCANNER_URL`) |
| `make check` | Run `lint` + `typecheck` + `test` + `check-docs` |
| `make all` | Auto-format, then run all checks |
| `make hooks-install` | Install the pre-commit git hook |
| `make hooks-run` | Run all pre-commit checks against the full tree |

### Pre-commit hooks

Linting, type-checking, and the test suite run automatically on `git commit` via
[pre-commit](https://pre-commit.com/). After installing dev dependencies:

```bash
make hooks-install
```

This checks formatting (`ruff format`), lint rules (`ruff check`), strict typing
(`mypy --strict`), and the non-hardware test suite (`pytest -m "not hardware"`) on
every commit, plus basic file hygiene (trailing whitespace, merge conflict markers,
large files). Run `make hooks-run` to check the whole tree on demand.

### Hardware testing

Hardware tests (`tests/test_hardware.py`, marked `@pytest.mark.hardware`) verify behaviour
against a real Uniden scanner connected via serial or a remote socket. They are **skipped**
during normal `make test` runs.

To run them, set the `SCANNER_URL` environment variable and use the `test-hw` target:

```bash
# Serial connection
make test-hw SCANNER_URL=/dev/ttyACM0

# Remote socket
make test-hw SCANNER_URL=socket://192.168.1.10:54321
```

If `SCANNER_URL` is unset, the test fixture falls back to a `socat`-bridged virtual serial
port at `~/vmodem0`, spawned against `$VMODEM_TARGET` (defaults to a lab-specific address —
override it for your own network, or just set `SCANNER_URL` instead). This fallback exists for
the project's own CI-like setup and is unlikely to apply to a fresh checkout.

Tests preserve and restore device state, so running them is non-destructive.

Run `make check` to validate everything before committing:

```bash
make check
```

### Project structure

```
src/uniden_scanner/
  __init__.py      Public API surface (__all__)
  scanner.py        Scanner — connection, program mode, all get_*/set_* commands
  cli.py             Click CLI (uniden-scanner entry point)
  models.py          Dataclasses/enums: Channel, Frequency, ScannerStatus, settings types
  monitor.py          ScannerMonitor — background GLG polling, transmission detection
  ctcss_dcs.py         CTCSS/DCS wire-code <-> display-string tables and conversions
  channels_io.py        CSV/JSON channel import/export
  chirp.py               CHIRP CSV import
  transport.py             Transport / SerialTransport / MockTransport
  protocol.py               Wire framing: command send + response parsing
  validators.py             Input validation (raises ValidationError)
  exceptions.py             Exception hierarchy (UnidenError and subclasses)
tests/               One test module per src module, plus test_hardware.py,
                     test_cli_branch_coverage.py, test_cli_integration.py, and
                     test_docs.py (README/API sync checks)
```

## Requirements

- Python 3.11+
- Runtime: [`pyserial`](https://pypi.org/project/pyserial/) >= 3.5, [`click`](https://pypi.org/project/click/) >= 8.0
- Dev (`pip install -e ".[dev]"`): `pytest`, `pytest-cov`, `pytest-timeout`, `mypy`, `ruff`, `types-pyserial`, `pre-commit`

## License

MIT — see [LICENSE](LICENSE).
