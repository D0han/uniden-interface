"""Low-level command framing, send/receive, and error parsing."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    TransportTimeoutError,
    ValidationError,
)

if TYPE_CHECKING:
    from uniden_scanner.transport import Transport

_ILLEGAL_COMMAND_CHARS = re.compile(r"[\r\n]")
_ILLEGAL_PARAM_CHARS = re.compile(r"[\r\n,]")


class ProtocolHandler:
    """Handles framing and parsing of scanner protocol commands.

    Sends: COMMAND[,param1,param2,...]\r
    Reads until: \r
    Parses: ERR -> CommandError, CMD,...,NG -> CommandNotAvailableError,
            CMD,OK -> [], otherwise strips command prefix and returns fields.
    """

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def execute(self, command: str, params: list[str] | None = None) -> list[str]:
        """Send a command and parse the response.

        Returns the response fields (command prefix stripped).
        Raises CommandError for ERR, CommandNotAvailableError for NG.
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
        self._transport.write(wire.encode("ascii"))

        # Read response
        raw = self._transport.read_until(b"\r")
        if not raw.endswith(b"\r"):
            # Empty read (dead peer) and truncated/slow partial frames both land here.
            raise TransportTimeoutError(f"Incomplete response for {command}: {raw!r}")
        response = raw.decode("ascii").strip()

        fields = response.split(",")

        # ERR response
        if fields[0] == "ERR":
            raise CommandError(f"Scanner returned ERR for command {command}")

        # Strip command prefix — first field should echo the command
        if fields[0] == command:
            fields = fields[1:]
        else:
            # Some commands return just the data without echo
            pass

        # Check for NG (not available in current mode)
        if fields == ["NG"]:
            raise CommandNotAvailableError(f"Command {command} not available in current mode")

        # OK response (setter acknowledgment)
        if fields == ["OK"]:
            return []

        return fields
