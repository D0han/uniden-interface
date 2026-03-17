"""Convert CHIRP CSV exports to Channel objects."""
from __future__ import annotations

import csv
import io
import sys

from uniden_scanner.ctcss_dcs import ctcss_freq_to_wire, dcs_code_to_wire
from uniden_scanner.models import Channel, Frequency, Modulation
from uniden_scanner.validators import FREQ_MAX_RAW, FREQ_MIN_RAW

_MODE_MAP = {"FM": Modulation.FM, "NFM": Modulation.NFM, "AM": Modulation.AM}


def import_chirp_csv(csv_text: str) -> list[Channel]:
    """Import channels from a CHIRP CSV export."""
    reader = csv.DictReader(io.StringIO(csv_text))
    channels: list[Channel] = []
    for row in reader:
        name = row.get("Name", "")[:16]
        freq = Frequency.from_mhz(row["Frequency"])
        if not (FREQ_MIN_RAW <= freq.raw <= FREQ_MAX_RAW):
            print(
                f"Warning: skipping '{name}' ({row['Frequency']} MHz) — out of BC125AT range",
                file=sys.stderr,
            )
            continue
        tone_mode = row.get("Tone", "")
        ctcss_dcs = 0
        if tone_mode in ("Tone", "TSQL"):
            try:
                ctcss_dcs = ctcss_freq_to_wire(f"{float(row.get('rToneFreq', '0')):.1f}")
            except ValueError:
                print(
                    f"Warning: channel '{name}' has unsupported CTCSS tone "
                    f"{row.get('rToneFreq', '0')} Hz — importing without tone",
                    file=sys.stderr,
                )
        elif tone_mode == "DTCS":
            try:
                ctcss_dcs = dcs_code_to_wire(int(row.get("DtcsCode", "0")))
            except ValueError:
                print(
                    f"Warning: channel '{name}' has unsupported DCS code "
                    f"{row.get('DtcsCode', '0')} — importing without tone",
                    file=sys.stderr,
                )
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
