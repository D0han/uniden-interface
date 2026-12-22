"""CLI smoke tests via CliRunner."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from uniden_scanner.cli import main
from uniden_scanner.exceptions import TransportError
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
    PriorityMode,
    SearchSettings,
    ServiceSearchGroup,
)

# Common CLI args prefix for tests with explicit baudrate
_T = ["-p", "/dev/test", "-b", "9600"]
_T_ACM = ["-p", "/dev/ttyACM0", "-b", "9600"]


def _make_mock_scanner(**kwargs: object) -> MagicMock:
    """Return a mock scanner configured as a context manager."""
    mock = MagicMock(**kwargs)
    mock.__enter__ = MagicMock(return_value=mock)
    mock.__exit__ = MagicMock(return_value=False)
    return mock


class TestCLI:
    def test_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0
        assert "Uniden" in result.output

    def test_info_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["info", "--help"])
        assert result.exit_code == 0
        assert "model" in result.output.lower() or "version" in result.output.lower()

    def test_volume_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["volume", "--help"])
        assert result.exit_code == 0

    def test_squelch_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["squelch", "--help"])
        assert result.exit_code == 0

    def test_channel_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["channel", "--help"])
        assert result.exit_code == 0

    def test_download_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["download", "--help"])
        assert result.exit_code == 0
        assert "csv" in result.output.lower() or "json" in result.output.lower()

    def test_upload_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["upload", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_info_command(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_model.return_value = "BC125AT"
        mock_scanner.get_version.return_value = "1.01.00"
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "info"])
        assert result.exit_code == 0
        assert "BC125AT" in result.output
        assert "1.01.00" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_volume_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_volume.return_value = 8
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "volume"])
        assert result.exit_code == 0
        assert "Volume: 8" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_chirp_format(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_chirp_csv.return_value = [MagicMock()]
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("test.csv", "w") as f:
            f.write("fake chirp csv")
        result = runner.invoke(main, [*_T, "upload", "test.csv", "--format", "chirp"])
        assert result.exit_code == 0
        mock_scanner.import_channels_chirp_csv.assert_called_once()
        mock_scanner.upload_channels.assert_called_once()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_prints_actual_uploaded_count(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CLI must print upload_channels' returned count, not len(channels)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.return_value = [MagicMock(), MagicMock(), MagicMock()]
        mock_scanner.upload_channels.return_value = 1  # e.g. 2 of 3 were empty and skipped
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("ch.csv", "w") as f:
            f.write("index,name\n1,TEST\n")
        result = runner.invoke(main, [*_T, "upload", "ch.csv"])
        assert result.exit_code == 0
        assert "Uploaded 1 channels" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_no_skip_empty_flag(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.return_value = [MagicMock()]
        mock_scanner.upload_channels.return_value = 1
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("ch.csv", "w") as f:
            f.write("index,name\n1,TEST\n")
        result = runner.invoke(main, [*_T, "upload", "ch.csv", "--no-skip-empty"])
        assert result.exit_code == 0
        mock_scanner.upload_channels.assert_called_once_with(
            mock_scanner.import_channels_csv.return_value,
            skip_empty=False,
            progress_callback=mock_scanner.upload_channels.call_args.kwargs["progress_callback"],
        )

    def test_upload_directory_path_gives_clean_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A directory passed as the input file must not dump a raw traceback."""
        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        os.mkdir("a_directory")
        result = runner.invoke(main, [*_T, "upload", "a_directory"])
        assert result.exit_code == 2
        assert "is a directory" in result.output
        assert "Traceback" not in result.output
        assert "port:" not in result.output

    def test_upload_binary_file_gives_clean_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A non-UTF-8 file passed as CSV must not dump a raw traceback."""
        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("binary.csv", "wb") as f:
            f.write(bytes([0xFF, 0xFE, 0x00, 0x01]))
        result = runner.invoke(main, [*_T, "upload", "binary.csv", "--format", "csv"])
        assert result.exit_code == 1
        assert result.output.startswith("Error:")
        assert "Traceback" not in result.output
        assert "port:" not in result.output

    def test_upload_open_oserror_gives_clean_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An OSError at open() time (file vanishes after the exists check) stays inside
        _handle_errors: clean CLI error, not a raw traceback."""
        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("ch.csv", "w", encoding="utf-8") as f:
            f.write("index,name\n")
        with patch("uniden_scanner.cli.open", side_effect=OSError(2, "No such file")):
            result = runner.invoke(main, [*_T, "upload", "ch.csv"])
        assert isinstance(result.exception, SystemExit)
        assert result.output.startswith("Error:")
        assert "Traceback" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_local_file_read_is_bounded(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The local-file branch caps its read like the stdin branch does, so a file that
        grows after the size check cannot be read unbounded."""
        from uniden_scanner.cli import MAX_IMPORT_FILE_BYTES

        read_sizes: list[int] = []

        class GrowingFile:
            def __enter__(self) -> GrowingFile:
                return self

            def __exit__(self, *exc: object) -> bool:
                return False

            def read(self, size: int = -1) -> bytes:
                read_sizes.append(size)
                return b"x" * (MAX_IMPORT_FILE_BYTES + 1)

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("ch.csv", "w", encoding="utf-8") as f:
            f.write("index,name\n")
        with patch("uniden_scanner.cli.open", return_value=GrowingFile()):
            result = runner.invoke(main, [*_T, "upload", "ch.csv"])
        assert read_sizes == [MAX_IMPORT_FILE_BYTES + 1]
        assert result.exit_code != 0
        assert "import limit" in result.output
        mock_connect.assert_not_called()

    def test_upload_missing_path_is_click_usage_error(self) -> None:
        """A non-existent path still yields Click's BadParameter usage message."""
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "does_not_exist.csv"])
        assert result.exit_code == 2
        assert "does not exist" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_rejects_oversized_file(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file over the import byte cap is rejected before any scanner connection."""
        from uniden_scanner.cli import MAX_IMPORT_FILE_BYTES

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("big.csv", "wb") as f:
            f.write(b"x" * (MAX_IMPORT_FILE_BYTES + 1))
        result = runner.invoke(main, [*_T, "upload", "big.csv"])
        assert result.exit_code != 0
        assert "import limit" in result.output
        mock_connect.assert_not_called()

    def test_upload_malformed_json_gives_clean_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Malformed JSON passed to upload must not dump a raw traceback."""
        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("bad.json", "w", encoding="utf-8") as f:
            f.write("{not json")
        result = runner.invoke(main, [*_T, "upload", "-f", "json", "bad.json"])
        assert result.exit_code == 1
        assert result.output.startswith("Error:")
        assert "Traceback" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_volume_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "volume", "5"])
        assert result.exit_code == 0
        mock_scanner.set_volume.assert_called_once_with(5)


