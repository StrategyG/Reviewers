"""Tests for M4 (self-validation loop, max 3 iterations) and M5 (cross-document consistency)."""
from __future__ import annotations

import json
import types
import uuid

import pytest

from app.domain.enums import GenerationEngine, ValidationStatus
from app.services import autonomous_loop_service, generation_service, validation_service
from tests.conftest import auth_headers, register_user

MCP_ACCEPT = "application/json, text/event-stream"


def _rpc_payload(resp) -> dict:
    text = resp.text.strip()
    if text.startswith("data:"):
        payloads = [
            json.loads(line[len("data:"):].strip())
            for line in text.splitlines()
            if line.startswith("data:")
        ]
        assert payloads, f"no SSE payload in response: {resp.text!r}"
        return payloads[0]
    return resp.json()


class _FakeScalars:
    def __init__(self, items):
        self._items = items

    def all(self):
        return list(self._items)


class _FakeResult:
    def __init__(self, items):
        self._items = items

    def scalars(self):
        return _FakeScalars(self._items)


class _FakeDb:
    def __init__(self, *, execute_batches=None, revisions=None):
        self._batches = list(execute_batches or [])
        self._revisions = dict(revisions or {})

    def execute(self, _stmt):
        items = self._batches.pop(0) if self._batches else []
        return _FakeResult(items)

    def get(self, _model, key):
        return self._revisions.get(key)

    def refresh(self, _obj):
        return None


def _make_finding(rule_id: str, message: str, *, section: str = "Overview"):
    return types.SimpleNamespace(
        id=uuid.uuid4(),
        rule_id=rule_id,
        section=section,
        severity="HIGH",
        status=ValidationStatus.FAIL,
        level="error",
        message=message,
        recommended_action="Fix the failing requirement",
    )


def test_m4_rejects_invalid_max_iterations():
    with pytest.raises(ValueError, match="between 1 and 3"):
        autonomous_loop_service.run_self_validation_loop(
            _FakeDb(),
            document=types.SimpleNamespace(id=uuid.uuid4(), current_revision_id=uuid.uuid4()),
            plan=types.SimpleNamespace(project=None),
            node=None,
            actor=None,
            max_iterations=4,
        )
    with pytest.raises(ValueError, match="between 1 and 3"):
        autonomous_loop_service.run_self_validation_loop(
            _FakeDb(),
            document=types.SimpleNamespace(id=uuid.uuid4(), current_revision_id=uuid.uuid4()),
            plan=types.SimpleNamespace(project=None),
            node=None,
            actor=None,
            max_iterations=0,
        )


def test_m4_converges_within_3_iterations_and_never_approves(monkeypatch):
    doc = types.SimpleNamespace(id=uuid.uuid4(), current_revision_id=uuid.uuid4())
    plan = types.SimpleNamespace(project=types.SimpleNamespace(id=uuid.uuid4()))
    f1 = _make_finding("REQ-001", "Missing executive summary")
    runs = [
        types.SimpleNamespace(id=uuid.uuid4(), status=ValidationStatus.FAIL),
        types.SimpleNamespace(id=uuid.uuid4(), status=ValidationStatus.PASS),
    ]
    db = _FakeDb(execute_batches=[[f1], []])
    revise_calls = []

    monkeypatch.setattr(validation_service, "run_validation", lambda *_a, **_kw: runs.pop(0))

    def _fake_generate(*_a, **kw):
        revise_calls.append(kw.get("instruction", ""))
        doc.current_revision_id = uuid.uuid4()
        return types.SimpleNamespace(id=uuid.uuid4()), types.SimpleNamespace(id=doc.current_revision_id), None

    monkeypatch.setattr(generation_service, "generate_single", _fake_generate)

    result = autonomous_loop_service.run_self_validation_loop(
        db,
        document=doc,
        plan=plan,
        node=types.SimpleNamespace(id=uuid.uuid4()),
        actor=types.SimpleNamespace(id=uuid.uuid4()),
        engine=GenerationEngine.TEMPLATE,
        max_iterations=3,
    )

    assert result["outcome"] == "CONVERGED"
    assert result["escalated"] is False
    assert result["approved"] is False
    assert result["iterations_used"] == 2
    assert result["failing_findings"] == []
    assert len(revise_calls) == 1
    assert "REQ-001" in revise_calls[0]


