"""Tests for CHIRP CSV import."""

from __future__ import annotations

import logging
import pathlib
import time

import pytest

import uniden_scanner.chirp
from uniden_scanner.chirp import import_chirp_csv
from uniden_scanner.exceptions import ValidationError
from uniden_scanner.models import Modulation
from uniden_scanner.scanner import Scanner

SAMPLE_CSV = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,Simplex,146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
1,Repeater,146.940000,-,0.600000,TSQL,103.5,103.5,023,NN,NFM,5.00,,,,,,
2,Weather,162.400000,,0.000000,,88.5,88.5,023,NN,FM,25.00,S,,,,,,
3,AirBand,121.500000,,0.000000,,88.5,88.5,023,NN,AM,25.00,,,,,,
4,OutRange,10.000000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
"""


class TestChirpImport:
    def test_basic_import(self):
        channels = import_chirp_csv(SAMPLE_CSV)
        assert len(channels) == 4
        assert [ch.index for ch in channels] == [1, 2, 3, 4]

    def test_name_truncation(self):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,ThisNameIsWayTooLong,146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        channels = import_chirp_csv(csv)
        assert channels[0].name == "ThisNameIsWayToo"

    def test_mode_mapping(self):
        channels = import_chirp_csv(SAMPLE_CSV)
        assert channels[0].modulation == Modulation.FM  # Simplex: FM
        assert channels[1].modulation == Modulation.NFM  # Repeater: NFM
        assert channels[3].modulation == Modulation.AM  # AirBand: AM

    def test_unknown_mode_maps_to_auto(self):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,Test,146.520000,,0.000000,,88.5,88.5,023,NN,WFM,5.00,,,,,,
"""
        channels = import_chirp_csv(csv)
        assert channels[0].modulation == Modulation.AUTO

    def test_ctcss_tone(self):
        # Repeater: TSQL + rToneFreq=103.5 → wire code 77
        channels = import_chirp_csv(SAMPLE_CSV)
        assert channels[1].ctcss_dcs == 77

    def test_dtcs_code(self):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,Test,146.520000,,0.000000,DTCS,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        channels = import_chirp_csv(csv)
        assert channels[0].ctcss_dcs == 128  # DCS 023 → wire 128

    def test_skip_to_lockout(self):
        channels = import_chirp_csv(SAMPLE_CSV)
        assert channels[2].lockout is True  # Weather: Skip="S"
        assert channels[0].lockout is False  # Simplex: no skip

    def test_out_of_range_skipped(self, caplog):
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(SAMPLE_CSV)
        assert any(
            "out of BC125AT range" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        # OutRange (10 MHz) should be excluded
        assert all(ch.name != "OutRange" for ch in channels)

    def test_no_tone(self):
        # Simplex has no Tone set → ctcss_dcs=0
        channels = import_chirp_csv(SAMPLE_CSV)
        assert channels[0].ctcss_dcs == 0

    def test_unsupported_ctcss_warns(self, caplog):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadTone,146.520000,,0.000000,Tone,60.0,60.0,023,NN,FM,5.00,,,,,,
"""
        # "Tone" is transmit-only encode; the rToneFreq value is ignored and
        # no RX squelch filter is programmed regardless of its value.
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "transmit-only" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_unsupported_tsql_ctcss_warns(self, caplog):
        """TSQL uses cToneFreq — a distinct branch from the rToneFreq 'Tone' path above."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadTSQL,146.520000,,0.000000,TSQL,88.5,60.0,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "unsupported CTCSS tone" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_unsupported_dcs_warns(self, caplog):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadDCS,146.520000,,0.000000,DTCS,88.5,88.5,999,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "unsupported DCS code" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_malformed_tone_ctcss_warns(self, caplog):
        """The 'Tone' path never parses rToneFreq, so any value (even garbage) is ignored."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadTone,146.520000,,0.000000,Tone,xyz,88.5,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "transmit-only" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_malformed_tsql_ctcss_warns(self, caplog):
        """A non-numeric cToneFreq cell is malformed, distinct from out-of-table."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadTSQL,146.520000,,0.000000,TSQL,88.5,abc,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "malformed CTCSS tone value" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_malformed_dcs_warns(self, caplog):
        """A non-numeric DtcsCode cell is malformed, distinct from out-of-table."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadDCS,146.520000,,0.000000,DTCS,88.5,88.5,notanumber,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "malformed DCS code value" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_reversed_rx_dcs_polarity_warns(self, caplog):
        """Reversed RX polarity (NR) can't be represented — warn and drop the tone."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,RevDCS,146.520000,,0.000000,DTCS,88.5,88.5,023,NR,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "reversed-polarity DCS" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0  # NOT wire 128 for DCS 023

    def test_reversed_tx_only_dcs_polarity_still_programs(self):
        """Reversed TX / normal RX (RN) is receivable — only RX polarity gates."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,TxRevDCS,146.520000,,0.000000,DTCS,88.5,88.5,023,RN,FM,5.00,,,,,,
"""
        channels = import_chirp_csv(csv)
        assert channels[0].ctcss_dcs == 128  # DCS 023 → wire 128, same as NN

    def test_tone_mode_is_receive_only_no_rx_filter(self, caplog):
        """Regression proof: a valid CTCSS freq under 'Tone' must NOT program ctcss_dcs."""
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,TxTone,146.520000,,0.000000,Tone,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "transmit-only" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_cross_mode_warns(self, caplog):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,CrossCh,146.520000,,0.000000,Cross,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "unsupported tone mode" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_unknown_tone_mode_warns(self, caplog):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BogusCh,146.520000,,0.000000,Bogus,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert any(
            "unsupported tone mode" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        assert channels[0].ctcss_dcs == 0

    def test_blank_tone_mode_does_not_warn(self, caplog):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,NoTone,146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        tone_logs = [
            r
            for r in caplog.records
            if "transmit-only" in r.getMessage() or "unsupported tone mode" in r.getMessage()
        ]
        assert tone_logs == []
        assert channels[0].ctcss_dcs == 0

    def test_default_delay_and_priority(self):
        channels = import_chirp_csv(SAMPLE_CSV)
        for ch in channels:
            assert ch.delay == 2
            assert ch.priority is False

    def test_non_chirp_csv_raises_validation_error(self):
        csv = "a,b,c\n1,2,3\n"
        with pytest.raises(ValidationError, match="CHIRP row 1"):
            import_chirp_csv(csv)

    def test_short_row_raises_validation_error(self):
        csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
            "0\n"
        )
        with pytest.raises(ValidationError, match="CHIRP row 1"):
            import_chirp_csv(csv)

    def test_bad_frequency_raises_validation_error_with_row_context(self):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadFreq,not-a-frequency,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
"""
        with pytest.raises(ValidationError, match="CHIRP row 1") as excinfo:
            import_chirp_csv(csv)
        assert str(excinfo.value).count("CHIRP row 1") == 1

    def test_channel_cap(self, caplog):
        header = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
        )
        rows = "".join(
            f"{i},Ch{i},146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n" for i in range(600)
        )
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(header + rows)
        assert any("truncated" in r.getMessage() for r in caplog.records)
        assert len(channels) == Scanner._MAX_CHANNELS

    def test_channel_cap_warns_exactly_once(self, caplog):
        header = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
        )
        rows = "".join(
            f"{i},Ch{i},146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n" for i in range(600)
        )
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(header + rows)
        truncation_logs = [r for r in caplog.records if "truncated" in r.getMessage()]
        assert len(truncation_logs) == 1
        assert len(channels) == Scanner._MAX_CHANNELS

    def test_tsql_uses_ctone_freq(self):
        csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
            "0,Test,146.520000,,0.000000,TSQL,88.5,103.5,023,NN,FM,5.00,,,,,,\n"
        )
        channels = import_chirp_csv(csv)
        assert channels[0].ctcss_dcs == 77  # cToneFreq=103.5 -> wire 77, not rToneFreq's 72

    def test_comma_in_quoted_name_raises_validation_error(self):
        csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
            '0,"Evil,Name",146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n'
        )
        with pytest.raises(ValidationError, match="CHIRP row 1") as excinfo:
            import_chirp_csv(csv)
        assert str(excinfo.value).count("CHIRP row 1") == 1

    def test_control_char_in_name_raises_validation_error(self):
        csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
            "0,Evil\x1bName,146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n"
        )
        with pytest.raises(ValidationError, match="CHIRP row 1") as excinfo:
            import_chirp_csv(csv)
        assert str(excinfo.value).count("CHIRP row 1") == 1

    def test_clean_name_still_imports(self):
        channels = import_chirp_csv(SAMPLE_CSV)
        assert channels[0].name == "Simplex"

    def test_out_of_range_skip_count_logged(self, caplog):
        csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
            "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
            "0,Out1,10.000000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n"
            "1,Out2,10.000000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n"
        )
        with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
            channels = import_chirp_csv(csv)
        assert channels == []
        assert any("2 skipped" in r.message for r in caplog.records)


_CHIRP_HEADER = (
    "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,"
    "DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL\n"
)


def _chirp_rows(*freqs):
    """Build a CHIRP CSV with one row per frequency string."""
    return _CHIRP_HEADER + "".join(
        f"{i},Ch{i},{f},,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,\n" for i, f in enumerate(freqs)
    )


def test_chirp_huge_exponent_row_fails_fast():
    csv = _chirp_rows(*["1e999990"] * 1000)
    start = time.perf_counter()
    with pytest.raises(ValidationError, match="CHIRP row 1"):
        import_chirp_csv(csv)
    assert time.perf_counter() - start < 0.5


def test_chirp_pmr446_6_25khz_raster_truncates_with_warning(caplog):
    csv = _chirp_rows("446.006250", "446.018750", "446.031250")
    with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
        channels = import_chirp_csv(csv)
    assert [ch.frequency.raw for ch in channels] == [4460062, 4460187, 4460312]
    assert sum("truncated" in r.message for r in caplog.records) == 3


def test_chirp_8_33khz_air_channel():
    channels = import_chirp_csv(_chirp_rows("118.008330"))
    assert channels[0].frequency.raw == 1180083


def test_chirp_trailing_zero_precision_no_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
        channels = import_chirp_csv(_chirp_rows("146.520000"))
    assert channels[0].frequency.raw == 1465200
    assert not any("truncated" in r.message for r in caplog.records)


def test_chirp_non_numeric_frequency_still_raises():
    with pytest.raises(ValidationError, match="CHIRP row 1"):
        import_chirp_csv(_chirp_rows("abc"))


def test_chirp_oversized_precision_value_raises_cleanly():
    with pytest.raises(ValidationError, match="CHIRP row 1"):
        import_chirp_csv(_chirp_rows("1" * 1000 + ".00001"))


def test_chirp_tiny_value_truncates_to_zero_and_is_skipped(caplog):
    with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
        channels = import_chirp_csv(_chirp_rows("0.00001"))
    assert channels == []
    assert any("truncated" in r.message for r in caplog.records)
    assert any("out of BC125AT range" in r.message for r in caplog.records)


def test_chirp_module_has_no_scanner_reach_through():
    """chirp.py must not import or reference scanner.py (scanner imports chirp, not the reverse)."""
    source = pathlib.Path(uniden_scanner.chirp.__file__).read_text()
    assert "uniden_scanner.scanner" not in source
    assert "Scanner" not in source


def test_chirp_import_accepts_bare_cr_line_endings():
    channels = import_chirp_csv(_chirp_rows("146.520000").replace("\n", "\r"))
    assert [c.name for c in channels] == ["Ch0"]


def test_chirp_import_strips_utf8_bom():
    text = "\ufeffFrequency,Name\n146.520000,Bom\n"
    channels = import_chirp_csv(text)
    assert [c.name for c in channels] == ["Bom"]


def test_chirp_import_oversize_field_raises_validation_error():
    text = 'Frequency,Name\n146.520000,"' + "x" * 140_000 + '"\n'
    with pytest.raises(ValidationError, match="line"):
        import_chirp_csv(text)


def test_chirp_warnings_do_not_echo_raw_control_characters(caplog):
    text = (
        _CHIRP_HEADER
        + '0,A,"\r\n999.0\u2028",,0,,88.5,88.5,023,NN,FM,5.00,,,,,,\n'
        + '1,B,146.520000,,0,TSQL,88.5,"\n 300.0",023,NN,FM,5.00,,,,,,\n'
        + '2,C,146.520000,,0,DTCS,88.5,88.5,"\n999",NN,FM,5.00,,,,,,\n'
    )
    with caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"):
        import_chirp_csv(text)
    messages = [r.getMessage() for r in caplog.records]
    assert any("out of BC125AT range" in m for m in messages)
    assert any("unsupported CTCSS tone" in m for m in messages)
    assert any("unsupported DCS code" in m for m in messages)
    assert not any(c in m for m in messages for c in ("\r", "\n", "\u2028"))


def test_chirp_nan_frequency_rejected_without_truncation_warning(caplog):
    with (
        caplog.at_level(logging.WARNING, logger="uniden_scanner.chirp"),
        pytest.raises(ValidationError, match="Invalid frequency"),
    ):
        import_chirp_csv(_chirp_rows("NaN"))
    assert not any("truncated" in r.getMessage() for r in caplog.records)


def test_chirp_snan_frequency_gives_readable_error():
    with pytest.raises(ValidationError, match="Invalid frequency"):
        import_chirp_csv(_chirp_rows("sNaN"))
