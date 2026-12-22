"""Typed domain objects for the Uniden scanner protocol."""

from __future__ import annotations

import decimal
import enum
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from uniden_scanner.exceptions import CommandError, ValidationError

_log = logging.getLogger(__name__)

_MAX_INBOUND_NAME_LEN = 64


def _clamp_inbound_name(name: str) -> str:
    """Bound a device-supplied name to a safety ceiling well above the 16-char spec max."""
    if len(name) > _MAX_INBOUND_NAME_LEN:
        _log.warning("Truncating oversized inbound name (%d chars)", len(name))
        return name[:_MAX_INBOUND_NAME_LEN]
    return name


class Modulation(enum.StrEnum):
    AUTO = "AUTO"
    AM = "AM"
    FM = "FM"
    NFM = "NFM"


class BacklightMode(enum.StrEnum):
    """Backlight behavior for the scanner's screen.

    Wire values AO/AF match bc125at-perl and bc125py (AO = Always On,
    AF = Always oFf) rather than a literal reading of the member names.
    This mapping is still pending one on-hardware confirmation: set
    ALWAYS_OFF via the CLI and confirm the physical screen goes dark.
    If hardware disagrees, revert this mapping (and the paired pinning
    test below) in one commit.
    """

    ALWAYS_OFF = "AF"
    ALWAYS_ON = "AO"
    KEYPRESS = "KY"
    SQUELCH = "SQ"
    KEY_AND_SQUELCH = "KS"


class PriorityMode(enum.IntEnum):
    OFF = 0
    ON = 1
    PLUS_ON = 2
    DO_NOT_DISTURB = 3


class Delay(enum.IntEnum):
    NEG_10 = -10
    NEG_5 = -5
    ZERO = 0
    ONE = 1
    TWO = 2
    THREE = 3
    FOUR = 4
    FIVE = 5


class CloseCallMode(enum.IntEnum):
    OFF = 0
    PRIORITY = 1
    DO_NOT_DISTURB = 2


# Largest accepted decimal exponent (``Decimal.adjusted()``) for a MHz value: |value| < 1e7 MHz.
# Far above the scanner's 512 MHz ceiling, but small enough that scaling cannot burn CPU.
_MAX_MHZ_ADJUSTED_EXPONENT = 6


@dataclass(frozen=True)
class Frequency:
    """Stores frequency as a raw integer (Hz / 100, e.g. 25.0000 MHz = 250000).

    Uses Decimal for MHz conversion to avoid float precision errors.
    """

    raw: int = 0

    @classmethod
    def from_mhz(cls, mhz: str | Decimal) -> Frequency:
        """Create from a MHz string or Decimal (e.g. '155.3125')."""
        try:
            d = Decimal(str(mhz))
            if not d.is_finite():
                raise ValidationError(f"Frequency must be a finite number, got {mhz!r}")
            if not d.is_zero() and d.adjusted() > _MAX_MHZ_ADJUSTED_EXPONENT:
                raise ValidationError(f"Invalid frequency: {mhz!r} (magnitude out of range)")
            with decimal.localcontext() as ctx:
                ctx.traps[decimal.Inexact] = True
                try:
                    scaled = d * 10000
                except decimal.Inexact:  # >28 significant digits, or underflow to 0
                    raise ValidationError(
                        f"Frequency must have at most 4 decimal places, got {mhz!r}"
                    ) from None
        except decimal.DecimalException as exc:
            raise ValidationError(f"Invalid frequency: {mhz!r}") from exc
        if scaled != scaled.to_integral_value():
            raise ValidationError(f"Frequency must have at most 4 decimal places, got {mhz!r}")
        return cls(raw=int(scaled))

    @property
    def mhz(self) -> Decimal:
        return Decimal(self.raw) / 10000

    @property
    def wire_format(self) -> str:
        """8-digit zero-padded string for wire protocol."""
        return f"{self.raw:08d}"

    @property
    def is_empty(self) -> bool:
        return self.raw == 0

    def __str__(self) -> str:
        if self.is_empty:
            return "0"
        return f"{self.mhz:.4f}"


@dataclass
class Channel:
    index: int
    name: str = ""
    frequency: Frequency = field(default_factory=Frequency)
    modulation: Modulation = Modulation.AUTO
    ctcss_dcs: int = 0
    delay: Delay = Delay.TWO
    lockout: bool = False
    priority: bool = False

    @property
    def is_empty(self) -> bool:
        return self.frequency.is_empty

    def to_wire_params(self) -> list[str]:
        """Serialize to CIN command parameter list."""
        return [
            str(self.index),
            self.name,
            self.frequency.wire_format,
            self.modulation.value,
            str(self.ctcss_dcs),
            str(self.delay.value),
            "1" if self.lockout else "0",
            "1" if self.priority else "0",
        ]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> Channel:
        """Deserialize from CIN response fields (after command prefix stripped)."""
        if len(fields) < 8:
            raise CommandError(f"Malformed CIN response: {fields!r}")
        try:
            return cls(
                index=int(fields[0]),
                name=_clamp_inbound_name(fields[1]),
                frequency=Frequency(raw=int(fields[2])),
                modulation=Modulation(fields[3]),
                ctcss_dcs=int(fields[4]),
                delay=Delay(int(fields[5])),
                lockout=fields[6] == "1",
                priority=fields[7] == "1",
            )
        except (ValueError, IndexError) as exc:
            raise CommandError(f"Malformed CIN response: {fields!r}") from exc


