"""Tests for domain model dataclasses."""

import time
from decimal import Decimal

import pytest

from uniden_scanner.exceptions import CommandError, UnidenError, ValidationError
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    ChannelGroup,
    CloseCallMode,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    ScannerSnapshot,
    ScannerStatus,
    SearchSettings,
    ServiceSearchGroup,
    build_frequency_index,
    channel_from_dict,
    channel_to_dict,
    find_channels_by_frequency,
    find_channels_in_range,
)


class TestBacklightMode:
    def test_wire_values_match_reference_implementations(self) -> None:
        """Pins AO=Always On / AF=Always oFf per bc125at-perl and bc125py.

        Flip this test (and the BacklightMode wire values in models.py) if
        an on-hardware check shows the mapping is inverted.
        """
        assert BacklightMode.ALWAYS_OFF.value == "AF"
        assert BacklightMode.ALWAYS_ON.value == "AO"


class TestFrequency:
    def test_default_empty(self) -> None:
        f = Frequency()
        assert f.raw == 0
        assert f.is_empty

    def test_from_mhz_string(self) -> None:
        f = Frequency.from_mhz("155.3125")
        assert f.raw == 1553125
        assert f.mhz == Decimal("155.3125")

    def test_from_mhz_decimal(self) -> None:
        f = Frequency.from_mhz(Decimal("462.5625"))
        assert f.raw == 4625625

    def test_from_mhz_rejects_infinity(self) -> None:
        with pytest.raises(ValidationError, match="finite"):
            Frequency.from_mhz(Decimal("Infinity"))

    def test_from_mhz_rejects_nan(self) -> None:
        with pytest.raises(ValidationError, match="finite"):
            Frequency.from_mhz(Decimal("NaN"))

    def test_from_mhz_rejects_over_precise_input(self) -> None:
        with pytest.raises(ValidationError, match="decimal places"):
            Frequency.from_mhz("155.31255")

    def test_from_mhz_accepts_exactly_four_decimal_places(self) -> None:
        f = Frequency.from_mhz("155.3125")
        assert f.raw == 1553125

    @pytest.mark.parametrize(
        "text", ["100.00000000000000000000000001", "155.3125000000000000000000000001"]
    )
    def test_from_mhz_rejects_hidden_rounding(self, text: str) -> None:
        with pytest.raises(ValidationError, match="at most 4 decimal places"):
            Frequency.from_mhz(text)

    def test_from_mhz_rejects_underflow_to_zero(self) -> None:
        with pytest.raises(ValidationError, match="at most 4 decimal places"):
            Frequency.from_mhz("1e-999999999")

    def test_from_mhz_accepts_long_trailing_zeros(self) -> None:
        assert Frequency.from_mhz("146.5200000000000000000000000000000").raw == 1465200

    def test_from_mhz_rejects_unparseable_string(self) -> None:
        with pytest.raises(ValidationError, match="Invalid frequency"):
            Frequency.from_mhz("abc")

    def test_from_mhz_rejects_malformed_decimal_syntax(self) -> None:
        with pytest.raises(ValidationError, match="Invalid frequency"):
            Frequency.from_mhz("1.2.3")

    def test_from_mhz_rejects_overflowing_exponent(self) -> None:
        with pytest.raises(ValidationError, match="Invalid frequency"):
            Frequency.from_mhz("1E+1000000")

    def test_from_mhz_rejects_negative_overflowing_exponent(self) -> None:
        with pytest.raises(ValidationError, match="Invalid frequency"):
            Frequency.from_mhz("-1E+1000000")

    @pytest.mark.parametrize("text", ["1e999990", "-1e400000", "1" * 100_000])
    def test_from_mhz_rejects_huge_exponent_quickly(self, text: str) -> None:
        start = time.perf_counter()
        with pytest.raises(ValidationError, match="Invalid frequency"):
            Frequency.from_mhz(text)
        assert time.perf_counter() - start < 0.5

    def test_from_mhz_accepts_zero_with_large_exponent(self) -> None:
        assert Frequency.from_mhz("0e999999").raw == 0

    def test_from_mhz_upper_sane_bound(self) -> None:
        assert Frequency.from_mhz("9999999").raw == 99999990000
        with pytest.raises(ValidationError, match="Invalid frequency"):
            Frequency.from_mhz("10000000")

    def test_wire_format_zero_padded(self) -> None:
        f = Frequency(raw=1553125)
        assert f.wire_format == "01553125"

    def test_wire_format_empty(self) -> None:
        f = Frequency()
        assert f.wire_format == "00000000"

    def test_roundtrip_mhz(self) -> None:
        original = "155.3125"
        f = Frequency.from_mhz(original)
        assert str(f.mhz) == original

    def test_str_display(self) -> None:
        f = Frequency.from_mhz("155.3125")
        assert str(f) == "155.3125"

    def test_str_empty(self) -> None:
        assert str(Frequency()) == "0"