def _make_status_scanner() -> MagicMock:
    """Return a mock scanner pre-configured for the status command."""
    mock = _make_mock_scanner()
    mock.get_model.return_value = "BC125AT"
    mock.get_version.return_value = "Version 1.01.00"
    mock.get_volume.return_value = 8
    mock.get_squelch.return_value = 3
    mock.get_backlight.return_value = BacklightMode.KEYPRESS
    mock.get_contrast.return_value = 7
    mock.get_charge_time.return_value = 14
    mock.get_keypad.return_value = KeypadSettings(lock=False, beep=True)
    mock.get_priority.return_value = PriorityMode.ON
    mock.get_weather_alert.return_value = False
    mock.get_search_settings.return_value = SearchSettings(delay=Delay.TWO, code_search=False)
    mock.get_close_call.return_value = CloseCallSettings(
        mode=CloseCallMode.OFF,
        alert_beep=False,
        alert_light=True,
        bands=[True] * 5,
    )
    mock.get_channel_group.return_value = ChannelGroup(groups=[True] * 10)
    mock.get_service_search_group.return_value = ServiceSearchGroup(groups=[True] * 10)
    mock.get_custom_search_group.return_value = CustomSearchGroup(
        groups=[True, False] + [False] * 8
    )
    mock.get_global_lockout_frequencies.return_value = [
        Frequency.from_mhz("155.3125"),
        Frequency.from_mhz("162.4000"),
    ]
    return mock


class TestStatus:
    def test_status_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["status", "--help"])
        assert result.exit_code == 0
        assert "settings" in result.output.lower()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_status_command(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_status_scanner()
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "status"])
        assert result.exit_code == 0
        # Section headers
        assert "=== Scanner Info ===" in result.output
        assert "=== Display & Power ===" in result.output
        assert "=== Keypad ===" in result.output
        assert "=== Scanning ===" in result.output
        assert "=== Close Call ===" in result.output
        assert "=== Groups ===" in result.output
        assert "=== Global Lockout ===" in result.output
        # Key data points
        assert "BC125AT" in result.output
        assert "Version 1.01.00" in result.output
        assert "keypress" in result.output
        assert "155.3125" in result.output
        # Extended section should NOT appear
        assert "Custom Search Ranges" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_status_no_lockout_frequencies(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_status_scanner()
        mock_scanner.get_global_lockout_frequencies.return_value = []
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "status"])
        assert result.exit_code == 0
        assert "(none)" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_status_extended(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_status_scanner()

        def _mock_range(index: int) -> CustomSearchRange:
            if index == 1:
                return CustomSearchRange(
                    index=1,
                    lower=Frequency.from_mhz("25.0000"),
                    upper=Frequency.from_mhz("54.0000"),
                )
            return CustomSearchRange(
                index=index,
                lower=Frequency.from_mhz("0"),
                upper=Frequency.from_mhz("0"),
            )

        mock_scanner.get_custom_search_range.side_effect = _mock_range
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "status", "--extended"])
        assert result.exit_code == 0
        assert "=== Custom Search Ranges ===" in result.output
        assert "25.0000" in result.output
        assert "54.0000" in result.output


class TestBacklight:
    def test_backlight_help(self) -> None:
        result = CliRunner().invoke(main, ["backlight", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_backlight_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_backlight.return_value = BacklightMode.ALWAYS_ON
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "backlight"])
        assert result.exit_code == 0
        assert "Backlight: on" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_backlight_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "backlight", "keypress"])
        assert result.exit_code == 0
        mock_scanner.set_backlight.assert_called_once_with(BacklightMode.KEYPRESS)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_backlight_set_off(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "backlight", "off"])
        assert result.exit_code == 0
        mock_scanner.set_backlight.assert_called_once_with(BacklightMode.ALWAYS_OFF)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_backlight_get_squelch(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_backlight.return_value = BacklightMode.SQUELCH
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "backlight"])
        assert result.exit_code == 0
        assert "squelch" in result.output


class TestContrast:
    def test_contrast_help(self) -> None:
        result = CliRunner().invoke(main, ["contrast", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_contrast_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_contrast.return_value = 7
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "contrast"])
        assert result.exit_code == 0
        assert "Contrast: 7" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_contrast_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "contrast", "10"])
        assert result.exit_code == 0
        mock_scanner.set_contrast.assert_called_once_with(10)


class TestChargeTime:
    def test_charge_time_help(self) -> None:
        result = CliRunner().invoke(main, ["charge-time", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_charge_time_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_charge_time.return_value = 12
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "charge-time"])
        assert result.exit_code == 0
        assert "Charge time: 12 hours" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_charge_time_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "charge-time", "8"])
        assert result.exit_code == 0
        mock_scanner.set_charge_time.assert_called_once_with(8)


class TestPriority:
    def test_priority_help(self) -> None:
        result = CliRunner().invoke(main, ["priority", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_priority_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_priority.return_value = PriorityMode.ON
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "priority"])
        assert result.exit_code == 0
        assert "Priority: on" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_priority_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "priority", "do-not-disturb"])
        assert result.exit_code == 0
        mock_scanner.set_priority.assert_called_once_with(PriorityMode.DO_NOT_DISTURB)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_priority_set_plus_on(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "priority", "plus-on"])
        assert result.exit_code == 0
        mock_scanner.set_priority.assert_called_once_with(PriorityMode.PLUS_ON)


