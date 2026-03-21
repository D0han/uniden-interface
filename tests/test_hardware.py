"""Hardware integration tests — requires real scanner at $HOME/vmodem0.

Skipped automatically when hardware is unavailable.
All tests marked with @pytest.mark.hardware.
Device state is fully captured before tests and restored after.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import time
from collections.abc import Generator

import pytest

from uniden_scanner.exceptions import TransportError
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    PriorityMode,
    ScannerGroup,
    SearchDirection,
    SearchSettings,
    ServiceSearchGroup,
)
from uniden_scanner.scanner import Scanner

VMODEM_PATH = os.path.join(os.path.expanduser("~"), "vmodem0")
SOCAT_CMD = ["socat", f"pty,link={VMODEM_PATH},waitslave", "tcp:192.168.100.13:54321"]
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
    _socat_proc.terminate()
    _socat_proc = None
    return False


@pytest.fixture(scope="session")
def hw_scanner() -> Generator[Scanner, None, None]:
    if not _ensure_vmodem():
        pytest.skip("Hardware not available: vmodem0 not found and socat failed")
    try:
        scanner = Scanner.connect(VMODEM_PATH, baudrate=9600, timeout=2.0)
    except TransportError as exc:
        pytest.skip(f"Hardware not available: {exc}")
        return  # unreachable; tells mypy scanner is bound below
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
    channel_group: ScannerGroup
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


# --- Hardware test classes ---


class TestHardwareIdentification:
    def test_get_model(self, hw_scanner: Scanner) -> None:
        model = hw_scanner.get_model()
        assert "BC125AT" in model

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
            new_settings = KeypadSettings(lock=not original.lock, beep=not original.beep)
            hw_scanner.set_keypad(new_settings)
            read_back = hw_scanner.get_keypad()
            assert read_back.lock == new_settings.lock
            assert read_back.beep == new_settings.beep
            hw_scanner.set_keypad(original)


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
            new_dir = (
                SearchDirection.FORWARD
                if original.direction != SearchDirection.FORWARD
                else SearchDirection.REVERSE
            )
            new_settings = SearchSettings(
                delay=2 if original.delay != 2 else 3,
                direction=new_dir,
            )
            hw_scanner.set_search_settings(new_settings)
            read_back = hw_scanner.get_search_settings()
            assert read_back.delay == new_settings.delay
            assert read_back.direction == new_settings.direction
            hw_scanner.set_search_settings(original)


class TestHardwareProgramMode:
    def test_context_manager_on_real_device(self, hw_scanner: Scanner) -> None:
        assert not hw_scanner._in_program_mode
        with hw_scanner.program_mode():
            assert hw_scanner._in_program_mode
        assert not hw_scanner._in_program_mode