class TestChannel:
    def test_empty_channel(self) -> None:
        ch = Channel(index=1)
        assert ch.is_empty

    def test_to_wire_params(self) -> None:
        ch = Channel(
            index=1,
            name="Police",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=False,
            priority=True,
        )
        params = ch.to_wire_params()
        assert params == ["1", "Police", "01553125", "FM", "0", "2", "0", "1"]

    def test_from_wire_fields(self) -> None:
        fields = ["1", "Police", "01553125", "FM", "0", "2", "0", "1"]
        ch = Channel.from_wire_fields(fields)
        assert ch.index == 1
        assert ch.name == "Police"
        assert ch.frequency.raw == 1553125
        assert ch.modulation == Modulation.FM
        assert ch.lockout is False
        assert ch.priority is True

    def test_roundtrip_wire(self) -> None:
        original = Channel(
            index=42,
            name="Fire Dept",
            frequency=Frequency.from_mhz("154.0000"),
            modulation=Modulation.NFM,
            ctcss_dcs=76,
            delay=Delay.ZERO,
            lockout=True,
            priority=False,
        )
        fields = original.to_wire_params()
        restored = Channel.from_wire_fields(fields)
        assert restored.index == original.index
        assert restored.name == original.name
        assert restored.frequency.raw == original.frequency.raw
        assert restored.modulation == original.modulation
        assert restored.ctcss_dcs == original.ctcss_dcs
        assert restored.delay == original.delay
        assert restored.lockout == original.lockout
        assert restored.priority == original.priority

    def test_empty_channel_wire(self) -> None:
        ch = Channel(index=5)
        params = ch.to_wire_params()
        assert params[2] == "00000000"

    def test_from_wire_fields_too_short_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            Channel.from_wire_fields(["1", "Police", "01553125"])

    def test_from_wire_fields_non_numeric_frequency_raises_command_error(self) -> None:
        fields = ["1", "Police", "NOTANUMBER", "FM", "0", "2", "0", "1"]
        with pytest.raises(CommandError):
            Channel.from_wire_fields(fields)

    def test_from_wire_fields_unknown_modulation_raises_command_error(self) -> None:
        fields = ["1", "Police", "01553125", "ZZ", "0", "2", "0", "1"]
        with pytest.raises(CommandError):
            Channel.from_wire_fields(fields)

    def test_from_wire_fields_clamps_oversized_name_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = ["1", "P" * 3000, "01553125", "FM", "0", "2", "0", "1"]
        with caplog.at_level("WARNING", logger="uniden_scanner.models"):
            ch = Channel.from_wire_fields(fields)
        assert len(ch.name) == 64
        assert "Truncating oversized inbound name" in caplog.text

    def test_from_wire_fields_normal_name_passes_through_unchanged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = ["1", "Police Dept 1", "01553125", "FM", "0", "2", "0", "1"]
        with caplog.at_level("WARNING", logger="uniden_scanner.models"):
            ch = Channel.from_wire_fields(fields)
        assert ch.name == "Police Dept 1"
        assert "Truncating oversized inbound name" not in caplog.text


