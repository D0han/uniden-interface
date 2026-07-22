# uniden-scanner

Control your Uniden BC125AT / UBC125XLT / UBC126AT scanner from the terminal — back up
channels, tweak settings, and watch live traffic with a single command. A Python library
is also included for building your own scanner applications on top of the same protocol.

## Supported Models

- **BC125AT** — Uniden Bearcat 125AT (North America)
- **UBC125XLT** — Uniden UBC125XLT (Europe/international)
- **UBC126AT** — Uniden UBC126AT (Australia)

All three models share the same serial protocol and are fully interchangeable from this
library's perspective.

## Getting Started

Install the package (Python 3.11+):

```bash
pip install uniden-scanner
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

The `--port` option also accepts pyserial URL schemes for remote and virtual connections
(see [Remote & Virtual Serial Ports](#remote--virtual-serial-ports)):

```bash
uniden-scanner -p socket://192.168.1.10:54321 info
```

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
  Lockout: False
  Priority: False
```

### `download` — Download all 500 channels to a file

```bash
# CSV (default)
uniden-scanner download channels.csv

# JSON
uniden-scanner download channels.json --format json
```

Progress is printed as channels are read. The file can be edited and re-uploaded.

### `upload` — Upload channels from a file

```bash
# From CSV
uniden-scanner upload channels.csv

# From JSON
uniden-scanner upload channels.json --format json

# From CHIRP export (Baofeng UV-5R, etc.)
uniden-scanner upload uv5r.csv --format chirp
```

| Format | `--format` value | Description |
|--------|-----------------|-------------|
| Native CSV | `csv` (default) | CSV produced by the `download` command |
| Native JSON | `json` | JSON produced by the `download` command |
| CHIRP export | `chirp` | CHIRP "common CSV" export |

Empty channels are skipped by default. Use the file you downloaded, edit it, then upload.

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
| `--ctcss-dcs CODE` | CTCSS/DCS tone code (integer) |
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

### `channel-groups [MASK]` — Get or set channel group bitmask

```bash
uniden-scanner channel-groups
uniden-scanner channel-groups 1111100000
```

The mask is a 10-character string of `0` and `1`. At least one group must be enabled.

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

Both `LOW` and `HIGH` must be provided together (in MHz), or omitted to show the current range.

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
| `Frequency` | Frequency | MHz float → scanner format |
| `Mode` | Modulation | FM→FM, NFM→NFM, AM→AM, other→AUTO |
| `TSQL`/`cToneFreq` | CTCSS/DCS | "TSQL" decode/squelch tones mapped to wire codes |
| `Tone`/`rToneFreq` | *(none)* | Transmit-only encode tone — no RX squelch programmed; `rToneFreq` ignored, imported without tone |
| `DTCS`/`DtcsCode`/`DtcsPolarity` | CTCSS/DCS | Normal-polarity codes mapped to wire codes; reversed RX polarity (`NR`/`RR`) unsupported, imported without tone |
| `Skip` | Lockout | `"S"` → locked out of scan |

**What gets dropped:** TX offset, duplex, TX power, tuning step, comments, and digital call fields — these have no equivalent on the BC125AT receive-only scanner.

**Out-of-range frequencies:** The UV-5R covers 136–174 MHz and 400–520 MHz; the BC125AT covers
25–512 MHz. Any CHIRP channel outside 25–512 MHz is skipped with a warning printed to stderr.

### CSV Format

```csv
index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority
1,Police,155.3125,1553125,FM,0,2,False,False
2,Fire,154.0000,1540000,NFM,76,2,False,True
```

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
with ScannerMonitor(scanner, config) as monitor:
    monitor.on_transmission_start = on_start
    monitor.on_transmission_end = on_end
    # Main thread does other work while monitor polls in background
    import time; time.sleep(60)
```

#### ScannerStatus fields

| Field | Type | Description |
|-------|------|-------------|
| `frequency` | `Frequency` | Current RX frequency (empty if scanning) |
| `modulation` | `Modulation` | AM / FM / NFM |
| `attenuation` | `bool` | RF attenuation on/off |
| `ctcss_dcs` | `int` | CTCSS/DCS wire code (0-231) |
| `channel_name` | `str` | Channel display name |
| `squelch_open` | `bool` | True = receiving a transmission |
| `muted` | `bool` | True = audio muted |
| `channel_number` | `int` | Channel index |
| `signal_strength` | `int \| None` | RSSI 0-1023 from PWR (if available) |
| `is_receiving` | `bool` | Squelch open and frequency present |
| `is_scanning` | `bool` | No active reception |

#### TransmissionEvent fields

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

#### Connection resilience

```python
scanner = Scanner.auto_connect("/dev/ttyACM0")

# Health check
if not scanner.ping():
    scanner.reconnect()

# Connection-lost callback
scanner.on_connection_lost = lambda err: print(f"Lost connection: {err}")
```

#### Snapshot and restore

```python
# Save/restore scanner config around a monitoring session
with scanner.monitoring_session():
    scanner.set_close_call(aggressive_settings)
    scanner.set_squelch(2)
    # ... monitor ...
