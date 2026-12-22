"""Click-based CLI for the Uniden scanner."""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Any, TypeVar

import click

from uniden_scanner.ctcss_dcs import wire_code_to_display
from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    TransportError,
    TransportTimeoutError,
    UnidenError,
    ValidationError,
)
from uniden_scanner.models import (
    BacklightMode,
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
from uniden_scanner.scanner import Scanner
from uniden_scanner.validators import (
    FREQ_MAX_RAW,
    FREQ_MIN_RAW,
    validate_channel_index,
    validate_channel_name,
    validate_charge_time,
    validate_contrast,
    validate_ctcss_dcs,
    validate_custom_search_index,
    validate_squelch,
    validate_volume,
)

_BACKLIGHT_NAMES: dict[str, BacklightMode] = {
    "off": BacklightMode.ALWAYS_OFF,
    "on": BacklightMode.ALWAYS_ON,
    "keypress": BacklightMode.KEYPRESS,
    "squelch": BacklightMode.SQUELCH,
    "key-squelch": BacklightMode.KEY_AND_SQUELCH,
}
_BACKLIGHT_DISPLAY: dict[BacklightMode, str] = {v: k for k, v in _BACKLIGHT_NAMES.items()}

MAX_IMPORT_FILE_BYTES = 8 * 1024 * 1024

_PRIORITY_NAMES: dict[str, PriorityMode] = {
    "off": PriorityMode.OFF,
    "on": PriorityMode.ON,
    "plus-on": PriorityMode.PLUS_ON,
    "do-not-disturb": PriorityMode.DO_NOT_DISTURB,
}
_PRIORITY_DISPLAY: dict[PriorityMode, str] = {v: k for k, v in _PRIORITY_NAMES.items()}


if TYPE_CHECKING:
    # click.ParamType is only subscriptable at runtime on newer Click releases; the
    # project floor is click>=8.0, so parametrise it for the type checker only.
    _BitmaskBase = click.ParamType[list[bool]]
else:
    _BitmaskBase = click.ParamType


class _BitmaskType(_BitmaskBase):
    """A fixed-length 0/1 string, converted to list[bool] at parse time (exit 2 on error)."""

    name = "bitmask"

    def __init__(self, length: int, require_any: bool, noun: str = "group") -> None:
        self.length = length
        self.require_any = require_any
        self.noun = noun

    def convert(
        self, value: Any, param: click.Parameter | None, ctx: click.Context | None
    ) -> list[bool]:
        text = str(value)
        if not text or not all(c in "01" for c in text):
            self.fail(f"must be characters of 0 or 1 (e.g. '{'1' * self.length}')", param, ctx)
        if len(text) != self.length:
            self.fail(f"must be exactly {self.length} characters, got {len(text)}", param, ctx)
        bits = [c == "1" for c in text]
        if self.require_any and not any(bits):
            self.fail(f"at least one {self.noun} must be enabled", param, ctx)
        return bits


_GROUP_MASK = _BitmaskType(10, require_any=True)
_BANDS_MASK = _BitmaskType(5, require_any=True, noun="band")

_V = TypeVar("_V")


def _validated_by(
    validator: Callable[[_V], None],
) -> Callable[[click.Context, click.Parameter, _V | None], _V | None]:
    """Run a library validator at parse time, so bad values exit 2 before connecting."""

    def callback(ctx: click.Context, param: click.Parameter, value: _V | None) -> _V | None:
        if value is not None:
            try:
                validator(value)
            except ValidationError as exc:
                raise click.BadParameter(str(exc), ctx=ctx, param=param) from None
        return value

    return callback


if TYPE_CHECKING:
    _MhzBase = click.ParamType[Frequency]
else:
    _MhzBase = click.ParamType


class _MhzType(_MhzBase):
    """A MHz value converted to Frequency at parse time (exit 2 on error)."""

    name = "mhz"

    def __init__(self, allow_empty: bool) -> None:
        self.allow_empty = allow_empty

    def convert(
        self, value: Any, param: click.Parameter | None, ctx: click.Context | None
    ) -> Frequency:
        try:
            freq = Frequency.from_mhz(str(value))
        except ValidationError as exc:
            self.fail(str(exc), param, ctx)
        if freq.is_empty and self.allow_empty:
            return freq
        if not FREQ_MIN_RAW <= freq.raw <= FREQ_MAX_RAW:
            self.fail(
                f"{value!r} is outside {Frequency(raw=FREQ_MIN_RAW)}-"
                f"{Frequency(raw=FREQ_MAX_RAW)} MHz",
                param,
                ctx,
            )
        return freq


_MHZ = _MhzType(allow_empty=True)  # set-channel --frequency, custom-search bounds
_MHZ_NONZERO = _MhzType(allow_empty=False)  # lockout add/remove (the library rejects 0)


def _bits_str(bits: list[bool]) -> str:
    return "".join("1" if b else "0" for b in bits)


def _format_groups(bits: list[bool]) -> str:
    return ", ".join(f"{i + 1}={'on' if b else 'off'}" for i, b in enumerate(bits))


def _conn_info(port: str, ctx_obj: dict[str, object]) -> str:
    baudrate = ctx_obj.get("baudrate")
    if baudrate is not None:
        return f"port: {port}, baudrate: {baudrate}"
    return f"port: {port}"


def _silence_stdout() -> None:
    """Point fd 1 at devnull so interpreter-shutdown flush cannot re-raise EPIPE (exit 120)."""
    with suppress(OSError, ValueError):  # io.UnsupportedOperation under CliRunner
        fd = sys.stdout.fileno()
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, fd)
        finally:
            os.close(devnull)


