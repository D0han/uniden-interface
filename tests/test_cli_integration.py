"""Real CLI-to-Scanner integration tests, running against a fake serial wire.

Unlike test_cli.py (which patches ``Scanner.connect`` and asserts against a
permissive ``MagicMock``), these tests let the real ``Scanner`` +
``ProtocolHandler`` + CLI wiring execute against ``fake_serials``, so a
renamed kwarg, wrong wire frame, or dropped program-mode step fails here
instead of passing silently.
"""

from __future__ import annotations

from typing import Any

import pytest
from click.testing import CliRunner

from uniden_scanner import transport
from uniden_scanner.cli import main

from .conftest import FakeSerial

_T = ["-p", "/dev/test", "-b", "9600"]

# Real CHIRP export format (matches tests/test_chirp.py's SAMPLE_CSV header).
# NormDCS/RevDCS differ only in DtcsPolarity; OutRange is below the scanner's band.
_CHIRP_CSV = """\
Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Power,Comment,URCALL,RPT1CALL,RPT2CALL
0,Simplex,146.520000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
1,Repeater,146.940000,-,0.600000,TSQL,103.5,103.5,023,NN,NFM,5.00,,,,,,
2,NormDCS,146.550000,,0.000000,DTCS,88.5,88.5,023,NN,FM,5.00,,,,,,
3,RevDCS,146.580000,,0.000000,DTCS,88.5,88.5,023,NR,FM,5.00,,,,,,
4,OutRange,10.000000,,0.000000,,88.5,88.5,023,NN,FM,5.00,,,,,,
"""


def _queue_wire_responses(monkeypatch: pytest.MonkeyPatch, *responses: bytes) -> None:
    """Patch FakeSerial.read_until to pop scripted wire frames in order."""
    queue = list(responses)

    def read_until(self: FakeSerial, terminator: bytes, size: int | None = None) -> bytes:
        self.read_until_sizes.append(size)
        if self.read_exc:
            raise self.read_exc
        return queue.pop(0)

    monkeypatch.setattr(FakeSerial, "read_until", read_until)


def _record_probe_baudrates(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the baud rate of every serial_for_url call, keeping `fake_serials` intact."""
    inner = transport.serial_module.serial_for_url
    rates: list[int] = []

    def recording(port: str, baudrate: int, **kwargs: Any) -> Any:
        rates.append(baudrate)
        return inner(port, baudrate, **kwargs)

    monkeypatch.setattr("uniden_scanner.transport.serial_module.serial_for_url", recording)
    return rates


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

    def test_info_without_baudrate_probes_rates_on_the_real_wire(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """README's first example (`info`, no -b) end-to-end through auto_connect.

        test_cli.py mocks `Scanner.auto_connect` wholesale and test_scanner.py
        mocks `SerialTransport` below it; neither proves the CLI's no-baudrate
        path reaches a real MDL handshake or connects at the rate it found.
        """
        probed = _record_probe_baudrates(monkeypatch)
        _queue_wire_responses(
            monkeypatch,
            b"ERR\r",  # 115200: garbage back -> CommandError
            b"",  # 57600: silence -> TransportTimeoutError
            b"MDL,BC125AT\r",  # 38400: probe answers
            b"MDL,BC125AT\r",  # reconnect at 38400, then `info`
            b"VER,1.06.06\r",
        )

        result = CliRunner().invoke(main, ["-p", "/dev/test", "info"])

        assert result.exit_code == 0
        assert "Model: BC125AT" in result.output
        assert "Version: 1.06.06" in result.output
        # Probes stop at the first rate that answers, then reconnect at THAT rate.
        assert probed == [115200, 57600, 38400, 38400]
        assert [fs.written for fs in fake_serials] == [
            [b"MDL\r"],
            [b"MDL\r"],
            [b"MDL\r"],
            [b"MDL\r", b"VER\r"],
        ]
        assert all(fs.closed for fs in fake_serials)

    def test_chirp_upload_parses_and_writes_real_wire_frames(
        self, fake_serials: list[FakeSerial], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """README's `upload --format chirp` with the real parser on the wire.

        test_cli.py mocks `import_channels_chirp_csv` away, so nothing else
        proves the parser's output and the CIN encoder agree — the seam
        f40c7ec's reversed-DCS-polarity bug lived in.
        """
        _queue_wire_responses(
            monkeypatch,
            b"PRG,OK\r",
            b"CIN,OK\r",
            b"CIN,OK\r",
            b"CIN,OK\r",
            b"CIN,OK\r",
            b"EPG,OK\r",
        )

        runner = CliRunner()
        with runner.isolated_filesystem():
            with open("chirp.csv", "w", encoding="utf-8") as f:
                f.write(_CHIRP_CSV)
            result = runner.invoke(main, [*_T, "upload", "chirp.csv", "--format", "chirp"])

        assert result.exit_code == 0
        # 5 data rows in, 4 channels out: OutRange (10 MHz) is below the scanner's band.
        assert len(_CHIRP_CSV.strip().split("\n")[1:]) == 5
        assert "Uploaded 4 channels" in result.output
        assert fake_serials[0].written == [
            b"PRG\r",
            b"CIN,1,Simplex,01465200,FM,0,2,0,0\r",
            b"CIN,2,Repeater,01469400,NFM,77,2,0,0\r",
            b"CIN,3,NormDCS,01465500,FM,128,2,0,0\r",
            # RevDCS carries the same DtcsCode as NormDCS but ends up toneless:
            # a regression to the pre-f40c7ec behavior would write 128 here.
            b"CIN,4,RevDCS,01465800,FM,0,2,0,0\r",
            b"EPG\r",
        ]
