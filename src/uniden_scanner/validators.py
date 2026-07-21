"""Input validation functions — raise ValidationError before sending to scanner."""

from __future__ import annotations

import re

from uniden_scanner.ctcss_dcs import is_valid_wire_code
from uniden_scanner.exceptions import ValidationError

_INVALID_WIRE_CHARS = re.compile(r"[\r\n,]")

FREQ_MIN_RAW = 250000  # 25.0000 MHz
FREQ_MAX_RAW = 5120000  # 512.0000 MHz
MAX_CHANNELS = 500
MAX_IMPORT_TEXT_LEN = 16 * 1024 * 1024  # 16 MiB
VALID_DELAYS = {-10, -5, 0, 1, 2, 3, 4, 5}


def validate_channel_index(index: int) -> None:
    if not 1 <= index <= 500:
        raise ValidationError(f"Channel index must be 1-500, got {index}")


def validate_volume(level: int) -> None:
    if not 0 <= level <= 15:
        raise ValidationError(f"Volume must be 0-15, got {level}")


def validate_squelch(level: int) -> None:
    if not 0 <= level <= 15:
        raise ValidationError(f"Squelch must be 0-15, got {level}")


def validate_contrast(level: int) -> None:
    if not 1 <= level <= 15:
        raise ValidationError(f"Contrast must be 1-15, got {level}")


def validate_charge_time(hours: int) -> None:
    if not 1 <= hours <= 16:
        raise ValidationError(f"Charge time must be 1-16 hours, got {hours}")


def contains_control_chars(s: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in s)


def validate_channel_name(name: str) -> None:
    if len(name) > 16:
        raise ValidationError(f"Channel name max 16 chars, got {len(name)}")
    if _INVALID_WIRE_CHARS.search(name):
        raise ValidationError("Channel name must not contain commas or line endings")
    if not name.isascii():
        raise ValidationError("Channel name must be ASCII")
    if contains_control_chars(name):
        raise ValidationError("Channel name must not contain control characters")


def validate_frequency_range(freq: int) -> None:
    """Validate raw frequency integer (in Hz / 100, i.e. 25.0000 MHz = 250000)."""
    if freq != 0 and not FREQ_MIN_RAW <= freq <= FREQ_MAX_RAW:
        raise ValidationError(
            f"Frequency must be 0 (empty) or {FREQ_MIN_RAW}-{FREQ_MAX_RAW}, got {freq}"
        )


def validate_delay(delay: int) -> None:
    if delay not in VALID_DELAYS:
        raise ValidationError(f"Delay must be one of {sorted(VALID_DELAYS)}, got {delay}")


def validate_ctcss_dcs(code: int) -> None:
    if not is_valid_wire_code(code):
        raise ValidationError(f"Invalid CTCSS/DCS wire code: {code}")


def validate_custom_search_index(index: int) -> None:
    if not 1 <= index <= 10:
        raise ValidationError(f"Custom search index must be 1-10, got {index}")


def validate_group_bitmask(bitmask: list[bool], expected_len: int | None = None) -> None:
    if not bitmask:
        raise ValidationError("Group bitmask must not be empty")
    if expected_len is not None and len(bitmask) != expected_len:
        raise ValidationError(
            f"Group bitmask must be exactly {expected_len} elements, got {len(bitmask)}"
        )
    if not any(bitmask):
        raise ValidationError("At least one group must be enabled")