class TestChannelGroup:
    def test_default_all_enabled(self) -> None:
        g = ChannelGroup()
        assert all(g.groups)

    def test_to_wire(self) -> None:
        g = ChannelGroup(groups=[True, False, True, False, True, False, True, False, True, False])
        assert g.to_wire() == "0101010101"

    def test_from_wire(self) -> None:
        g = ChannelGroup.from_wire("0011001100")
        assert g.groups == [True, True, False, False, True, True, False, False, True, True]

    def test_roundtrip(self) -> None:
        original = [True, False, False, True, True, False, True, False, False, True]
        g = ChannelGroup(groups=original)
        restored = ChannelGroup.from_wire(g.to_wire())
        assert restored.groups == original

    def test_from_wire_wrong_length_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            ChannelGroup.from_wire("110011")

    def test_from_wire_non_binary_chars_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            ChannelGroup.from_wire("11001100XX")

    def test_to_wire_default_all_enabled(self) -> None:
        assert ChannelGroup().to_wire() == "0000000000"

    def test_to_wire_partial_enabled(self) -> None:
        g = ChannelGroup(groups=[True] * 5 + [False] * 5)
        assert g.to_wire() == "0000011111"

    def test_from_wire_partial_enabled(self) -> None:
        g = ChannelGroup.from_wire("0000011111")
        assert g.groups == [True] * 5 + [False] * 5


class TestServiceSearchGroup:
    def test_roundtrip(self) -> None:
        original = [False, True, False, True, False, True, False, True, False, True]
        g = ServiceSearchGroup(groups=original)
        restored = ServiceSearchGroup.from_wire(g.to_wire())
        assert restored.groups == original

    def test_from_wire_wrong_length_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            ServiceSearchGroup.from_wire("1010101010101")

    def test_to_wire_default_all_enabled(self) -> None:
        assert ServiceSearchGroup().to_wire() == "0000000000"

    def test_to_wire_partial_enabled(self) -> None:
        g = ServiceSearchGroup(groups=[True] * 5 + [False] * 5)
        assert g.to_wire() == "0000011111"

    def test_from_wire_partial_enabled(self) -> None:
        g = ServiceSearchGroup.from_wire("0000011111")
        assert g.groups == [True] * 5 + [False] * 5


class TestCustomSearchGroup:
    def test_roundtrip(self) -> None:
        original = [True, True, True, True, True, False, False, False, False, False]
        g = CustomSearchGroup(groups=original)
        restored = CustomSearchGroup.from_wire(g.to_wire())
        assert restored.groups == original

    def test_from_wire_wrong_length_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            CustomSearchGroup.from_wire("11")

    def test_to_wire_default_all_enabled(self) -> None:
        assert CustomSearchGroup().to_wire() == "0000000000"

    def test_to_wire_partial_enabled(self) -> None:
        g = CustomSearchGroup(groups=[True] * 5 + [False] * 5)
        assert g.to_wire() == "0000011111"

    def test_from_wire_partial_enabled(self) -> None:
        g = CustomSearchGroup.from_wire("0000011111")
        assert g.groups == [True] * 5 + [False] * 5