@contextmanager
def _handle_errors(port: str, ctx_obj: dict[str, object]) -> Iterator[None]:
    try:
        yield
    except TransportTimeoutError as e:
        click.echo(f"Error: {e} ({_conn_info(port, ctx_obj)})", err=True)
        click.echo("Hint: Scanner did not respond — check power/cable and try again.", err=True)
        raise SystemExit(1) from None
    except TransportError as e:
        click.echo(f"Error: {e} ({_conn_info(port, ctx_obj)})", err=True)
        if "://" not in port:
            click.echo(
                "Hint: Check the port (-p) and that the scanner is connected via USB.", err=True
            )
        raise SystemExit(1) from None
    except ValidationError as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1) from None
    except CommandNotAvailableError as e:
        click.echo(f"Error: {e} ({_conn_info(port, ctx_obj)})", err=True)
        click.echo("Hint: Try disconnecting and reconnecting the scanner.", err=True)
        raise SystemExit(1) from None
    except CommandError as e:
        click.echo(f"Error: {e} ({_conn_info(port, ctx_obj)})", err=True)
        click.echo("Hint: The scanner may be busy — try again or power cycle.", err=True)
        raise SystemExit(1) from None
    except UnidenError as e:
        click.echo(f"Error: {e} ({_conn_info(port, ctx_obj)})", err=True)
        raise SystemExit(1) from None
    except BrokenPipeError:
        click.echo("Error: Output pipe closed before all output was written.", err=True)
        _silence_stdout()
        raise SystemExit(1) from None
    except (OSError, ValueError) as e:
        if isinstance(e, OSError) and e.filename is not None:
            # Local filesystem error: the port/baudrate suffix would be misleading.
            click.echo(f"Error: {e}", err=True)
        else:
            click.echo(f"Error: {e} ({_conn_info(port, ctx_obj)})", err=True)
        raise SystemExit(1) from None


