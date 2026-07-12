"""Exception hierarchy for the Uniden scanner library."""


class UnidenError(Exception):
    """Base exception for all Uniden scanner errors."""


class CommandError(UnidenError):
    """Scanner returned ERR response."""


class CommandNotAvailableError(UnidenError):
    """Scanner returned NG — command not available in current mode."""


class ProgramModeError(UnidenError):
    """Error related to entering or exiting program mode."""


class ValidationError(UnidenError):
    """Input validation failed before sending command to scanner."""


class TransportError(UnidenError):
    """Error in the communication transport layer."""


class ConnectionLostError(TransportError):
    """Connection to the scanner was lost (e.g. USB disconnect)."""


class TransportTimeoutError(TransportError):
    """Read timed out — device said nothing (not necessarily disconnected)."""
