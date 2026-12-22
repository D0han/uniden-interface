"""Package-level logging behaviour (NullHandler on the ``uniden_scanner`` logger).

Subprocesses are used so logging state left behind by other tests (handlers, caplog)
cannot mask the result.
"""

import logging
import subprocess
import sys

_PROBE = (
    "import logging, uniden_scanner; "
    "{setup}logging.getLogger('uniden_scanner.chirp').warning('probe-r14')"
)


def _stderr(setup: str = "") -> str:
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE.format(setup=setup)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return proc.stderr


def test_library_is_silent_without_logging_config() -> None:
    assert "probe-r14" not in _stderr()


def test_library_warnings_reach_configured_root_handler() -> None:
    assert "probe-r14" in _stderr("logging.basicConfig(); ")


def test_package_logger_has_null_handler() -> None:
    import uniden_scanner  # noqa: F401

    assert any(
        isinstance(h, logging.NullHandler) for h in logging.getLogger("uniden_scanner").handlers
    )