class _CliWarningHandler(logging.Handler):
    """Print library warnings/errors as one-line messages, without tracebacks."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                msg = f"{msg}: {record.exc_info[1]}"
            prefix = "Error" if record.levelno >= logging.ERROR else "Warning"
            click.echo(f"{prefix}: {msg}", err=True)  # resolves sys.stderr at emit time
        except RecursionError:
            raise
        except Exception:
            self.handleError(record)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option(
    "--port", "-p", default="/dev/ttyACM0", help="Serial port or URL (e.g. socket://host:port)"
)
@click.option(
    "--baudrate",
    "-b",
    default=None,
    type=click.IntRange(min=1),
    help="Baud rate (auto-detect if omitted)",
)
@click.pass_context
def main(ctx: click.Context, port: str, baudrate: int | None) -> None:
    """Uniden BC125AT/UBC125XLT scanner control."""
    handler = _CliWarningHandler(logging.WARNING)
    lib_logger = logging.getLogger("uniden_scanner")
    lib_logger.addHandler(handler)
    ctx.call_on_close(lambda: lib_logger.removeHandler(handler))
    ctx.ensure_object(dict)
    ctx.obj["port"] = port
    ctx.obj["baudrate"] = baudrate


def _get_scanner(ctx: click.Context) -> Scanner:
    baudrate = ctx.obj["baudrate"]
    port = ctx.obj["port"]
    if baudrate is None:
        scanner = Scanner.auto_connect(port)
        ctx.obj["baudrate"] = scanner.baudrate
        return scanner
    return Scanner.connect(port, baudrate)


@main.command()
@click.pass_context
def info(ctx: click.Context) -> None:
    """Show scanner model and firmware version."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        click.echo(f"Model: {s.get_model()}")
        click.echo(f"Version: {s.get_version()}")


@main.command()
@click.option("--extended", "-e", is_flag=True, default=False, help="Show custom search ranges")
@click.pass_context
def status(ctx: click.Context, extended: bool) -> None:
    """Show all scanner settings in one view."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        # Scanner Info (non-program-mode)
        click.echo("=== Scanner Info ===")
        click.echo(f"Model:    {s.get_model()}")
        click.echo(f"Firmware: {s.get_version()}")
        click.echo(f"Volume:   {s.get_volume()}")
        click.echo(f"Squelch:  {s.get_squelch()}")

        # Display & Power (program-mode auto-entered)
        click.echo()
        click.echo("=== Display & Power ===")
        click.echo(f"Backlight:    {_BACKLIGHT_DISPLAY[s.get_backlight()]}")
        click.echo(f"Contrast:     {s.get_contrast()}")
        click.echo(f"Charge time:  {s.get_charge_time()} hours")

        # Keypad
        click.echo()
        click.echo("=== Keypad ===")
        kp = s.get_keypad()
        click.echo(f"Lock: {'on' if kp.lock else 'off'}")
        click.echo(f"Beep: {'on' if kp.beep else 'off'}")

        # Scanning
        click.echo()
        click.echo("=== Scanning ===")
        click.echo(f"Priority:      {_PRIORITY_DISPLAY[s.get_priority()]}")
        click.echo(f"Weather alert: {'on' if s.get_weather_alert() else 'off'}")
        ss = s.get_search_settings()
        click.echo(f"Search delay:  {ss.delay.value}")
        click.echo(f"Code search:   {'on' if ss.code_search else 'off'}")

        # Close Call
        click.echo()
        click.echo("=== Close Call ===")
        cc = s.get_close_call()
        click.echo(f"Mode:        {_CLOSE_CALL_MODE_DISPLAY[cc.mode]}")
        click.echo(f"Alert beep:  {'on' if cc.alert_beep else 'off'}")
        click.echo(f"Alert light: {'on' if cc.alert_light else 'off'}")
        click.echo(f"Bands:       {_bits_str(cc.bands)}")

        # Groups
        click.echo()
        click.echo("=== Groups ===")
        click.echo(f"Channel groups: [{_format_groups(s.get_channel_group().groups)}]")
        click.echo(f"Service groups: [{_format_groups(s.get_service_search_group().groups)}]")
        click.echo(f"Custom groups:  [{_format_groups(s.get_custom_search_group().groups)}]")

        # Custom Search Ranges (extended only)
        if extended:
            click.echo()
            click.echo("=== Custom Search Ranges ===")
            for i in range(1, 11):
                r = s.get_custom_search_range(i)
                click.echo(f"{i:2d}: {r.lower} - {r.upper} MHz")

        # Global Lockout
        click.echo()
        click.echo("=== Global Lockout ===")
        freqs = s.get_global_lockout_frequencies()
        if not freqs:
            click.echo("(none)")
        else:
            for f in freqs:
                click.echo(f"{f} MHz")


@main.command()
@click.argument("level", required=False, type=int, callback=_validated_by(validate_volume))
@click.pass_context
def volume(ctx: click.Context, level: int | None) -> None:
    """Get or set volume (0-15)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if level is None:
            click.echo(f"Volume: {s.get_volume()}")
        else:
            s.set_volume(level)
            click.echo(f"Volume set to {level}")


