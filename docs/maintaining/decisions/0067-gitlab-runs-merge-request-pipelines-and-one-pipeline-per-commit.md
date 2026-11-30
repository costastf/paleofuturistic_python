# ADR-0067: GitLab runs merge request pipelines, and one pipeline per commit

- **Status**: accepted
- **Date**: 2026-11-30

## Context

The first merge request against a generated GitLab project was refused before any job ran:

```
'secure' job needs 'build-deps-image' job, but 'build-deps-image' does not exist in the
pipeline. This might be because of the only, except, or rules keywords.
```

The pipeline file had no `workflow:` block, and GitLab's defaults then pull in two directions.
A job with no `rules:` keeps the legacy default of `except: merge_requests`, so
`plan-deps-image`, `build-deps-image` and `preflight` were left out of the merge request
pipeline. A job with `rules:` is evaluated against the merge request, and `secure` has a
`changes:` rule that matched because the request updated `uv.lock`. GitLab therefore built a
merge request pipeline holding `secure` alone, and refused it for needing a job it did not
have. Every merge request that touches the dependency surface, which a template update
always does, hit the same wall.

`preflight` already read `CI_MERGE_REQUEST_DIFF_BASE_SHA` to check the commits a request
adds (ADR-0053), so the pipeline meant to run for merge requests and never said so. The
GitHub workflows run on `push` and `pull_request` both; GitLab had the first half only.

## Decision

The pipeline file opens with a `workflow:` block that admits merge request pipelines,
schedules and branch pipelines, in that order, and refuses a branch pipeline for a branch
that is the source of an open merge request:

```yaml
workflow:
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_PIPELINE_SOURCE == "schedule"
    - if: $CI_COMMIT_BRANCH && $CI_OPEN_MERGE_REQUESTS
      when: never
    - if: $CI_COMMIT_BRANCH
```

With a `workflow:` block present, a job with no `rules:` is in every pipeline the block
admits, so the deps image and `preflight` now run for a merge request and `secure` finds the
job it needs. `changes:` in a merge request pipeline compares against the target branch,
which is the comparison the audit's rule wanted. The schedule rule comes before the refusal
so a scheduled audit on a branch with an open request is never suppressed.

Nothing in the block matches a tag. `publish` creates the release tag through the Releases
API after the push that carried the release has run (ADR-0049), and the only thing a tag
pipeline could do is build the deps image again. The jobs' own rules are unchanged, including
the one that keeps `publish` on pushes to the default branch.

## Consequences

- A branch with an open merge request gets one pipeline per push, the merge request's,
  instead of two that run the same gate.
- A push to a branch without a merge request still runs the gate, as before.
- Tag pipelines no longer run. A project that wants one must add a tag rule to the block and
  a job that does something with it.
- An invariant evaluates the file's rules for each way a pipeline can start, the merge
  request, the branch push with and without an open request, the default branch, the
  schedule and the tag, asserts which jobs each one holds, and that no job needs a job its
  pipeline does not have. It reads only the rule forms the file uses and fails on any other,
  so a new form has to be taught to it rather than slipping past.

## References

- [ADR-0053](0053-ci-hands-the-commit-check-the-range-it-cannot-infer.md), which gave
  `preflight` the merge request's diff base to check against.
- [ADR-0049](0049-publish-is-one-sequence.md), the release tag's origin.
- [GitLab: switch between branch pipelines and merge request pipelines](https://docs.gitlab.com/ci/yaml/workflow/#switch-between-branch-pipelines-and-merge-request-pipelines),
  the block's source.
