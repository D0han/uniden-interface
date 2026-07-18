"""Real CLI-to-Scanner integration tests, running against a fake serial wire.

Unlike test_cli.py (which patches ``Scanner.connect`` and asserts against a
permissive ``MagicMock``), these tests let the real ``Scanner`` +
``ProtocolHandler`` + CLI wiring execute against ``fake_serials``, so a
renamed kwarg, wrong wire frame, or dropped program-mode step fails here
instead of passing silently.
"""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from uniden_scanner.cli import main

from .conftest import FakeSerial

_T = ["-p", "/dev/test", "-b", "9600"]


def _queue_wire_responses(monkeypatch: pytest.MonkeyPatch, *responses: bytes) -> None:
    """Patch FakeSerial.read_until to pop scripted wire frames in order."""
    queue = list(responses)

    def read_until(self: FakeSerial, terminator: bytes, size: int | None = None) -> bytes:
        self.read_until_sizes.append(size)
        if self.read_exc:
            raise self.read_exc
        return queue.pop(0)

    monkeypatch.setattr(FakeSerial, "read_until", read_until)


class TestCliWireIntegration:
    def test_volume_get_reads_real_wire_frame(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _queue_wire_responses(monkeypatch, b"VOL,8\r")

        result = CliRunner().invoke(main, [*_T, "volume"])

        assert result.exit_code == 0
        assert "Volume: 8" in result.output

    def test_volume_set_sends_exact_wire_frame(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _queue_wire_responses(monkeypatch, b"VOL,OK\r")

        result = CliRunner().invoke(main, [*_T, "volume", "5"])

        assert result.exit_code == 0
        assert "Volume set to 5" in result.output
        assert fake_serials[0].written == [b"VOL,5\r"]

    def test_error_response_prints_clean_error_not_traceback(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _queue_wire_responses(monkeypatch, b"ERR\r")

        result = CliRunner().invoke(main, [*_T, "squelch"])

        assert result.exit_code == 1
        assert "Error: Scanner returned ERR for command SQL" in result.output
        assert "Hint: The scanner may be busy" in result.output
        assert "Traceback" not in result.output

    def test_upload_then_download_roundtrip_reflects_uploaded_channels(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Catches upload_channels/download_all_channels signature drift.

        A mocked-Scanner test never would, since MagicMock accepts any
        call signature.
        """
        csv_in = (
            "index,name,frequency_mhz,frequency_raw,"
            "modulation,ctcss_dcs,delay,lockout,priority\n"
            "1,Test,155.3125,1553125,FM,0,2,False,False\n"
            "2,Fire,154.3625,1543625,NFM,0,1,False,False\n"
        )
        _queue_wire_responses(monkeypatch, b"PRG,OK\r", b"CIN,OK\r", b"CIN,OK\r", b"EPG,OK\r")

        runner = CliRunner()
        with runner.isolated_filesystem():
            with open("ch.csv", "w", encoding="utf-8") as f:
                f.write(csv_in)
            upload_result = runner.invoke(main, [*_T, "upload", "ch.csv"])
            assert upload_result.exit_code == 0
            assert "Uploaded 2 channels" in upload_result.output
            assert fake_serials[0].written == [
                b"PRG\r",
                b"CIN,1,Test,01553125,FM,0,2,0,0\r",
                b"CIN,2,Fire,01543625,NFM,0,1,0,0\r",
                b"EPG\r",
            ]

            download_responses = [b"PRG,OK\r"]
            for i in range(1, 501):
                if i == 1:
                    download_responses.append(b"CIN,1,Test,01553125,FM,0,2,0,0\r")
                elif i == 2:
                    download_responses.append(b"CIN,2,Fire,01543625,NFM,0,1,0,0\r")
                else:
                    download_responses.append(f"CIN,{i},,00000000,AUTO,0,2,0,0\r".encode())
            download_responses.append(b"EPG,OK\r")
            _queue_wire_responses(monkeypatch, *download_responses)

            download_result = runner.invoke(main, [*_T, "download", "out.csv"])
            assert download_result.exit_code == 0
            assert "Saved 500 channels to out.csv" in download_result.output

            with open("out.csv", encoding="utf-8") as f:
                exported = f.read()

        assert "Test,155.3125" in exported
        assert "Fire,154.3625" in exported