class TestWeatherAlert:
    def test_weather_alert_help(self) -> None:
        result = CliRunner().invoke(main, ["weather-alert", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_weather_alert_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_weather_alert.return_value = True
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "weather-alert"])
        assert result.exit_code == 0
        assert "Weather alert: on" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_weather_alert_set_on(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "weather-alert", "on"])
        assert result.exit_code == 0
        mock_scanner.set_weather_alert.assert_called_once_with(True)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_weather_alert_set_off(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "weather-alert", "off"])
        assert result.exit_code == 0
        mock_scanner.set_weather_alert.assert_called_once_with(False)


class TestKeypad:
    def test_keypad_help(self) -> None:
        result = CliRunner().invoke(main, ["keypad", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_keypad_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_keypad.return_value = KeypadSettings(lock=False, beep=True)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "keypad"])
        assert result.exit_code == 0
        assert "Lock" in result.output
        assert "Beep" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_keypad_set_lock(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_keypad.return_value = KeypadSettings(lock=False, beep=True)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "keypad", "--lock"])
        assert result.exit_code == 0
        mock_scanner.set_keypad.assert_called_once_with(KeypadSettings(lock=True, beep=True))

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_keypad_set_no_beep(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_keypad.return_value = KeypadSettings(lock=False, beep=True)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "keypad", "--no-beep"])
        assert result.exit_code == 0
        mock_scanner.set_keypad.assert_called_once_with(KeypadSettings(lock=False, beep=False))

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_keypad_set_lock_and_beep(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_keypad.return_value = KeypadSettings(lock=False, beep=False)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "keypad", "--lock", "--beep"])
        assert result.exit_code == 0
        mock_scanner.set_keypad.assert_called_once_with(KeypadSettings(lock=True, beep=True))

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_keypad_set_no_lock_and_beep(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_keypad.return_value = KeypadSettings(lock=True, beep=False)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "keypad", "--no-lock", "--beep"])
        assert result.exit_code == 0
        mock_scanner.set_keypad.assert_called_once_with(KeypadSettings(lock=False, beep=True))

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_keypad_set_lock_and_no_beep(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_keypad.return_value = KeypadSettings(lock=False, beep=True)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "keypad", "--lock", "--no-beep"])
        assert result.exit_code == 0
        mock_scanner.set_keypad.assert_called_once_with(KeypadSettings(lock=True, beep=False))


