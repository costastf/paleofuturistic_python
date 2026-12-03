"""Maintenance tasks for the template repository itself."""

import importlib.util
import re
import shutil
import tarfile
import tempfile
import tomllib
import types
import urllib.request
from collections.abc import Callable
from pathlib import Path

import yaml
from invoke import Context, task

from _CI import PROJECT_ROOT_DIRECTORY, emojize_message

from .configuration import PUBLISHED_DECISIONS_URL, SHIPPED_RATIONALE_PAGES, TEMPLATE_PYPROJECT

REPO_PYPROJECT = PROJECT_ROOT_DIRECTORY / 'pyproject.toml'
COPIER_YML = PROJECT_ROOT_DIRECTORY / 'copier.yml'

# The resolver ships inside the template so generated projects get it too; this repo loads the
# same file rather than keeping a second copy that could drift from it.
UV_RELEASE_MODULE = PROJECT_ROOT_DIRECTORY / 'template' / '_CI' / 'uv_release.py'


def load_uv_release() -> types.ModuleType:
    """Import `template/_CI/uv_release.py` by path.

    It is stdlib-only by design, so importing it outside a generated project is safe.
    """
    spec = importlib.util.spec_from_file_location('uv_release', UV_RELEASE_MODULE)
    if spec is None or spec.loader is None:
        missing = f'no loadable module at {UV_RELEASE_MODULE}'
        raise ImportError(missing)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def supported_python_versions() -> list[str]:
    """Return the Python versions the template offers, from copier.yml's choices.

    Read rather than hardcoded so adding a Python version to `copier.yml` automatically
    extends the set of image digests this bumps.
    """
    data = yaml.safe_load(COPIER_YML.read_text(encoding='utf-8'))
    return list(data['min_python_version']['choices'])


def rewrite_template(text: str, version: str, digests: dict[str, str]) -> str:
    """Return the template's Jinja source with every uv pin and every image digest moved.

    The template's shape differs from a generated project's: its `base-image` line interpolates
    `{{ min_python_version }}` and looks up a Jinja map holding one digest per supported Python,
    so all of them move at once rather than the single digest a real project carries.

    Raises:
        RuntimeError: If any substitution matches nothing, rather than writing a half-bumped file.

    """
    substitutions = [
        ('test-group pin', r'"uv==[^"]+"', f'"uv=={version}"'),
        ('uv_build bound', r'(requires = \["uv_build>=[^,]+,<=)[^"]+(")', rf'\g<1>{version}\g<2>'),
        ('required-version', r'^required-version = "==[^"]+"$', f'required-version = "=={version}"'),
        (
            'base-image tag',
            r'^(base-image = "[^:]+:)[^"]*?(-python\{\{ min_python_version \}\}-trixie-slim)',
            rf'\g<1>{version}\g<2>',
        ),
    ]
    for python_version, digest in digests.items():
        substitutions.append(
            (
                f'digest for Python {python_version}',
                rf"^(\s*'{re.escape(python_version)}': ')sha256:[0-9a-f]+(',)$",
                rf'\g<1>{digest}\g<2>',
            )
        )

    updated = text
    for label, pattern, replacement in substitutions:
        updated, count = re.subn(pattern, replacement, updated, flags=re.MULTILINE)
        if not count:
            msg = f'no {label} found in {TEMPLATE_PYPROJECT.name}; refusing to write a half-bumped template'
            raise RuntimeError(msg)
    return updated


def rewrite_repo_pin(text: str, version: str) -> str:
    """Return this repo's own pyproject with its `required-version` moved.

    This is the version CI installs before generating anything, and the floor a generated
    project falls back to when PyPI is unreachable, so it tracks the template's pin.

    Raises:
        RuntimeError: If the pin is not found.

    """
    updated, count = re.subn(
        r'^required-version = "==[^"]+"$', f'required-version = "=={version}"', text, flags=re.MULTILINE
    )
    if not count:
        msg = f'no required-version found in {REPO_PYPROJECT.name}'
        raise RuntimeError(msg)
    return updated


