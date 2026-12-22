"""Tests for the CTCSS/DCS code table."""

import time

import pytest

from uniden_scanner.ctcss_dcs import (
    CTCSS_TONES,
    DCS_CODES,
    SPECIAL_CODES,
    ctcss_freq_to_wire,
    dcs_code_to_wire,
    display_to_wire_code,
    is_valid_wire_code,
    wire_code_to_display,
)


class TestTableSizes:
    def test_ctcss_count(self) -> None:
        assert len(CTCSS_TONES) == 50

    def test_dcs_count(self) -> None:
        assert len(DCS_CODES) == 104

    def test_special_count(self) -> None:
        assert len(SPECIAL_CODES) == 3


class TestCTCSSRange:
    def test_wire_codes_64_to_113(self) -> None:
        assert min(CTCSS_TONES.keys()) == 64
        assert max(CTCSS_TONES.keys()) == 113
        assert set(CTCSS_TONES.keys()) == set(range(64, 114))


class TestDCSRange:
    def test_wire_codes_128_to_231(self) -> None:
        assert min(DCS_CODES.keys()) == 128
        assert max(DCS_CODES.keys()) == 231
        assert set(DCS_CODES.keys()) == set(range(128, 232))


class TestSpotChecks:
    def test_ctcss_67hz(self) -> None:
        assert CTCSS_TONES[64] == "67.0"

    def test_ctcss_254_1hz(self) -> None:
        assert CTCSS_TONES[113] == "254.1"

    def test_ctcss_100hz(self) -> None:
        assert CTCSS_TONES[76] == "100.0"

    def test_dcs_023(self) -> None:
        assert DCS_CODES[128] == 23

    def test_dcs_754(self) -> None:
        assert DCS_CODES[231] == 754


class TestWireCodeToDisplay:
    def test_none(self) -> None:
        assert wire_code_to_display(0) == "None"

    def test_search(self) -> None:
        assert wire_code_to_display(127) == "Search"

    def test_no_tone(self) -> None:
        assert wire_code_to_display(240) == "No Tone"

    def test_ctcss(self) -> None:
        assert wire_code_to_display(76) == "CTCSS 100.0 Hz"

    def test_dcs(self) -> None:
        assert wire_code_to_display(128) == "DCS 23"

    def test_unknown(self) -> None:
        assert wire_code_to_display(999) == "Unknown(999)"


class TestReverseLookup:
    def test_ctcss_freq_to_wire(self) -> None:
        assert ctcss_freq_to_wire("100.0") == 76

    def test_ctcss_invalid(self) -> None:
        with pytest.raises(ValueError):
            ctcss_freq_to_wire("99.9")

    def test_dcs_code_to_wire(self) -> None:
        assert dcs_code_to_wire(23) == 128

    def test_dcs_invalid(self) -> None:
        with pytest.raises(ValueError):
            dcs_code_to_wire(999)


class TestDisplayToWireCode:
    def test_raw_integer(self) -> None:
        assert display_to_wire_code("79") == 79

    def test_ctcss_display(self) -> None:
        assert display_to_wire_code("CTCSS 110.9") == 79

    def test_ctcss_display_with_hz(self) -> None:
        assert display_to_wire_code("CTCSS 110.9 Hz") == 79

    def test_dcs_display(self) -> None:
        assert display_to_wire_code("DCS 23") == 128

    def test_dcs_display_leading_zero(self) -> None:
        assert display_to_wire_code("DCS 023") == 128

    def test_none_string(self) -> None:
        assert display_to_wire_code("None") == 0

    def test_search_string(self) -> None:
        assert display_to_wire_code("Search") == 127

    def test_no_tone_string(self) -> None:
        assert display_to_wire_code("No Tone") == 240

    def test_empty_string(self) -> None:
        assert display_to_wire_code("") == 0

    def test_whitespace(self) -> None:
        assert display_to_wire_code("  CTCSS 100.0 Hz  ") == 76

    def test_invalid_raises(self) -> None:
        with pytest.raises(ValueError, match="Unrecognized"):
            display_to_wire_code("bogus")

    def test_raw_integer_out_of_range_raises(self) -> None:
        with pytest.raises(ValueError, match="Invalid CTCSS/DCS wire code"):
            display_to_wire_code("999")

    def test_raw_integer_negative_raises(self) -> None:
        with pytest.raises(ValueError, match="Invalid CTCSS/DCS wire code"):
            display_to_wire_code("-1")

    def test_roundtrip_ctcss(self) -> None:
        display = wire_code_to_display(79)
        assert display_to_wire_code(display) == 79

    def test_roundtrip_dcs(self) -> None:
        display = wire_code_to_display(128)
        assert display_to_wire_code(display) == 128


ALL_VALID_WIRE_CODES = sorted(set(SPECIAL_CODES) | set(CTCSS_TONES) | set(DCS_CODES))


@pytest.mark.parametrize("code", ALL_VALID_WIRE_CODES)
def test_ctcss_dcs_roundtrip_all(code: int) -> None:
    assert display_to_wire_code(wire_code_to_display(code)) == code


class TestIsValidWireCode:
    def test_special(self) -> None:
        assert is_valid_wire_code(0)
        assert is_valid_wire_code(127)
        assert is_valid_wire_code(240)

    def test_ctcss(self) -> None:
        assert is_valid_wire_code(64)
        assert is_valid_wire_code(113)

    def test_dcs(self) -> None:
        assert is_valid_wire_code(128)
        assert is_valid_wire_code(231)

    def test_invalid(self) -> None:
        assert not is_valid_wire_code(50)
        assert not is_valid_wire_code(999)


class TestCtcssDisplayLeniency:
    @pytest.mark.parametrize(
        ("text", "wire"),
        [
            ("CTCSS 67", 64),
            ("CTCSS 67.0", 64),
            ("CTCSS 100", 76),
            ("CTCSS 67.0HZ", 64),
            ("CTCSS 67.0 Hz", 64),
            ("ctcss 100.00", 76),
        ],
    )
    def test_accepted(self, text: str, wire: int) -> None:
        assert display_to_wire_code(text) == wire

    @pytest.mark.parametrize(
        "text",
        ["CTCSS 67.05", "CTCSS abc", "CTCSS inf", "CTCSS NaN", "CTCSS 1e999999", "CTCSS 68"],
    )
    def test_rejected(self, text: str) -> None:
        with pytest.raises(ValueError, match="Unknown CTCSS frequency"):
            display_to_wire_code(text)

    def test_csv_import_accepts_integer_ctcss_display(self) -> None:
        from uniden_scanner.channels_io import import_channels_csv

        csv_text = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,155.3125,1553125,FM,CTCSS 100,2,False,False\n"
        )
        assert import_channels_csv(csv_text)[0].ctcss_dcs == 76


class TestHzSuffix:
    @pytest.mark.parametrize(
        "text", ["CTCSS 110.9", "CTCSS 110.9HZ", "CTCSS 110.9 hz", "CTCSS 110.9 Hz "]
    )
    def test_accepted_forms(self, text: str) -> None:
        assert display_to_wire_code(text) == 79

    @pytest.mark.parametrize("text", ["CTCSS 110.9Hzhz", "CTCSS hz", "CTCSS 110.9 H z"])
    def test_rejected_forms(self, text: str) -> None:
        with pytest.raises(ValueError):
            display_to_wire_code(text)

    def test_long_internal_whitespace_is_linear(self) -> None:
        start = time.perf_counter()
        with pytest.raises(ValueError):
            display_to_wire_code("CTCSS 1" + " " * 50_000 + "1")
        assert time.perf_counter() - start < 1.0
