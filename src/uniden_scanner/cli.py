"""Click-based CLI for the Uniden scanner."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import click

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    TransportError,
    UnidenError,
    ValidationError,
)
from uniden_scanner.scanner import Scanner


@contextmanager
def _handle_errors(port: str) -> Iterator[None]:
    try:
        yield
    except TransportError as e:
        click.echo(f"Error: {e}", err=True)
        click.echo("Hint: Check the port (-p) and that the scanner is connected via USB.", err=True)
        raise SystemExit(1) from None
    except ValidationError as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1) from None
    except CommandNotAvailableError as e:
        click.echo(f"Error: {e}", err=True)
        click.echo("Hint: Try disconnecting and reconnecting the scanner.", err=True)
        raise SystemExit(1) from None
    except CommandError as e:
        click.echo(f"Error: {e}", err=True)
        click.echo("Hint: The scanner may be busy — try again or power cycle.", err=True)
        raise SystemExit(1) from None
    except UnidenError as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1) from None
    except (OSError, ValueError) as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1) from None


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--port", "-p", default="/dev/ttyACM0", help="Serial port")
@click.option("--baudrate", "-b", default=9600, help="Baud rate")
@click.pass_context
def main(ctx: click.Context, port: str, baudrate: int) -> None:
    """Uniden BC125AT/UBC125XLT scanner control."""
    ctx.ensure_object(dict)
    ctx.obj["port"] = port
    ctx.obj["baudrate"] = baudrate


def _get_scanner(ctx: click.Context) -> Scanner:
    return Scanner.connect(ctx.obj["port"], ctx.obj["baudrate"])


@main.command()
@click.pass_context
def info(ctx: click.Context) -> None:
    """Show scanner model and firmware version."""
    with _handle_errors(ctx.obj["port"]), _get_scanner(ctx) as s:
        click.echo(f"Model: {s.get_model()}")
        click.echo(f"Version: {s.get_version()}")


@main.command()
@click.argument("level", required=False, type=int)
@click.pass_context
def volume(ctx: click.Context, level: int | None) -> None:
    """Get or set volume (0-15)."""
    with _handle_errors(ctx.obj["port"]), _get_scanner(ctx) as s:
        if level is None:
            click.echo(f"Volume: {s.get_volume()}")
        else:
            s.set_volume(level)
            click.echo(f"Volume set to {level}")


@main.command()
@click.argument("level", required=False, type=int)
@click.pass_context
def squelch(ctx: click.Context, level: int | None) -> None:
    """Get or set squelch (0-15)."""
    with _handle_errors(ctx.obj["port"]), _get_scanner(ctx) as s:
        if level is None:
            click.echo(f"Squelch: {s.get_squelch()}")
        else:
            s.set_squelch(level)
            click.echo(f"Squelch set to {level}")


@main.command()
@click.argument("index", type=int)
@click.pass_context
def channel(ctx: click.Context, index: int) -> None:
    """Show channel info."""
    with _handle_errors(ctx.obj["port"]), _get_scanner(ctx) as s:
        ch = s.get_channel(index)
        if ch.is_empty:
            click.echo(f"Channel {index}: empty")
        else:
            click.echo(f"Channel {index}: {ch.name or '(no name)'}")
            click.echo(f"  Frequency: {ch.frequency} MHz")
            click.echo(f"  Modulation: {ch.modulation.value}")
            click.echo(f"  Delay: {ch.delay}")
            click.echo(f"  Lockout: {ch.lockout}")
            click.echo(f"  Priority: {ch.priority}")


@main.command()
@click.argument("output", type=click.Path())
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json"]), default="csv")
@click.pass_context
def download(ctx: click.Context, output: str, fmt: str) -> None:
    """Download all channels to file."""
    with _handle_errors(ctx.obj["port"]), _get_scanner(ctx) as s:

        def progress(current: int, total: int) -> None:
            click.echo(f"\rDownloading {current}/{total}...", nl=False)

        channels = s.download_all_channels(progress_callback=progress)
        click.echo()

        text = (
            s.export_channels_csv(channels) if fmt == "csv" else s.export_channels_json(channels)
        )

        with open(output, "w") as f:
            f.write(text)
        click.echo(f"Saved {len(channels)} channels to {output}")


@main.command()
@click.argument("input_file", type=click.Path(exists=True))
@click.option("--format", "-f", "fmt", type=click.Choice(["csv", "json", "chirp"]), default="csv")
@click.pass_context
def upload(ctx: click.Context, input_file: str, fmt: str) -> None:
    """Upload channels from file."""
    with _handle_errors(ctx.obj["port"]), _get_scanner(ctx) as s:
        with open(input_file) as f:
            text = f.read()

        if fmt == "csv":
            channels = s.import_channels_csv(text)
        elif fmt == "json":
            channels = s.import_channels_json(text)
        else:
            channels = s.import_channels_chirp_csv(text)

        def progress(current: int, total: int) -> None:
            click.echo(f"\rUploading {current}/{total}...", nl=False)

        s.upload_channels(channels, progress_callback=progress)
        click.echo()
        click.echo(f"Uploaded {len(channels)} channels")