@task(name='bump-uv')
def bump_uv(context: Context, version: str = '') -> None:  # noqa: ARG001
    """Move every uv pin in the template and this repo to the newest week-old release.

    Ten values change together: three version literals plus the base image tag in the template,
    one digest per supported Python version, and this repo's own pin. A tag carrying a digest
    resolves to the digest, so a bumped tag beside a stale digest would silently keep building
    the old image — which is why they are never written separately.

    Args:
        context: Invoke context.
        version: Pin this version instead of resolving one, skipping the cool-down.

    """
    uv_release = load_uv_release()
    template_text = TEMPLATE_PYPROJECT.read_text(encoding='utf-8')

    try:
        pinned = uv_release.current_pin(template_text)
        if version:
            target, age = version, 'requested explicitly'
        else:
            target, released = uv_release.latest_eligible()
            age = f'released {uv_release.describe_age(released)}'
        if uv_release.version_key(target) <= uv_release.version_key(pinned):
            print(emojize_message(f'uv {pinned} is already at or ahead of {target} ({age}); nothing to do.'))
            return
        if not uv_release.has_uv_build(target):
            print(
                emojize_message(
                    f'uv-build {target} does not exist; refusing a version that cannot build.', success=False
                )
            )
            raise SystemExit(1)
        digests = {python: uv_release.image_digest(target, python) for python in supported_python_versions()}
    except uv_release.UvReleaseError as exc:
        print(emojize_message(f'Could not bump uv: {exc}', success=False))
        raise SystemExit(1) from None

    try:
        updated_template = rewrite_template(template_text, target, digests)
        updated_repo = rewrite_repo_pin(REPO_PYPROJECT.read_text(encoding='utf-8'), target)
    except RuntimeError as exc:
        print(emojize_message(str(exc), success=False))
        raise SystemExit(1) from None

    # Both files are rendered before either is written, so a failure above leaves the tree clean.
    TEMPLATE_PYPROJECT.write_text(updated_template, encoding='utf-8')
    REPO_PYPROJECT.write_text(updated_repo, encoding='utf-8')

    print(emojize_message(f'uv {pinned} → {target} ({age})'))
    print(f'  {len(digests)} image digests refreshed: {", ".join(sorted(digests))}')
    if uv_release.crosses_minor(pinned, target):
        print(f'  NOTE: this crosses a minor version ({pinned} → {target}). uv is pre-1.0, so read its')
        print('        changelog before merging — minor releases are allowed to break behaviour.')
    print('  run `./workflow.cmd test.matrix` before committing: it is the only thing that')
    print('  proves generated projects still work on the new version.')


VENDOR_DESTINATIONS = (
    PROJECT_ROOT_DIRECTORY / '_CI' / 'lib',
    PROJECT_ROOT_DIRECTORY / 'template' / '_CI' / 'lib',
)
# Copied verbatim out of the upstream archive. `vendor.txt` records what was resolved and
# `patches/` holds the hand-maintained edits to the tree (the launcher's import path, invoke's
# version string), so a tree without them cannot be rebuilt or explained. The whole directory
# is copied, so a patch upstream adds arrives without a change here.
VENDOR_ARTEFACTS = ('vendor', 'vendor.txt', 'patches')
# Upstream's launcher, copied verbatim to this repository's root and the template's, so the
# command a person types behaves as upstream documents it (ADR-0070).
LAUNCHER_DESTINATIONS = (
    PROJECT_ROOT_DIRECTORY / 'workflow.cmd',
    PROJECT_ROOT_DIRECTORY / 'template' / 'workflow.cmd',
)


def vendored_invoke_pin() -> dict:
    """Return the `[tool.vendored-invoke]` table, or abort if it is missing or incomplete."""
    data = tomllib.loads(REPO_PYPROJECT.read_text(encoding='utf-8'))
    pin = data.get('tool', {}).get('vendored-invoke', {})
    missing = [key for key in ('repository', 'version', 'commit') if not pin.get(key)]
    if missing:
        print(emojize_message(f'[tool.vendored-invoke] is missing {", ".join(missing)}.', success=False))
        raise SystemExit(1)
    return pin


