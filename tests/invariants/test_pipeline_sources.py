"""Invariants over which GitLab pipelines run, and that each holds the jobs its jobs need."""

import re

import pytest
import yaml

# The predefined variables each kind of GitLab pipeline arrives with, as far as the pipeline
# file's rules read them. A merge request pipeline has no `CI_COMMIT_BRANCH`; a tag pipeline
# has `CI_COMMIT_TAG` in its place; `CI_OPEN_MERGE_REQUESTS` names the requests whose source
# the branch is.
PIPELINE_SOURCES = {
    'a merge request': {'CI_PIPELINE_SOURCE': 'merge_request_event', 'CI_OPEN_MERGE_REQUESTS': 'group/project!1'},
    'a push to a branch': {'CI_PIPELINE_SOURCE': 'push', 'CI_COMMIT_BRANCH': 'feature'},
    'a push to a branch with an open merge request': {
        'CI_PIPELINE_SOURCE': 'push',
        'CI_COMMIT_BRANCH': 'feature',
        'CI_OPEN_MERGE_REQUESTS': 'group/project!1',
    },
    'a push to the default branch': {'CI_PIPELINE_SOURCE': 'push', 'CI_COMMIT_BRANCH': 'main'},
    'a schedule': {'CI_PIPELINE_SOURCE': 'schedule', 'CI_COMMIT_BRANCH': 'main'},
    'a tag': {'CI_PIPELINE_SOURCE': 'push', 'CI_COMMIT_TAG': 'v1.0.0'},
}
ALWAYS = {'CI_DEFAULT_BRANCH': 'main'}
CLAUSE = re.compile(r'^\$(\w+)(?: == (?:"([^"]*)"|\$(\w+)))?$')
GATE = {'plan-deps-image', 'build-deps-image', 'preflight', 'secure'}
EXPECTED = {
    'a merge request': GATE,
    'a push to a branch': GATE,
    'a push to a branch with an open merge request': set(),
    'a push to the default branch': GATE | {'publish'},
    'a schedule': GATE,
    'a tag': set(),
}


def clause_holds(clause: str, variables: dict[str, str]) -> bool:
    """Evaluate one `$VAR`, `$VAR == "text"` or `$VAR == $OTHER` clause the way GitLab does."""
    match = CLAUSE.match(clause.strip())
    assert match, f'a rule form these invariants cannot read: {clause!r}'
    name, literal, other = match.groups()
    value = variables.get(name, '')
    if literal is not None:
        return value == literal
    if other is not None:
        return value == variables.get(other, '')
    return value != ''


def rules_admit(rules: list[dict], variables: dict[str, str]) -> bool:
    """Whether the first matching rule lets the job or pipeline run; a bare `changes:` is taken to match."""
    for rule in rules:
        condition = rule.get('if')
        if condition is None or all(clause_holds(clause, variables) for clause in condition.split('&&')):
            return rule.get('when', 'on_success') != 'never'
    return False


def job_admitted(config: dict, job: dict, variables: dict[str, str]) -> bool:
    """Whether GitLab puts one job in the pipeline `variables` describes.

    A job with no `rules:` is in every pipeline the `workflow:` admits; without a `workflow:`
    block GitLab keeps it out of merge request pipelines, which is the default these
    invariants exist to guard against.
    """
    if 'rules' in job:
        return rules_admit(job['rules'], variables)
    return 'workflow' in config or variables['CI_PIPELINE_SOURCE'] != 'merge_request_event'


def gitlab_jobs_in(config: dict, source: dict[str, str]) -> set[str]:
    """The jobs GitLab would put in a pipeline that arrives with `source`'s variables."""
    variables = ALWAYS | source
    if 'workflow' in config and not rules_admit(config['workflow']['rules'], variables):
        return set()
    jobs = {name: job for name, job in config.items() if isinstance(job, dict) and 'script' in job}
    return {name for name, job in jobs.items() if job_admitted(config, job, variables)}


def test_every_gitlab_pipeline_has_the_jobs_its_jobs_need(generated_project):
    """Whatever starts a GitLab pipeline, no job in it needs a job that is not in it (ADR-0067).

    A merge request pipeline runs the gate on the request's commits and audits when the
    request changes the dependency surface; a branch with an open request gets no second
    pipeline; a push to the default branch adds `publish`; a schedule audits; a tag runs
    nothing, the release tag being created by `publish` after the push it came from ran. The
    first merge request against a project found the hole this guards: `secure` has `rules:`
    and was in the merge request pipeline, the jobs with none were not, and GitLab refused
    the pipeline because `secure` needs `build-deps-image`.
    """
    project, cell = generated_project
    if cell['git_hosting_service'] != 'gitlab':
        pytest.skip('GitLab-only pipeline')
    config = yaml.safe_load((project / '.gitlab-ci.yml').read_text(encoding='utf-8'))
    for name, source in PIPELINE_SOURCES.items():
        jobs = gitlab_jobs_in(config, source)
        assert jobs == EXPECTED[name], f'{name} runs {sorted(jobs)}'
        for job in jobs:
            needed = {need['job'] for need in config[job].get('needs', [])}
            assert needed <= jobs, f'in {name}, {job} needs {sorted(needed - jobs)}, which the pipeline does not have'