def _parse_bitmask(wire: str, length: int | None = None) -> list[bool]:
    """Parse a bitmask string like '1001100110' into a list of bools.

    If length is None, parses the full wire string (device-adaptive).
    If length is given, the wire string must be exactly that many chars.
    """
    if length is not None and len(wire) != length:
        raise CommandError(f"Malformed bitmask response: expected {length} chars, got {wire!r}")
    if any(c not in "01" for c in wire):
        raise CommandError(f"Malformed bitmask response: expected only 0/1 chars, got {wire!r}")
    return [c == "1" for c in wire]


def _format_bitmask(bits: list[bool]) -> str:
    """Format a list of bools into a bitmask string."""
    return "".join("1" if b else "0" for b in bits)


# CAVEAT (unverified against hardware, 2026-07-16): SCG/SSG/CSG wire polarity
# (0=enabled, 1=disabled) is from the BC125AT spec, not confirmed on hardware.
# Same guess-class as Round 2 BacklightMode. Revert this isolated commit if a real
# device shows True=enabled maps to wire "1".
def _format_group_bitmask(bits: list[bool]) -> str:
    # BC125AT SCG/SSG/CSG: wire 0 = enabled, 1 = disabled (inverse of CLC bands).
    return "".join("0" if b else "1" for b in bits)


def _parse_group_bitmask(wire: str, length: int | None = None) -> list[bool]:
    return [not b for b in _parse_bitmask(wire, length=length)]


@dataclass
class ScannerGroup:
    """10-element channel group enable/disable (SCG command)."""

    groups: list[bool] = field(default_factory=lambda: [True] * 10)

    def to_wire(self) -> str:
        return _format_group_bitmask(self.groups)

    @classmethod
    def from_wire(cls, wire: str) -> ScannerGroup:
        return cls(groups=_parse_group_bitmask(wire, length=10))


@dataclass
class ServiceSearchGroup:
    """10-element service search group (SSG command)."""

    groups: list[bool] = field(default_factory=lambda: [True] * 10)

    def to_wire(self) -> str:
        return _format_group_bitmask(self.groups)

    @classmethod
    def from_wire(cls, wire: str) -> ServiceSearchGroup:
        return cls(groups=_parse_group_bitmask(wire, length=10))


@dataclass
class CustomSearchGroup:
    """10-element custom search group (CSG command)."""

    groups: list[bool] = field(default_factory=lambda: [True] * 10)

    def to_wire(self) -> str:
        return _format_group_bitmask(self.groups)

    @classmethod
    def from_wire(cls, wire: str) -> CustomSearchGroup:
        return cls(groups=_parse_group_bitmask(wire, length=10))


@dataclass
class CloseCallSettings:
    """Close Call settings (CLC command)."""

    mode: CloseCallMode = CloseCallMode.OFF
    alert_beep: bool = False
    alert_light: bool = False
    bands: list[bool] = field(default_factory=lambda: [True] * 5)
    cc_override: bool = False

    def to_wire_params(self) -> list[str]:
        return [
            str(self.mode.value),
            "1" if self.alert_beep else "0",
            "1" if self.alert_light else "0",
            _format_bitmask(self.bands),
            "1" if self.cc_override else "0",
        ]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> CloseCallSettings:
        if len(fields) < 4:
            raise CommandError(f"Malformed CLC response: {fields!r}")
        try:
            return cls(
                mode=CloseCallMode(int(fields[0])),
                alert_beep=fields[1] == "1",
                alert_light=fields[2] == "1",
                bands=_parse_bitmask(fields[3], length=5),
                cc_override=fields[4] == "1" if len(fields) > 4 else False,
            )
        except (ValueError, IndexError) as exc:
            raise CommandError(f"Malformed CLC response: {fields!r}") from exc


