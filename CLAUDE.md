# CLAUDE.md

Guidance for working in this repository.

## What this is

A Python library + CLI (`uniden-scanner`) for controlling Uniden BC125AT/UBC125XLT/UBC126AT
scanners over serial. Src-layout package at `src/uniden_scanner/`; see the "Project structure"
table in [README.md](README.md#project-structure) for the module map. Not published to PyPI —
install from a checkout (`pip install -e ".[dev]"`).

## Before committing

Always run `make check` before committing — it runs lint, strict mypy, the non-hardware test
suite, and the README/API doc-sync check, in that order:

```bash
make check
```

If it's red, use `make format` first (auto-fixes ruff formatting/lint), then re-run `make check`.
Individual targets (`make lint`, `make typecheck`, `make test`, `make check-docs`) are useful
while iterating on one category of failure.

## Coverage and testing bar

- Coverage sits at ~99% (currently 2014 statements, 1 intentional miss — a documented-unreachable
  generation guard in `monitor.py`). Don't let a change drop this without a specific reason.
- `make test` deselects hardware tests (`-m "not hardware"`). Hardware tests
  (`tests/test_hardware.py`) need a real scanner: set `SCANNER_URL` (e.g. `/dev/ttyACM0` or
  `socket://host:port`) and run `make test-hw`. Without `SCANNER_URL`, the fixture falls back to
  a `socat`-bridged virtual port that is specific to this project's own lab setup — don't rely on
  that fallback working on a fresh machine.
- `tests/test_docs.py` enforces two invariants: every CLI command is named in README.md, and
  every name in `uniden_scanner.__all__` appears in README.md. Adding a public export or CLI
  command without a matching README mention will fail `make check-docs`.

## Type checking

`mypy --strict` on `src/uniden_scanner/` is a hard gate, not a suggestion — the codebase is fully
strict-typed. New code should type-check cleanly under strict mode, not just pass with `# type:
ignore`.

## Commit conventions

Conventional commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `style:`), often
with a short parenthetical scope (`fix(chirp): ...`, `fix(monitor): ...`). See
[CHANGELOG.md](CHANGELOG.md) or `git log` for the established style. Version bumps get their own
`chore: bump version to X.Y.Z` commit in `pyproject.toml`.

## Things that look wrong but are deliberate

A few mappings in `src/uniden_scanner/models.py` are flagged inline as **hardware-unverified,
isolated/revertible** — `BacklightMode` AO/AF wire values, `KeypadSettings`' KBP field order and
beep-level encoding, the SCG/SSG/CSG group bitmask polarity, and `SearchSettings`' SCO
tone-search field. These were corrected against reference implementations or spec documents but
not yet confirmed against a physical scanner. If you have hardware access and can confirm or
refute one, that's a welcome, narrowly-scoped fix — see the `CAVEAT` comments at each site for
exactly what to check and revert if wrong.

The `WIN` command (see README.md's "Undocumented commands" table) is confirmed to lock up the
scanner's serial port until power-cycled. Never call it, including from tests against a real
device.

## Security-relevant validation

Several validations exist specifically to defend against a hostile `socket://`/`rfc2217://` peer
or malicious import file, not just malformed local input: control-character/non-ASCII rejection
in device responses and channel names, CR/LF/comma framing-character rejection in protocol
commands and params, `MAX_FRAME_BYTES`-bounded reads, CSV-injection escaping on export, and
size caps on import files/text (`validators.py`'s `MAX_IMPORT_TEXT_LEN`,
`cli.py`'s `MAX_IMPORT_FILE_BYTES`). Don't loosen these without re-reading why they're there —
`git log` on the affected file has the original threat model in the commit message.