@main.command()
@click.argument("level", required=False, type=int, callback=_validated_by(validate_squelch))
@click.pass_context
def squelch(ctx: click.Context, level: int | None) -> None:
    """Get or set squelch (0-15)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if level is None:
            click.echo(f"Squelch: {s.get_squelch()}")
        else:
            s.set_squelch(level)
            click.echo(f"Squelch set to {level}")


@main.command()
@click.argument("index", type=int, callback=_validated_by(validate_channel_index))
@click.pass_context
def channel(ctx: click.Context, index: int) -> None:
    """Show channel info."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        ch = s.get_channel(index)
        if ch.is_empty:
            click.echo(f"Channel {index}: empty")
        else:
            click.echo(f"Channel {index}: {ch.name or '(no name)'}")
            click.echo(f"  Frequency: {ch.frequency} MHz")
            click.echo(f"  Modulation: {ch.modulation.value}")
            click.echo(f"  CTCSS/DCS: {wire_code_to_display(ch.ctcss_dcs)}")
            click.echo(f"  Delay: {ch.delay.value}")
            click.echo(f"  Lockout: {'on' if ch.lockout else 'off'}")
            click.echo(f"  Priority: {'on' if ch.priority else 'off'}")


@main.command()
@click.argument("output", type=click.Path())
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json"]), default="csv")
@click.pass_context
def download(ctx: click.Context, output: str, fmt: str) -> None:
    """Download all channels to file (use '-' for stdout)."""
    is_stdout = output == "-"
    if not is_stdout and os.path.isdir(output):
        # Fail before connecting: os.replace() onto a directory would only fail after
        # all 500 channel reads, naming the temp file.
        raise click.BadParameter(f"'{output}' is a directory.", param_hint="'OUTPUT'")
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:

        def progress(current: int, total: int) -> None:
            click.echo(f"\rDownloading {current}/{total}...", nl=False, err=is_stdout)

        tmp_fd = -1
        tmp_path = ""
        if not is_stdout:
            # Create the temp file in the destination's own directory before the 500-command
            # download: it doubles as the writability probe (an unwritable destination fails
            # here, not after the slow download) and gives os.replace() a same-filesystem
            # source. os.replace() swaps the destination's directory entry instead of following
            # it, so a symlink planted at `output` while the download runs cannot redirect the
            # write — a plain open(output, "w") here would follow it.
            try:
                tmp_fd, tmp_path = tempfile.mkstemp(
                    dir=os.path.dirname(output) or ".", prefix=".uniden-download-", suffix=".tmp"
                )
            except OSError as e:
                raise click.FileError(output, hint=e.strerror or str(e)) from e

        try:
            channels = s.download_all_channels(progress_callback=progress)
            click.echo(err=is_stdout)
            text = (
                s.export_channels_csv(channels)
                if fmt == "csv"
                else s.export_channels_json(channels)
            )

            if is_stdout:
                click.echo(text, nl=False)
            else:
                try:
                    with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                        tmp_fd = -1  # the wrapper owns the fd now
                        f.write(text)
                    os.replace(tmp_path, output)
                except OSError as e:
                    raise click.FileError(output, hint=e.strerror or str(e)) from e
                tmp_path = ""
                click.echo(f"Saved {len(channels)} channels to {output}")
        finally:
            if tmp_fd != -1:
                os.close(tmp_fd)
            if tmp_path:
                with suppress(OSError):
                    os.unlink(tmp_path)


