"""Convert CHIRP CSV exports to Channel objects."""

from __future__ import annotations

import decimal
import logging
from decimal import ROUND_DOWN, Decimal

from uniden_scanner.channels_io import iter_csv_rows
from uniden_scanner.ctcss_dcs import ctcss_freq_to_wire, dcs_code_to_wire
from uniden_scanner.exceptions import ValidationError
from uniden_scanner.models import Channel, Delay, Frequency, Modulation
from uniden_scanner.validators import (
    FREQ_MAX_RAW,
    FREQ_MIN_RAW,
    MAX_CHANNELS,
    MAX_IMPORT_TEXT_LEN,
    validate_channel_name,
)

_MODE_MAP = {"FM": Modulation.FM, "NFM": Modulation.NFM, "AM": Modulation.AM}

_RESOLUTION_MHZ = Decimal("0.0001")  # 100 Hz, the scanner's wire resolution

_log = logging.getLogger(__name__)


def _parse_chirp_frequency(text: str, name: str) -> Frequency:
    """Parse a CHIRP MHz value, truncating (with a warning) anything finer than 100 Hz.

    CHIRP exports 6.25 kHz / 8.33 kHz raster channels (PMR446, airband) with up to six
    decimals, which the scanner itself truncates to its 100 Hz resolution.
    """
    try:
        d = Decimal(text)
        if not d.is_finite():
            raise ValidationError(f"Invalid frequency: {text!r}")
        q = d.quantize(_RESOLUTION_MHZ, rounding=ROUND_DOWN)
    except decimal.DecimalException as exc:
        raise ValidationError(f"Invalid frequency: {text!r}") from exc
    if q != d:
        _log.warning(
            "Channel '%s': %s MHz truncated to %s MHz (scanner resolution is 100 Hz)",
            name,
            d,
            q,
        )
        return Frequency.from_mhz(q)
    return Frequency.from_mhz(text)


def import_chirp_csv(csv_text: str) -> list[Channel]:
    """Import channels from a CHIRP CSV export."""
    if len(csv_text) > MAX_IMPORT_TEXT_LEN:
        raise ValidationError(f"CHIRP import rejected: input exceeds {MAX_IMPORT_TEXT_LEN} bytes")
    channels: list[Channel] = []
    skipped = 0
    for i, row in iter_csv_rows(csv_text, "CHIRP"):
        if len(channels) >= MAX_CHANNELS:
            _log.warning("CHIRP import: truncated to %d channels (max)", MAX_CHANNELS)
            break
        try:
            name = (row.get("Name") or "")[:16]
            validate_channel_name(name)
            freq = _parse_chirp_frequency(row["Frequency"], name)
            if not (FREQ_MIN_RAW <= freq.raw <= FREQ_MAX_RAW):
                _log.warning(
                    "Skipping '%s' (%s MHz) — out of BC125AT range",
                    name,
                    freq.mhz,
                )
                skipped += 1
                continue
            tone_mode = row.get("Tone", "")
            ctcss_dcs = 0
            if tone_mode == "TSQL":
                try:
                    ctcss_freq = f"{float(row.get('cToneFreq', '0')):.1f}"
                except ValueError:
                    _log.warning(
                        "Channel '%s' has malformed CTCSS tone value %r — importing without tone",
                        name,
                        row.get("cToneFreq", "0"),
                    )
                else:
                    try:
                        ctcss_dcs = ctcss_freq_to_wire(ctcss_freq)
                    except ValueError:
                        _log.warning(
                            "Channel '%s' has unsupported CTCSS tone %s Hz "
                            "— importing without tone",
                            name,
                            ctcss_freq,
                        )
            elif tone_mode == "Tone":
                # CHIRP "Tone" is transmit-only encode (the access tone a TX
                # radio sends); a receive-only scanner has no RX squelch
                # requirement, so no CTCSS/DCS filter is programmed. rToneFreq
                # is deliberately ignored.
                _log.warning(
                    "Channel '%s' has transmit-only CHIRP 'Tone' mode "
                    "(no receive squelch tone) — importing without tone",
                    name,
                )
            elif tone_mode == "DTCS":
                dcs_polarity = row.get("DtcsPolarity", "NN")
                # DtcsPolarity is <TX><RX>, each N (normal) or R (reversed).
                # The scanner's DCS table has only normal-polarity codes, so a
                # reversed RX polarity ("*R") cannot be represented — programming
                # the normal code would silently never break squelch. The TX
                # character is irrelevant to this receive-only device.
                if dcs_polarity[1:2].upper() == "R":
                    _log.warning(
                        "Channel '%s' has reversed-polarity DCS (DtcsPolarity=%r) "
                        "unsupported by this receive-only scanner — importing without tone",
                        name,
                        dcs_polarity,
                    )
                else:
                    try:
                        dcs_code = int(row.get("DtcsCode", "0"))
                    except ValueError:
                        _log.warning(
                            "Channel '%s' has malformed DCS code value %r — importing without tone",
                            name,
                            row.get("DtcsCode", "0"),
                        )
                    else:
                        try:
                            ctcss_dcs = dcs_code_to_wire(dcs_code)
                        except ValueError:
                            _log.warning(
                                "Channel '%s' has unsupported DCS code %s — importing without tone",
                                name,
                                dcs_code,
                            )
            elif tone_mode != "":
                _log.warning(
                    "Channel '%s' has unsupported tone mode %r — importing without tone",
                    name,
                    tone_mode,
                )
            channels.append(
                Channel(
                    index=len(channels) + 1,
                    name=name,
                    frequency=freq,
                    modulation=_MODE_MAP.get(row.get("Mode", ""), Modulation.AUTO),
                    ctcss_dcs=ctcss_dcs,
                    delay=Delay.TWO,
                    lockout=row.get("Skip", "") == "S",
                    priority=False,
                )
            )
        except (KeyError, ValueError, TypeError, decimal.InvalidOperation, ValidationError) as exc:
            raise ValidationError(f"CHIRP row {i}: {exc}") from exc

    if skipped:
        _log.warning("CHIRP import: %d imported, %d skipped (out of range)", len(channels), skipped)
    return channels