# CAVEAT (unverified against hardware, 2026-07-16): the BC125AT SCO second field is
# modeled here as CTCSS/DCS tone search (CODE_SRCH), per spec — the PC protocol has
# no persisted search-direction setting. Lower confidence than the KBP/group-polarity
# fixes. Wire bytes are unchanged (0/1); only the semantic label changed. Revert this
# isolated commit if hardware disagrees.
@dataclass
class SearchSettings:
    """Search/Close Call settings (SCO command): SCO,[DLY],[CODE_SRCH]."""

    delay: Delay = Delay.TWO
    code_search: bool = False  # CTCSS/DCS tone search on/off

    def to_wire_params(self) -> list[str]:
        return [str(self.delay.value), "1" if self.code_search else "0"]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> SearchSettings:
        if len(fields) < 2:
            raise CommandError(f"Malformed SCO response: {fields!r}")
        try:
            return cls(delay=Delay(int(fields[0])), code_search=fields[1] == "1")
        except (ValueError, IndexError) as exc:
            raise CommandError(f"Malformed SCO response: {fields!r}") from exc


@dataclass
class CustomSearchRange:
    """Custom search range (CSP command)."""

    index: int = 1
    lower: Frequency = field(default_factory=Frequency)
    upper: Frequency = field(default_factory=Frequency)

    def to_wire_params(self) -> list[str]:
        return [str(self.index), self.lower.wire_format, self.upper.wire_format]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> CustomSearchRange:
        if len(fields) < 3:
            raise CommandError(f"Malformed CSP response: {fields!r}")
        try:
            return cls(
                index=int(fields[0]),
                lower=Frequency(raw=int(fields[1])),
                upper=Frequency(raw=int(fields[2])),
            )
        except (ValueError, IndexError) as exc:
            raise CommandError(f"Malformed CSP response: {fields!r}") from exc


@dataclass
class KeypadSettings:
    """Keypad lock and beep settings (KBP command)."""

    # CAVEAT (unverified against hardware, 2026-07-16): KBP field order and beep-level
    # encoding (LEVEL 0=on/99=off, then LOCK 0/1) are taken from the BC125AT Operation
    # Spec, not confirmed on a physical UBC125XLT. Round 2's BacklightMode AO/AF fix was
    # the same class of guess. If hardware shows the previous mapping was right, revert
    # this commit — it is deliberately isolated.
    _KBP_BEEP_ON = "0"  # BC125AT KBP LEVEL: 0 = Auto/on
    _KBP_BEEP_OFF = "99"  # 99 = OFF

    lock: bool = False
    beep: bool = True

    def to_wire_params(self) -> list[str]:
        return [
            self._KBP_BEEP_ON if self.beep else self._KBP_BEEP_OFF,
            "1" if self.lock else "0",
        ]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> KeypadSettings:
        if len(fields) < 2:
            raise CommandError(f"Malformed KBP response: {fields!r}")
        return cls(beep=fields[0] == cls._KBP_BEEP_ON, lock=fields[1] == "1")


def channel_to_dict(ch: Channel) -> dict[str, Any]:
    """Convert a Channel to a JSON-serializable dict."""
    return {
        "index": ch.index,
        "name": ch.name,
        "frequency_mhz": str(ch.frequency.mhz) if not ch.frequency.is_empty else "0",
        "frequency_raw": ch.frequency.raw,
        "modulation": ch.modulation.value,
        "ctcss_dcs": ch.ctcss_dcs,
        "delay": ch.delay.value,
        "lockout": ch.lockout,
        "priority": ch.priority,
    }


def _as_bool(v: Any) -> bool:
    """Coerce a JSON value to bool, treating stringy 'false'/'0'/'no' as False.

    Matches the CSV import path's semantics so a JSON string ``"false"``
    doesn't fall through Python's bare ``bool()`` truthiness and silently
    enable lockout/priority.
    """
    if isinstance(v, str):
        return v.lower() in ("true", "1", "yes")
    return bool(v)


def _as_int(v: object, field: str) -> int:
    """Coerce a JSON value to int without silent truncation.

    Accepts ints, integral floats and numeric strings; rejects bools, fractional or
    non-finite floats, and anything else.
    """
    if isinstance(v, bool):
        raise TypeError(f"{field} must be an integer, got bool")
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if v.is_integer():
            return int(v)
        raise TypeError(f"{field} must be an integer, got {v!r}")
    if isinstance(v, str):
        return int(v)
    raise TypeError(f"{field} must be an integer, got {type(v).__name__}")


def channel_from_dict(d: dict[str, Any]) -> Channel:
    """Create a Channel from a dict (as produced by channel_to_dict).

    Fields are coerced to their expected types here so a type mismatch (e.g. a
    JSON string where an int is expected) raises cleanly at import time instead
    of surfacing as a raw TypeError deep inside upload-time validation.
    """
    return Channel(
        index=_as_int(d["index"], "index"),
        name=d.get("name", ""),
        frequency=Frequency(raw=_as_int(d["frequency_raw"], "frequency_raw")),
        modulation=Modulation(d.get("modulation", "AUTO")),
        ctcss_dcs=_as_int(d.get("ctcss_dcs", 0), "ctcss_dcs"),
        delay=Delay(_as_int(d.get("delay", 2), "delay")),
        lockout=_as_bool(d.get("lockout", False)),
        priority=_as_bool(d.get("priority", False)),
    )