@main.command()
@click.argument("input_file", type=click.Path())
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json", "chirp"]), default="csv")
@click.option(
    "--skip-empty/--no-skip-empty",
    default=True,
    help="Skip empty channels when uploading (default: skip).",
)
@click.pass_context
def upload(ctx: click.Context, input_file: str, fmt: str, skip_empty: bool) -> None:
    """Upload channels from file (use '-' for stdin)."""
    with _handle_errors(ctx.obj["port"], ctx.obj):
        if input_file == "-":
            label = "Standard input"
            data = sys.stdin.buffer.read(MAX_IMPORT_FILE_BYTES + 1)
            if len(data) > MAX_IMPORT_FILE_BYTES:
                raise click.BadParameter(
                    f"Input exceeds the {MAX_IMPORT_FILE_BYTES}-byte import limit.",
                    param_hint="'INPUT_FILE'",
                )
        else:
            label = f"File '{input_file}'"
            if not os.path.exists(input_file):
                raise click.BadParameter(
                    f"Path '{input_file}' does not exist.", param_hint="'INPUT_FILE'"
                )
            if os.path.isdir(input_file):
                raise click.BadParameter(
                    f"'{input_file}' is a directory.", param_hint="'INPUT_FILE'"
                )
            try:
                with open(input_file, "rb") as f:
                    data = f.read(MAX_IMPORT_FILE_BYTES + 1)
            except OSError as e:
                raise click.FileError(input_file, hint=e.strerror or str(e)) from e
            if len(data) > MAX_IMPORT_FILE_BYTES:
                raise click.BadParameter(
                    f"File '{input_file}' exceeds the {MAX_IMPORT_FILE_BYTES}-byte import limit.",
                    param_hint="'INPUT_FILE'",
                )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValidationError(
                f"{label} is not valid UTF-8 text (byte {exc.start}: {exc.reason})"
            ) from exc
        with _get_scanner(ctx) as s:
            if fmt == "csv":
                channels = s.import_channels_csv(text)
            elif fmt == "json":
                channels = s.import_channels_json(text)
            else:
                channels = s.import_channels_chirp_csv(text)

            def progress(current: int, total: int) -> None:
                click.echo(f"\rUploading {current}/{total}...", nl=False)

            uploaded = s.upload_channels(
                channels, skip_empty=skip_empty, progress_callback=progress
            )
            click.echo()
            click.echo(f"Uploaded {uploaded} channels")


@main.command()
@click.argument("mode", required=False, type=click.Choice(list(_BACKLIGHT_NAMES)))
@click.pass_context
def backlight(ctx: click.Context, mode: str | None) -> None:
    """Get or set backlight mode (off, on, keypress, squelch, key-squelch)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if mode is None:
            current = s.get_backlight()
            click.echo(f"Backlight: {_BACKLIGHT_DISPLAY[current]}")
        else:
            s.set_backlight(_BACKLIGHT_NAMES[mode])
            click.echo(f"Backlight set to {mode}")


@main.command()
@click.argument("level", required=False, type=int, callback=_validated_by(validate_contrast))
@click.pass_context
def contrast(ctx: click.Context, level: int | None) -> None:
    """Get or set display contrast (1-15)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if level is None:
            click.echo(f"Contrast: {s.get_contrast()}")
        else:
            s.set_contrast(level)
            click.echo(f"Contrast set to {level}")


@main.command("charge-time")
@click.argument("hours", required=False, type=int, callback=_validated_by(validate_charge_time))
@click.pass_context
def charge_time(ctx: click.Context, hours: int | None) -> None:
    """Get or set battery charge time in hours (1-16)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if hours is None:
            click.echo(f"Charge time: {s.get_charge_time()} hours")
        else:
            s.set_charge_time(hours)
            click.echo(f"Charge time set to {hours} hours")


@main.command()
@click.argument("mode", required=False, type=click.Choice(list(_PRIORITY_NAMES)))
@click.pass_context
def priority(ctx: click.Context, mode: str | None) -> None:
    """Get or set priority mode (off, on, plus-on, do-not-disturb)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if mode is None:
            current = s.get_priority()
            click.echo(f"Priority: {_PRIORITY_DISPLAY[current]}")
        else:
            s.set_priority(_PRIORITY_NAMES[mode])
            click.echo(f"Priority set to {mode}")


