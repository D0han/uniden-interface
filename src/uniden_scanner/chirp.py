"""Convert CHIRP CSV exports to Channel objects."""
from __future__ import annotations

import contextlib
import csv
import io
import sys

from uniden_scanner.ctcss_dcs import ctcss_freq_to_wire, dcs_code_to_wire
from uniden_scanner.models import Channel, Frequency, Modulation

_MODE_MAP = {"FM": Modulation.FM, "NFM": Modulation.NFM, "AM": Modulation.AM}
_FREQ_MIN_RAW = 250000   # 25.0000 MHz
_FREQ_MAX_RAW = 5120000  # 512.0000 MHz


def import_chirp_csv(csv_text: str) -> list[Channel]:
    """Import channels from a CHIRP CSV export."""
    reader = csv.DictReader(io.StringIO(csv_text))
    channels: list[Channel] = []
    for row in reader:
        name = row.get("Name", "")[:16]
        freq = Frequency.from_mhz(row["Frequency"])
        if not (_FREQ_MIN_RAW <= freq.raw <= _FREQ_MAX_RAW):
            print(
                f"Warning: skipping '{name}' ({row['Frequency']} MHz) — out of BC125AT range",
                file=sys.stderr,
            )
            continue
        tone_mode = row.get("Tone", "")
        ctcss_dcs = 0
        if tone_mode in ("Tone", "TSQL"):
            with contextlib.suppress(ValueError):
                ctcss_dcs = ctcss_freq_to_wire(f"{float(row.get('rToneFreq', '0')):.1f}")
        elif tone_mode == "DTCS":
            with contextlib.suppress(ValueError):
                ctcss_dcs = dcs_code_to_wire(int(row.get("DtcsCode", "0")))
        channels.append(Channel(
            index=len(channels) + 1,
            name=name,
            frequency=freq,
            modulation=_MODE_MAP.get(row.get("Mode", ""), Modulation.AUTO),
            ctcss_dcs=ctcss_dcs,
            delay=2,
            lockout=row.get("Skip", "") == "S",
            priority=False,
        ))
    return channels
