"""Uniden BC125AT/UBC125XLT/UBC126AT scanner Python library."""

import logging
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
    ScannerSnapshot,
    ScannerStatus,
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

# Library logging best practice: emit nothing unless the application configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__version__ = version("uniden-scanner")

__all__ = [
    "BacklightMode",
    "Channel",
    "ChannelGroup",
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
    "ScannerMonitor",
    "ScannerSnapshot",
    "ScannerStatus",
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