@main.command("weather-alert")
@click.argument("state", required=False, type=click.Choice(["on", "off"]))
@click.pass_context
def weather_alert(ctx: click.Context, state: str | None) -> None:
    """Get or set weather alert priority (on, off)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if state is None:
            enabled = s.get_weather_alert()
            click.echo(f"Weather alert: {'on' if enabled else 'off'}")
        else:
            s.set_weather_alert(state == "on")
            click.echo(f"Weather alert set to {state}")


@main.command()
@click.option("--lock", "lock", flag_value=True, default=None, help="Enable keypad lock")
@click.option("--no-lock", "lock", flag_value=False, default=None, help="Disable keypad lock")
@click.option("--beep", "beep", flag_value=True, default=None, help="Enable keypad beep")
@click.option("--no-beep", "beep", flag_value=False, default=None, help="Disable keypad beep")
@click.pass_context
def keypad(ctx: click.Context, lock: bool | None, beep: bool | None) -> None:
    """Get or set keypad lock and beep settings."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if lock is None and beep is None:
            current = s.get_keypad()
            click.echo(f"Lock: {'on' if current.lock else 'off'}")
            click.echo(f"Beep: {'on' if current.beep else 'off'}")
        else:
            current = s.get_keypad()
            new_lock = lock if lock is not None else current.lock
            new_beep = beep if beep is not None else current.beep
            s.set_keypad(KeypadSettings(lock=new_lock, beep=new_beep))
            lock_str = "on" if new_lock else "off"
            beep_str = "on" if new_beep else "off"
            click.echo(f"Keypad updated: lock={lock_str}, beep={beep_str}")


@main.command("search-settings")
@click.option(
    "--delay",
    type=click.Choice(["-10", "-5", "0", "1", "2", "3", "4", "5"]),
    default=None,
    help="Search delay in seconds",
)
@click.option(
    "--code-search",
    "code_search",
    flag_value=True,
    default=None,
    help="Enable CTCSS/DCS tone search",
)
@click.option(
    "--no-code-search",
    "code_search",
    flag_value=False,
    default=None,
    help="Disable CTCSS/DCS tone search",
)
@click.pass_context
def search_settings(ctx: click.Context, delay: str | None, code_search: bool | None) -> None:
    """Get or set search settings (delay, code search)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if delay is None and code_search is None:
            current = s.get_search_settings()
            click.echo(f"Delay: {current.delay.value}")
            click.echo(f"Code search: {'on' if current.code_search else 'off'}")
        else:
            current = s.get_search_settings()
            new_delay = Delay(int(delay)) if delay is not None else current.delay
            new_code_search = code_search if code_search is not None else current.code_search
            s.set_search_settings(SearchSettings(delay=new_delay, code_search=new_code_search))
            code_search_str = "on" if new_code_search else "off"
            click.echo(
                f"Search settings updated: delay={new_delay.value}, code_search={code_search_str}"
            )


_CLOSE_CALL_MODE_NAMES: dict[str, CloseCallMode] = {
    "off": CloseCallMode.OFF,
    "priority": CloseCallMode.PRIORITY,
    "do-not-disturb": CloseCallMode.DO_NOT_DISTURB,
}
_CLOSE_CALL_MODE_DISPLAY: dict[CloseCallMode, str] = {
    v: k for k, v in _CLOSE_CALL_MODE_NAMES.items()
}


@main.command("close-call")
@click.option(
    "--mode",
    type=click.Choice(list(_CLOSE_CALL_MODE_NAMES)),
    default=None,
    help="Close call mode",
)
@click.option("--beep", "beep", flag_value=True, default=None, help="Enable alert beep")
@click.option("--no-beep", "beep", flag_value=False, default=None, help="Disable alert beep")
@click.option("--light", "light", flag_value=True, default=None, help="Enable alert light")
@click.option("--no-light", "light", flag_value=False, default=None, help="Disable alert light")
@click.option(
    "--bands", type=_BANDS_MASK, default=None, help="Band enable string of 0/1 (e.g. '11111')"
)
@click.pass_context
def close_call(
    ctx: click.Context,
    mode: str | None,
    beep: bool | None,
    light: bool | None,
    bands: list[bool] | None,
) -> None:
    """Get or set Close Call settings."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if mode is None and beep is None and light is None and bands is None:
            current = s.get_close_call()
            click.echo(f"Mode: {_CLOSE_CALL_MODE_DISPLAY[current.mode]}")
            click.echo(f"Alert beep: {'on' if current.alert_beep else 'off'}")
            click.echo(f"Alert light: {'on' if current.alert_light else 'off'}")
            click.echo(f"Bands: {_bits_str(current.bands)}")
        else:
            current = s.get_close_call()
            new_mode = _CLOSE_CALL_MODE_NAMES[mode] if mode is not None else current.mode
            new_beep = beep if beep is not None else current.alert_beep
            new_light = light if light is not None else current.alert_light
            new_bands = bands if bands is not None else current.bands
            s.set_close_call(
                CloseCallSettings(
                    mode=new_mode,
                    alert_beep=new_beep,
                    alert_light=new_light,
                    bands=new_bands,
                    override=current.override,
                )
            )
            click.echo("Close call settings updated")


