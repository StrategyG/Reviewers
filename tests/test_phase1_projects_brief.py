"""Scenario 1 (spec section 16): create a project and save an
incomplete brief as DRAFT. Also verifies brief revisions are immutable
and versioned.
"""

from tests.conftest import make_project, make_user


def test_create_project_starts_in_setup_and_creator_is_owner(client):
    user, headers = make_user(client)
    project = make_project(client, headers)
    assert project["state"] == "SETUP"
    assert project["created_by_id"] == user["id"]

    members = client.get(f"/api/v1/projects/{project['id']}/members", headers=headers)
    assert members.status_code == 200
    assert len(members.json()) == 1
    assert members.json()[0]["role"] == "OWNER"
    assert members.json()[0]["user_id"] == user["id"]


def test_incomplete_brief_saved_as_draft(client):
    _, headers = make_user(client)
    project = make_project(client, headers)

    # No brief exists yet.
    assert client.get(f"/api/v1/projects/{project['id']}/brief", headers=headers).status_code == 404

    # Save a partial brief: only free text, everything else empty.
    resp = client.post(
        f"/api/v1/projects/{project['id']}/brief",
        json={"free_text": "A short guide about bicycles."},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "DRAFT"
    assert body["current_revision"]["version"] == 1
    assert body["current_revision"]["snapshot"]["free_text"] == "A short guide about bicycles."
    assert body["current_revision"]["snapshot"]["purpose"] is None
    assert body["current_revision"]["snapshot"]["constraints"] == []


def test_brief_revisions_are_immutable_and_versioned(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    url = f"/api/v1/projects/{project['id']}/brief"

    client.post(url, json={"free_text": "version one"}, headers=headers)
    resp2 = client.post(
        url,
        json={"free_text": "version two", "purpose": "Teach beginners."},
        headers=headers,
    )
    assert resp2.json()["current_revision"]["version"] == 2

    # The first revision is preserved verbatim.
    rev1 = client.get(f"{url}/revisions/1", headers=headers)
    assert rev1.status_code == 200
    assert rev1.json()["snapshot"]["free_text"] == "version one"
    assert rev1.json()["snapshot"]["purpose"] is None

    revisions = client.get(f"{url}/revisions", headers=headers)
    assert [r["version"] for r in revisions.json()] == [1, 2]

    # Latest read returns version 2.
    latest = client.get(url, headers=headers)
    assert latest.json()["current_revision"]["snapshot"]["free_text"] == "version two"
    assert latest.json()["current_revision"]["snapshot"]["purpose"] == "Teach beginners."


def test_project_archive_and_restore(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    pid = project["id"]

    archived = client.post(f"/api/v1/projects/{pid}/archive", headers=headers)
    assert archived.status_code == 200
    assert archived.json()["state"] == "ARCHIVED"

    restored = client.post(f"/api/v1/projects/{pid}/restore", headers=headers)
    assert restored.status_code == 200
    assert restored.json()["state"] == "SETUP"

    # Invalid state transition via PATCH is rejected.
    bad = client.patch(f"/api/v1/projects/{pid}", json={"state": "GENERATING"}, headers=headers)
    assert bad.status_code == 422