class TestCloseCallSettings:
    def test_override_field_name(self) -> None:
        s = CloseCallSettings(override=True)
        assert s.to_wire_params()[4] == "1"
        assert not hasattr(s, "cc_override")

    def test_roundtrip(self) -> None:
        original = CloseCallSettings(
            mode=CloseCallMode.PRIORITY,
            alert_beep=True,
            alert_light=False,
            bands=[True, False, True, True, False],
        )
        fields = original.to_wire_params()
        assert fields == ["1", "1", "0", "10110", "0"]
        restored = CloseCallSettings.from_wire_fields(fields)
        assert restored.mode == original.mode
        assert restored.alert_beep == original.alert_beep
        assert restored.alert_light == original.alert_light
        assert restored.bands == original.bands
        assert restored.override == original.override

    def test_override_roundtrip(self) -> None:
        original = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=True,
            bands=[True, True, True, True, True],
            override=True,
        )
        fields = original.to_wire_params()
        assert fields[-1] == "1"
        restored = CloseCallSettings.from_wire_fields(fields)
        assert restored.override is True

    def test_from_wire_without_override(self) -> None:
        fields = ["1", "0", "0", "11111"]
        settings = CloseCallSettings.from_wire_fields(fields)
        assert settings.override is False

    def test_from_wire_fields_too_short_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            CloseCallSettings.from_wire_fields(["1", "0", "0"])

    def test_from_wire_fields_wrong_length_bands_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            CloseCallSettings.from_wire_fields(["1", "0", "0", "1011"])

    def test_from_wire_fields_non_binary_bands_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            CloseCallSettings.from_wire_fields(["1", "0", "0", "1X110"])

    def test_from_wire_fields_bad_mode_raises_command_error(self) -> None:
        with pytest.raises(UnidenError):
            CloseCallSettings.from_wire_fields(["X", "0", "0", "11111"])

    def test_bands_polarity_not_collaterally_flipped_by_group_bitmask_fix(self) -> None:
        # GUARD: CLC bands must keep the original (unflipped) polarity used by
        # the shared _format_bitmask/_parse_bitmask helpers; only SCG/SSG/CSG
        # use the new group-specific inverting helpers.
        settings = CloseCallSettings(bands=[True] * 5)
        assert settings.to_wire_params()[3] == "11111"


class TestSearchSettings:
    def test_roundtrip(self) -> None:
        original = SearchSettings(delay=Delay.THREE, code_search=True)
        fields = original.to_wire_params()
        restored = SearchSettings.from_wire_fields(fields)
        assert restored.delay == original.delay
        assert restored.code_search == original.code_search

    def test_to_wire_params_code_search_on(self) -> None:
        assert SearchSettings(delay=Delay.TWO, code_search=True).to_wire_params() == ["2", "1"]

    def test_from_wire_fields_code_search_on(self) -> None:
        assert SearchSettings.from_wire_fields(["2", "1"]).code_search is True

    def test_from_wire_fields_code_search_off(self) -> None:
        assert SearchSettings.from_wire_fields(["2", "0"]).code_search is False

    def test_from_wire_fields_too_short_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            SearchSettings.from_wire_fields(["1"])

    def test_from_wire_fields_non_numeric_delay_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            SearchSettings.from_wire_fields(["X", "1"])


class TestCustomSearchRange:
    def test_roundtrip(self) -> None:
        original = CustomSearchRange(
            index=1,
            lower=Frequency.from_mhz("25.0000"),
            upper=Frequency.from_mhz("512.0000"),
        )
        fields = original.to_wire_params()
        restored = CustomSearchRange.from_wire_fields(fields)
        assert restored.index == original.index
        assert restored.lower.raw == original.lower.raw
        assert restored.upper.raw == original.upper.raw

    def test_from_wire_fields_too_short_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            CustomSearchRange.from_wire_fields(["1", "0250000"])

    def test_from_wire_fields_non_numeric_raises_command_error(self) -> None:
        with pytest.raises(UnidenError):
            CustomSearchRange.from_wire_fields(["1", "abc", "200"])


class TestKeypadSettings:
    def test_roundtrip(self) -> None:
        original = KeypadSettings(lock=True, beep=False)
        fields = original.to_wire_params()
        restored = KeypadSettings.from_wire_fields(fields)
        assert restored.lock == original.lock
        assert restored.beep == original.beep

    def test_from_wire_fields_too_short_raises_command_error(self) -> None:
        with pytest.raises(CommandError):
            KeypadSettings.from_wire_fields(["1"])

    def test_to_wire_params_lock_no_beep(self) -> None:
        # CAVEAT (unverified against hardware): pins BC125AT KBP LEVEL/LOCK mapping.
        assert KeypadSettings(lock=True, beep=False).to_wire_params() == ["99", "1"]

    def test_to_wire_params_no_lock_beep(self) -> None:
        assert KeypadSettings(lock=False, beep=True).to_wire_params() == ["0", "0"]

    def test_from_wire_fields_beep_on_lock_on(self) -> None:
        kbp = KeypadSettings.from_wire_fields(["0", "1"])
        assert kbp.beep is True
        assert kbp.lock is True

    def test_from_wire_fields_beep_off_lock_off(self) -> None:
        kbp = KeypadSettings.from_wire_fields(["99", "0"])
        assert kbp.beep is False
        assert kbp.lock is False


