"""Tests for domain model dataclasses."""

from decimal import Decimal

from uniden_scanner.models import (
    Channel,
    CloseCallMode,
    CloseCallSettings,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    ScannerGroup,
    SearchDirection,
    SearchSettings,
    ServiceSearchGroup,
    channel_from_dict,
    channel_to_dict,
)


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


class TestScannerGroup:
    def test_default_all_enabled(self) -> None:
        g = ScannerGroup()
        assert all(g.groups)

    def test_to_wire(self) -> None:
        g = ScannerGroup(groups=[True, False, True, False, True, False, True, False, True, False])
        assert g.to_wire() == "1010101010"

    def test_from_wire(self) -> None:
        g = ScannerGroup.from_wire("1100110011")
        assert g.groups == [True, True, False, False, True, True, False, False, True, True]

    def test_roundtrip(self) -> None:
        original = [True, False, False, True, True, False, True, False, False, True]
        g = ScannerGroup(groups=original)
        restored = ScannerGroup.from_wire(g.to_wire())
        assert restored.groups == original


class TestServiceSearchGroup:
    def test_roundtrip(self) -> None:
        original = [False, True, False, True, False, True, False, True, False, True]
        g = ServiceSearchGroup(groups=original)
        restored = ServiceSearchGroup.from_wire(g.to_wire())
        assert restored.groups == original


class TestCloseCallSettings:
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
        assert restored.cc_override == original.cc_override

    def test_cc_override_roundtrip(self) -> None:
        original = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=True,
            bands=[True, True, True, True, True],
            cc_override=True,
        )
        fields = original.to_wire_params()
        assert fields[-1] == "1"
        restored = CloseCallSettings.from_wire_fields(fields)
        assert restored.cc_override is True

    def test_from_wire_without_cc_override(self) -> None:
        fields = ["1", "0", "0", "11111"]
        settings = CloseCallSettings.from_wire_fields(fields)
        assert settings.cc_override is False


class TestSearchSettings:
    def test_roundtrip(self) -> None:
        original = SearchSettings(delay=Delay.THREE, direction=SearchDirection.REVERSE)
        fields = original.to_wire_params()
        restored = SearchSettings.from_wire_fields(fields)
        assert restored.delay == original.delay
        assert restored.direction == original.direction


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


class TestKeypadSettings:
    def test_roundtrip(self) -> None:
        original = KeypadSettings(lock=True, beep=False)
        fields = original.to_wire_params()
        restored = KeypadSettings.from_wire_fields(fields)
        assert restored.lock == original.lock
        assert restored.beep == original.beep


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


class TestVersion:
    def test_version_is_nonempty_string(self) -> None:
        import uniden_scanner

        assert isinstance(uniden_scanner.__version__, str)
        assert len(uniden_scanner.__version__) > 0
