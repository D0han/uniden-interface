"""CTCSS/DCS code table from BC125AT protocol specification (page 63).

Wire format uses integer codes:
  0 = None, 127 = Search, 240 = No Tone (special codes)
  64-113 = CTCSS tones (50 tones)
  128-231 = DCS codes (104 codes)
"""

from __future__ import annotations

import decimal
from decimal import Decimal

# Special codes
CTCSS_DCS_NONE = 0
CTCSS_DCS_SEARCH = 127
CTCSS_DCS_NO_TONE = 240

# CTCSS tones: wire code -> frequency in Hz (as string for display)
CTCSS_TONES: dict[int, str] = {
    64: "67.0",
    65: "69.3",
    66: "71.9",
    67: "74.4",
    68: "77.0",
    69: "79.7",
    70: "82.5",
    71: "85.4",
    72: "88.5",
    73: "91.5",
    74: "94.8",
    75: "97.4",
    76: "100.0",
    77: "103.5",
    78: "107.2",
    79: "110.9",
    80: "114.8",
    81: "118.8",
    82: "123.0",
    83: "127.3",
    84: "131.8",
    85: "136.5",
    86: "141.3",
    87: "146.2",
    88: "151.4",
    89: "156.7",
    90: "159.8",
    91: "162.2",
    92: "165.5",
    93: "167.9",
    94: "171.3",
    95: "173.8",
    96: "177.3",
    97: "179.9",
    98: "183.5",
    99: "186.2",
    100: "189.9",
    101: "192.8",
    102: "196.6",
    103: "199.5",
    104: "203.5",
    105: "206.5",
    106: "210.7",
    107: "218.1",
    108: "225.7",
    109: "229.1",
    110: "233.6",
    111: "241.8",
    112: "250.3",
    113: "254.1",
}

# DCS codes: wire code -> DCS code number
DCS_CODES: dict[int, int] = {
    128: 23,
    129: 25,
    130: 26,
    131: 31,
    132: 32,
    133: 36,
    134: 43,
    135: 47,
    136: 51,
    137: 53,
    138: 54,
    139: 65,
    140: 71,
    141: 72,
    142: 73,
    143: 74,
    144: 114,
    145: 115,
    146: 116,
    147: 122,
    148: 125,
    149: 131,
    150: 132,
    151: 134,
    152: 143,
    153: 145,
    154: 152,
    155: 155,
    156: 156,
    157: 162,
    158: 165,
    159: 172,
    160: 174,
    161: 205,
    162: 212,
    163: 223,
    164: 225,
    165: 226,
    166: 243,
    167: 244,
    168: 245,
    169: 246,
    170: 251,
    171: 252,
    172: 255,
    173: 261,
    174: 263,
    175: 265,
    176: 266,
    177: 271,
    178: 274,
    179: 306,
    180: 311,
    181: 315,
    182: 325,
    183: 331,
    184: 332,
    185: 343,
    186: 346,
    187: 351,
    188: 356,
    189: 364,
    190: 365,
    191: 371,
    192: 411,
    193: 412,
    194: 413,
    195: 423,
    196: 431,
    197: 432,
    198: 445,
    199: 446,
    200: 452,
    201: 454,
    202: 455,
    203: 462,
    204: 464,
    205: 465,
    206: 466,
    207: 503,
    208: 506,
    209: 516,
    210: 523,
    211: 526,
    212: 532,
    213: 546,
    214: 565,
    215: 606,
    216: 612,
    217: 624,
    218: 627,
    219: 631,
    220: 632,
    221: 654,
    222: 662,
    223: 664,
    224: 703,
    225: 712,
    226: 723,
    227: 731,
    228: 732,
    229: 734,
    230: 743,
    231: 754,
}

SPECIAL_CODES: dict[int, str] = {
    CTCSS_DCS_NONE: "None",
    CTCSS_DCS_SEARCH: "Search",
    CTCSS_DCS_NO_TONE: "No Tone",
}

