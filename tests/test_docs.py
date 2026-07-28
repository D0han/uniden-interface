"""Verify that README.md documents every CLI command and public API name."""

import re
from pathlib import Path

import click

import uniden_scanner
from uniden_scanner.cli import main


def test_all_commands_documented_in_readme() -> None:
    readme = Path(__file__).resolve().parent.parent / "README.md"
    content = readme.read_text()

    missing: list[str] = []

    for name, cmd in main.commands.items():
        # Match `command-name` or `command-name ...` (with args/options after)
        if not re.search(rf"`{re.escape(name)}[\s`]", content):
            missing.append(name)

        if isinstance(cmd, click.Group):
            for sub_name in cmd.commands:
                if not re.search(rf"`{re.escape(name)} {re.escape(sub_name)}[\s`]", content):
                    missing.append(f"{name} {sub_name}")

    assert not missing, f"Commands missing from README.md: {missing}"


def test_all_public_api_names_documented_in_readme() -> None:
    """Every name exported in uniden_scanner.__all__ must appear somewhere in README.md.

    This is a name-presence check, not a signature check — it catches wholesale omissions
    (a class or exception nobody ever mentions) rather than stale parameter lists. Keeps
    the drift that accumulates between "add to __all__" and "document it" from going
    unnoticed for a whole release cycle.
    """
    readme = Path(__file__).resolve().parent.parent / "README.md"
    content = readme.read_text()

    missing = [
        name for name in uniden_scanner.__all__ if not re.search(rf"\b{re.escape(name)}\b", content)
    ]

    assert not missing, f"Public API names missing from README.md: {missing}"
