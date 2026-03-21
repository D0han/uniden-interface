"""Typed domain objects for the Uniden scanner protocol."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


class Modulation(enum.StrEnum):
    AUTO = "AUTO"
    AM = "AM"
    FM = "FM"
    NFM = "NFM"


class BacklightMode(enum.StrEnum):
    ALWAYS_OFF = "AO"
    ALWAYS_ON = "AF"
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


class SearchDirection(enum.IntEnum):
    FORWARD = 0
    REVERSE = 1


class CloseCallMode(enum.IntEnum):
    OFF = 0
    PRIORITY = 1
    DO_NOT_DISTURB = 2


@dataclass(frozen=True)
class Frequency:
    """Stores frequency as a raw integer (Hz / 100, e.g. 25.0000 MHz = 250000).

    Uses Decimal for MHz conversion to avoid float precision errors.
    """

    raw: int = 0

    @classmethod
    def from_mhz(cls, mhz: str | Decimal) -> Frequency:
        """Create from a MHz string or Decimal (e.g. '155.3125')."""
        d = Decimal(str(mhz))
        raw = int(d * 10000)
        return cls(raw=raw)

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
        raw_freq = int(fields[2])
        return cls(
            index=int(fields[0]),
            name=fields[1],
            frequency=Frequency(raw=raw_freq),
            modulation=Modulation(fields[3]),
            ctcss_dcs=int(fields[4]),
            delay=Delay(int(fields[5])),
            lockout=fields[6] == "1",
            priority=fields[7] == "1",
        )


def _parse_bitmask(wire: str, length: int | None = None) -> list[bool]:
    """Parse a bitmask string like '1001100110' into a list of bools.

    If length is None, parses the full wire string (device-adaptive).
    If length is given, requires at least that many chars and truncates.
    """
    actual = length if length is not None else len(wire)
    if len(wire) < actual:
        raise ValueError(f"Expected bitmask of length {actual}, got {len(wire)}")
    return [c == "1" for c in wire[:actual]]


def _format_bitmask(bits: list[bool]) -> str:
    """Format a list of bools into a bitmask string."""
    return "".join("1" if b else "0" for b in bits)


@dataclass
class ScannerGroup:
    """10-element channel group enable/disable (SCG command)."""

    groups: list[bool] = field(default_factory=lambda: [True] * 10)

    def to_wire(self) -> str:
        return _format_bitmask(self.groups)

    @classmethod
    def from_wire(cls, wire: str) -> ScannerGroup:
        return cls(groups=_parse_bitmask(wire))


@dataclass
class ServiceSearchGroup:
    """10-element service search group (SSG command)."""

    groups: list[bool] = field(default_factory=lambda: [True] * 10)

    def to_wire(self) -> str:
        return _format_bitmask(self.groups)

    @classmethod
    def from_wire(cls, wire: str) -> ServiceSearchGroup:
        return cls(groups=_parse_bitmask(wire))


@dataclass
class CustomSearchGroup:
    """10-element custom search group (CSG command)."""

    groups: list[bool] = field(default_factory=lambda: [True] * 10)

    def to_wire(self) -> str:
        return _format_bitmask(self.groups)

    @classmethod
    def from_wire(cls, wire: str) -> CustomSearchGroup:
        return cls(groups=_parse_bitmask(wire))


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
        return cls(
            mode=CloseCallMode(int(fields[0])),
            alert_beep=fields[1] == "1",
            alert_light=fields[2] == "1",
            bands=_parse_bitmask(fields[3]),
            cc_override=fields[4] == "1" if len(fields) > 4 else False,
        )


@dataclass
class SearchSettings:
    """Search/Close Call settings (SCO command)."""

    delay: Delay = Delay.TWO
    direction: SearchDirection = SearchDirection.FORWARD

    def to_wire_params(self) -> list[str]:
        return [str(self.delay.value), str(self.direction.value)]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> SearchSettings:
        return cls(delay=Delay(int(fields[0])), direction=SearchDirection(int(fields[1])))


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
        return cls(
            index=int(fields[0]),
            lower=Frequency(raw=int(fields[1])),
            upper=Frequency(raw=int(fields[2])),
        )


@dataclass
class KeypadSettings:
    """Keypad lock and beep settings (KBP command)."""

    lock: bool = False
    beep: bool = True

    def to_wire_params(self) -> list[str]:
        return ["1" if self.lock else "0", "1" if self.beep else "0"]

    @classmethod
    def from_wire_fields(cls, fields: list[str]) -> KeypadSettings:
        return cls(lock=fields[0] == "1", beep=fields[1] == "1")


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


def channel_from_dict(d: dict[str, Any]) -> Channel:
    """Create a Channel from a dict (as produced by channel_to_dict)."""
    return Channel(
        index=d["index"],
        name=d.get("name", ""),
        frequency=Frequency(raw=d["frequency_raw"]),
        modulation=Modulation(d.get("modulation", "AUTO")),
        ctcss_dcs=d.get("ctcss_dcs", 0),
        delay=Delay(d.get("delay", 2)),
        lockout=d.get("lockout", False),
        priority=d.get("priority", False),
    )
