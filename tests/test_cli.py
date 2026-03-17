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
    def test_upload_chirp_format(self, mock_connect: MagicMock) -> None:
        mock_scanner = MagicMock()
        mock_scanner.__enter__ = MagicMock(return_value=mock_scanner)
        mock_scanner.__exit__ = MagicMock(return_value=False)
        mock_scanner.import_channels_chirp_csv.return_value = [MagicMock()]
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        with runner.isolated_filesystem():
            with open("test.csv", "w") as f:
                f.write("fake chirp csv")
            result = runner.invoke(
                main, ["-p", "/dev/test", "upload", "test.csv", "--format", "chirp"]
            )
        assert result.exit_code == 0
        mock_scanner.import_channels_chirp_csv.assert_called_once()
        mock_scanner.upload_channels.assert_called_once()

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


class TestCLIErrors:
    @patch("uniden_scanner.cli.Scanner.connect")
    def test_transport_error_shows_hint(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import TransportError

        mock_connect.side_effect = TransportError(
            "Failed to open /dev/ttyACM0: [Errno 2] No such file or directory"
        )

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/ttyACM0", "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Hint:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_validation_error_no_hint(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import ValidationError

        mock_connect.side_effect = ValidationError("Channel index must be 1-500, got 999")

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/ttyACM0", "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Hint:" not in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_command_error_shows_hint(self, mock_connect: MagicMock) -> None:
        from uniden_scanner.exceptions import CommandError

        mock_scanner = MagicMock()
        mock_scanner.get_model.side_effect = CommandError("Scanner returned ERR for command MDL")
        mock_scanner.__enter__ = MagicMock(return_value=mock_scanner)
        mock_scanner.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        result = runner.invoke(main, ["-p", "/dev/ttyACM0", "info"])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Hint:" in result.output

    @patch("uniden_scanner.cli.Scanner.connect")
    def test_oserror_on_download(self, mock_connect: MagicMock) -> None:
        mock_scanner = MagicMock()
        mock_scanner.download_all_channels.return_value = []
        mock_scanner.export_channels_csv.return_value = ""
        mock_scanner.__enter__ = MagicMock(return_value=mock_scanner)
        mock_scanner.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_scanner

        runner = CliRunner()
        with runner.isolated_filesystem(), patch(
            "builtins.open",
            side_effect=[OSError("[Errno 28] No space left on device")],
        ):
            result = runner.invoke(main, ["-p", "/dev/ttyACM0", "download", "out.csv"])
        assert result.exit_code == 1
        assert "Error:" in result.output
