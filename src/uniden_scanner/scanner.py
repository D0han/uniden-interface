"""Scanner class — main entry point for all scanner operations."""

from __future__ import annotations

import contextlib
import csv
import io
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from uniden_scanner.chirp import import_chirp_csv
from uniden_scanner.ctcss_dcs import display_to_wire_code
from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    ProgramModeError,
    TransportError,
)
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    PriorityMode,
    ScannerGroup,
    SearchSettings,
    ServiceSearchGroup,
    channel_from_dict,
    channel_to_dict,
)
from uniden_scanner.protocol import ProtocolHandler
from uniden_scanner.transport import SerialTransport, Transport
from uniden_scanner.validators import (
    FREQ_MAX_RAW,
    validate_channel_index,
    validate_channel_name,
    validate_charge_time,
    validate_contrast,
    validate_custom_search_index,
    validate_delay,
    validate_frequency_range,
    validate_group_bitmask,
    validate_squelch,
    validate_volume,
)

PROBE_BAUDRATES = (115200, 57600, 38400, 19200, 9600, 4800)
PROBE_TIMEOUT = 0.5


class Scanner:
    """High-level interface to a Uniden BC125AT/UBC125XLT/UBC126AT scanner."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._protocol = ProtocolHandler(transport)
        self._in_program_mode = False

    @classmethod
    def connect(cls, port: str, baudrate: int = 9600, timeout: float = 2.0) -> Scanner:
        """Create a Scanner connected via serial port at a specific baud rate."""
        transport = SerialTransport(port, baudrate, timeout)
        transport.open()
        return cls(transport)

    @classmethod
    def auto_connect(cls, port: str, timeout: float = 2.0) -> Scanner:
        """Probe the scanner at multiple baud rates and connect at the fastest working rate."""
        for baudrate in PROBE_BAUDRATES:
            transport = SerialTransport(port, baudrate, PROBE_TIMEOUT)
            try:
                transport.open()
            except TransportError:
                # Port doesn't exist or can't be opened — no point trying other rates
                raise
            try:
                ProtocolHandler(transport).execute("MDL")
            except (TransportError, CommandError, CommandNotAvailableError):
                transport.close()
                continue
            else:
                transport.close()
                return cls.connect(port, baudrate, timeout)
        rates = ", ".join(str(r) for r in PROBE_BAUDRATES)
        raise TransportError(f"Could not auto-detect baudrate on {port} (tried {rates})")

    @property
    def baudrate(self) -> int:
        """Return the baud rate of the underlying transport."""
        return self._transport.baudrate

    def __enter__(self) -> Scanner:
        if not self._transport.is_open:
            self._transport.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the connection, exiting program mode if active."""
        if self._in_program_mode:
            with contextlib.suppress(Exception):
                self._exit_program_mode()
        if self._transport.is_open:
            self._transport.close()

    # --- Program mode management ---

    def _enter_program_mode(self) -> None:
        try:
            self._protocol.execute("PRG")
        except CommandNotAvailableError as exc:
            raise ProgramModeError("Failed to enter program mode") from exc
        self._in_program_mode = True

    def _exit_program_mode(self) -> None:
        self._protocol.execute("EPG")
        self._in_program_mode = False

    def _ensure_program_mode(self) -> None:
        """Lazily enter program mode if not already in it."""
        if not self._in_program_mode:
            self._enter_program_mode()

    @contextmanager
    def program_mode(self) -> Iterator[Scanner]:
        """Context manager for explicit program mode batching."""
        self._enter_program_mode()
        try:
            yield self
        finally:
            self._exit_program_mode()

    # --- Non-program-mode commands ---

    def get_model(self) -> str:
        """MDL — Get scanner model name."""
        fields = self._protocol.execute("MDL")
        return fields[0] if fields else ""

    def get_version(self) -> str:
        """VER — Get firmware version."""
        fields = self._protocol.execute("VER")
        return fields[0] if fields else ""

    def get_volume(self) -> int:
        """VOL — Get current volume level (0-15)."""
        fields = self._protocol.execute("VOL")
        return int(fields[0])

    def set_volume(self, level: int) -> None:
        """VOL,level — Set volume level (0-15)."""
        validate_volume(level)
        self._protocol.execute("VOL", [str(level)])

    def get_squelch(self) -> int:
        """SQL — Get current squelch level (0-15)."""
        fields = self._protocol.execute("SQL")
        return int(fields[0])

    def set_squelch(self, level: int) -> None:
        """SQL,level — Set squelch level (0-15)."""
        validate_squelch(level)
        self._protocol.execute("SQL", [str(level)])

    # --- Program-mode commands ---

    def get_backlight(self) -> BacklightMode:
        """BLT — Get backlight mode."""
        self._ensure_program_mode()
        fields = self._protocol.execute("BLT")
        return BacklightMode(fields[0])

    def set_backlight(self, mode: BacklightMode) -> None:
        """BLT,mode — Set backlight mode."""
        self._ensure_program_mode()
        self._protocol.execute("BLT", [mode.value])

    def get_charge_time(self) -> int:
        """BSV — Get battery charge time in hours (1-16)."""
        self._ensure_program_mode()
        fields = self._protocol.execute("BSV")
        return int(fields[0])

    def set_charge_time(self, hours: int) -> None:
        """BSV,hours — Set battery charge time (1-16)."""
        validate_charge_time(hours)
        self._ensure_program_mode()
        self._protocol.execute("BSV", [str(hours)])

    def clear_all_memory(self) -> None:
        """CLR — Clear all channels in memory."""
        self._ensure_program_mode()
        self._protocol.execute("CLR")

    def get_keypad(self) -> KeypadSettings:
        """KBP — Get keypad lock and beep settings."""
        self._ensure_program_mode()
        fields = self._protocol.execute("KBP")
        return KeypadSettings.from_wire_fields(fields)

    def set_keypad(self, settings: KeypadSettings) -> None:
        """KBP,lock,beep — Set keypad settings."""
        self._ensure_program_mode()
        self._protocol.execute("KBP", settings.to_wire_params())

    def get_priority(self) -> PriorityMode:
        """PRI — Get priority mode."""
        self._ensure_program_mode()
        fields = self._protocol.execute("PRI")
        return PriorityMode(int(fields[0]))

    def set_priority(self, mode: PriorityMode) -> None:
        """PRI,mode — Set priority mode."""
        self._ensure_program_mode()
        self._protocol.execute("PRI", [str(mode.value)])

    def get_channel_group(self) -> ScannerGroup:
        """SCG — Get channel group enable/disable bitmask."""
        self._ensure_program_mode()
        fields = self._protocol.execute("SCG")
        return ScannerGroup.from_wire(fields[0])

    def set_channel_group(self, group: ScannerGroup) -> None:
        """SCG,bitmask — Set channel group enable/disable."""
        validate_group_bitmask(group.groups)
        self._ensure_program_mode()
        self._protocol.execute("SCG", [group.to_wire()])

    def delete_channel(self, index: int) -> None:
        """DCH,index — Delete a channel."""
        validate_channel_index(index)
        self._ensure_program_mode()
        self._protocol.execute("DCH", [str(index)])

    def get_channel(self, index: int) -> Channel:
        """CIN,index — Get channel settings."""
        validate_channel_index(index)
        self._ensure_program_mode()
        fields = self._protocol.execute("CIN", [str(index)])
        return Channel.from_wire_fields(fields)

    def set_channel(self, channel: Channel) -> None:
        """CIN,params... — Set channel settings."""
        validate_channel_index(channel.index)
        if not channel.is_empty:
            validate_frequency_range(channel.frequency.raw)
            validate_channel_name(channel.name)
            validate_delay(channel.delay)
        self._ensure_program_mode()
        self._protocol.execute("CIN", channel.to_wire_params())

    def get_search_settings(self) -> SearchSettings:
        """SCO — Get search/close call settings."""
        self._ensure_program_mode()
        fields = self._protocol.execute("SCO")
        return SearchSettings.from_wire_fields(fields)

    def set_search_settings(self, settings: SearchSettings) -> None:
        """SCO,delay,direction — Set search settings."""
        validate_delay(settings.delay)
        self._ensure_program_mode()
        self._protocol.execute("SCO", settings.to_wire_params())

    def get_global_lockout_frequencies(self) -> list[Frequency]:
        """GLF — Get all global lockout frequencies (iterative)."""
        self._ensure_program_mode()
        frequencies: list[Frequency] = []
        while True:
            fields = self._protocol.execute("GLF")
            if not fields or fields[0] in ("", "00000000", "-1"):
                break
            raw = int(fields[0])
            if raw <= 0:
                break
            frequencies.append(Frequency(raw=raw))
        return frequencies

    def lock_frequency(self, freq: Frequency) -> None:
        """LOF,freq — Add a frequency to the global lockout list."""
        validate_frequency_range(freq.raw)
        self._ensure_program_mode()
        self._protocol.execute("LOF", [freq.wire_format])

    def unlock_frequency(self, freq: Frequency) -> None:
        """ULF,freq — Remove a frequency from the global lockout list."""
        validate_frequency_range(freq.raw)
        self._ensure_program_mode()
        self._protocol.execute("ULF", [freq.wire_format])

    def get_close_call(self) -> CloseCallSettings:
        """CLC — Get Close Call settings."""
        self._ensure_program_mode()
        fields = self._protocol.execute("CLC")
        return CloseCallSettings.from_wire_fields(fields)

    def set_close_call(self, settings: CloseCallSettings) -> None:
        """CLC,params... — Set Close Call settings."""
        self._ensure_program_mode()
        self._protocol.execute("CLC", settings.to_wire_params())

    def get_service_search_group(self) -> ServiceSearchGroup:
        """SSG — Get service search group bitmask."""
        self._ensure_program_mode()
        fields = self._protocol.execute("SSG")
        return ServiceSearchGroup.from_wire(fields[0])

    def set_service_search_group(self, group: ServiceSearchGroup) -> None:
        """SSG,bitmask — Set service search group."""
        validate_group_bitmask(group.groups)
        self._ensure_program_mode()
        self._protocol.execute("SSG", [group.to_wire()])

    def get_custom_search_group(self) -> CustomSearchGroup:
        """CSG — Get custom search group bitmask."""
        self._ensure_program_mode()
        fields = self._protocol.execute("CSG")
        return CustomSearchGroup.from_wire(fields[0])

    def set_custom_search_group(self, group: CustomSearchGroup) -> None:
        """CSG,bitmask — Set custom search group."""
        validate_group_bitmask(group.groups)
        self._ensure_program_mode()
        self._protocol.execute("CSG", [group.to_wire()])

    def get_custom_search_range(self, index: int) -> CustomSearchRange:
        """CSP,index — Get custom search range."""
        validate_custom_search_index(index)
        self._ensure_program_mode()
        fields = self._protocol.execute("CSP", [str(index)])
        return CustomSearchRange.from_wire_fields(fields)

    def set_custom_search_range(self, search_range: CustomSearchRange) -> None:
        """CSP,index,lower,upper — Set custom search range."""
        validate_custom_search_index(search_range.index)
        self._ensure_program_mode()
        self._protocol.execute("CSP", search_range.to_wire_params())

    def get_weather_alert(self) -> bool:
        """WXS — Get weather alert priority setting."""
        self._ensure_program_mode()
        fields = self._protocol.execute("WXS")
        return fields[0] == "1"

    def set_weather_alert(self, enabled: bool) -> None:
        """WXS,flag — Set weather alert priority."""
        self._ensure_program_mode()
        self._protocol.execute("WXS", ["1" if enabled else "0"])

    def get_contrast(self) -> int:
        """CNT — Get display contrast (1-15)."""
        self._ensure_program_mode()
        fields = self._protocol.execute("CNT")
        return int(fields[0])

    def set_contrast(self, level: int) -> None:
        """CNT,level — Set display contrast (1-15)."""
        validate_contrast(level)
        self._ensure_program_mode()
        self._protocol.execute("CNT", [str(level)])

    # --- Bulk operations ---

    def download_all_channels(
        self, progress_callback: Callable[[int, int], None] | None = None
    ) -> list[Channel]:
        """Download all 500 channels from the scanner."""
        self._ensure_program_mode()
        channels: list[Channel] = []
        for i in range(1, 501):
            fields = self._protocol.execute("CIN", [str(i)])
            ch = Channel.from_wire_fields(fields)
            channels.append(ch)
            if progress_callback:
                progress_callback(i, 500)
        return channels

    def upload_channels(
        self,
        channels: list[Channel],
        skip_empty: bool = True,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> None:
        """Upload channels to the scanner."""
        self._ensure_program_mode()
        total = sum(1 for ch in channels if not ch.is_empty) if skip_empty else len(channels)
        uploaded = 0
        for ch in channels:
            if skip_empty and ch.is_empty:
                continue
            validate_channel_index(ch.index)
            if not ch.is_empty:
                validate_frequency_range(ch.frequency.raw)
                validate_channel_name(ch.name)
                validate_delay(ch.delay)
            self._protocol.execute("CIN", ch.to_wire_params())
            uploaded += 1
            if progress_callback:
                progress_callback(uploaded, total)

    # --- Import/Export ---

    @staticmethod
    def export_channels_csv(channels: list[Channel]) -> str:
        """Export channels to CSV string."""
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "index",
                "name",
                "frequency_mhz",
                "frequency_raw",
                "modulation",
                "ctcss_dcs",
                "delay",
                "lockout",
                "priority",
            ]
        )
        for ch in channels:
            writer.writerow(
                [
                    ch.index,
                    ch.name,
                    str(ch.frequency.mhz) if not ch.frequency.is_empty else "0",
                    ch.frequency.raw,
                    ch.modulation.value,
                    ch.ctcss_dcs,
                    ch.delay.value,
                    ch.lockout,
                    ch.priority,
                ]
            )
        return output.getvalue()

    @staticmethod
    def _parse_csv_frequency(row: dict[str, str]) -> Frequency:
        """Parse frequency from a CSV row, accepting multiple formats.

        Prefers frequency_mhz (unambiguous). Falls back to frequency_raw,
        auto-detecting Hz values (> FREQ_MAX_RAW) and converting them.
        """
        mhz = row.get("frequency_mhz") or ""
        raw = row.get("frequency_raw") or ""

        if mhz and mhz != "0":
            return Frequency.from_mhz(mhz)

        if not raw or raw == "0":
            return Frequency()

        raw_int = int(raw)
        if raw_int == 0:
            return Frequency()

        # If the value exceeds the max raw range, it's likely Hz — convert
        if raw_int > FREQ_MAX_RAW:
            raw_int = raw_int // 100

        return Frequency(raw=raw_int)

    @staticmethod
    def import_channels_csv(csv_text: str) -> list[Channel]:
        """Import channels from CSV string."""
        reader = csv.DictReader(io.StringIO(csv_text))
        channels: list[Channel] = []
        for row in reader:
            ch = Channel(
                index=int(row["index"]),
                name=row.get("name") or "",
                frequency=Scanner._parse_csv_frequency(row),
                modulation=Modulation(row.get("modulation") or "AUTO"),
                ctcss_dcs=display_to_wire_code(row.get("ctcss_dcs") or "0"),
                delay=Delay(int(row.get("delay") or "2")),
                lockout=(row.get("lockout") or "").lower() in ("true", "1", "yes"),
                priority=(row.get("priority") or "").lower() in ("true", "1", "yes"),
            )
            channels.append(ch)
        return channels

    @staticmethod
    def export_channels_json(channels: list[Channel]) -> str:
        """Export channels to JSON string."""
        data = [channel_to_dict(ch) for ch in channels]
        return json.dumps(data, indent=2)

    @staticmethod
    def import_channels_json(json_text: str) -> list[Channel]:
        """Import channels from JSON string."""
        data: list[dict[str, Any]] = json.loads(json_text)
        return [channel_from_dict(d) for d in data]

    @staticmethod
    def import_channels_chirp_csv(csv_text: str) -> list[Channel]:
        """Import channels from a CHIRP CSV export."""
        return import_chirp_csv(csv_text)
