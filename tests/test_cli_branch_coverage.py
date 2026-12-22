"""Mocked-Scanner CLI tests covering cli.py branches test_cli.py misses.

For real wire-level coverage, see tests/test_cli_integration.py.

Coverage targets (previously-uncovered cli.py branches; see cli.py for current
line numbers, which drift as the file changes):
  - group mask (_BitmaskType) edge cases (empty string, all-zeros via service/custom groups)
  - UnidenError / ValueError / BrokenPipeError handlers in _handle_errors
  - squelch get and set
  - channel command (populated channel and empty channel)
  - download progress callback invocation
  - download to file (file-write path)
  - upload --format json
  - upload progress callback invocation
  - set-channel --modulation, --ctcss-dcs, --delay, --priority
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from uniden_scanner.cli import main
from uniden_scanner.models import (
    Channel,
    Delay,
    Frequency,
    Modulation,
)

# Common CLI prefix matching the pattern used in test_cli.py
_T = ["-p", "/dev/test", "-b", "9600"]


def _make_mock_scanner(**kwargs: object) -> MagicMock:
    """Return a mock scanner configured as a context manager."""
    mock = MagicMock(**kwargs)
    mock.__enter__ = MagicMock(return_value=mock)
    mock.__exit__ = MagicMock(return_value=False)
    return mock


# ---------------------------------------------------------------------------
# group mask (_BitmaskType) edge cases
# ---------------------------------------------------------------------------


class TestParseGroupMaskEdgeCases:
    """Test the group-mask parameter type via the channel-groups command."""

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_empty_string_mask_rejected(self, mock_connect: MagicMock) -> None:
        """Empty string should fail validation."""
        mock_connect.return_value = _make_mock_scanner()
        result = CliRunner().invoke(main, [*_T, "channel-groups", ""])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "MASK" in result.output
        assert "must be characters of 0 or 1" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_service_groups_all_zeros_rejected(self, mock_connect: MagicMock) -> None:
        """All-zeros mask for service-groups hits the require_any branch."""
        mock_connect.return_value = _make_mock_scanner()
        result = CliRunner().invoke(main, [*_T, "service-groups", "0000000000"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "MASK" in result.output
        assert "at least one group must be enabled" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_custom_groups_all_zeros_rejected(self, mock_connect: MagicMock) -> None:
        """All-zeros mask for custom-groups hits the require_any branch."""
        mock_connect.return_value = _make_mock_scanner()
        result = CliRunner().invoke(main, [*_T, "custom-groups", "0000000000"])
        assert result.exit_code == 2
        mock_connect.assert_not_called()
        assert "MASK" in result.output
        assert "at least one group must be enabled" in result.output


# ---------------------------------------------------------------------------
# Error handler paths
# ---------------------------------------------------------------------------


class TestErrorHandlers:
    """Exercise UnidenError and ValueError branches of _handle_errors."""

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_uniden_error_exits_1(self, mock_connect: MagicMock) -> None:
        """Generic UnidenError should produce exit code 1 with 'Error:' (lines 94-95)."""
        from uniden_scanner.exceptions import UnidenError

        mock_scanner = _make_mock_scanner()
        mock_scanner.get_model.side_effect = UnidenError("Something went wrong")
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_value_error_exits_1(self, mock_connect: MagicMock) -> None:
        """ValueError from scanner methods should produce exit code 1 (lines 96-98)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_volume.side_effect = ValueError("bad value")
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "volume"])
        assert result.exit_code == 1
        assert "Error:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_broken_pipe_message_omits_connection_hint(self, mock_connect: MagicMock) -> None:
        """A broken stdout pipe (download - | head) reports the pipe, not the serial port."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.side_effect = BrokenPipeError(32, "Broken pipe")
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "download", "-"])
        assert result.exit_code == 1
        assert "Output pipe closed" in result.output
        assert "baudrate" not in result.output
        assert "port:" not in result.output

    def test_silence_stdout_redirects_fd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from uniden_scanner.cli import _silence_stdout

        target = tmp_path / "o"
        with open(target, "w") as fh:
            monkeypatch.setattr(sys, "stdout", fh)
            saved_fd = os.dup(fh.fileno())
            try:
                _silence_stdout()
                fh.write("hello")
                fh.flush()
            finally:
                os.dup2(saved_fd, fh.fileno())
                os.close(saved_fd)
        assert target.read_text() == ""

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipe semantics")
    def test_broken_pipe_exit_code_is_1(self) -> None:
        script = (
            "import click\n"
            "from uniden_scanner.cli import _handle_errors\n"
            "with _handle_errors('p', {}):\n"
            "    for i in range(200000):\n"
            "        click.echo('line %d' % i)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        assert proc.stdout is not None
        proc.stdout.read(10)
        proc.stdout.close()
        _, stderr = proc.communicate(timeout=30)
        assert proc.returncode == 1
        assert b"Exception ignored" not in stderr


# ---------------------------------------------------------------------------
# squelch command
# ---------------------------------------------------------------------------


class TestSquelch:
    def test_squelch_help(self) -> None:
        result = CliRunner().invoke(main, ["squelch", "--help"])
        assert result.exit_code == 0

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_squelch_get(self, mock_connect: MagicMock) -> None:
        """squelch with no argument prints current level (lines 223-225)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_squelch.return_value = 5
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "squelch"])
        assert result.exit_code == 0
        assert "5" in result.output
        mock_scanner.get_squelch.assert_called_once()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_squelch_set(self, mock_connect: MagicMock) -> None:
        """squelch <level> calls set_squelch and confirms (lines 226-228)."""
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "squelch", "3"])
        assert result.exit_code == 0
        mock_scanner.set_squelch.assert_called_once_with(3)
        assert "3" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_squelch_set_zero(self, mock_connect: MagicMock) -> None:
        """squelch 0 is a valid boundary value."""
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "squelch", "0"])
        assert result.exit_code == 0
        mock_scanner.set_squelch.assert_called_once_with(0)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_squelch_set_max(self, mock_connect: MagicMock) -> None:
        """squelch 15 is the maximum boundary value."""
        mock_scanner = _make_mock_scanner()
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "squelch", "15"])
        assert result.exit_code == 0
        mock_scanner.set_squelch.assert_called_once_with(15)