@main.command("channel-groups")
@click.argument("mask", required=False, type=_GROUP_MASK)
@click.pass_context
def channel_groups(ctx: click.Context, mask: list[bool] | None) -> None:
    """Get or set channel group bitmask (10-char string, e.g. '1111111111')."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if mask is None:
            current = s.get_channel_group()
            click.echo(f"Groups: [{_format_groups(current.groups)}]")
        else:
            s.set_channel_group(ChannelGroup(groups=mask))
            click.echo(f"Channel groups set to {_bits_str(mask)}")


@main.command("service-groups")
@click.argument("mask", required=False, type=_GROUP_MASK)
@click.pass_context
def service_groups(ctx: click.Context, mask: list[bool] | None) -> None:
    """Get or set service search group bitmask (10-char string)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if mask is None:
            current = s.get_service_search_group()
            click.echo(f"Groups: [{_format_groups(current.groups)}]")
        else:
            s.set_service_search_group(ServiceSearchGroup(groups=mask))
            click.echo(f"Service groups set to {_bits_str(mask)}")


@main.command("custom-groups")
@click.argument("mask", required=False, type=_GROUP_MASK)
@click.pass_context
def custom_groups(ctx: click.Context, mask: list[bool] | None) -> None:
    """Get or set custom search group bitmask (10-char string)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if mask is None:
            current = s.get_custom_search_group()
            click.echo(f"Groups: [{_format_groups(current.groups)}]")
        else:
            s.set_custom_search_group(CustomSearchGroup(groups=mask))
            click.echo(f"Custom groups set to {_bits_str(mask)}")


@main.command("custom-search")
@click.argument("index", type=int, callback=_validated_by(validate_custom_search_index))
@click.argument("low_mhz", required=False, type=_MHZ)
@click.argument("high_mhz", required=False, type=_MHZ)
@click.pass_context
def custom_search(
    ctx: click.Context, index: int, low_mhz: Frequency | None, high_mhz: Frequency | None
) -> None:
    """Get or set custom search range (INDEX, optional LOW_MHZ HIGH_MHZ)."""
    if (low_mhz is None) != (high_mhz is None):
        raise click.UsageError("Provide both LOW_MHZ and HIGH_MHZ, or neither.")
    if low_mhz is not None and high_mhz is not None and low_mhz.raw > high_mhz.raw:
        raise click.UsageError("LOW_MHZ must be <= HIGH_MHZ.")

    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        if low_mhz is None:
            r = s.get_custom_search_range(index)
            click.echo(f"Range {index}: {r.lower} - {r.upper} MHz")
        else:
            assert high_mhz is not None  # enforced by the XOR guard above
            s.set_custom_search_range(CustomSearchRange(index=index, lower=low_mhz, upper=high_mhz))
            click.echo(f"Range {index} set to {low_mhz} - {high_mhz} MHz")


@main.command("set-channel")
@click.argument("index", type=int, callback=_validated_by(validate_channel_index))
@click.option("--frequency", "frequency", type=_MHZ, default=None, help="Frequency in MHz")
@click.option(
    "--name", default=None, callback=_validated_by(validate_channel_name), help="Channel name"
)
@click.option(
    "--modulation",
    type=click.Choice(["AUTO", "AM", "FM", "NFM"]),
    default=None,
    help="Modulation",
)
@click.option(
    "--ctcss-dcs",
    "ctcss_dcs",
    type=int,
    default=None,
    callback=_validated_by(validate_ctcss_dcs),
    help="CTCSS/DCS code",
)
@click.option(
    "--delay",
    type=click.Choice(["-10", "-5", "0", "1", "2", "3", "4", "5"]),
    default=None,
    help="Delay in seconds",
)
@click.option("--lockout", "lockout", flag_value=True, default=None, help="Enable lockout")
@click.option("--no-lockout", "lockout", flag_value=False, default=None, help="Disable lockout")
@click.option("--priority", "prio", flag_value=True, default=None, help="Enable priority")
@click.option("--no-priority", "prio", flag_value=False, default=None, help="Disable priority")
@click.pass_context
def set_channel(
    ctx: click.Context,
    index: int,
    frequency: Frequency | None,
    name: str | None,
    modulation: str | None,
    ctcss_dcs: int | None,
    delay: str | None,
    lockout: bool | None,
    prio: bool | None,
) -> None:
    """Read-modify-write a channel (only specified fields are changed)."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        ch = s.get_channel(index)
        if frequency is not None:
            ch.frequency = frequency
        if name is not None:
            ch.name = name
        if modulation is not None:
            ch.modulation = Modulation(modulation)
        if ctcss_dcs is not None:
            ch.ctcss_dcs = ctcss_dcs
        if delay is not None:
            ch.delay = Delay(int(delay))
        if lockout is not None:
            ch.lockout = lockout
        if prio is not None:
            ch.priority = prio
        s.set_channel(ch)
        click.echo(f"Channel {index} updated")


