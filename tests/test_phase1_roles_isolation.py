"""Scenario 15 (spec section 16) + project isolation: roles restrict
access, and a user cannot access another user's unauthorized project.
"""

from tests.conftest import make_project, make_user, register_user


def test_non_member_gets_404_not_403(client):
    owner, owner_headers = make_user(client)
    project = make_project(client, owner_headers)
    _, stranger_headers = make_user(client)

    # Existence of the project is not leaked to non-members.
    assert client.get(f"/api/v1/projects/{project['id']}", headers=stranger_headers).status_code == 404
    assert client.get(f"/api/v1/projects/{project['id']}/audit", headers=stranger_headers).status_code == 404
    assert client.get(f"/api/v1/projects/{project['id']}/sources", headers=stranger_headers).status_code == 404
    assert client.post(
        f"/api/v1/projects/{project['id']}/brief", json={}, headers=stranger_headers
    ).status_code == 404

    # The stranger's project list does not contain the owner's project.
    mine = client.get("/api/v1/projects", headers=stranger_headers).json()
    assert all(p["id"] != project["id"] for p in mine)
    # ...while the owner's list does.
    owners = client.get("/api/v1/projects", headers=owner_headers).json()
    assert any(p["id"] == project["id"] for p in owners)


def test_viewer_is_read_only(client):
    owner, owner_headers = make_user(client)
    project = make_project(client, owner_headers)
    viewer, viewer_headers = make_user(client)
    pid = project["id"]

    add = client.post(
        f"/api/v1/projects/{pid}/members",
        json={"user_id": viewer["id"], "role": "VIEWER"},
        headers=owner_headers,
    )
    assert add.status_code == 201

    assert client.get(f"/api/v1/projects/{pid}", headers=viewer_headers).status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/sources", headers=viewer_headers).status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/audit", headers=viewer_headers).status_code == 200

    # Every write is forbidden for VIEWER.
    assert client.post(f"/api/v1/projects/{pid}/brief", json={}, headers=viewer_headers).status_code == 403
    assert client.post(
        f"/api/v1/projects/{pid}/sources/upload",
        files={"file": ("a.txt", b"hi", "text/plain")},
        data={"authority": "REFERENCE"},
        headers=viewer_headers,
    ).status_code == 403
    assert client.patch(f"/api/v1/projects/{pid}", json={"name": "x"}, headers=viewer_headers).status_code == 403
    assert client.post(f"/api/v1/projects/{pid}/archive", headers=viewer_headers).status_code == 403
    assert client.post(
        f"/api/v1/projects/{pid}/members",
        json={"user_id": viewer["id"], "role": "EDITOR"},
        headers=viewer_headers,
    ).status_code == 403


def test_editor_can_write_but_not_manage_members(client):
    owner, owner_headers = make_user(client)
    project = make_project(client, owner_headers)
    editor, editor_headers = make_user(client)
    pid = project["id"]
    client.post(
        f"/api/v1/projects/{pid}/members",
        json={"user_id": editor["id"], "role": "EDITOR"},
        headers=owner_headers,
    )

    assert client.post(f"/api/v1/projects/{pid}/brief", json={"free_text": "hi"}, headers=editor_headers).status_code == 201
    assert client.post(
        f"/api/v1/projects/{pid}/sources/upload",
        files={"file": ("a.txt", b"hi", "text/plain")},
        data={"authority": "REFERENCE"},
        headers=editor_headers,
    ).status_code == 201

    third, _ = make_user(client)
    assert client.post(
        f"/api/v1/projects/{pid}/members",
        json={"user_id": third["id"], "role": "VIEWER"},
        headers=editor_headers,
    ).status_code == 403


def test_role_change_and_last_owner_protection(client):
    owner, owner_headers = make_user(client)
    project = make_project(client, owner_headers)
    member_user, _ = make_user(client)
    pid = project["id"]

    added = client.post(
        f"/api/v1/projects/{pid}/members",
        json={"user_id": member_user["id"], "role": "VIEWER"},
        headers=owner_headers,
    )
    member_id = added.json()["id"]

    changed = client.patch(
        f"/api/v1/projects/{pid}/members/{member_id}",
        json={"role": "REVIEWER"},
        headers=owner_headers,
    )
    assert changed.status_code == 200
    assert changed.json()["role"] == "REVIEWER"

    # Cannot remove the last OWNER.
    owners = client.get(f"/api/v1/projects/{pid}/members", headers=owner_headers).json()
    owner_member = [m for m in owners if m["role"] == "OWNER"][0]
    assert client.delete(
        f"/api/v1/projects/{pid}/members/{owner_member['id']}", headers=owner_headers
    ).status_code == 409


def test_auth_basics(client):
    # Duplicate registration is rejected; wrong password fails; no token fails.
    user, password = register_user(client, email="dup@example.com")
    assert client.post(
        "/api/v1/auth/register", json={"email": "dup@example.com", "password": password}
    ).status_code == 409
    assert client.post(
        "/api/v1/auth/login", json={"email": "dup@example.com", "password": "wrong-password"}
    ).status_code == 401
    assert client.get("/api/v1/projects").status_code == 401
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer nonsense"}).status_code == 401