# ---------------------------------------------------------------------------
# channel command
# ---------------------------------------------------------------------------


class TestChannel:
    def test_channel_help(self) -> None:
        result = CliRunner().invoke(main, ["channel", "--help"])
        assert result.exit_code == 0
        assert "index" in result.output.lower() or "INDEX" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_show_populated(self, mock_connect: MagicMock) -> None:
        """channel <index> with a populated channel prints all fields (lines 241-246)."""
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=7,
            name="FIRE",
            frequency=Frequency.from_mhz("155.3125"),
            modulation=Modulation.FM,
            ctcss_dcs=0,
            delay=Delay.TWO,
            lockout=False,
            priority=True,
        )
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel", "7"])
        assert result.exit_code == 0
        assert "FIRE" in result.output
        assert "155.3125" in result.output
        assert "FM" in result.output
        mock_scanner.get_channel.assert_called_once_with(7)

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_show_unnamed(self, mock_connect: MagicMock) -> None:
        """A channel with an empty name should show '(no name)' (line 241)."""
        mock_scanner = _make_mock_scanner()
        ch = Channel(
            index=1,
            name="",
            frequency=Frequency.from_mhz("162.400"),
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
        assert "(no name)" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_channel_show_empty(self, mock_connect: MagicMock) -> None:
        """An empty channel slot should print '<index>: empty' (lines 238-239)."""
        mock_scanner = _make_mock_scanner()
        ch = MagicMock()
        ch.is_empty = True
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "channel", "42"])
        assert result.exit_code == 0
        assert "empty" in result.output
        assert "42" in result.output


# ---------------------------------------------------------------------------
# download command — file-write path and progress callback
# ---------------------------------------------------------------------------


