"""Audit log (spec sections 5, 10): append-only AuditEvent records for
material Fase 1 actions, readable per project by members.
"""

from tests.conftest import make_project, make_user


def test_audit_trail_records_material_events(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    pid = project["id"]

    client.post(f"/api/v1/projects/{pid}/brief", json={"free_text": "brief v1"}, headers=headers)
    up = client.post(
        f"/api/v1/projects/{pid}/sources/upload",
        files={"file": ("a.txt", b"hello", "text/plain")},
        data={"authority": "PRIMARY"},
        headers=headers,
    )
    source_id = up.json()["id"]
    client.delete(f"/api/v1/projects/{pid}/sources/{source_id}", headers=headers)
    client.post(f"/api/v1/projects/{pid}/archive", headers=headers)

    events = client.get(f"/api/v1/projects/{pid}/audit", headers=headers)
    assert events.status_code == 200
    types = [e["event_type"] for e in events.json()]
    for expected in (
        "project.created",
        "brief.revision.created",
        "source.added",
        "source.removed",
        "project.archived",
    ):
        assert expected in types, types
    # Every event carries an actor and a timestamp; none is mutable via API.
    for e in events.json():
        assert e["user_id"] is not None
        assert e["created_at"] is not None
    assert client.get(f"/api/v1/projects/{pid}/audit", headers=headers).json() == events.json()


def test_audit_trail_is_member_only(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    _, stranger_headers = make_user(client)
    assert client.get(f"/api/v1/projects/{project['id']}/audit", headers=stranger_headers).status_code == 404