class TestChannelDictConversion:
    def test_roundtrip(self) -> None:
        original = Channel(
            index=1,
            name="Test",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=76,
            delay=Delay.TWO,
            lockout=True,
            priority=False,
        )
        d = channel_to_dict(original)
        restored = channel_from_dict(d)
        assert restored.index == original.index
        assert restored.name == original.name
        assert restored.frequency.raw == original.frequency.raw
        assert restored.modulation == original.modulation

    def test_empty_channel(self) -> None:
        original = Channel(index=5)
        d = channel_to_dict(original)
        assert d["frequency_mhz"] == "0"
        restored = channel_from_dict(d)
        assert restored.is_empty

    def test_string_false_lockout_coerces_to_false(self) -> None:
        d = {"index": 1, "frequency_raw": 0, "lockout": "false", "priority": "false"}
        ch = channel_from_dict(d)
        assert ch.lockout is False
        assert ch.priority is False

    def test_string_true_lockout_coerces_to_true(self) -> None:
        d = {"index": 1, "frequency_raw": 0, "lockout": "true", "priority": "true"}
        ch = channel_from_dict(d)
        assert ch.lockout is True
        assert ch.priority is True

    def test_bool_lockout_unaffected(self) -> None:
        d = {"index": 1, "frequency_raw": 0, "lockout": True, "priority": False}
        ch = channel_from_dict(d)
        assert ch.lockout is True
        assert ch.priority is False


