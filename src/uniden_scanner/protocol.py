"""Low-level command framing, send/receive, and error parsing."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    TransportTimeoutError,
    ValidationError,
)
from uniden_scanner.validators import contains_control_chars

if TYPE_CHECKING:
    from uniden_scanner.transport import Transport

_log = logging.getLogger(__name__)

_ILLEGAL_COMMAND_CHARS = re.compile(r"[\r\n]")
_ILLEGAL_PARAM_CHARS = re.compile(r"[\r\n,]")
MAX_FRAME_BYTES = 4096


class ProtocolHandler:
    """Handles framing and parsing of scanner protocol commands.

    Sends: COMMAND[,param1,param2,...]\r
    Reads until: \r
    Parses: ERR -> CommandError, CMD,...,NG -> CommandNotAvailableError,
            CMD,OK -> [], otherwise strips command prefix and returns fields.
    """

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._needs_drain = False

    def drain_if_needed(self) -> None:
        if self._needs_drain:
            self._transport.reset_input_buffer()
            self._needs_drain = False

    def mark_drain(self) -> None:
        self._needs_drain = True

    def execute(self, command: str, params: list[str] | None = None) -> list[str]:
        """Send a command and parse the response.

        Returns the response fields (command prefix stripped).
        Raises CommandError for ERR, CommandNotAvailableError for NG.
        Raises ValidationError for framing characters or non-ASCII input,
        TransportTimeoutError for an incomplete frame, and CommandError also for
        malformed, desynced, non-ASCII or control-character replies.
        """
        # Build wire command
        if _ILLEGAL_COMMAND_CHARS.search(command):
            raise ValidationError(f"Command contains illegal framing character: {command!r}")
        if params:
            for p in params:
                if _ILLEGAL_PARAM_CHARS.search(p):
                    raise ValidationError(
                        f"Command param contains illegal framing character: {p!r}"
                    )
        parts = [command]
        if params:
            parts.extend(params)
        wire = ",".join(parts) + "\r"
        try:
            data = wire.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValidationError(f"Command contains non-ASCII characters: {exc}") from exc

        self.drain_if_needed()

        self._transport.write(data)

        # Read response
        raw = self._transport.read_until(b"\r", MAX_FRAME_BYTES)
        if not raw.endswith(b"\r"):
            # Empty read (dead peer) and truncated/slow partial frames both land here.
            self.mark_drain()
            raise TransportTimeoutError(f"Incomplete response for {command}: {raw!r}")
        try:
            response = raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            self.mark_drain()
            raise CommandError(f"Non-ASCII response for {command}: {raw!r}") from exc

        if contains_control_chars(response):
            self.mark_drain()
            raise CommandError(f"Response for {command} contains control characters: {raw!r}")

        fields = response.split(",")

        # ERR response
        if fields[0] == "ERR":
            raise CommandError(f"Scanner returned ERR for command {command}")

        # Strip command prefix — first field should echo the command
        if fields[0] == command:
            fields = fields[1:]
        elif len(fields[0]) == 3 and fields[0].isalpha() and fields[0].isupper():
            # Looks like a plausible command echo, but not the one we sent — possible desync.
            self.mark_drain()
            raise CommandError(f"Response for {command} echoes {fields[0]!r} — possible desync")
        else:
            # All valid BC125AT responses echo the command; a non-echoing printable
            # frame is a desync (e.g. a stale numeric frame), never real data.
            self.mark_drain()
            raise CommandError(
                f"Response for {command} does not echo command: {response!r} — possible desync"
            )

        # Check for NG (not available in current mode)
        if fields == ["NG"]:
            raise CommandNotAvailableError(f"Command {command} not available in current mode")

        # OK response (setter acknowledgment)
        if fields == ["OK"]:
            return []

        return fields