class TestSearchSettings:
    def test_search_settings_help(self) -> None:
        result = CliRunner().invoke(main, ["search-settings", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_search_settings_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_search_settings.return_value = SearchSettings(
            delay=Delay.TWO, code_search=False
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "search-settings"])
        assert result.exit_code == 0
        assert "Delay" in result.output
        assert "Code search" in result.output
        assert "Code search: off" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_search_settings_set_delay(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_search_settings.return_value = SearchSettings(
            delay=Delay.TWO, code_search=False
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "search-settings", "--delay", "5"])
        assert result.exit_code == 0
        mock_scanner.set_search_settings.assert_called_once_with(
            SearchSettings(delay=Delay.FIVE, code_search=False)
        )

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_search_settings_set_code_search_on(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_search_settings.return_value = SearchSettings(
            delay=Delay.TWO, code_search=False
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "search-settings", "--code-search"])
        assert result.exit_code == 0
        mock_scanner.set_search_settings.assert_called_once_with(
            SearchSettings(delay=Delay.TWO, code_search=True)
        )

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_search_settings_get_code_search_on(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_search_settings.return_value = SearchSettings(
            delay=Delay.TWO, code_search=True
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "search-settings"])
        assert result.exit_code == 0
        assert "Code search" in result.output
        assert "Code search: on" in result.output


class TestCloseCall:
    def test_close_call_help(self) -> None:
        result = CliRunner().invoke(main, ["close-call", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_close_call.return_value = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=False,
            bands=[True] * 5,
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "close-call"])
        assert result.exit_code == 0
        assert "Mode" in result.output
        assert "Mode: off" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_set_mode(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_close_call.return_value = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=False,
            bands=[True] * 5,
            override=True,
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "close-call", "--mode", "priority"])
        assert result.exit_code == 0
        called_settings = mock_scanner.set_close_call.call_args[0][0]
        assert called_settings.mode == CloseCallMode.PRIORITY
        assert called_settings.override is True

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_set_bands(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_close_call.return_value = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=False,
            bands=[True] * 5,
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "close-call", "--bands", "10101"])
        assert result.exit_code == 0
        called_settings = mock_scanner.set_close_call.call_args[0][0]
        assert called_settings.bands == [True, False, True, False, True]

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_set_beep_and_light(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_close_call.return_value = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=False,
            alert_light=True,
            bands=[True] * 5,
            override=False,
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "close-call", "--beep", "--no-light"])
        assert result.exit_code == 0
        mock_scanner.set_close_call.assert_called_once_with(
            CloseCallSettings(
                mode=CloseCallMode.OFF,
                alert_beep=True,
                alert_light=False,
                bands=[True] * 5,
                override=False,
            )
        )

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_set_no_beep_and_light(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_close_call.return_value = CloseCallSettings(
            mode=CloseCallMode.OFF,
            alert_beep=True,
            alert_light=False,
            bands=[True] * 5,
            override=False,
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "close-call", "--no-beep", "--light"])
        assert result.exit_code == 0
        mock_scanner.set_close_call.assert_called_once_with(
            CloseCallSettings(
                mode=CloseCallMode.OFF,
                alert_beep=False,
                alert_light=True,
                bands=[True] * 5,
                override=False,
            )
        )

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_invalid_bands(self, mock_connect: MagicMock) -> None:
        result = CliRunner().invoke(main, [*_T, "close-call", "--bands", "123"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "--bands" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_empty_bands_is_rejected(self, mock_connect: MagicMock) -> None:
        result = CliRunner().invoke(main, [*_T, "close-call", "--bands", ""])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "must be characters of 0 or 1" in result.output
        assert "--bands" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_bands_wrong_length_too_short(self, mock_connect: MagicMock) -> None:
        result = CliRunner().invoke(main, [*_T, "close-call", "--bands", "1010"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "must be exactly 5 characters" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_bands_wrong_length_too_long(self, mock_connect: MagicMock) -> None:
        result = CliRunner().invoke(main, [*_T, "close-call", "--bands", "101010"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "must be exactly 5 characters" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_close_call_all_zero_bands_rejected_before_connect(
        self, mock_connect: MagicMock
    ) -> None:
        result = CliRunner().invoke(main, [*_T, "close-call", "--bands", "00000"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "--bands" in result.output
        assert "at least one band must be enabled" in result.output

    def test_close_call_all_zero_bands_matches_library_rule(self) -> None:
        """The CLI rule must not drift from what set_close_call enforces on a real Scanner."""
        from uniden_scanner.exceptions import ValidationError
        from uniden_scanner.scanner import Scanner
        from uniden_scanner.transport import MockTransport

        transport = MockTransport()
        transport.open()
        with pytest.raises(ValidationError):
            Scanner(transport).set_close_call(CloseCallSettings(bands=[False] * 5))


class TestChannelGroups:
    def test_channel_groups_help(self) -> None:
        result = CliRunner().invoke(main, ["channel-groups", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_groups_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel_group.return_value = ChannelGroup(groups=[True] * 10)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel-groups"])
        assert result.exit_code == 0
        assert "Groups" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_groups_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel-groups", "1010101010"])
        assert result.exit_code == 0
        expected = ChannelGroup(
            groups=[True, False, True, False, True, False, True, False, True, False]
        )
        mock_scanner.set_channel_group.assert_called_once_with(expected)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_groups_invalid_mask(self, mock_connect: MagicMock) -> None:
        result = CliRunner().invoke(main, [*_T, "channel-groups", "abc"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "MASK" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_groups_all_zero(self, mock_connect: MagicMock) -> None:
        result = CliRunner().invoke(main, [*_T, "channel-groups", "0000000000"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "at least one group must be enabled" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_group_mask_rejected_when_scanner_unreachable(self, mock_connect: MagicMock) -> None:
        mock_connect.side_effect = TransportError("no port")
        result = CliRunner().invoke(main, [*_T, "channel-groups", "12"])
        assert result.exit_code == 2
        assert "must be characters of 0 or 1" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_groups_mask_too_short(self, mock_connect: MagicMock) -> None:
        mock_connect.return_value = _make_mock_scanner()

        result = CliRunner().invoke(main, [*_T, "channel-groups", "101010"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "must be exactly 10 characters" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_groups_mask_too_long(self, mock_connect: MagicMock) -> None:
        mock_connect.return_value = _make_mock_scanner()

        result = CliRunner().invoke(main, [*_T, "channel-groups", "101010101010"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "must be exactly 10 characters" in result.output


class TestServiceGroups:
    def test_service_groups_help(self) -> None:
        result = CliRunner().invoke(main, ["service-groups", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_service_groups_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_service_search_group.return_value = ServiceSearchGroup(groups=[True] * 10)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "service-groups"])
        assert result.exit_code == 0
        assert "Groups" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_service_groups_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "service-groups", "1111100000"])
        assert result.exit_code == 0
        expected = ServiceSearchGroup(groups=[True] * 5 + [False] * 5)
        mock_scanner.set_service_search_group.assert_called_once_with(expected)


class TestCustomGroups:
    def test_custom_groups_help(self) -> None:
        result = CliRunner().invoke(main, ["custom-groups", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_custom_groups_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_custom_search_group.return_value = CustomSearchGroup(groups=[True] * 10)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "custom-groups"])
        assert result.exit_code == 0
        assert "Groups" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_custom_groups_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "custom-groups", "1000000001"])
        assert result.exit_code == 0
        expected = CustomSearchGroup(
            groups=[True, False, False, False, False, False, False, False, False, True]
        )
        mock_scanner.set_custom_search_group.assert_called_once_with(expected)


class TestCustomSearch:
    def test_custom_search_help(self) -> None:
        result = CliRunner().invoke(main, ["custom-search", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_custom_search_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_custom_search_range.return_value = CustomSearchRange(
            index=1,
            lower=Frequency.from_mhz("108.0"),
            upper=Frequency.from_mhz("137.0"),
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "custom-search", "1"])
        assert result.exit_code == 0
        assert "Range 1" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_custom_search_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "custom-search", "3", "108.0", "137.0"])
        assert result.exit_code == 0
        called_range = mock_scanner.set_custom_search_range.call_args[0][0]
        assert called_range.index == 3
        assert called_range.lower == Frequency.from_mhz("108.0")
        assert called_range.upper == Frequency.from_mhz("137.0")

    def test_custom_search_only_one_freq_fails(self) -> None:
        result = CliRunner().invoke(main, [*_T, "custom-search", "1", "108.0"])
        assert result.exit_code != 0


class TestChannel:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_display_no_tone(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=1,
            name="Police Dispatch",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=False,
            priority=False,
        )
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel", "1"])
        assert result.exit_code == 0
        assert "CTCSS/DCS: None" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_display_ctcss_tone(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=1,
            name="Police Dispatch",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=76,
            delay=Delay.TWO,
            lockout=False,
            priority=False,
        )
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel", "1"])
        assert result.exit_code == 0
        assert "CTCSS/DCS: CTCSS 100.0 Hz" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_display_booleans_as_on_off(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = Channel(
            index=1,
            name="Test",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=True,
            priority=False,
        )
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel", "1"])
        assert result.exit_code == 0
        assert "Lockout: on" in result.output
        assert "Priority: off" in result.output
        assert "True" not in result.output
        assert "False" not in result.output


class TestSetChannel:
    def test_set_channel_help(self) -> None:
        result = CliRunner().invoke(main, ["set-channel", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_name_only(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=5,
            name="OLD",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=False,
            priority=False,
        )
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "5", "--name", "FIRE"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.name == "FIRE"
        assert called_ch.frequency == Frequency.from_mhz("155.3125")

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_frequency(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=1,
            name="TEST",
            frequency=Frequency.from_mhz("100.0"),
            modulation=Modulation.AUTO,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=False,
            priority=False,
        )
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "1", "--frequency", "155.3125"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.frequency == Frequency.from_mhz("155.3125")

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_lockout(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=2,
            name="",
            frequency=Frequency.from_mhz("155.0"),
            modulation=Modulation.FM,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=False,
            priority=False,
        )
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "2", "--lockout"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.lockout is True


class TestDeleteChannel:
    def test_delete_channel_help(self) -> None:
        result = CliRunner().invoke(main, ["delete-channel", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_delete_channel(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "delete-channel", "42"])
        assert result.exit_code == 0
        mock_scanner.delete_channel.assert_called_once_with(42)


class TestClearMemory:
    def test_clear_memory_help(self) -> None:
        result = CliRunner().invoke(main, ["clear-memory", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_clear_memory_with_yes_flag(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "clear-memory", "--yes"])
        assert result.exit_code == 0
        mock_scanner.clear_all_memory.assert_called_once()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_clear_memory_prompt_yes(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "clear-memory"], input="y\n")
        assert result.exit_code == 0
        mock_scanner.clear_all_memory.assert_called_once()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_clear_memory_prompt_no(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "clear-memory"], input="n\n")
        assert result.exit_code != 0
        mock_scanner.clear_all_memory.assert_not_called()


class TestLockout:
    def test_lockout_help(self) -> None:
        result = CliRunner().invoke(main, ["lockout", "--help"])
        assert result.exit_code == 0

    def test_lockout_list_help(self) -> None:
        result = CliRunner().invoke(main, ["lockout", "list", "--help"])
        assert result.exit_code == 0

    def test_lockout_add_help(self) -> None:
        result = CliRunner().invoke(main, ["lockout", "add", "--help"])
        assert result.exit_code == 0

    def test_lockout_remove_help(self) -> None:
        result = CliRunner().invoke(main, ["lockout", "remove", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_lockout_list(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_global_lockout_frequencies.return_value = [
            Frequency.from_mhz("155.3125"),
            Frequency.from_mhz("162.4"),
        ]
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "lockout", "list"])
        assert result.exit_code == 0
        assert "155.3125" in result.output
        assert "162.4" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_lockout_list_empty(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_global_lockout_frequencies.return_value = []
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "lockout", "list"])
        assert result.exit_code == 0
        assert "No locked" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_lockout_add(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "lockout", "add", "155.3125"])
        assert result.exit_code == 0
        mock_scanner.lock_frequency.assert_called_once_with(Frequency.from_mhz("155.3125"))

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_lockout_remove(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "lockout", "remove", "155.3125"])
        assert result.exit_code == 0
        mock_scanner.unlock_frequency.assert_called_once_with(Frequency.from_mhz("155.3125"))


class TestCLIErrors:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_transport_error_shows_hint(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import TransportError

        mock_connect.side_effect = TransportError(
            "Failed to open /dev/ttyACM0: [Errno 2] No such file or directory"
        )

        runner = CliRunner()
        result = runner.invoke(main, [*_T_ACM, "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "port: /dev/ttyACM0" in result.output
        assert "baudrate: 9600" in result.output
        assert "Hint:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_transport_timeout_error_shows_timeout_hint_not_usb_hint(
        self, mock_connect: MagicMock
    ) -> None:
        from uniden_scanner.exceptions import TransportTimeoutError

        mock_connect.side_effect = TransportTimeoutError("No response for command MDL")

        runner = CliRunner()
        result = runner.invoke(main, [*_T_ACM, "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Hint: Scanner did not respond" in result.output
        assert "connected via USB" not in result.output
        assert "--timeout" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_transport_error_shows_usb_hint_for_device_path(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import ConnectionLostError

        mock_connect.side_effect = ConnectionLostError("Device disconnected")

        runner = CliRunner()
        result = runner.invoke(main, [*_T_ACM, "info"])
        assert result.exit_code == 1
        assert "connected via USB" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_transport_error_omits_usb_hint_for_socket_port(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import ConnectionLostError

        mock_connect.side_effect = ConnectionLostError("Device disconnected")

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "socket://192.168.1.10:54321", "-b", "9600", "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "connected via USB" not in result.output

    def test_malformed_transport_url_shows_transport_error_branch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def raise_value_error(*args: object, **kwargs: object) -> None:
            raise ValueError("unknown protocol")

        monkeypatch.setattr(
            "uniden_scanner.transport.serial_module.serial_for_url", raise_value_error
        )

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "socket://127.0.0.1:54321", "-b", "9600", "info"])
        assert result.exit_code == 1
        assert "Error: Failed to open socket://127.0.0.1:54321" in result.output
        assert "port: socket://127.0.0.1:54321" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_validation_error_no_hint(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import ValidationError

        mock_connect.side_effect = ValidationError("Channel index must be 1-500, got 999")

        runner = CliRunner()
        result = runner.invoke(main, [*_T_ACM, "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Hint:" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_command_error_shows_hint(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import CommandError

        mock_scanner = _make_mock_scanner()
        mock_scanner.get_model.side_effect = CommandError("Scanner returned ERR for command MDL")
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T_ACM, "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "port: /dev/ttyACM0" in result.output
        assert "baudrate: 9600" in result.output
        assert "Hint:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_command_not_available_error_shows_port(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import CommandNotAvailableError

        mock_scanner = _make_mock_scanner()
        mock_scanner.get_model.side_effect = CommandNotAvailableError("Command MDL not available")
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "socket://192.168.1.10:54321", "-b", "9600", "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "port: socket://192.168.1.10:54321" in result.output
        assert "baudrate: 9600" in result.output
        assert "Hint:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_oserror_on_download(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = []
        mock_scanner.export_channels_csv.return_value = ""
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with (
            patch(
                "uniden_scanner.cli.tempfile.mkstemp",
                side_effect=OSError("[Errno 28] No space left on device"),
            ),
        ):
            result = runner.invoke(main, [*_T_ACM, "download", "out.csv"])
        assert result.exit_code == 1
        assert "Error:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_permission_error_fails_before_download(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = []
        mock_scanner.export_channels_csv.return_value = ""
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with (
            patch(
                "uniden_scanner.cli.tempfile.mkstemp",
                side_effect=PermissionError(13, "Permission denied"),
            ),
        ):
            result = runner.invoke(main, [*_T_ACM, "download", "out.csv"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Permission denied" in result.output
        # The slow download must never run once the output file can't be opened.
        mock_scanner.download_all_channels.assert_not_called()
        assert "Downloading" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_failure_preserves_existing_file(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mid-download failure must not truncate a backup already at the output path."""
        from uniden_scanner.exceptions import ConnectionLostError

        prior_content = "index,name\n1,PREVIOUS BACKUP\n"

        def fail_midway(progress_callback: object = None) -> list:
            if progress_callback is not None:
                progress_callback(1, 500)  # type: ignore[operator]
            raise ConnectionLostError("Connection to scanner lost")

        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.side_effect = fail_midway
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("out.csv", "w", encoding="utf-8") as f:
            f.write(prior_content)
        result = runner.invoke(main, [*_T_ACM, "download", "out.csv"])
        with open("out.csv", encoding="utf-8") as f:
            surviving_content = f.read()

        assert surviving_content == prior_content
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Traceback" not in result.output
        assert "Saved" not in result.output
        assert "Downloading 1/500" in result.output
        mock_scanner.export_channels_csv.assert_not_called()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_failure_leaves_no_partial_output(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When the destination did not exist, a failed download leaves nothing usable."""
        from uniden_scanner.exceptions import ConnectionLostError

        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.side_effect = ConnectionLostError("lost")
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, [*_T_ACM, "download", "out.csv"])
        leftover = os.path.getsize("out.csv") if os.path.exists("out.csv") else 0

        assert result.exit_code == 1
        assert leftover == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_does_not_follow_symlink_swapped_in_mid_download(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A symlink planted at the destination mid-download must not redirect the write."""
        victim_content = "DO NOT OVERWRITE\n"

        def swap_in_symlink(progress_callback: object = None) -> list:
            if progress_callback is not None:
                progress_callback(1, 500)  # type: ignore[operator]
            # Stands in for a local attacker with write access to the destination directory,
            # replacing the destination after the download has started.
            os.unlink("out.csv")
            os.symlink("victim.csv", "out.csv")
            return []

        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.side_effect = swap_in_symlink
        mock_scanner.export_channels_csv.return_value = "index,name\n"
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("victim.csv", "w", encoding="utf-8") as f:
            f.write(victim_content)
        with open("out.csv", "w", encoding="utf-8") as f:
            f.write("original\n")
        result = runner.invoke(main, [*_T_ACM, "download", "out.csv"])
        out_is_symlink = os.path.islink("out.csv")
        with open("victim.csv", encoding="utf-8") as f:
            victim_after = f.read()
        with open("out.csv", encoding="utf-8") as f:
            out_after = f.read()

        assert result.exit_code == 0
        assert victim_after == victim_content
        assert not out_is_symlink
        assert out_after == "index,name\n"


class TestDownloadStdout:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_to_stdout(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = [
            Channel(
                index=1,
                name="Test",
                frequency=Frequency.from_mhz("155.3125"),
                modulation=Modulation.FM,
                delay=Delay.TWO,
            ),
        ]
        mock_scanner.export_channels_csv.return_value = "csv-data-here"
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "download", "-"])
        assert result.exit_code == 0
        assert "csv-data-here" in result.output
        # "Saved ... to ..." should NOT appear when writing to stdout
        assert "Saved" not in result.output


class TestUploadStdin:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_from_stdin(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.return_value = [MagicMock()]
        mock_connect.return_value = mock_scanner

        csv_data = (
            "index,name,frequency_mhz,frequency_raw,"
            "modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,155.3125,1553125,FM,0,2,False,False\n"
        )
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "-f", "csv", "-"], input=csv_data)
        assert result.exit_code == 0
        mock_scanner.import_channels_csv.assert_called_once()
        mock_scanner.upload_channels.assert_called_once()

    def test_upload_nonexistent_file(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "/no/such/file.csv"])
        assert result.exit_code != 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_rejects_oversized_stdin(self, mock_connect: MagicMock) -> None:
        """Stdin input over the byte cap is rejected without a scanner connection."""
        from uniden_scanner.cli import MAX_IMPORT_FILE_BYTES

        runner = CliRunner()
        result = runner.invoke(
            main,
            [*_T, "upload", "-f", "csv", "-"],
            input="x" * (MAX_IMPORT_FILE_BYTES + 1),
        )
        assert result.exit_code != 0
        assert "import limit" in result.output
        mock_connect.assert_not_called()


class TestUploadByteCap:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_cap_counts_bytes_not_characters_stdin(self, mock_connect: MagicMock) -> None:
        runner = CliRunner()
        with patch("uniden_scanner.cli.MAX_IMPORT_FILE_BYTES", 10):
            result = runner.invoke(main, [*_T, "upload", "-f", "csv", "-"], input="\u00e9" * 6)
        assert result.exit_code != 0
        assert "import limit" in result.output
        mock_connect.assert_not_called()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_cap_counts_bytes_not_characters_file(
        self, mock_connect: MagicMock, tmp_path: Path
    ) -> None:
        path = tmp_path / "ch.csv"
        path.write_text("\u00e9" * 6, encoding="utf-8")
        runner = CliRunner()
        with patch("uniden_scanner.cli.MAX_IMPORT_FILE_BYTES", 10):
            # the size pre-check is on-disk bytes; the bounded read must also trip
            result = runner.invoke(main, [*_T, "upload", str(path)])
        assert result.exit_code != 0
        assert "import limit" in result.output
        mock_connect.assert_not_called()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_crlf_csv_still_imports(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.channels_io import import_channels_csv

        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.side_effect = import_channels_csv
        mock_connect.return_value = mock_scanner
        csv_data = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\r\n"
            "1,Test,155.3125,1553125,FM,0,2,False,False\r\n"
        )
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "-f", "csv", "-"], input=csv_data)
        assert result.exit_code == 0, result.output
        channels = mock_scanner.upload_channels.call_args.args[0]
        assert [c.name for c in channels] == ["Test"]

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_bare_cr_csv_imports(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.channels_io import import_channels_csv

        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.side_effect = import_channels_csv
        mock_connect.return_value = mock_scanner
        csv_data = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\r"
            "1,Test,155.3125,1553125,FM,0,2,False,False\r"
        )
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "-f", "csv", "-"], input=csv_data)
        assert result.exit_code == 0, result.output
        channels = mock_scanner.upload_channels.call_args.args[0]
        assert [c.name for c in channels] == ["Test"]

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_oversize_csv_field_gives_clean_error(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.channels_io import import_channels_csv

        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.side_effect = import_channels_csv
        mock_connect.return_value = mock_scanner
        csv_data = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            '1,"' + "x" * 140_000 + '",155.3125,1553125,FM,0,2,False,False\n'
        )
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "-f", "csv", "-"], input=csv_data)
        assert result.exit_code == 1
        assert result.output.startswith("Error:")
        assert "port:" not in result.output
        assert isinstance(result.exception, SystemExit)


class TestUploadJsonOverflow:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_json_overflow_is_clean_error(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.channels_io import import_channels_json

        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_json.side_effect = import_channels_json
        mock_connect.return_value = mock_scanner
        runner = CliRunner()
        result = runner.invoke(
            main,
            [*_T, "upload", "-f", "json", "-"],
            input='[{"index": 1, "name": "T", "frequency_raw": 1e999}]',
        )
        assert result.exit_code == 1
        assert "Error: JSON entry 1" in result.output
        assert "Traceback" not in result.output


class TestLocalFilesystemErrors:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_to_missing_directory_names_users_path(self, mock_connect: MagicMock) -> None:
        mock_connect.return_value = _make_mock_scanner()
        result = CliRunner().invoke(main, [*_T, "download", "/nonexistent_dir/x.csv"])
        assert result.exit_code == 1
        assert "x.csv" in result.output
        assert ".uniden-download" not in result.output
        assert "port:" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_filename_oserror_omits_connection_suffix(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.side_effect = OSError(2, "No such file", "somefile")
        mock_connect.return_value = mock_scanner
        result = CliRunner().invoke(main, [*_T, "download", "-"])
        assert result.exit_code == 1
        assert "somefile" in result.output
        assert "port:" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_non_filename_oserror_keeps_connection_suffix(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.side_effect = OSError("boom")
        mock_connect.return_value = mock_scanner
        result = CliRunner().invoke(main, [*_T, "download", "-"])
        assert result.exit_code == 1
        assert "port:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_to_directory_fails_before_connecting(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        os.mkdir("adir")
        result = CliRunner().invoke(main, [*_T, "download", "adir"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert ".uniden-download" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_write_failure_names_users_path(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = []
        mock_scanner.export_channels_csv.return_value = "x"
        mock_connect.return_value = mock_scanner
        real_fdopen = os.fdopen

        def failing_fdopen(fd: int, *args: object, **kwargs: object) -> object:
            f = real_fdopen(fd, *args, **kwargs)  # type: ignore[call-overload]
            f.write = MagicMock(side_effect=OSError(28, "No space left on device"))
            return f

        with patch("uniden_scanner.cli.os.fdopen", side_effect=failing_fdopen):
            result = CliRunner().invoke(main, [*_T, "download", "out.csv"])
        assert result.exit_code == 1
        assert "out.csv" in result.output
        assert "port:" not in result.output
        assert not list(tmp_path.glob(".uniden-download-*.tmp"))

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_read_failure_names_users_path(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("ch.csv").write_text("index,name\n", encoding="utf-8")
        mock_connect.return_value = _make_mock_scanner()
        broken = MagicMock()
        broken.__enter__.return_value.read.side_effect = OSError(5, "Input/output error")
        with patch("uniden_scanner.cli.open", return_value=broken):
            result = CliRunner().invoke(main, [*_T, "upload", "ch.csv"])
        assert result.exit_code == 1
        assert "ch.csv" in result.output
        assert "port:" not in result.output


class TestCliWarningHandler:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_connection_lost_mid_download_prints_no_traceback(
        self, mock_connect: MagicMock
    ) -> None:
        from uniden_scanner.exceptions import ConnectionLostError
        from uniden_scanner.scanner import Scanner
        from uniden_scanner.transport import MockTransport

        transport = MockTransport()
        transport.open()
        transport.queue_response("PRG,OK")
        transport.queue_response("CIN,1,,00000000,AUTO,0,2,0,0")
        transport.queue_response("CIN,2,,00000000,AUTO,0,2,0,0")
        transport.queue_error(ConnectionLostError("socket disconnected"))
        transport.queue_error(ConnectionLostError("socket disconnected"))
        mock_connect.return_value = Scanner(transport)

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "download", "-"])
        assert result.exit_code == 1
        assert "Traceback" not in result.output
        assert "Warning: Failed to exit program mode on close" in result.output
        assert "Error:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_import_warning_reaches_cli_stderr(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.channels_io import import_channels_csv

        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.side_effect = import_channels_csv
        mock_connect.return_value = mock_scanner
        csv_data = (
            "index,name,frequency_mhz,frequency_raw,modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,A,155.3125,1553125,FM,0,2,False,False\n"
            "1,B,155.3125,1553125,FM,0,2,False,False\n"
        )
        runner = CliRunner()
        result = runner.invoke(main, [*_T, "upload", "-f", "csv", "-"], input=csv_data)
        assert "Warning: CSV row" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_cli_log_handler_removed_after_invoke(self, mock_connect: MagicMock) -> None:
        import logging

        from uniden_scanner.cli import _CliWarningHandler

        mock_connect.return_value = _make_mock_scanner()
        CliRunner().invoke(main, [*_T, "info"])
        handlers = logging.getLogger("uniden_scanner").handlers
        assert not any(isinstance(h, _CliWarningHandler) for h in handlers)

    def test_warning_handler_swallows_broken_stderr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import logging
        import sys

        from uniden_scanner.cli import _CliWarningHandler

        class _RaisingStream:
            def write(self, _s: str) -> int:
                raise BrokenPipeError

            def flush(self) -> None:
                raise BrokenPipeError

        logger = logging.getLogger("uniden_scanner.test_r13")
        handler = _CliWarningHandler(logging.WARNING)
        logger.addHandler(handler)
        try:
            monkeypatch.setattr(sys, "stderr", _RaisingStream())
            logger.warning("x")  # must not raise
        finally:
            logger.removeHandler(handler)

    def test_warning_handler_propagates_recursion_error(self) -> None:
        import logging

        from uniden_scanner.cli import _CliWarningHandler

        class _Record(logging.LogRecord):
            def getMessage(self) -> str:  # noqa: N802
                raise RecursionError

        record = _Record("n", logging.WARNING, __file__, 1, "x", None, None)
        with pytest.raises(RecursionError):
            _CliWarningHandler(logging.WARNING).emit(record)

    def test_warning_handler_labels_error_records(self, capsys: pytest.CaptureFixture[str]) -> None:
        import logging

        from uniden_scanner.cli import _CliWarningHandler

        handler = _CliWarningHandler(logging.WARNING)
        handler.handle(
            logging.makeLogRecord({"msg": "boom", "levelno": logging.ERROR, "levelname": "ERROR"})
        )
        handler.handle(
            logging.makeLogRecord(
                {"msg": "hmm", "levelno": logging.WARNING, "levelname": "WARNING"}
            )
        )
        err = capsys.readouterr().err
        assert err.startswith("Error: boom")
        assert "Warning: hmm" in err


class TestAutoDetect:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_auto_detect_not_called_with_explicit_baudrate(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_model.return_value = "BC125AT"
        mock_scanner.get_version.return_value = "1.01.00"
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, [*_T, "info"])
        assert result.exit_code == 0
        mock_connect.assert_called_once_with("/dev/test", 9600)

    @pytest.mark.parametrize("value", ["-5", "0", "abc"])
    @patch("uniden_scanner.cli.Scanner.auto_connect")
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_invalid_baudrate_exits_2_before_connecting(
        self, mock_connect: MagicMock, mock_auto: MagicMock, value: str
    ) -> None:
        result = CliRunner().invoke(main, ["-p", "/dev/test", f"--baudrate={value}", "info"])
        assert result.exit_code == 2
        assert "baudrate" in result.output
        mock_connect.assert_not_called()
        mock_auto.assert_not_called()

    @patch("uniden_scanner.cli.Scanner.auto_connect")
    def test_auto_detect_called_without_baudrate(self, mock_auto_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_model.return_value = "BC125AT"
        mock_scanner.get_version.return_value = "1.01.00"
        mock_scanner.baudrate = 115200
        mock_auto_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/test", "info"])
        assert result.exit_code == 0
        mock_auto_connect.assert_called_once_with("/dev/test")

    @patch("uniden_scanner.cli.Scanner.auto_connect")
    def test_transport_error_shows_baudrate_after_auto_detect(
        self, mock_auto_connect: MagicMock
    ) -> None:
        from uniden_scanner.exceptions import TransportError

        mock_auto_connect.side_effect = TransportError("Could not auto-detect baudrate")

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/test", "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "port: /dev/test" in result.output


class TestPreConnectValidation:
    """Malformed or out-of-range arguments exit 2 before the CLI connects."""

    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            (["volume", "16"], "Volume must be 0-15"),
            (["squelch", "16"], "Squelch must be 0-15"),
            (["contrast", "0"], "Contrast must be 1-15"),
            (["charge-time", "17"], "Charge time must be 1-16"),
            (["channel", "0"], "Channel index must be 1-500"),
            (["delete-channel", "501"], "Channel index must be 1-500"),
            (["set-channel", "501", "--name", "X"], "Channel index must be 1-500"),
            (["custom-search", "11"], "Custom search index must be 1-10"),
            (["set-channel", "1", "--name", "a,b"], "commas"),
            (["set-channel", "1", "--name", "x" * 17], "max 16 chars"),
            (["set-channel", "1", "--ctcss-dcs", "9999"], "Invalid CTCSS/DCS wire code"),
            (["lockout", "add", "abc"], "Invalid frequency"),
            (["lockout", "add", "600"], "outside 25.0000-512.0000 MHz"),
            (["lockout", "remove", "0"], "outside 25.0000-512.0000 MHz"),
            (["set-channel", "1", "--frequency", "1e999"], "Invalid frequency"),
            (["custom-search", "1", "600", "700"], "outside 25.0000-512.0000 MHz"),
            (["custom-search", "1", "148", "144"], "LOW_MHZ must be <= HIGH_MHZ"),
        ],
    )
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_bad_argument_exits_2_without_connecting(
        self, mock_connect: MagicMock, args: list[str], expected: str
    ) -> None:
        result = CliRunner().invoke(main, [*_T, *args])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert expected in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_zero_frequency_means_empty(self, mock_connect: MagicMock) -> None:
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = Channel(index=1)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "1", "--frequency", "0"])
        assert result.exit_code == 0
        assert mock_scanner.set_channel.call_args.args[0].frequency.raw == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_lockout_add_echoes_normalised_frequency(self, mock_connect: MagicMock) -> None:
        mock_connect.return_value = _make_mock_scanner()

        result = CliRunner().invoke(main, [*_T, "lockout", "add", "155"])
        assert result.exit_code == 0
        assert "Locked out 155.0000 MHz" in result.output
