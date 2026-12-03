# ADR-0069: Hooks run the launcher's command, not the launcher

- **Status**: accepted
- **Date**: 2026-12-01

## Context

The hook entries were `./workflow.cmd verify.staged`, `./workflow.cmd verify` and
`./workflow.cmd secure.validate-overrides`, the commands a person types, and one wrapped in
`sh -c` to reshape pre-commit's file argument for the commit-message check. The first
project worked on from Windows could not commit: pre-commit failed every hook with
`Executable /bin/sh not found`, and the project wrapped all four entries in `sh -c` to get
past it, a change that conflicts with every template update touching those lines.

pre-commit does not hand an entry to a shell. Its `normalize_cmd` resolves the entry's first
word, reads that file's shebang and puts the interpreter in front, which is how a hook script
runs on Windows at all, where the kernel reads no shebangs. `workflow.cmd` opens with
`#!/bin/sh`, so on every platform the hook runs `/bin/sh ./workflow.cmd verify`. That
interpreter exists on macOS, Linux and WSL. On Windows the file is looked for at `\bin\sh`
on the current drive and is not there. Which shell the developer typed `git commit` in makes
no difference: Git for Windows runs the hook through its own `sh`, pre-commit is a native
Python, and the lookup is pre-commit's.

`sh -c './workflow.cmd verify'` resolves `sh` by PATH instead, which finds Git's `sh.exe` in
a hook `git commit` started, since Git's launcher puts its `usr/bin` on the PATH of
everything it runs. It finds nothing in a PowerShell session with Git installed the default
way, where `develop.pre-commit` runs `pre-commit run` directly, so the dry run of a commit
fails on the machine the commit itself works on.

Dropping the shebang is not an option either: a POSIX shell falls back to `sh` for a file the
kernel refuses, but Python's `subprocess`, which pre-commit uses, does not, and fish refuses
outright.

## Decision

Each hook entry is the command the launcher's sh line runs, `uv run python
_CI/lib/vendor/bin/invoke --search-root _CI`, followed by the task. `uv` is resolved by
PATH, as `uv.exe` through `PATHEXT` on Windows, and is there wherever the launcher works at
all, so the four entries run the same on macOS, Linux, WSL, PowerShell and git-bash, and
nothing is wrapped. The commit-message hook passes its file as pre-commit appends it,
after `--commit-msg-file`, which invoke reads as that option's value; the `sh -c` that once
reshaped the argument into `--commit-msg-file="$1"` goes with the others.

The hook and the pipeline still run the same task with the same flags, which is to say
none. The pipeline runs it through the launcher and the hook one layer down.

## Consequences

- Hooks work on Windows, from PowerShell as from git-bash, with no change to the generated
  project. The project that carried the `sh -c` wrapper resolves its next update's conflict
  by taking the template's lines.
- The launcher's command appears in four hook entries as well as in the launcher. An
  invariant reads the launcher's sh line and asserts every entry starts with it, names a task
  and contains neither `workflow.cmd` nor a leading `sh`, so a change to the launcher fails
  the gate until the hooks follow.
- The entries are no longer the command a person types. The design principles and the
  architecture page say why, and the hooks' names still say what they run.

## References

- [ADR-0003](0003-vendored-invoke-behind-one-launcher.md), the launcher and its sh line.
- [ADR-0070](0070-the-launcher-is-upstreams-and-has-no-shebang.md), which dropped the shebang
  this record kept.
- [ADR-0022](0022-one-commit-stage-hook-and-no-filter-on-pre-push.md), which gave the
  staged hook its filename-free entry.
- [ADR-0068](0068-every-command-a-task-runs-writes-utf-8.md), the other Windows finding from
  the same project.
- [pre-commit #1588](https://github.com/pre-commit/pre-commit/issues/1588), the same
  `/bin/sh` lookup failing for a legacy hook script on Windows, where the maintainer's answer
  is that `/bin/sh` is not portable.
