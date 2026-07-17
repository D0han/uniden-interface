"""Boundary value tests for validators."""

import pytest

from uniden_scanner.exceptions import ValidationError
from uniden_scanner.validators import (
    contains_control_chars,
    validate_channel_index,
    validate_channel_name,
    validate_charge_time,
    validate_contrast,
    validate_ctcss_dcs,
    validate_delay,
    validate_frequency_range,
    validate_group_bitmask,
    validate_squelch,
    validate_volume,
)


class TestValidateChannelIndex:
    def test_valid_bounds(self) -> None:
        validate_channel_index(1)
        validate_channel_index(250)
        validate_channel_index(500)

    def test_zero_invalid(self) -> None:
        with pytest.raises(ValidationError, match="1-500"):
            validate_channel_index(0)

    def test_above_max(self) -> None:
        with pytest.raises(ValidationError):
            validate_channel_index(501)

    def test_negative(self) -> None:
        with pytest.raises(ValidationError):
            validate_channel_index(-1)


class TestValidateVolume:
    def test_valid_range(self) -> None:
        for v in range(16):
            validate_volume(v)

    def test_below_min(self) -> None:
        with pytest.raises(ValidationError, match="0-15"):
            validate_volume(-1)

    def test_above_max(self) -> None:
        with pytest.raises(ValidationError):
            validate_volume(16)


class TestValidateSquelch:
    def test_valid_range(self) -> None:
        for v in range(16):
            validate_squelch(v)

    def test_below_min(self) -> None:
        with pytest.raises(ValidationError):
            validate_squelch(-1)

    def test_above_max(self) -> None:
        with pytest.raises(ValidationError):
            validate_squelch(16)


class TestValidateContrast:
    def test_valid_range(self) -> None:
        for v in range(1, 16):
            validate_contrast(v)

    def test_zero_invalid(self) -> None:
        with pytest.raises(ValidationError, match="1-15"):
            validate_contrast(0)

    def test_above_max(self) -> None:
        with pytest.raises(ValidationError):
            validate_contrast(16)


class TestValidateChargeTime:
    def test_valid_range(self) -> None:
        for v in range(1, 17):
            validate_charge_time(v)

    def test_zero_invalid(self) -> None:
        with pytest.raises(ValidationError, match="1-16"):
            validate_charge_time(0)

    def test_above_max(self) -> None:
        with pytest.raises(ValidationError):
            validate_charge_time(17)


class TestValidateChannelName:
    def test_valid(self) -> None:
        validate_channel_name("")
        validate_channel_name("A")
        validate_channel_name("A" * 16)

    def test_too_long(self) -> None:
        with pytest.raises(ValidationError, match="16"):
            validate_channel_name("A" * 17)

    @pytest.mark.parametrize("bad_char", [",", "\r", "\n"])
    def test_rejects_comma_and_line_endings(self, bad_char: str) -> None:
        with pytest.raises(ValidationError, match="commas or line endings"):
            validate_channel_name(f"FIRE{bad_char}CLR")

    def test_rejects_non_ascii(self) -> None:
        with pytest.raises(ValidationError, match="ASCII"):
            validate_channel_name("Pölizei")

    def test_rejects_esc_control_char(self) -> None:
        with pytest.raises(ValidationError, match="control characters"):
            validate_channel_name("A\x1bB")

    def test_rejects_del_control_char(self) -> None:
        with pytest.raises(ValidationError, match="control characters"):
            validate_channel_name("A\x7fB")

    def test_printable_ascii_with_spaces_valid(self) -> None:
        validate_channel_name("Fire Dept 1")

    def test_too_long_with_bad_chars_raises_length_error_first(self) -> None:
        with pytest.raises(ValidationError, match="16"):
            validate_channel_name("Pölizei" + "A" * 16)


class TestContainsControlChars:
    def test_plain_string_returns_false(self) -> None:
        assert contains_control_chars("Fire Dept 1") is False

    def test_empty_string_returns_false(self) -> None:
        assert contains_control_chars("") is False

    def test_esc_returns_true(self) -> None:
        assert contains_control_chars("A\x1bB") is True

    def test_del_returns_true(self) -> None:
        assert contains_control_chars("A\x7fB") is True


class TestValidateFrequencyRange:
    def test_valid_bounds(self) -> None:
        validate_frequency_range(250000)
        validate_frequency_range(5120000)
        validate_frequency_range(1550000)

    def test_zero_allowed(self) -> None:
        validate_frequency_range(0)

    def test_below_min(self) -> None:
        with pytest.raises(ValidationError):
            validate_frequency_range(249999)

    def test_above_max(self) -> None:
        with pytest.raises(ValidationError):
            validate_frequency_range(5120001)

    def test_small_nonzero_invalid(self) -> None:
        with pytest.raises(ValidationError):
            validate_frequency_range(1)


class TestValidateDelay:
    def test_all_valid(self) -> None:
        for d in [-10, -5, 0, 1, 2, 3, 4, 5]:
            validate_delay(d)

    def test_invalid(self) -> None:
        with pytest.raises(ValidationError):
            validate_delay(6)
        with pytest.raises(ValidationError):
            validate_delay(-1)


class TestValidateCtcssDcs:
    def test_valid_special_codes(self) -> None:
        validate_ctcss_dcs(0)
        validate_ctcss_dcs(127)
        validate_ctcss_dcs(240)

    def test_valid_ctcss(self) -> None:
        validate_ctcss_dcs(64)
        validate_ctcss_dcs(113)

    def test_valid_dcs(self) -> None:
        validate_ctcss_dcs(128)
        validate_ctcss_dcs(231)

    def test_invalid_gap(self) -> None:
        with pytest.raises(ValidationError, match="Invalid CTCSS/DCS"):
            validate_ctcss_dcs(999)

    def test_invalid_negative(self) -> None:
        with pytest.raises(ValidationError):
            validate_ctcss_dcs(-1)


class TestValidateGroupBitmask:
    def test_valid(self) -> None:
        validate_group_bitmask([True] * 10)
        validate_group_bitmask([True] + [False] * 9)
        validate_group_bitmask([True] * 7)

    def test_empty(self) -> None:
        with pytest.raises(ValidationError, match="empty"):
            validate_group_bitmask([])

    def test_all_disabled(self) -> None:
        with pytest.raises(ValidationError, match="enabled"):
            validate_group_bitmask([False] * 10)

    def test_no_expected_len_allows_any_nonempty_length(self) -> None:
        validate_group_bitmask([True] * 3)
        validate_group_bitmask([True] * 20)

    def test_expected_len_accepts_matching_length(self) -> None:
        validate_group_bitmask([True] * 10, expected_len=10)
        validate_group_bitmask([True] * 5, expected_len=5)

    def test_expected_len_rejects_too_short(self) -> None:
        with pytest.raises(ValidationError, match="exactly 10"):
            validate_group_bitmask([True] * 9, expected_len=10)

    def test_expected_len_rejects_too_long(self) -> None:
        with pytest.raises(ValidationError, match="exactly 10"):
            validate_group_bitmask([True] * 11, expected_len=10)

    def test_expected_len_5_rejects_wrong_length(self) -> None:
        with pytest.raises(ValidationError, match="exactly 5"):
            validate_group_bitmask([True] * 4, expected_len=5)