def extract_vendor_tree(archive: Path, destination: Path) -> int:
    """Replace `destination`'s vendored artefacts with the ones inside `archive`. Return file count."""
    with tarfile.open(archive) as tar:
        # GitHub archives nest everything under a single `<repo>-<sha>/` directory.
        root = tar.getnames()[0].split('/')[0]
        with tempfile.TemporaryDirectory() as unpacked:
            # `filter='data'` refuses absolute paths, `..` traversal and device nodes. It is the
            # default from 3.14, but this repo also runs on 3.12.
            tar.extractall(unpacked, filter='data')
            source = Path(unpacked) / root / '_CI' / 'lib'
            for artefact in VENDOR_ARTEFACTS:
                replace_artefact(source / artefact, destination / artefact)
            retarget_manifest(destination, upstream_name=project_name(Path(unpacked) / root / '_CI'))
    return sum(1 for path in (destination / 'vendor').rglob('*') if path.is_file())


def extract_launcher(archive: Path) -> None:
    """Put the `workflow.cmd` inside `archive` at every launcher destination, mode bits included."""
    with tarfile.open(archive) as tar:
        root = tar.getnames()[0].split('/')[0]
        with tempfile.TemporaryDirectory() as unpacked:
            tar.extract(f'{root}/workflow.cmd', unpacked, filter='data')
            for destination in LAUNCHER_DESTINATIONS:
                replace_artefact(Path(unpacked) / root / 'workflow.cmd', destination)


def replace_artefact(origin: Path, target: Path) -> None:
    """Put ``origin``, a file or a directory, at ``target``, removing whatever was there."""
    if target.is_dir():
        shutil.rmtree(target)
    elif target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    if origin.is_dir():
        # `copytree` keeps the mode bits, which matters: bin/invoke must stay executable or
        # every `./workflow.cmd` invocation exits 126.
        shutil.copytree(origin, target)
    else:
        shutil.copy2(origin, target)


def project_name(ci_directory: Path) -> str:
    """Return the `[project] name` of a `_CI/pyproject.toml`."""
    return tomllib.loads((ci_directory / 'pyproject.toml').read_text(encoding='utf-8'))['project']['name']


def retarget_manifest(destination: Path, upstream_name: str) -> None:
    """Rewrite vendor.txt's `# via <package>` attribution to name the local CI package.

    `uv pip compile` stamps the resolving project's name into every `# via` comment, so a
    manifest copied verbatim credits upstream's package — reintroducing a name this repository
    deliberately retired, and which an invariant still guards. Only the attribution is
    rewritten: re-resolving locally could pick different versions from the tree that was
    actually copied, and then the manifest would no longer describe it.
    """
    manifest = destination / 'vendor.txt'
    local_name = project_name(destination.parent)
    text = manifest.read_text(encoding='utf-8')
    if upstream_name != local_name:
        manifest.write_text(text.replace(upstream_name, local_name), encoding='utf-8')


# The directives a canonical explanation page may carry, all HTML comments so the parent site
# renders none of them (ADR-0046):
#   <!-- template-only --> … <!-- /template-only -->   lines dropped from the shipped copy
#   <!-- shipped-only … -->                             a comment whose body the shipped copy gets
#   <!-- shipped: … -->                                 replaces the block just above it
#   <!-- shipped-line: … -->                            replaces the one line just above it
TEMPLATE_ONLY_START = '<!-- template-only -->'
TEMPLATE_ONLY_END = '<!-- /template-only -->'
SHIPPED_ONLY_START = '<!-- shipped-only'
SHIPPED_REPLACE_START = '<!-- shipped:'
SHIPPED_LINE_START = '<!-- shipped-line:'
COMMENT_END = '-->'
DECISION_LINK = re.compile(r'\]\(\.\./decisions/([^)#]+)\.md(#[^)]*)?\)')
# Phrases that address the template's audience, and what the project developer reads instead.
SHIPPED_WORDING = (
    ("A generated project's", "This project's"),
    ("a generated project's", "this project's"),
    ('A generated project', 'This project'),
    ('a generated project', 'this project'),
    ('a project built from this template', 'this project'),
    ('the generated project', 'this project'),
    ('generated projects', 'projects generated from it'),
    ('<your_package>', '{{ project_slug }}'),
    ('<project_slug>', '{{ project_slug }}'),
    ('](../../maintaining/explanation/', ']('),
)