# Reverse lookups
_CTCSS_BY_FREQ: dict[str, int] = {v: k for k, v in CTCSS_TONES.items()}
_DCS_BY_CODE: dict[int, int] = {v: k for k, v in DCS_CODES.items()}


def wire_code_to_display(code: int) -> str:
    """Convert a wire code to a human-readable string."""
    if code in SPECIAL_CODES:
        return SPECIAL_CODES[code]
    if code in CTCSS_TONES:
        return f"CTCSS {CTCSS_TONES[code]} Hz"
    if code in DCS_CODES:
        return f"DCS {DCS_CODES[code]}"
    return f"Unknown({code})"


def ctcss_freq_to_wire(freq: str) -> int:
    """Convert a CTCSS frequency string to its wire code."""
    if freq not in _CTCSS_BY_FREQ:
        raise ValueError(f"Unknown CTCSS frequency: {freq}")
    return _CTCSS_BY_FREQ[freq]


def dcs_code_to_wire(code: int) -> int:
    """Convert a DCS code number to its wire code."""
    if code not in _DCS_BY_CODE:
        raise ValueError(f"Unknown DCS code: {code}")
    return _DCS_BY_CODE[code]


def is_valid_wire_code(code: int) -> bool:
    """Check if a wire code is valid."""
    return code in SPECIAL_CODES or code in CTCSS_TONES or code in DCS_CODES


_SPECIAL_BY_NAME: dict[str, int] = {v.lower(): k for k, v in SPECIAL_CODES.items()}


_ONE_DECIMAL = Decimal("0.1")
_MAX_CTCSS_ADJUSTED_EXPONENT = 3


def _ctcss_display_to_wire(raw: str) -> int:
    """Parse the frequency part of a "CTCSS <freq>[ Hz]" display string.

    Accepts integers ("100"), one decimal place ("100.0") and a case-insensitive "Hz"
    suffix. Never rounds: "67.05" is rejected rather than treated as 67.0.
    """
    text = raw.strip()
    if text[-2:].lower() == "hz":
        text = text[:-2].rstrip()
    try:
        d = Decimal(text)
        if not d.is_finite() or d.adjusted() > _MAX_CTCSS_ADJUSTED_EXPONENT:
            raise ValueError
        q = d.quantize(_ONE_DECIMAL)
        if q != d:
            raise ValueError
    except (decimal.DecimalException, ValueError):
        raise ValueError(f"Unknown CTCSS frequency: {raw!r}") from None
    return ctcss_freq_to_wire(f"{q}")


def display_to_wire_code(text: str) -> int:
    """Convert a display string or raw integer string to a wire code.

    Accepts formats like:
      "79"              -> 79  (raw wire code)
      "CTCSS 110.9"    -> 79  (with or without "Hz")
      "CTCSS 110.9 Hz" -> 79
      "DCS 023"        -> 128
      "DCS 23"         -> 128
      "None"           -> 0
      "Search"         -> 127
      "No Tone"        -> 240
    """
    text = text.strip()
    if not text:
        return CTCSS_DCS_NONE

    # Try raw integer first
    try:
        code = int(text)
    except ValueError:
        pass
    else:
        if not is_valid_wire_code(code):
            raise ValueError(f"Invalid CTCSS/DCS wire code: {code}")
        return code

    lower = text.lower()

    # Special names
    if lower in _SPECIAL_BY_NAME:
        return _SPECIAL_BY_NAME[lower]

    # "CTCSS 110.9" or "CTCSS 110.9 Hz"
    if lower.startswith("ctcss"):
        return _ctcss_display_to_wire(text[5:])

    # "DCS 023" or "DCS 23"
    if lower.startswith("dcs"):
        code_str = text[3:].strip()
        return dcs_code_to_wire(int(code_str))

    raise ValueError(f"Unrecognized CTCSS/DCS value: {text!r}")
