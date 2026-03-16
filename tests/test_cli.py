"""CLI smoke tests via CliRunner."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from uniden_scanner.cli import main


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
        mock_scanner = MagicMock()
        mock_scanner.get_model.return_value = "BC125AT"
        mock_scanner.get_version.return_value = "1.01.00"
        mock_scanner.__enter__ = MagicMock(return_value=mock_scanner)
        mock_scanner.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/test", "info"])
        assert result.exit_code == 0
        assert "BC125AT" in result.output
        assert "1.01.00" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_volume_get(self, mock_connect: MagicMock) -> None:
        mock_scanner = MagicMock()
        mock_scanner.get_volume.return_value = 8
        mock_scanner.__enter__ = MagicMock(return_value=mock_scanner)
        mock_scanner.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/test", "volume"])
        assert result.exit_code == 0
        assert "8" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_volume_set(self, mock_connect: MagicMock) -> None:
        mock_scanner = MagicMock()
        mock_scanner.__enter__ = MagicMock(return_value=mock_scanner)
        mock_scanner.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/test", "volume", "5"])
        assert result.exit_code == 0
        mock_scanner.set_volume.assert_called_once_with(5)
