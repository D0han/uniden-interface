"""Hardware integration tests — requires real scanner.

Connect via:
  - SCANNER_URL env var (e.g. socket://192.168.100.13:54321) — direct TCP
  - socat-bridged vmodem at $HOME/vmodem0 — fallback

Skipped automatically when hardware is unavailable.
All tests marked with @pytest.mark.hardware.
Device state is fully captured before tests and restored after.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import subprocess
import time
from collections.abc import Generator

import pytest

from uniden_scanner.exceptions import TransportError, ValidationError
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    ChannelGroup,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    PriorityMode,
    SearchSettings,
    ServiceSearchGroup,
)
from uniden_scanner.scanner import Scanner

SCANNER_URL = os.environ.get("SCANNER_URL", "")
VMODEM_PATH = os.path.join(os.path.expanduser("~"), "vmodem0")
VMODEM_TARGET = os.environ.get("VMODEM_TARGET", "tcp:192.168.100.13:54321")
SOCAT_CMD = ["socat", f"pty,link={VMODEM_PATH},waitslave", VMODEM_TARGET]
pytestmark = pytest.mark.hardware  # all tests in file get this marker
_socat_proc: subprocess.Popen[bytes] | None = None  # kept alive for session


def _ensure_vmodem(timeout: float = 5.0) -> bool:
    """Ensure vmodem0 exists; restart socat if needed. Returns True if available."""
    global _socat_proc
    if os.path.exists(VMODEM_PATH):
        return True
    try:
        _socat_proc = subprocess.Popen(
            SOCAT_CMD, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except FileNotFoundError:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.exists(VMODEM_PATH):
            return True
        time.sleep(0.2)
    _cleanup_vmodem()
    return False


def _cleanup_vmodem() -> None:
    """Terminate any socat we spawned and drop the vmodem0 symlink we created.

    No-op when we never spawned socat (SCANNER_URL path, or a pre-existing
    vmodem0) so we never disturb a symlink the user owns.
    """
    global _socat_proc
    if _socat_proc is None:
        return
    _socat_proc.terminate()
    try:
        _socat_proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        _socat_proc.kill()
        _socat_proc.wait()
    _socat_proc = None
    if os.path.islink(VMODEM_PATH):
        with contextlib.suppress(OSError):
            os.unlink(VMODEM_PATH)


@pytest.fixture(scope="session", autouse=True)
def _vmodem_cleanup() -> Generator[None, None, None]:
    """Unconditionally tear down socat + vmodem0 at session end, even when
    hw_scanner skips before yielding (the H1 leak path)."""
    yield
    _cleanup_vmodem()


@pytest.fixture(scope="session")
def hw_scanner(_vmodem_cleanup: None) -> Generator[Scanner, None, None]:
    # If SCANNER_URL is set, use it directly (e.g. socket://host:port)
    if SCANNER_URL:
        port = SCANNER_URL
        try:
            scanner = Scanner.connect(port, baudrate=9600, timeout=5.0)
        except TransportError as exc:
            pytest.skip(f"Hardware not available via SCANNER_URL: {exc}")
            return
    else:
        if not _ensure_vmodem():
            pytest.skip("Hardware not available: vmodem0 not found and socat failed")
        port = VMODEM_PATH
        try:
            scanner = Scanner.connect(port, baudrate=9600, timeout=5.0)
        except TransportError as exc:
            pytest.skip(f"Hardware not available: {exc}")
            return
    # Probe connectivity — if the device doesn't respond, skip gracefully
    try:
        scanner.get_model()
    except Exception as exc:
        scanner.close()
        pytest.skip(f"Hardware not responding: {exc}")
        return  # unreachable
    try:
        yield scanner
    finally:
        scanner.close()


@dataclasses.dataclass
class ScannerSnapshot:
    channels: list[Channel]
    volume: int
    squelch: int
    backlight: BacklightMode
    charge_time: int
    keypad: KeypadSettings
    priority_mode: PriorityMode
    channel_group: ChannelGroup
    search_settings: SearchSettings
    close_call: CloseCallSettings
    service_search_group: ServiceSearchGroup
    custom_search_group: CustomSearchGroup
    custom_search_ranges: list[CustomSearchRange]
    weather_alert: bool
    contrast: int
    lockout_frequencies: list[Frequency]


def _capture_state(scanner: Scanner) -> ScannerSnapshot:
    volume = scanner.get_volume()
    squelch = scanner.get_squelch()
    with scanner.program_mode():
        channels = scanner.download_all_channels()
        backlight = scanner.get_backlight()
        charge_time = scanner.get_charge_time()
        keypad = scanner.get_keypad()
        priority_mode = scanner.get_priority()
        channel_group = scanner.get_channel_group()
        search_settings = scanner.get_search_settings()
        close_call = scanner.get_close_call()
        ssg = scanner.get_service_search_group()
        csg = scanner.get_custom_search_group()
        custom_search_ranges = [scanner.get_custom_search_range(i) for i in range(1, 11)]
        weather_alert = scanner.get_weather_alert()
        contrast = scanner.get_contrast()
        lockout_frequencies = scanner.get_global_lockout_frequencies()
    return ScannerSnapshot(
        channels=channels,
        volume=volume,
        squelch=squelch,
        backlight=backlight,
        charge_time=charge_time,
        keypad=keypad,
        priority_mode=priority_mode,
        channel_group=channel_group,
        search_settings=search_settings,
        close_call=close_call,
        service_search_group=ssg,
        custom_search_group=csg,
        custom_search_ranges=custom_search_ranges,
        weather_alert=weather_alert,
        contrast=contrast,
        lockout_frequencies=lockout_frequencies,
    )


def _restore_state(scanner: Scanner, snapshot: ScannerSnapshot) -> None:
    scanner.set_volume(snapshot.volume)
    scanner.set_squelch(snapshot.squelch)
    with scanner.program_mode():
        scanner.set_backlight(snapshot.backlight)
        scanner.set_charge_time(snapshot.charge_time)
        scanner.set_keypad(snapshot.keypad)
        scanner.set_priority(snapshot.priority_mode)
        scanner.set_channel_group(snapshot.channel_group)
        scanner.set_search_settings(snapshot.search_settings)
        scanner.set_close_call(snapshot.close_call)
        scanner.set_service_search_group(snapshot.service_search_group)
        scanner.set_custom_search_group(snapshot.custom_search_group)
        for csr in snapshot.custom_search_ranges:
            scanner.set_custom_search_range(csr)
        scanner.set_weather_alert(snapshot.weather_alert)
        scanner.set_contrast(snapshot.contrast)
        scanner.upload_channels(snapshot.channels, skip_empty=False)
        current_lockouts = scanner.get_global_lockout_frequencies()
        for freq in current_lockouts:
            scanner.unlock_frequency(freq)
        for freq in snapshot.lockout_frequencies:
            scanner.lock_frequency(freq)


@pytest.fixture(scope="session", autouse=True)
def _device_state_guard(hw_scanner: Scanner) -> Generator[None, None, None]:
    snapshot = _capture_state(hw_scanner)
    yield
    _restore_state(hw_scanner, snapshot)
    # Post-restore verification
    after = _capture_state(hw_scanner)
    assert after.volume == snapshot.volume, "Volume not restored"
    assert after.squelch == snapshot.squelch, "Squelch not restored"
    assert after.backlight == snapshot.backlight, "Backlight not restored"
    assert after.charge_time == snapshot.charge_time, "Charge time not restored"
    assert after.priority_mode == snapshot.priority_mode, "Priority not restored"
    assert after.contrast == snapshot.contrast, "Contrast not restored"
    assert after.weather_alert == snapshot.weather_alert, "Weather alert not restored"
    assert after.search_settings.delay == snapshot.search_settings.delay, (
        "Search delay not restored"
    )
    assert after.search_settings.code_search == snapshot.search_settings.code_search, (
        "Search code_search not restored"
    )
    # Verify non-empty channels match
    orig_nonempty = [ch for ch in snapshot.channels if not ch.is_empty]
    after_nonempty = [ch for ch in after.channels if not ch.is_empty]
    assert len(after_nonempty) == len(orig_nonempty), (
        f"Channel count mismatch: {len(after_nonempty)} vs {len(orig_nonempty)}"
    )


# --- Read-only validation tests ---


class TestHardwareReadOnlyValidation:
    """Tests that only read state — no writes to the scanner."""

    def test_model_contains_bc125at(self, hw_scanner: Scanner) -> None:
        model = hw_scanner.get_model()
        assert "BC125AT" in model or "UBC" in model

    def test_firmware_version_nonempty(self, hw_scanner: Scanner) -> None:
        version = hw_scanner.get_version()
        assert isinstance(version, str)
        assert len(version) > 0

    def test_volume_in_range(self, hw_scanner: Scanner) -> None:
        vol = hw_scanner.get_volume()
        assert isinstance(vol, int)
        assert 0 <= vol <= 15

    def test_squelch_in_range(self, hw_scanner: Scanner) -> None:
        sql = hw_scanner.get_squelch()
        assert isinstance(sql, int)
        assert 0 <= sql <= 15

    def test_all_500_channels_parse(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            channels = hw_scanner.download_all_channels()
        assert len(channels) == 500
        assert [c.index for c in channels] == list(range(1, 501))
        for ch in channels:
            assert 1 <= ch.index <= 500
            assert isinstance(ch.modulation, Modulation)
            assert isinstance(ch.delay, Delay)
            if not ch.is_empty:
                assert ch.frequency.raw > 0
                assert len(ch.name) <= 16

    def test_backlight_valid_enum(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            bl = hw_scanner.get_backlight()
        assert isinstance(bl, BacklightMode)

    def test_priority_valid_enum(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            pri = hw_scanner.get_priority()
        assert isinstance(pri, PriorityMode)

    def test_close_call_has_bands(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            cc = hw_scanner.get_close_call()
        assert len(cc.bands) >= 5

    def test_channel_group_has_10_elements(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            grp = hw_scanner.get_channel_group()
        assert len(grp.groups) == 10

    def test_service_search_group_has_elements(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            ssg = hw_scanner.get_service_search_group()
        assert len(ssg.groups) >= 7

    def test_custom_search_group_has_10_elements(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            csg = hw_scanner.get_custom_search_group()
        assert len(csg.groups) == 10

    def test_all_10_custom_search_ranges_readable(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            for i in range(1, 11):
                csr = hw_scanner.get_custom_search_range(i)
                assert csr.index == i
                assert isinstance(csr.lower, Frequency)
                assert isinstance(csr.upper, Frequency)

    def test_search_settings_delay_is_valid_enum(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            settings = hw_scanner.get_search_settings()
        assert isinstance(settings.delay, Delay)
        assert isinstance(settings.code_search, bool)

    def test_global_lockout_frequencies_valid(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            freqs = hw_scanner.get_global_lockout_frequencies()
        for f in freqs:
            assert f.raw > 0
            assert isinstance(f, Frequency)

    def test_charge_time_in_range(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            ct = hw_scanner.get_charge_time()
        assert isinstance(ct, int)
        assert 1 <= ct <= 16

    def test_contrast_in_range(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            cnt = hw_scanner.get_contrast()
        assert isinstance(cnt, int)
        assert 1 <= cnt <= 15

    def test_weather_alert_is_bool(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            wa = hw_scanner.get_weather_alert()
        assert isinstance(wa, bool)

    def test_keypad_parses(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            kbp = hw_scanner.get_keypad()
        assert isinstance(kbp.lock, bool)
        assert isinstance(kbp.beep, bool)


# --- Hardware test classes (write/roundtrip) ---


class TestHardwareIdentification:
    def test_get_model(self, hw_scanner: Scanner) -> None:
        model = hw_scanner.get_model()
        assert "BC125AT" in model or "UBC125XLT" in model or "UBC126AT" in model

    def test_get_version(self, hw_scanner: Scanner) -> None:
        version = hw_scanner.get_version()
        assert version  # non-empty string


class TestHardwareVolumeSquelch:
    def test_volume_roundtrip(self, hw_scanner: Scanner) -> None:
        original = hw_scanner.get_volume()
        new_val = 7 if original != 7 else 8
        hw_scanner.set_volume(new_val)
        assert hw_scanner.get_volume() == new_val
        hw_scanner.set_volume(original)
        assert hw_scanner.get_volume() == original

    def test_squelch_roundtrip(self, hw_scanner: Scanner) -> None:
        original = hw_scanner.get_squelch()
        new_val = 5 if original != 5 else 6
        hw_scanner.set_squelch(new_val)
        assert hw_scanner.get_squelch() == new_val
        hw_scanner.set_squelch(original)
        assert hw_scanner.get_squelch() == original


class TestHardwareProgramSettings:
    def test_backlight_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_backlight()
            if original != BacklightMode.KEYPRESS:
                new_val = BacklightMode.KEYPRESS
            else:
                new_val = BacklightMode.SQUELCH
            hw_scanner.set_backlight(new_val)
            assert hw_scanner.get_backlight() == new_val
            hw_scanner.set_backlight(original)
            assert hw_scanner.get_backlight() == original

    def test_all_backlight_modes_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_backlight()
            for mode in BacklightMode:
                hw_scanner.set_backlight(mode)
                assert hw_scanner.get_backlight() == mode
            hw_scanner.set_backlight(original)

    def test_contrast_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_contrast()
            new_val = 8 if original != 8 else 9
            hw_scanner.set_contrast(new_val)
            assert hw_scanner.get_contrast() == new_val
            hw_scanner.set_contrast(original)

    def test_weather_alert_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_weather_alert()
            hw_scanner.set_weather_alert(not original)
            assert hw_scanner.get_weather_alert() == (not original)
            hw_scanner.set_weather_alert(original)
            assert hw_scanner.get_weather_alert() == original

    def test_all_priority_modes_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_priority()
            for mode in PriorityMode:
                hw_scanner.set_priority(mode)
                assert hw_scanner.get_priority() == mode
            hw_scanner.set_priority(original)

    def test_priority_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_priority()
            new_val = PriorityMode.ON if original != PriorityMode.ON else PriorityMode.OFF
            hw_scanner.set_priority(new_val)
            assert hw_scanner.get_priority() == new_val
            hw_scanner.set_priority(original)

    def test_keypad_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_keypad()
            # Toggle beep (works on all models)
            new_beep = not original.beep
            hw_scanner.set_keypad(KeypadSettings(lock=original.lock, beep=new_beep))
            read_back = hw_scanner.get_keypad()
            assert read_back.beep == new_beep
            # Toggle lock (UBC125XLT silently ignores lock via serial)
            hw_scanner.set_keypad(KeypadSettings(lock=not original.lock, beep=original.beep))
            read_back_lock = hw_scanner.get_keypad()
            if read_back_lock.lock != original.lock:
                # Lock is settable — verify
                assert read_back_lock.lock == (not original.lock)
                hw_scanner.set_keypad(original)
            else:
                # Lock not settable remotely — just restore beep
                hw_scanner.set_keypad(original)

    def test_close_call_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_close_call()
            # Toggle beep and light, keep at least one band enabled
            new_settings = CloseCallSettings(
                mode=original.mode,
                alert_beep=not original.alert_beep,
                alert_light=not original.alert_light,
                bands=original.bands,
                cc_override=original.cc_override,
            )
            hw_scanner.set_close_call(new_settings)
            read_back = hw_scanner.get_close_call()
            assert read_back.alert_beep == new_settings.alert_beep
            assert read_back.alert_light == new_settings.alert_light
            assert read_back.bands == original.bands
            hw_scanner.set_close_call(original)
            restored = hw_scanner.get_close_call()
            assert restored.alert_beep == original.alert_beep
            assert restored.alert_light == original.alert_light

    def test_channel_group_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_channel_group()
            # Toggle first group, keep at least one enabled
            toggled = list(original.groups)
            toggled[0] = not toggled[0]
            if not any(toggled):
                toggled[0] = True
            hw_scanner.set_channel_group(ChannelGroup(groups=toggled))
            read_back = hw_scanner.get_channel_group()
            assert read_back.groups == toggled
            hw_scanner.set_channel_group(original)

    def test_service_search_group_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_service_search_group()
            toggled = list(original.groups)
            toggled[0] = not toggled[0]
            if not any(toggled):
                toggled[0] = True
            hw_scanner.set_service_search_group(ServiceSearchGroup(groups=toggled))
            read_back = hw_scanner.get_service_search_group()
            assert read_back.groups == toggled
            hw_scanner.set_service_search_group(original)

    def test_custom_search_group_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_custom_search_group()
            toggled = list(original.groups)
            toggled[0] = not toggled[0]
            if not any(toggled):
                toggled[0] = True
            hw_scanner.set_custom_search_group(CustomSearchGroup(groups=toggled))
            read_back = hw_scanner.get_custom_search_group()
            assert read_back.groups == toggled
            hw_scanner.set_custom_search_group(original)

    def test_charge_time_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_charge_time()
            new_val = 8 if original != 8 else 9
            hw_scanner.set_charge_time(new_val)
            assert hw_scanner.get_charge_time() == new_val
            hw_scanner.set_charge_time(original)
            assert hw_scanner.get_charge_time() == original


class TestHardwareChannels:
    SCRATCH_INDEX = 500

    def test_write_read_delete_channel(self, hw_scanner: Scanner) -> None:
        ch = Channel(
            index=self.SCRATCH_INDEX,
            name="SCRATCH",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            delay=Delay.TWO,
        )
        with hw_scanner.program_mode():
            hw_scanner.set_channel(ch)
            read_back = hw_scanner.get_channel(self.SCRATCH_INDEX)
            assert read_back.name == "SCRATCH"
            assert read_back.frequency.raw == ch.frequency.raw
            assert read_back.modulation == Modulation.FM
            hw_scanner.delete_channel(self.SCRATCH_INDEX)
            deleted = hw_scanner.get_channel(self.SCRATCH_INDEX)
            assert deleted.is_empty

    def test_download_all_channels_count(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            channels = hw_scanner.download_all_channels()
        assert len(channels) == 500


class TestHardwareCustomSearch:
    def test_all_ranges_readable(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            for i in range(1, 11):
                csr = hw_scanner.get_custom_search_range(i)
                assert csr.index == i

    def test_index_10_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_custom_search_range(10)
            new_csr = CustomSearchRange(
                index=10,
                lower=Frequency.from_mhz("25.0000"),
                upper=Frequency.from_mhz("50.0000"),
            )
            hw_scanner.set_custom_search_range(new_csr)
            read_back = hw_scanner.get_custom_search_range(10)
            assert read_back.lower.raw == new_csr.lower.raw
            assert read_back.upper.raw == new_csr.upper.raw
            hw_scanner.set_custom_search_range(original)

    def test_index_0_rejected(self, hw_scanner: Scanner) -> None:
        with pytest.raises(ValidationError), hw_scanner.program_mode():
            hw_scanner.get_custom_search_range(0)

    def test_index_11_rejected(self, hw_scanner: Scanner) -> None:
        with pytest.raises(ValidationError), hw_scanner.program_mode():
            hw_scanner.get_custom_search_range(11)


class TestHardwareLockoutFrequencies:
    TEST_FREQ = Frequency.from_mhz("155.3125")

    def test_lock_verify_unlock_verify(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            # Ensure not already locked
            current = hw_scanner.get_global_lockout_frequencies()
            if any(f.raw == self.TEST_FREQ.raw for f in current):
                hw_scanner.unlock_frequency(self.TEST_FREQ)

            hw_scanner.lock_frequency(self.TEST_FREQ)
            after_lock = hw_scanner.get_global_lockout_frequencies()
            assert any(f.raw == self.TEST_FREQ.raw for f in after_lock)

            hw_scanner.unlock_frequency(self.TEST_FREQ)
            after_unlock = hw_scanner.get_global_lockout_frequencies()
            assert not any(f.raw == self.TEST_FREQ.raw for f in after_unlock)


class TestHardwareSearchSettings:
    def test_search_settings_roundtrip(self, hw_scanner: Scanner) -> None:
        with hw_scanner.program_mode():
            original = hw_scanner.get_search_settings()
            new_settings = SearchSettings(
                delay=Delay.TWO if original.delay != Delay.TWO else Delay.THREE,
                code_search=not original.code_search,
            )
            hw_scanner.set_search_settings(new_settings)
            read_back = hw_scanner.get_search_settings()
            assert read_back.delay == new_settings.delay
            assert read_back.code_search == new_settings.code_search
            hw_scanner.set_search_settings(original)

    def test_all_delay_values_roundtrip(self, hw_scanner: Scanner) -> None:
        """Test all Delay enum values work for SCO (search settings)."""
        with hw_scanner.program_mode():
            original = hw_scanner.get_search_settings()
            for delay_val in Delay:
                settings = SearchSettings(delay=delay_val, code_search=original.code_search)
                hw_scanner.set_search_settings(settings)
                read_back = hw_scanner.get_search_settings()
                assert read_back.delay == delay_val
            hw_scanner.set_search_settings(original)

    def test_all_delay_values_roundtrip_channel(self, hw_scanner: Scanner) -> None:
        """Test all Delay enum values work for CIN (channels)."""
        with hw_scanner.program_mode():
            original = hw_scanner.get_channel(500)
            for delay_val in Delay:
                ch = Channel(
                    index=500,
                    name="DLYTEST",
                    frequency=Frequency.from_mhz("155.3125"),
                    modulation=Modulation.FM,
                    delay=delay_val,
                )
                hw_scanner.set_channel(ch)
                read_back = hw_scanner.get_channel(500)
                assert read_back.delay == delay_val
            # Restore original channel state
            if original.is_empty:
                hw_scanner.delete_channel(500)
            else:
                hw_scanner.set_channel(original)


class TestHardwareProgramMode:
    def test_context_manager_on_real_device(self, hw_scanner: Scanner) -> None:
        assert not hw_scanner._in_program_mode
        with hw_scanner.program_mode():
            assert hw_scanner._in_program_mode
        assert not hw_scanner._in_program_mode