def test_m4_escalates_after_3_iterations_with_exact_findings(monkeypatch):
    doc = types.SimpleNamespace(id=uuid.uuid4(), current_revision_id=uuid.uuid4())
    plan = types.SimpleNamespace(project=types.SimpleNamespace(id=uuid.uuid4()))
    f_persistent = _make_finding("CIT-009", "Claim lacks source citation", section="Evidence")
    runs = [
        types.SimpleNamespace(id=uuid.uuid4(), status=ValidationStatus.FAIL),
        types.SimpleNamespace(id=uuid.uuid4(), status=ValidationStatus.FAIL),
        types.SimpleNamespace(id=uuid.uuid4(), status=ValidationStatus.FAIL),
    ]
    db = _FakeDb(execute_batches=[[f_persistent], [f_persistent], [f_persistent]])
    revise_calls = []

    monkeypatch.setattr(validation_service, "run_validation", lambda *_a, **_kw: runs.pop(0))

    def _fake_generate(*_a, **kw):
        revise_calls.append(kw.get("instruction", ""))
        return types.SimpleNamespace(id=uuid.uuid4()), types.SimpleNamespace(id=uuid.uuid4()), None

    monkeypatch.setattr(generation_service, "generate_single", _fake_generate)

    result = autonomous_loop_service.run_self_validation_loop(
        db,
        document=doc,
        plan=plan,
        node=types.SimpleNamespace(id=uuid.uuid4()),
        actor=types.SimpleNamespace(id=uuid.uuid4()),
        max_iterations=3,
    )

    assert result["outcome"] == "ESCALATED_TO_HUMAN"
    assert result["escalated"] is True
    assert result["approved"] is False
    assert result["iterations_used"] == 3
    assert len(revise_calls) == 2
    assert len(result["failing_findings"]) == 1
    assert result["failing_findings"][0]["rule_id"] == "CIT-009"
    assert "Claim lacks source citation" in result["failing_findings"][0]["message"]


def test_m5_catches_glossary_and_numeric_contradictions_naming_both_docs():
    rev_a_id, rev_b_id = uuid.uuid4(), uuid.uuid4()
    doc_a = types.SimpleNamespace(
        id=uuid.uuid4(), document_id="DOC-01", title="Architecture Spec", current_revision_id=rev_a_id
    )
    doc_b = types.SimpleNamespace(
        id=uuid.uuid4(), document_id="DOC-02", title="Budget Plan", current_revision_id=rev_b_id
    )
    revs = {
        rev_a_id: types.SimpleNamespace(
            id=rev_a_id,
            content=(
                "# Architecture\n"
                "- **GDE**: Generative Document Engine\n"
                "- **Budget**: $50,000\n"
                "Target SLA: 99.9%\n"
            ),
        ),
        rev_b_id: types.SimpleNamespace(
            id=rev_b_id,
            content=(
                "# Budget\n"
                "- **GDE**: Global Data Engine\n"
                "- **Budget**: $75,000\n"
                "Target SLA: 99.9%\n"
            ),
        ),
    }
    db = _FakeDb(execute_batches=[[doc_a, doc_b]], revisions=revs)
    plan = types.SimpleNamespace(id=uuid.uuid4())

    report = autonomous_loop_service.check_cross_document_consistency(db, plan=plan)

    assert report["status"] == "FAIL"
    assert report["contradiction_count"] == 2
    kinds = {c["kind"] for c in report["contradictions"]}
    assert kinds == {"glossary_contradiction", "numeric_contradiction"}
    for contradiction in report["contradictions"]:
        assert "DOC-01 (Architecture Spec)" in contradiction["documents"]
        assert "DOC-02 (Budget Plan)" in contradiction["documents"]


def test_m5_passes_when_documents_agree_on_glossary_and_numbers():
    rev_a_id, rev_b_id = uuid.uuid4(), uuid.uuid4()
    doc_a = types.SimpleNamespace(
        id=uuid.uuid4(), document_id="DOC-01", title="Spec", current_revision_id=rev_a_id
    )
    doc_b = types.SimpleNamespace(
        id=uuid.uuid4(), document_id="DOC-02", title="Runbook", current_revision_id=rev_b_id
    )
    revs = {
        rev_a_id: types.SimpleNamespace(
            id=rev_a_id,
            content="- **GDE**: Generative Document Engine\nBudget: $50,000\n",
        ),
        rev_b_id: types.SimpleNamespace(
            id=rev_b_id,
            content="- **GDE**: Generative Document Engine.\nBudget: $50000\n",
        ),
    }
    db = _FakeDb(execute_batches=[[doc_a, doc_b]], revisions=revs)
    plan = types.SimpleNamespace(id=uuid.uuid4())

    report = autonomous_loop_service.check_cross_document_consistency(
        db, plan=plan, glossary={"GDE": "Generative Document Engine"}
    )

    assert report["status"] == "PASS"
    assert report["contradiction_count"] == 0
    assert report["glossary"]["gde"] == "Generative Document Engine"


def test_m4_mcp_http_rejects_max_iterations_over_3(client):
    user, pw = register_user(client)
    headers = {**auth_headers(client, user["email"], pw), "Accept": MCP_ACCEPT}

    init_resp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "m4-test", "version": "1.0"},
            },
        },
        headers=headers,
    )
    assert init_resp.status_code == 200, init_resp.text
    sid = init_resp.headers.get("mcp-session-id")
    call_headers = {**headers, **({"mcp-session-id": sid} if sid else {})}

    resp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "self_validate_document",
                "arguments": {"document_id": str(uuid.uuid4()), "max_iterations": 4},
            },
        },
        headers=call_headers,
    )
    assert resp.status_code == 200, resp.text
    payload = _rpc_payload(resp)
    assert payload["result"]["isError"] is True
    assert "max_iterations" in payload["result"]["content"][0]["text"]