class TestScannerStatusFromGlgFields:
    def test_all_empty_means_scanning(self) -> None:
        status = ScannerStatus.from_glg_fields(["", "", "", "", "", "", "", "", "", "", ""])
        assert status.is_scanning

    def test_garbled_frequency_raises_command_error(self) -> None:
        fields = ["NOTANUMBER", "FM", "0", "0", "", "", "Police", "1", "0", "", "1"]
        with pytest.raises(CommandError):
            ScannerStatus.from_glg_fields(fields)

    def test_garbled_channel_number_raises_command_error(self) -> None:
        fields = ["01553125", "FM", "0", "0", "", "", "Police", "1", "0", "", "NOTANUMBER"]
        with pytest.raises(CommandError):
            ScannerStatus.from_glg_fields(fields)

    def test_unrecognized_modulation_coerces_to_auto_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = ["01553125", "WFM", "0", "0", "", "", "Police", "1", "0", "", "1"]
        with caplog.at_level("DEBUG", logger="uniden_scanner.models"):
            status = ScannerStatus.from_glg_fields(fields)
        assert status.modulation == Modulation.AUTO
        assert "Unrecognized GLG modulation" in caplog.text

    def test_known_modulation_maps_through_without_coercion_log(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = ["01553125", "FM", "0", "0", "", "", "Police", "1", "0", "", "1"]
        with caplog.at_level("DEBUG", logger="uniden_scanner.models"):
            status = ScannerStatus.from_glg_fields(fields)
        assert status.modulation == Modulation.FM
        assert "Unrecognized GLG modulation" not in caplog.text

    def test_from_glg_fields_clamps_oversized_name_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = ["01553125", "FM", "0", "0", "", "", "P" * 3000, "1", "0", "", "1"]
        with caplog.at_level("WARNING", logger="uniden_scanner.models"):
            status = ScannerStatus.from_glg_fields(fields)
        assert len(status.channel_name) == 64
        assert "Truncating oversized inbound name" in caplog.text

    def test_from_glg_fields_normal_name_passes_through_unchanged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = ["01553125", "FM", "0", "0", "", "", "Police", "1", "0", "", "1"]
        with caplog.at_level("WARNING", logger="uniden_scanner.models"):
            status = ScannerStatus.from_glg_fields(fields)
        assert status.channel_name == "Police"
        assert "Truncating oversized inbound name" not in caplog.text


class TestChannelLookupUtilities:
    def _channels(self) -> list[Channel]:
        return [
            Channel(index=1, name="Police", frequency=Frequency.from_mhz("155.3125")),
            Channel(index=2, name="Fire", frequency=Frequency.from_mhz("154.0000")),
            Channel(index=3, name="EMS", frequency=Frequency.from_mhz("155.3125")),
            Channel(index=4),  # empty
            Channel(index=5, name="Air", frequency=Frequency.from_mhz("300.0000")),
        ]

    def test_find_by_frequency_exact_match(self) -> None:
        channels = self._channels()
        freq = Frequency.from_mhz("155.3125")
        result = find_channels_by_frequency(channels, freq)
        assert len(result) == 2
        assert {ch.name for ch in result} == {"Police", "EMS"}

    def test_find_by_frequency_no_match(self) -> None:
        channels = self._channels()
        freq = Frequency.from_mhz("462.5625")
        result = find_channels_by_frequency(channels, freq)
        assert result == []

    def test_find_by_frequency_skips_empty(self) -> None:
        channels = self._channels()
        freq = Frequency()  # empty frequency
        result = find_channels_by_frequency(channels, freq)
        assert result == []

    def test_find_in_range(self) -> None:
        channels = self._channels()
        low = Frequency.from_mhz("154.0000")
        high = Frequency.from_mhz("156.0000")
        result = find_channels_in_range(channels, low, high)
        assert len(result) == 3
        names = {ch.name for ch in result}
        assert names == {"Police", "Fire", "EMS"}

    def test_find_in_range_no_match(self) -> None:
        channels = self._channels()
        low = Frequency.from_mhz("400.0000")
        high = Frequency.from_mhz("410.0000")
        result = find_channels_in_range(channels, low, high)
        assert result == []

    def test_find_in_range_single_frequency(self) -> None:
        channels = self._channels()
        freq = Frequency.from_mhz("300.0000")
        result = find_channels_in_range(channels, freq, freq)
        assert len(result) == 1
        assert result[0].name == "Air"

    def test_build_frequency_index(self) -> None:
        channels = self._channels()
        index = build_frequency_index(channels)
        assert Frequency.from_mhz("300.0000").raw in index
        assert index[Frequency.from_mhz("300.0000").raw].name == "Air"
        # Empty channels excluded
        assert 0 not in index

    def test_build_frequency_index_last_wins(self) -> None:
        """When multiple channels share a frequency, last one wins."""
        channels = self._channels()
        index = build_frequency_index(channels)
        # Both Police (idx=1) and EMS (idx=3) have 155.3125
        ch = index[Frequency.from_mhz("155.3125").raw]
        assert ch.name == "EMS"  # last one

    def test_build_frequency_index_empty_list(self) -> None:
        assert build_frequency_index([]) == {}


class TestScannerSnapshot:
    def test_default_values(self) -> None:
        snap = ScannerSnapshot()
        assert snap.volume == 8
        assert snap.channels is None
        assert snap.custom_search_ranges == []

    def test_with_channels(self) -> None:
        channels = [Channel(index=1, frequency=Frequency.from_mhz("155.3125"))]
        snap = ScannerSnapshot(channels=channels)
        assert snap.channels is not None
        assert len(snap.channels) == 1


class TestVersion:
    def test_version_is_nonempty_string(self) -> None:
        import uniden_scanner

        assert isinstance(uniden_scanner.__version__, str)
        assert len(uniden_scanner.__version__) > 0