# --- Scanner real-time status (GLG command) ---


@dataclass(frozen=True)
class ScannerStatus:
    """Real-time scanner reception state from the undocumented GLG command.

    When the scanner is actively scanning (no reception), ``frequency`` will be
    empty and ``squelch_open`` will be False.  When the scanner is stopped on a
    transmission, all fields are populated.
    """

    frequency: Frequency = field(default_factory=Frequency)
    modulation: Modulation = Modulation.AUTO
    attenuation: bool = False
    ctcss_dcs: int = 0
    channel_name: str = ""
    squelch_open: bool = False
    muted: bool = False
    channel_number: int = 0
    signal_strength: int | None = None

    @property
    def is_receiving(self) -> bool:
        """True when the scanner is stopped on a transmission."""
        return self.squelch_open and not self.frequency.is_empty

    @property
    def is_scanning(self) -> bool:
        """True when the scanner is actively scanning (no reception)."""
        return self.frequency.is_empty

    @classmethod
    def from_glg_fields(cls, fields: list[str]) -> ScannerStatus:
        """Parse GLG response fields into a ScannerStatus.

        Expected field layout (after command prefix is stripped):
        [0] frequency  [1] modulation  [2] attenuation  [3] ctcss/dcs
        [4] (empty)    [5] (empty)     [6] channel name  [7] squelch
        [8] mute       [9] (empty)    [10] channel number

        All fields may be empty when the scanner is actively scanning.
        """
        # All-empty means scanning
        if not fields or all(f == "" for f in fields):
            return cls()

        def _field(idx: int) -> str:
            return fields[idx] if idx < len(fields) else ""

        mod_str = _field(1)
        try:
            mod = Modulation(mod_str) if mod_str else Modulation.AUTO
        except ValueError:
            _log.debug("Unrecognized GLG modulation %r; coercing to AUTO", mod_str)
            mod = Modulation.AUTO

        att_str = _field(2)
        ctcss_str = _field(3)
        name = _clamp_inbound_name(_field(6))
        sql_str = _field(7)
        mut_str = _field(8)
        chan_str = _field(10)

        try:
            freq_str = _field(0)
            freq = Frequency() if not freq_str else Frequency(raw=int(freq_str))
            return cls(
                frequency=freq,
                modulation=mod,
                attenuation=att_str == "1",
                ctcss_dcs=int(ctcss_str) if ctcss_str else 0,
                channel_name=name,
                squelch_open=sql_str == "1",
                muted=mut_str == "1",
                channel_number=int(chan_str) if chan_str else 0,
            )
        except (ValueError, IndexError) as exc:
            raise CommandError(f"Malformed GLG response: {fields!r}") from exc


# --- Scanner state snapshot ---


@dataclass
class ScannerSnapshot:
    """Complete snapshot of all configurable scanner state."""

    volume: int = 8
    squelch: int = 3
    backlight: BacklightMode = BacklightMode.ALWAYS_OFF
    contrast: int = 8
    charge_time: int = 14
    keypad: KeypadSettings = field(default_factory=KeypadSettings)
    priority: PriorityMode = PriorityMode.OFF
    weather_alert: bool = False
    search_settings: SearchSettings = field(default_factory=SearchSettings)
    close_call: CloseCallSettings = field(default_factory=CloseCallSettings)
    channel_group: ScannerGroup = field(default_factory=ScannerGroup)
    service_search_group: ServiceSearchGroup = field(default_factory=ServiceSearchGroup)
    custom_search_group: CustomSearchGroup = field(default_factory=CustomSearchGroup)
    custom_search_ranges: list[CustomSearchRange] = field(default_factory=list)
    channels: list[Channel] | None = None


# --- Channel lookup utilities ---


def find_channels_by_frequency(channels: list[Channel], freq: Frequency) -> list[Channel]:
    """Return all channels matching the given frequency exactly."""
    return [ch for ch in channels if ch.frequency.raw == freq.raw and not ch.is_empty]


def find_channels_in_range(
    channels: list[Channel], low: Frequency, high: Frequency
) -> list[Channel]:
    """Return all channels whose frequency falls within [low, high]."""
    return [ch for ch in channels if not ch.is_empty and low.raw <= ch.frequency.raw <= high.raw]


def build_frequency_index(channels: list[Channel]) -> dict[int, Channel]:
    """Build a dict mapping frequency raw values to channels for O(1) lookup.

    If multiple channels share a frequency, the last one wins.
    """
    return {ch.frequency.raw: ch for ch in channels if not ch.is_empty}