@main.command("delete-channel")
@click.argument("index", type=int, callback=_validated_by(validate_channel_index))
@click.pass_context
def delete_channel(ctx: click.Context, index: int) -> None:
    """Delete a channel by index."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        s.delete_channel(index)
        click.echo(f"Channel {index} deleted")


@main.command("clear-memory")
@click.option("--yes", is_flag=True, default=False, help="Skip confirmation prompt")
@click.pass_context
def clear_memory(ctx: click.Context, yes: bool) -> None:
    """Clear all 500 channels from memory."""
    if not yes:
        click.confirm("This will delete all 500 channels. Continue?", default=False, abort=True)
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        s.clear_all_memory()
        click.echo("All channels cleared")


@main.group()
@click.pass_context
def lockout(ctx: click.Context) -> None:
    """Manage global lockout frequencies."""


@lockout.command("list")
@click.pass_context
def lockout_list(ctx: click.Context) -> None:
    """List all locked-out frequencies."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        freqs = s.get_global_lockout_frequencies()
        if not freqs:
            click.echo("No locked-out frequencies")
        else:
            for f in freqs:
                click.echo(f"{f} MHz")


@lockout.command("add")
@click.argument("frequency_mhz", type=_MHZ_NONZERO)
@click.pass_context
def lockout_add(ctx: click.Context, frequency_mhz: Frequency) -> None:
    """Add a frequency to the lockout list."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        s.lock_frequency(frequency_mhz)
        click.echo(f"Locked out {frequency_mhz} MHz")


@lockout.command("remove")
@click.argument("frequency_mhz", type=_MHZ_NONZERO)
@click.pass_context
def lockout_remove(ctx: click.Context, frequency_mhz: Frequency) -> None:
    """Remove a frequency from the lockout list."""
    with _handle_errors(ctx.obj["port"], ctx.obj), _get_scanner(ctx) as s:
        s.unlock_frequency(frequency_mhz)
        click.echo(f"Removed {frequency_mhz} MHz from lockout")
