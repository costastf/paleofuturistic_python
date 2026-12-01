# ADR-0068: Every command a task runs writes UTF-8

- **Status**: accepted
- **Date**: 2026-12-01

## Context

The first generated project worked on from a Windows console failed its gate before any check
had a verdict. complexipy prints a status tick and pyscn draws its report in box characters;
neither is in cp1252, the codepage a Windows console hands a Python process as its stdout
encoding, and each tool ended with `UnicodeEncodeError`.

`shared.py` already reconfigures the task runner's own streams to UTF-8 at import, for a
different reason (line buffering in CI logs). That fixes one interpreter. Every tool a task
runs is a fresh Python, started by invoke through the shell, and it decides its own stdout
encoding at startup from the console it inherits. The project carried a local patch to
`execute` that added `PYTHONIOENCODING=utf-8` to the environment of the command it ran, which
worked for the commands that go through `execute` and for nothing else: the retried audit, the
quiet `hide=True` probes, and the engine login all call `context.run` directly.

## Decision

`shared.py` sets `PYTHONIOENCODING` to `utf-8` in the process environment when it loads, next
to the stream reconfiguration and for the same reason, and leaves a value that is already set
alone. Every child of the task runner inherits it, whichever helper started it.

## Consequences

- The tools write UTF-8 on every console, so a Windows developer gets the same output as the
  pipeline, with no patch to carry across template updates.
- A developer who wants another encoding sets the variable before running the launcher and
  keeps it. The reference table of environment variables says so.
- An invariant loads the generated module with the variable absent and asserts it is then
  `utf-8`, and loads it with the variable set and asserts the value is untouched.
- The setting is process-wide, as the stream reconfiguration already was: a task that
  deliberately wanted a child to write in the console codepage would have to unset it for that
  child. None does.

## References

- [ADR-0003](0003-vendored-invoke-behind-one-launcher.md), the launcher every task starts from.
- `_CI/tasks/shared.py`, the stream reconfiguration the setting sits beside.
