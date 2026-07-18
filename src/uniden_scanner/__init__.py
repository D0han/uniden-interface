"""Uniden BC125AT/UBC125XLT/UBC126AT scanner Python library."""

from importlib.metadata import version

from uniden_scanner.exceptions import (
    CommandError,
    CommandNotAvailableError,
    ConnectionLostError,
    ProgramModeError,
    TransportError,
    TransportTimeoutError,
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
    ScannerSnapshot,
    ScannerStatus,
    SearchDirection,
    SearchSettings,
    ServiceSearchGroup,
    build_frequency_index,
    channel_from_dict,
    channel_to_dict,
    find_channels_by_frequency,
    find_channels_in_range,
)
from uniden_scanner.monitor import MonitorConfig, ScannerMonitor, TransmissionEvent
from uniden_scanner.scanner import Scanner
from uniden_scanner.transport import MockTransport, SerialTransport, Transport

__version__ = version("uniden-scanner")

__all__ = [
    "BacklightMode",
    "Channel",
    "CloseCallMode",
    "CloseCallSettings",
    "CommandError",
    "CommandNotAvailableError",
    "ConnectionLostError",
    "CustomSearchGroup",
    "CustomSearchRange",
    "Delay",
    "Frequency",
    "KeypadSettings",
    "MockTransport",
    "Modulation",
    "MonitorConfig",
    "PriorityMode",
    "ProgramModeError",
    "Scanner",
    "ScannerGroup",
    "ScannerMonitor",
    "ScannerSnapshot",
    "ScannerStatus",
    "SearchDirection",
    "SearchSettings",
    "SerialTransport",
    "ServiceSearchGroup",
    "TransmissionEvent",
    "Transport",
    "TransportError",
    "TransportTimeoutError",
    "UnidenError",
    "ValidationError",
    "__version__",
    "build_frequency_index",
    "channel_from_dict",
    "channel_to_dict",
    "find_channels_by_frequency",
    "find_channels_in_range",
]
