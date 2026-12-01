"""Invariants over the registry reader `container.audit` uses where no engine exists."""

import urllib.request

from .support import function_source, load_module

BLOB = 'https://registry.example.com/v2/widgets/widget/blobs/sha256:1234'
HEADERS = {'Authorization': 'Bearer minted', 'Accept': 'application/json'}


def registry_module(project):
    """The generated project's `_CI/tasks/registry.py`, pure stdlib, loaded on its own."""
    return load_module('generated_registry', project / '_CI' / 'tasks' / 'registry.py')


def redirected(registry, newurl):
    """The request the reader would follow a 307 from the blob URL to `newurl` with."""
    request = urllib.request.Request(BLOB, headers=HEADERS)
    return registry.CrossHostRedirect().redirect_request(request, None, 307, 'Temporary Redirect', {}, newurl)


def test_the_token_stays_behind_when_a_blob_redirects_to_another_host(generated_project):
    """A redirect to the object store goes without the bearer token; one within the registry keeps it.

    GitLab's registry answers a blob request with a redirect to a presigned URL on its object
    store, which refuses a request that also carries an `Authorization` header: the first
    project to audit its image on GitLab got a 403 on the config blob. The container engines
    drop the header on a cross-host redirect, and so does the reader. Python's own handler
    keeps every header, which is why the reader has its own.
    """
    project, _ = generated_project
    registry = registry_module(project)
    elsewhere = redirected(registry, 'https://storage.example.com/blob?X-Amz-Signature=abc')
    assert elsewhere is not None
    assert not elsewhere.has_header('Authorization'), 'the token followed the redirect to the object store'
    assert elsewhere.get_header('Accept') == 'application/json', 'the other headers did not follow'
    within = redirected(registry, 'https://registry.example.com/v2/widgets/widget/blobs/moved')
    assert within is not None
    assert within.get_header('Authorization') == 'Bearer minted', 'the token did not follow within the registry'


def test_every_read_goes_through_the_redirect_handler(generated_project):
    """`read` opens every URL with the opener that carries the handler, never bare `urlopen`."""
    project, _ = generated_project
    source = (project / '_CI' / 'tasks' / 'registry.py').read_text(encoding='utf-8')
    read = function_source(source, 'read')
    assert 'OPENER.open(' in read, read
    assert 'urlopen(' not in read, 'a bare urlopen keeps the token on a cross-host redirect'
    registry = registry_module(project)
    handlers = [type(handler) for handler in registry.OPENER.handlers]
    assert registry.CrossHostRedirect in handlers
    assert urllib.request.HTTPRedirectHandler not in handlers, "urllib's own redirect handler is still installed"
