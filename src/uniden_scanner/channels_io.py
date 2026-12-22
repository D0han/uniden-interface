"""CSV/JSON import and export for Channel objects.

Leaf module (imports validators/models/ctcss_dcs/exceptions only, never
scanner) — extracted from scanner.py to keep it under the size guideline.
"""

from __future__ import annotations

import csv
import decimal
import io
import json
import logging
from collections.abc import Iterator

from uniden_scanner.ctcss_dcs import display_to_wire_code
from uniden_scanner.exceptions import ValidationError
from uniden_scanner.models import (
    Channel,
    Delay,
    Frequency,
    Modulation,
    channel_from_dict,
    channel_to_dict,
)
from uniden_scanner.validators import (
    FREQ_MAX_RAW,
    MAX_CHANNELS,
    MAX_IMPORT_TEXT_LEN,
    validate_channel_index,
    validate_channel_name,
    validate_ctcss_dcs,
    validate_delay,
    validate_frequency_range,
)

_log = logging.getLogger(__name__)

_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe_name(name: str) -> str:
    # OWASP CSV-injection guard: prefix a formula-triggering leading char
    # with an apostrophe so spreadsheets treat the cell as text. A literal
    # leading apostrophe is also escaped (doubled) so the transform is
    # reversible. Reversed on import.
    if name and (name[0] in _CSV_FORMULA_TRIGGERS or name[0] == "'"):
        return "'" + name
    return name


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
                _csv_safe_name(ch.name),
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

    # If the value exceeds the max raw range, it's likely Hz — convert.
    # A true Hz value is always a multiple of 100 (the device's 100 Hz
    # step); anything else is a malformed/typo'd value we must not silently
    # truncate.
    if raw_int > FREQ_MAX_RAW:
        if raw_int % 100 != 0:
            raise ValidationError(
                f"frequency_raw {raw_int} looks like Hz but is not a multiple of 100"
            )
        raw_int = raw_int // 100

    return Frequency(raw=raw_int)


def iter_csv_rows(csv_text: str, label: str) -> Iterator[tuple[int, dict[str, str]]]:
    """Yield ``(row_number, row)`` from CSV text, wrapping ``csv.Error`` as ValidationError.

    Strips a leading UTF-8 BOM and accepts LF, CRLF or bare-CR line endings.
    """
    reader = csv.DictReader(io.StringIO(csv_text.removeprefix("\ufeff"), newline=None))
    try:
        yield from enumerate(reader, start=1)
    except csv.Error as exc:
        raise ValidationError(f"{label} line {reader.line_num}: {exc}") from exc


def import_channels_csv(csv_text: str) -> list[Channel]:
    """Import channels from CSV string.

    Validates index/name/delay/ctcss_dcs per row at import time so a bad
    row is rejected before any channel is written to the device, rather
    than failing mid-upload with a partially-written bank. A repeated
    channel index is logged as a warning, not a hard failure.
    """
    if len(csv_text) > MAX_IMPORT_TEXT_LEN:
        raise ValidationError(f"CSV import rejected: input exceeds {MAX_IMPORT_TEXT_LEN} bytes")

    channels: list[Channel] = []
    seen_indices: set[int] = set()
    for i, row in iter_csv_rows(csv_text, "CSV"):
        if len(channels) >= MAX_CHANNELS:
            _log.warning("CSV import: truncated to %d channels (max)", MAX_CHANNELS)
            break
        _raw_name = row.get("name") or ""
        if _raw_name[:1] == "'" and (
            _raw_name[1:2] in _CSV_FORMULA_TRIGGERS or _raw_name[1:2] == "'"
        ):
            _raw_name = _raw_name[1:]
        try:
            ch = Channel(
                index=int(row["index"]),
                name=_raw_name,
                frequency=_parse_csv_frequency(row),
                modulation=Modulation(row.get("modulation") or "AUTO"),
                ctcss_dcs=display_to_wire_code(row.get("ctcss_dcs") or "0"),
                delay=Delay(int(row.get("delay") or "2")),
                lockout=(row.get("lockout") or "").lower() in ("true", "1", "yes"),
                priority=(row.get("priority") or "").lower() in ("true", "1", "yes"),
            )
            validate_channel_index(ch.index)
            validate_channel_name(ch.name)
            validate_delay(ch.delay)
            validate_ctcss_dcs(ch.ctcss_dcs)
            if not ch.is_empty:
                validate_frequency_range(ch.frequency.raw)
        except (
            KeyError,
            TypeError,
            ValueError,
            decimal.InvalidOperation,
            ValidationError,
        ) as exc:
            raise ValidationError(f"CSV row {i}: {exc}") from exc
        if ch.index in seen_indices:
            _log.warning("CSV row %d: duplicate channel index %d", i, ch.index)
        seen_indices.add(ch.index)
        channels.append(ch)
    return channels


def export_channels_json(channels: list[Channel]) -> str:
    """Export channels to JSON string."""
    data = [channel_to_dict(ch) for ch in channels]
    return json.dumps(data, indent=2)


def import_channels_json(json_text: str) -> list[Channel]:
    """Import channels from JSON string.

    Validates index/name/delay/ctcss_dcs per entry at import time — see
    ``import_channels_csv`` for why. A repeated channel index is logged
    as a warning, not a hard failure.
    """
    if len(json_text) > MAX_IMPORT_TEXT_LEN:
        raise ValidationError(f"JSON import rejected: input exceeds {MAX_IMPORT_TEXT_LEN} bytes")
    try:
        data = json.loads(json_text.removeprefix("\ufeff"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON: {exc}") from exc
    except RecursionError as exc:
        raise ValidationError("JSON import rejected: structure too deeply nested") from exc
    except ValueError as exc:  # e.g. int literal over sys.get_int_max_str_digits()
        raise ValidationError(f"Invalid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ValidationError(f"JSON import expects a top-level array, got {type(data).__name__}")
    if len(data) > MAX_CHANNELS:
        _log.warning("JSON import: truncated to %d channels (max)", MAX_CHANNELS)
        data = data[:MAX_CHANNELS]
    channels: list[Channel] = []
    seen_indices: set[int] = set()
    for i, d in enumerate(data, start=1):
        try:
            ch = channel_from_dict(d)
            validate_channel_index(ch.index)
            validate_channel_name(ch.name)
            validate_delay(ch.delay)
            validate_ctcss_dcs(ch.ctcss_dcs)
            if not ch.is_empty:
                validate_frequency_range(ch.frequency.raw)
        except (KeyError, TypeError, ValueError, OverflowError, ValidationError) as exc:
            raise ValidationError(f"JSON entry {i}: {exc}") from exc
        if ch.index in seen_indices:
            _log.warning("JSON entry %d: duplicate channel index %d", i, ch.index)
        seen_indices.add(ch.index)
        channels.append(ch)
    return channels
