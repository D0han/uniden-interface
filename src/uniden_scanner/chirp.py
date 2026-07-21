"""Convert CHIRP CSV exports to Channel objects."""

from __future__ import annotations

import csv
import decimal
import io
import logging
import warnings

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

_log = logging.getLogger(__name__)


def import_chirp_csv(csv_text: str) -> list[Channel]:
    """Import channels from a CHIRP CSV export."""
    if len(csv_text) > MAX_IMPORT_TEXT_LEN:
        raise ValidationError(f"CHIRP import rejected: input exceeds {MAX_IMPORT_TEXT_LEN} bytes")
    reader = csv.DictReader(io.StringIO(csv_text))
    channels: list[Channel] = []
    skipped = 0
    for i, row in enumerate(reader, start=1):
        if len(channels) >= MAX_CHANNELS:
            warnings.warn(
                f"CHIRP import: truncated to {MAX_CHANNELS} channels (max)",
                stacklevel=2,
            )
            break
        try:
            name = (row.get("Name") or "")[:16]
            validate_channel_name(name)
            freq = Frequency.from_mhz(row["Frequency"])
            if not (FREQ_MIN_RAW <= freq.raw <= FREQ_MAX_RAW):
                warnings.warn(
                    f"Skipping '{name}' ({row['Frequency']} MHz) — out of BC125AT range",
                    stacklevel=2,
                )
                skipped += 1
                continue
            tone_mode = row.get("Tone", "")
            ctcss_dcs = 0
            if tone_mode == "TSQL":
                try:
                    ctcss_freq = f"{float(row.get('cToneFreq', '0')):.1f}"
                except ValueError:
                    warnings.warn(
                        f"Channel '{name}' has malformed CTCSS tone value "
                        f"{row.get('cToneFreq', '0')!r} — importing without tone",
                        stacklevel=2,
                    )
                else:
                    try:
                        ctcss_dcs = ctcss_freq_to_wire(ctcss_freq)
                    except ValueError:
                        warnings.warn(
                            f"Channel '{name}' has unsupported CTCSS tone "
                            f"{row.get('cToneFreq', '0')} Hz — importing without tone",
                            stacklevel=2,
                        )
            elif tone_mode == "Tone":
                # CHIRP "Tone" is transmit-only encode (the access tone a TX
                # radio sends); a receive-only scanner has no RX squelch
                # requirement, so no CTCSS/DCS filter is programmed. rToneFreq
                # is deliberately ignored.
                warnings.warn(
                    f"Channel '{name}' has transmit-only CHIRP 'Tone' mode "
                    f"(no receive squelch tone) — importing without tone",
                    stacklevel=2,
                )
            elif tone_mode == "DTCS":
                try:
                    dcs_code = int(row.get("DtcsCode", "0"))
                except ValueError:
                    warnings.warn(
                        f"Channel '{name}' has malformed DCS code value "
                        f"{row.get('DtcsCode', '0')!r} — importing without tone",
                        stacklevel=2,
                    )
                else:
                    try:
                        ctcss_dcs = dcs_code_to_wire(dcs_code)
                    except ValueError:
                        warnings.warn(
                            f"Channel '{name}' has unsupported DCS code "
                            f"{row.get('DtcsCode', '0')} — importing without tone",
                            stacklevel=2,
                        )
            elif tone_mode != "":
                warnings.warn(
                    f"Channel '{name}' has unsupported tone mode {tone_mode!r} "
                    f"— importing without tone",
                    stacklevel=2,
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
