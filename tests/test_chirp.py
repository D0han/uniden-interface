"""Tests for CHIRP CSV import."""
from __future__ import annotations

from uniden_scanner.chirp import import_chirp_csv
from uniden_scanner.models import Modulation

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
        assert channels[0].modulation == Modulation.FM     # Simplex: FM
        assert channels[1].modulation == Modulation.NFM    # Repeater: NFM
        assert channels[3].modulation == Modulation.AM     # AirBand: AM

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
        assert channels[2].lockout is True   # Weather: Skip="S"
        assert channels[0].lockout is False  # Simplex: no skip

    def test_out_of_range_skipped(self, capsys):
        channels = import_chirp_csv(SAMPLE_CSV)
        # OutRange (10 MHz) should be excluded
        assert all(ch.name != "OutRange" for ch in channels)
        captured = capsys.readouterr()
        assert "OutRange" in captured.err
        assert "out of BC125AT range" in captured.err

    def test_no_tone(self):
        # Simplex has no Tone set → ctcss_dcs=0
        channels = import_chirp_csv(SAMPLE_CSV)
        assert channels[0].ctcss_dcs == 0

    def test_unsupported_ctcss_warns(self, capsys):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadTone,146.520000,,0.000000,Tone,60.0,60.0,023,NN,FM,5.00,,,,,,
"""
        channels = import_chirp_csv(csv)
        assert channels[0].ctcss_dcs == 0
        captured = capsys.readouterr()
        assert "unsupported CTCSS tone" in captured.err
        assert "BadTone" in captured.err

    def test_unsupported_dcs_warns(self, capsys):
        csv = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,BadDCS,146.520000,,0.000000,DTCS,88.5,88.5,999,NN,FM,5.00,,,,,,
"""
        channels = import_chirp_csv(csv)
        assert channels[0].ctcss_dcs == 0
        captured = capsys.readouterr()
        assert "unsupported DCS code" in captured.err
        assert "BadDCS" in captured.err

    def test_default_delay_and_priority(self):
        channels = import_chirp_csv(SAMPLE_CSV)
        for ch in channels:
            assert ch.delay == 2
            assert ch.priority is False