def shipped_marker(canonical_path: str) -> str:
    """Return the first line of every shipped copy, naming the page it is rendered from."""
    return (
        f'<!-- canonical: rendered from {canonical_path} in the paleofuturistic_python template '
        'repo by `./workflow.cmd maintain.sync-docs`. Edit there, not here. -->'
    )


def comment_body(lines: list[str], start: int, prefix: str) -> tuple[list[str], int]:
    """Return the body of the comment opening at ``lines[start]`` and the index after it.

    A one-line comment carries its body between ``prefix`` and ``-->``; a multi-line one opens
    with ``prefix`` alone, holds the body on the following lines, and closes with ``-->`` on
    its own line.
    """
    first = lines[start].strip()
    if first.endswith(COMMENT_END):
        return [first[len(prefix) : -len(COMMENT_END)].strip()], start + 1
    body = []
    index = start + 1
    while index < len(lines) and lines[index].strip() != COMMENT_END:
        body.append(lines[index])
        index += 1
    if index == len(lines):
        message = f'unterminated {prefix} directive at line {start + 1}'
        raise ValueError(message)
    return body, index + 1


def after_template_only(lines: list[str], start: int) -> int:
    """Return the index after the ``template-only`` block opening at ``lines[start]``."""
    try:
        return lines.index(TEMPLATE_ONLY_END, start) + 1
    except ValueError:
        message = f'unterminated {TEMPLATE_ONLY_START} at line {start + 1}'
        raise ValueError(message) from None


def add_body(out: list[str], body: list[str]) -> None:
    """``shipped-only``: the body goes in where the comment stood."""
    out.extend(body)


def replace_line(out: list[str], body: list[str]) -> None:
    """``shipped-line``: the body replaces the one line just above the comment."""
    out.pop()
    out.extend(body)


def replace_block(out: list[str], body: list[str]) -> None:
    """``shipped``: the body replaces the block just above the comment, back to a blank line."""
    while out and out[-1].strip():
        out.pop()
    out.extend(body)


# Each shipped directive's opening and what its body does to the lines rendered so far.
SHIPPED_DIRECTIVES: tuple[tuple[str, Callable[[list[str], list[str]], None]], ...] = (
    (SHIPPED_ONLY_START, add_body),
    (SHIPPED_LINE_START, replace_line),
    (SHIPPED_REPLACE_START, replace_block),
)


def apply_directives(lines: list[str], out: list[str]) -> None:
    """Append ``lines`` to ``out`` with every directive applied and the template-only blocks dropped."""
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == TEMPLATE_ONLY_START:
            index = after_template_only(lines, index)
            continue
        directive = next(((prefix, apply) for prefix, apply in SHIPPED_DIRECTIVES if stripped.startswith(prefix)), None)
        if directive is None:
            out.append(lines[index])
            index += 1
            continue
        prefix, apply = directive
        body, index = comment_body(lines, index, prefix)
        apply(out, body)


def reword_for_shipping(text: str) -> str:
    """Point decision links at the published site and address the project developer."""
    text = DECISION_LINK.sub(lambda m: f']({PUBLISHED_DECISIONS_URL}{m.group(1)}.html{m.group(2) or ""})', text)
    for before, after in SHIPPED_WORDING:
        text = text.replace(before, after)
    return re.sub(r'\n{3,}', '\n\n', text)


