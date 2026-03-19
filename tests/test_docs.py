"""Verify that README.md documents every CLI command."""

import re
from pathlib import Path

import click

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
