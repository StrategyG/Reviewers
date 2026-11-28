"""Scenario 2 (spec section 16): upload a supported source and preserve
authority / metadata / checksum. Also covers upload validation.
"""

import hashlib

from tests.conftest import make_project, make_user

CONTENT = b"Chapter one. The city wakes at dawn.\nSecond line of the source.\n"


def _upload(client, pid, headers, content=CONTENT, filename="notes.txt", authority="PRIMARY"):
    return client.post(
        f"/api/v1/projects/{pid}/sources/upload",
        files={"file": (filename, content, "text/plain")},
        data={"authority": authority},
        headers=headers,
    )


def test_upload_text_source_preserves_metadata_and_checksum(client):
    _, headers = make_user(client)
    project = make_project(client, headers)

    resp = _upload(client, project["id"], headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["authority"] == "PRIMARY"
    assert body["filename"] == "notes.txt"
    assert body["size_bytes"] == len(CONTENT)
    assert body["sha256"] == hashlib.sha256(CONTENT).hexdigest()
    assert body["mime_type"] == "text/plain"
    assert body["extraction_status"] == "EXTRACTED"
    assert body["locator"].endswith(body["id"])  # stored under server-generated id

    # Chunks exist with exact locators covering the whole text.
    chunks = client.get(
        f"/api/v1/projects/{project['id']}/sources/{body['id']}/chunks", headers=headers
    )
    assert chunks.status_code == 200
    joined = "".join(c["text"] for c in chunks.json())
    assert joined == CONTENT.decode("utf-8")
    assert chunks.json()[0]["char_start"] == 0
    assert chunks.json()[-1]["char_end"] == len(CONTENT)

    # The stored file on disk matches the checksum.
    import os

    stored = os.path.join("/tmp/gde_test_storage", body["locator"])
    with open(stored, "rb") as fh:
        assert hashlib.sha256(fh.read()).hexdigest() == body["sha256"]


def test_upload_requires_valid_authority(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    resp = client.post(
        f"/api/v1/projects/{project['id']}/sources/upload",
        files={"file": ("notes.txt", CONTENT, "text/plain")},
        data={"authority": "TRUSTED"},  # not a spec authority class
        headers=headers,
    )
    assert resp.status_code == 422


def test_upload_rejects_dangerous_file_types(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    for name in ("evil.exe", "run.sh", "script.py"):
        resp = _upload(client, project["id"], headers, filename=name, content=b"#!/bin/sh\n")
        assert resp.status_code == 422, name


def test_upload_binary_format_is_stored_but_not_extracted(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    resp = _upload(
        client, project["id"], headers,
        content=b"%PDF-1.4 fake pdf bytes", filename="doc.pdf", authority="REFERENCE",
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["extraction_status"] == "UNSUPPORTED"
    chunks = client.get(
        f"/api/v1/projects/{project['id']}/sources/{body['id']}/chunks", headers=headers
    )
    assert chunks.json() == []


def test_reference_source_and_source_update_delete(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    pid = project["id"]

    ref = client.post(
        f"/api/v1/projects/{pid}/sources",
        json={"title": "External style guide", "authority": "EXAMPLE_ONLY",
              "reference_url": "https://example.com/guide"},
        headers=headers,
    )
    assert ref.status_code == 201, ref.text
    assert ref.json()["sha256"] is None
    assert ref.json()["locator"] == "https://example.com/guide"

    # Authority can be reclassified; the change is recorded.
    updated = client.patch(
        f"/api/v1/projects/{pid}/sources/{ref.json()['id']}",
        json={"authority": "CONSTRAINT"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["authority"] == "CONSTRAINT"

    deleted = client.delete(f"/api/v1/projects/{pid}/sources/{ref.json()['id']}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/projects/{pid}/sources/{ref.json()['id']}", headers=headers).status_code == 404