class TestDownloadToFile:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_csv_to_file(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """download <file> writes CSV and prints 'Saved N channels to <file>' (lines 270-271)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = [MagicMock(), MagicMock()]
        mock_scanner.export_channels_csv.return_value = "csv-content"
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, [*_T, "download", "output.csv"])

        assert result.exit_code == 0
        assert "Saved 2 channels to output.csv" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_json_to_file(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """download --format json <file> calls export_channels_json (line 264 json branch)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = [MagicMock()]
        mock_scanner.export_channels_json.return_value = '{"channels": []}'
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, [*_T, "download", "output.json", "--format", "json"])

        assert result.exit_code == 0
        assert "Saved 1 channels to output.json" in result.output
        mock_scanner.export_channels_json.assert_called_once()

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_download_progress_callback_invoked(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The progress callback passed to download_all_channels should be callable (line 259)."""
        mock_scanner = _make_mock_scanner()
        captured_callback = []

        def capture_progress(progress_callback: object = None) -> list:
            captured_callback.append(progress_callback)
            if progress_callback:
                progress_callback(1, 10)
            return []

        mock_scanner.download_all_channels.side_effect = capture_progress
        mock_scanner.export_channels_csv.return_value = ""
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, [*_T, "download", "out.csv"])

        assert result.exit_code == 0
        assert len(captured_callback) == 1
        assert captured_callback[0] is not None


# ---------------------------------------------------------------------------
# upload command — JSON format and progress callback
# ---------------------------------------------------------------------------


class TestUploadJSON:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_json_format(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """upload --format json calls import_channels_json (line 291)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_json.return_value = [MagicMock(), MagicMock()]
        mock_scanner.upload_channels.return_value = 2
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("channels.json", "w") as f:
            f.write('{"channels": []}')
        result = runner.invoke(main, [*_T, "upload", "channels.json", "--format", "json"])

        assert result.exit_code == 0
        mock_scanner.import_channels_json.assert_called_once()
        mock_scanner.upload_channels.assert_called_once()
        assert "2" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_upload_progress_callback_invoked(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The progress callback passed to upload_channels should be callable (line 296)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.import_channels_csv.return_value = [MagicMock()]
        captured_callback = []

        def capture_upload(
            channels: list, skip_empty: bool = True, progress_callback: object = None
        ) -> int:
            captured_callback.append(progress_callback)
            if progress_callback:
                progress_callback(1, 1)
            return 1

        mock_scanner.upload_channels.side_effect = capture_upload
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        with open("ch.csv", "w") as f:
            f.write("index,name\n1,TEST\n")
        result = runner.invoke(main, [*_T, "upload", "ch.csv", "--format", "csv"])

        assert result.exit_code == 0
        assert len(captured_callback) == 1
        assert captured_callback[0] is not None


# ---------------------------------------------------------------------------
# set-channel — modulation, ctcss-dcs, delay, priority options
# ---------------------------------------------------------------------------


def _base_channel(index: int = 1) -> Channel:
    return Channel(
        index=index,
        name="BASE",
        frequency=Frequency.from_mhz("155.3125"),
        modulation=Modulation.FM,
        ctcss_dcs=0,
        delay=Delay.TWO,
        lockout=False,
        priority=False,
    )


class TestSetChannelExtendedOptions:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_modulation(self, mock_connect: MagicMock) -> None:
        """set-channel --modulation AM updates the modulation field (line 593)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(3)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "3", "--modulation", "AM"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.modulation == Modulation.AM

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_modulation_nfm(self, mock_connect: MagicMock) -> None:
        """set-channel --modulation NFM updates the modulation field (line 593)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(5)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "5", "--modulation", "NFM"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.modulation == Modulation.NFM

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_ctcss_dcs(self, mock_connect: MagicMock) -> None:
        """set-channel --ctcss-dcs updates the CTCSS/DCS code (line 595)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(2)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "2", "--ctcss-dcs", "100"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.ctcss_dcs == 100

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_delay(self, mock_connect: MagicMock) -> None:
        """set-channel --delay updates the delay field (line 597)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(4)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "4", "--delay", "5"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.delay == Delay.FIVE

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_delay_negative(self, mock_connect: MagicMock) -> None:
        """set-channel --delay -10 sets a negative delay value."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(6)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "6", "--delay", "-10"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.delay == Delay.NEG_10

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_priority_enable(self, mock_connect: MagicMock) -> None:
        """set-channel --priority enables priority on the channel (line 601)."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(8)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "8", "--priority"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.priority is True

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_no_priority(self, mock_connect: MagicMock) -> None:
        """set-channel --no-priority disables priority on the channel (line 601)."""
        mock_scanner = _make_mock_scanner()
        ch = _base_channel(9)
        ch.priority = True
        mock_scanner.get_channel.return_value = ch
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(main, [*_T, "set-channel", "9", "--no-priority"])
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.priority is False

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_set_channel_multiple_options(self, mock_connect: MagicMock) -> None:
        """set-channel with several options at once updates all specified fields."""
        mock_scanner = _make_mock_scanner()
        mock_scanner.get_channel.return_value = _base_channel(10)
        mock_connect.return_value = mock_scanner

        result = CliRunner().invoke(
            main,
            [
                *_T,
                "set-channel",
                "10",
                "--modulation",
                "AUTO",
                "--ctcss-dcs",
                "77",
                "--delay",
                "0",
                "--priority",
            ],
        )
        assert result.exit_code == 0
        called_ch = mock_scanner.set_channel.call_args[0][0]
        assert called_ch.modulation == Modulation.AUTO
        assert called_ch.ctcss_dcs == 77
        assert called_ch.delay == Delay.ZERO
        assert called_ch.priority is True


# ---------------------------------------------------------------------------
# End-to-end flow: download then upload round-trip (integration-style)
# ---------------------------------------------------------------------------


class TestDownloadUploadRoundTrip:
    """Simulate downloading channels from scanner, saving to file, re-uploading."""

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_csv_round_trip_via_filesystem(
        self, mock_connect: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Download to CSV file then upload that file back — verifying the full file I/O path."""
        csv_data = (
            "index,name,frequency_mhz,frequency_raw,"
            "modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,FIRE,155.3125,1553125,FM,0,2,False,False\n"
            "2,POLICE,155.0100,1550100,FM,0,2,False,True\n"
        )

        mock_scanner = _make_mock_scanner()
        mock_scanner.download_all_channels.return_value = [MagicMock(), MagicMock()]
        mock_scanner.export_channels_csv.return_value = csv_data
        mock_scanner.import_channels_csv.return_value = [MagicMock(), MagicMock()]
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        monkeypatch.chdir(tmp_path)
        # Step 1: download to file
        dl_result = runner.invoke(main, [*_T, "download", "channels.csv"])
        assert dl_result.exit_code == 0
        assert "Saved 2 channels" in dl_result.output

        # Confirm the file was actually written
        with open("channels.csv") as f:
            written = f.read()
        assert "FIRE" in written

        # Step 2: upload the file back
        ul_result = runner.invoke(main, [*_T, "upload", "channels.csv"])
        assert ul_result.exit_code == 0
        mock_scanner.import_channels_csv.assert_called_once()
        mock_scanner.upload_channels.assert_called_once()