def render_shipped(canonical: str, canonical_path: str) -> str:
    """Render a shipped copy of ``canonical`` from its directives, with the audience rewording."""
    out: list[str] = [shipped_marker(canonical_path)]
    apply_directives(canonical.splitlines(), out)
    return reword_for_shipping('\n'.join(out) + '\n')


def stale_shipped_pages() -> dict[Path, str]:
    """``{shipped path: rendered text}`` for every shipped page that differs from its render."""
    stale = {}
    for canonical_path, shipped_path in SHIPPED_RATIONALE_PAGES.items():
        canonical = (PROJECT_ROOT_DIRECTORY / canonical_path).read_text(encoding='utf-8')
        rendered = render_shipped(canonical, canonical_path)
        shipped = PROJECT_ROOT_DIRECTORY / shipped_path
        if not shipped.exists() or shipped.read_text(encoding='utf-8') != rendered:
            stale[shipped] = rendered
    return stale


@task(name='sync-docs')
def sync_docs(context: Context, write: bool = False) -> None:  # noqa: ARG001
    """Render the shipped explanation pages from their canonical pages, or say which are stale.

    The six pages in ``SHIPPED_RATIONALE_PAGES`` ship into every generated project. Each is
    rendered from the canonical page's directives, so prose edited in the canonical page reaches
    the shipped copy on the next ``--write``, and an invariant fails until it does (ADR-0046).

    Args:
        context: Invoke context.
        write: Write the rendered copies. Without it, name the stale ones and exit 1.

    """
    stale = stale_shipped_pages()
    if not stale:
        print(emojize_message('Every shipped explanation page matches its canonical page.', success=True))
        return
    for shipped, rendered in stale.items():
        if write:
            shipped.write_text(rendered, encoding='utf-8')
            print(f'  wrote {shipped.relative_to(PROJECT_ROOT_DIRECTORY)}')
        else:
            print(f'  stale: {shipped.relative_to(PROJECT_ROOT_DIRECTORY)}')
    if not write:
        print(emojize_message('Run `./workflow.cmd maintain.sync-docs --write` and commit the result.', success=False))
        raise SystemExit(1)
    print(emojize_message(f'Rendered {len(stale)} shipped page(s).', success=True))


@task(name='sync-vendor')
def sync_vendor(context: Context) -> None:
    """Refresh both vendored invoke trees and both launchers from the pinned upstream commit.

    The tree is built by schubergphilis/vendored_invoke and copied in verbatim — editing it
    here would silently detach it from the source it is supposed to mirror. Both copies move
    together so a generated project never gets a different tree from this repository.

    Refuses to run on a dirty working tree: the whole point is being able to read the resulting
    diff and see that nothing but the vendored files changed.
    """
    pin = vendored_invoke_pin()
    status = context.run('git status --porcelain', hide=True, warn=True)
    if status.stdout.strip():
        print(emojize_message('Working tree is dirty; commit or stash first.', success=False))
        raise SystemExit(1)
    url = f'https://codeload.github.com/{pin["repository"]}/tar.gz/{pin["commit"]}'
    print(f'Fetching {pin["repository"]} {pin["version"]} ({pin["commit"][:12]})')
    with tempfile.TemporaryDirectory() as workspace:
        archive = Path(workspace) / 'vendored_invoke.tar.gz'
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                archive.write_bytes(response.read())
        except OSError as exc:
            print(emojize_message(f'Could not fetch {url}: {exc}', success=False))
            raise SystemExit(1) from exc
        for destination in VENDOR_DESTINATIONS:
            count = extract_vendor_tree(archive, destination)
            print(f'  {destination.relative_to(PROJECT_ROOT_DIRECTORY)}/vendor -> {count} files')
        extract_launcher(archive)
        for destination in LAUNCHER_DESTINATIONS:
            print(f'  {destination.relative_to(PROJECT_ROOT_DIRECTORY)}')
    print(emojize_message(f'Vendored invoke synced to {pin["version"]}.'))
