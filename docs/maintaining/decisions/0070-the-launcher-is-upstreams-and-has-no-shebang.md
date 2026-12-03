# ADR-0070: The launcher is upstream's, and has no shebang

- **Status**: accepted
- **Date**: 2026-12-03

## Context

vendored_invoke started shipping its own `workflow.cmd` in v3.0.0, next to the tree
`maintain.sync-vendor` copies. The sync took only `_CI/lib/`, so this repository kept two
hand-maintained launchers that had drifted from upstream and from each other. Neither listed the
tasks when run with no arguments, as upstream's does. The template's did not clear
`VIRTUAL_ENV`, so a virtualenv activated for another project made uv warn on every task, and
on Windows nothing it set was scoped by `setlocal`.

The template's launcher also opened with `#!/bin/sh`, which ADR-0069 kept because pre-commit
and Python's `subprocess` exec a file directly and refuse one without a shebang, as fish does.
Since ADR-0069 the hooks no longer run the launcher. Every remaining caller goes through a
shell, which falls back to `sh` for a file the kernel refuses: the GitHub and GitLab pipeline
steps, the template matrix (`subprocess.run(..., shell=True)`), and a person at a bash or zsh
prompt. On Windows, cmd reads the shebang line as a command it cannot find.

## Decision

`maintain.sync-vendor` copies upstream's `workflow.cmd` verbatim into this repository's root
and the template's, as it copies the vendored tree. Neither copy is edited here, and neither has
a shebang. fish compatibility is not a goal. The hooks keep running the launcher's command, not
the launcher (ADR-0069).

## Consequences

- `./workflow.cmd` with no arguments lists the tasks, both sides clear `VIRTUAL_ENV`, and the
  launcher changes only when the pin moves.
- An invariant holds the two copies byte-identical, and the hook invariant reads the command
  after the sh line's `exec`, so the statements upstream runs before it are the launcher's own.
- A tool that execs `./workflow.cmd` without a shell gets `Exec format error`, and so does fish.
  Run it through `sh`.
- The sync now depends on upstream keeping `workflow.cmd` at its repository root.

## References

- [ADR-0003](0003-vendored-invoke-behind-one-launcher.md), the launcher and the vendored tree.
- [ADR-0069](0069-hooks-run-the-launchers-command-not-the-launcher.md), which moved the hooks
  off the launcher and is why the shebang no longer has a caller.
- [The CI tasks architecture](../explanation/the-ci-tasks-architecture.md).