# Original settings restored automatically
```

#### Channel lookup utilities

```python
from uniden_scanner import find_channels_by_frequency, find_channels_in_range, build_frequency_index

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
response = scanner.send_raw("STS\r")
```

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
     │      │     │       └─ CTCSS/DCS wire code (0-231)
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
| `get_status()` | Real-time scanner status via GLG (undocumented) |
| `get_signal_strength()` | RSSI + frequency via PWR (undocumented, may not be supported) |
| `get_battery_level()` | Battery level via BAV (undocumented) |
| `ping()` | Health check — returns True if scanner responds |
| `reconnect()` | Close and reopen connection |
| `snapshot()` / `restore(snap)` | Capture/restore full scanner configuration |
| `monitoring_session()` | Context manager: snapshot on enter, restore on exit |
| `execute_raw(cmd, params)` | Send arbitrary command, return parsed fields (raises `ValidationError` if command/params contain `\r`, `\n`, or `,`) |
| `send_raw(data)` | Write raw bytes (ASCII, max 256 chars), return raw response |
| `get_channel(index)` / `set_channel(ch)` | Channel read/write |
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
| `get_custom_search_range(i)` / `set_custom_search_range(r)` | Custom search ranges |
| `get_weather_alert()` / `set_weather_alert(bool)` | Weather alert |
| `get_global_lockout_frequencies()` | List locked frequencies |
| `lock_frequency(freq)` / `unlock_frequency(freq)` | Frequency lockout |
| `clear_all_memory()` | Erase all channels |
| `download_all_channels()` | Bulk download 500 channels |
| `upload_channels(channels)` | Bulk upload channels |
| `export_channels_csv(channels)` | Export to CSV string |
| `export_channels_json(channels)` | Export to JSON string |
| `import_channels_csv(text)` | Import from CSV |
| `import_channels_json(text)` | Import from JSON |
| `import_channels_chirp_csv(text)` | Import from CHIRP CSV export |

#### Exceptions

All exceptions inherit from `UnidenError`, so `except UnidenError:` catches everything the library raises.

| Exception | Raised when |
|-----------|-------------|
| `CommandError` | Scanner returned `ERR` |
| `CommandNotAvailableError` | Scanner returned `NG` — command not available in the current mode |
| `ProgramModeError` | Entering or exiting program mode failed |
| `ValidationError` | Input failed validation before being sent to the scanner (bad frequency, oversized import file, malformed channel name, etc.) |
| `TransportError` | Communication transport failure |
| `ConnectionLostError` | Connection was lost (e.g. USB disconnect) — subclass of `TransportError` |
| `TransportTimeoutError` | Read timed out with no response — subclass of `TransportError` |

#### ScannerMonitor

| Method/Property | Description |
|----------------|-------------|
| `ScannerMonitor(scanner, config)` | Create monitor with optional config |
| `start()` / `stop()` | Start/stop background polling thread |
| `on_transmission_start` | Callback: `(TransmissionEvent) -> None` |
| `on_transmission_end` | Callback: `(TransmissionEvent) -> None` |
| `on_status_change` | Callback: `(ScannerStatus) -> None` |
| `status` | Last polled `ScannerStatus` |
| `is_running` | True if polling thread is active |
| `is_receiving` | True if scanner is receiving |
| `current_transmission` | In-progress `TransmissionEvent` or None |

#### Program Mode

Commands that modify scanner settings auto-enter program mode. For batching:

```python
with scanner.program_mode():
    scanner.set_channel(ch1)
    scanner.set_channel(ch2)
    scanner.set_channel(ch3)
# Exits program mode automatically
```

#### Frequency

```python
from uniden_scanner import Frequency

f = Frequency.from_mhz("155.3125")
print(f.mhz)          # Decimal('155.3125')
print(f.wire_format)   # '01553125'
print(f.is_empty)      # False
```

---

## Development

```bash
pip install -e ".[dev]"
```

### Makefile targets

| Target | Description |
|--------|-------------|
| `make test` | Run all tests |
| `make test-cov` | Run tests with coverage report |
| `make lint` | Lint with `ruff` |
| `make typecheck` | Type-check with `mypy --strict` |
| `make format` | Auto-format code (`ruff format` + `ruff check --fix`) |
| `make check-docs` | Verify README documents all CLI commands |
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

Hardware tests verify behaviour against a real Uniden scanner connected via serial
or a remote socket. They are **skipped** during normal `make test` runs.

To run them, set the `SCANNER_URL` environment variable and use the `test-hw` target:

```bash
# Serial connection
make test-hw SCANNER_URL=/dev/ttyACM0

# Remote socket
make test-hw SCANNER_URL=socket://192.168.1.10:54321
```

Tests preserve and restore device state, so running them is non-destructive.

Run `make check` to validate everything before committing:

```bash
make check
```
