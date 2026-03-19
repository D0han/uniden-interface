"""Uniden BC125AT/UBC125XLT/UBC126AT scanner Python library."""

from importlib.metadata import version

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    ProgramModeError,
    TransportError,
    UnidenError,
    ValidationError,
)
from uniden_scanner.models import (
    BacklightMode,
    Channel,
    CloseCallMode,
    CloseCallSettings,
    CustomSearchGroup,
    CustomSearchRange,
    Delay,
    Frequency,
    KeypadSettings,
    Modulation,
    PriorityMode,
    ScannerGroup,
    SearchDirection,
    SearchSettings,
    ServiceSearchGroup,
)
from uniden_scanner.scanner import Scanner
from uniden_scanner.transport import MockTransport, SerialTransport

__version__ = version("uniden-scanner")

__all__ = [
    "BacklightMode",
    "Channel",
    "CloseCallMode",
    "CloseCallSettings",
    "CommandError",
    "CommandNotAvailableError",
    "CustomSearchGroup",
    "CustomSearchRange",
    "Delay",
    "Frequency",
    "KeypadSettings",
    "MockTransport",
    "Modulation",
    "PriorityMode",
    "ProgramModeError",
    "Scanner",
    "ScannerGroup",
    "SearchDirection",
    "SearchSettings",
    "SerialTransport",
    "ServiceSearchGroup",
    "TransportError",
    "UnidenError",
    "ValidationError",
    "__version__",
]
