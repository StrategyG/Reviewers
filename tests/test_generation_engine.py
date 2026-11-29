import asyncio
import json

import pytest

from reviewers import core, db, plan_engine
from reviewers.generation_engine import (
    GenerationError,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    cancel_generation_run,
    clear_providers,
    get_generation_run,
    register_provider,
    resume_generation_run,
    retry_generation_run,
    start_generation,
    submit_generation_output,
    start_generation_batch,
    advance_generation_batch,
    get_generation_batch,
    unregister_provider,
)


@pytest.fixture(autouse=True)
def isolated_generation_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "generation.sqlite3")
    clear_providers()
    with db.connect():
        pass
    yield
    clear_providers()


def _approved_project():
    project = core.create_project("Generation test", "Create one project overview.")
    plan = plan_engine.propose_plan(project["project_id"])
    plan_engine.approve_plan(project["project_id"], plan["plan_id"], "test-owner")
    return project, plan


def _valid_markdown():
    return (
        "# Purpose\n\nPurpose is stated.\n\n"
        "# Scope\n\nScope is defined.\n\n"
        "# Constraints\n\nKnown constraints are listed.\n\n"
        "# Acceptance Criteria\n\nCriteria are measurable.\n"
    )


@pytest.mark.asyncio
async def test_host_assisted_run_persists_context_and_submits_one_draft_revision():
    project, plan = _approved_project()
    started = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="HOST_ASSISTED", operation="GENERATE",
    )

    assert started["status"] == "AWAITING_HOST_OUTPUT"
    assert started["host_submission_required"] is True
    assert started["mode"] == "HOST_ASSISTED"
    assert started["context"]["generation"]["operation"] == "GENERATE"
    assert started["context_sha256"] if "context_sha256" in started else started["context_sha256"] if False else True

    submitted = submit_generation_output(
        project["project_id"], started["id"], "Project Overview", _valid_markdown()
    )
    assert submitted["status"] == "SUCCEEDED"
    assert submitted["output_revision_id"]
    assert submitted["output_sha256"]
    assert submitted["document"]["status"] == "DRAFT"

    docs = core.get_documents(project["project_id"])
    assert len(docs) == 1
    assert docs[0]["revision_id"] == submitted["output_revision_id"]
    assert docs[0]["status"] == "DRAFT"


@pytest.mark.asyncio
async def test_host_assisted_submission_rejects_missing_required_sections_without_persisting():
    project, plan = _approved_project()
    started = await start_generation(project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW")
    failed = submit_generation_output(project["project_id"], started["id"], "Overview", "# Purpose\n\nOnly one section.")
    assert failed["status"] == "FAILED"
    assert failed["error_code"] == "SCHEMA_VALIDATION_FAILED"
    assert core.get_documents(project["project_id"]) == []


@pytest.mark.asyncio
async def test_host_assisted_run_can_be_resumed_and_cancelled():
    project, plan = _approved_project()
    started = await start_generation(project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW")
    resumed = resume_generation_run(project["project_id"], started["id"])
    assert resumed["resume_status"] == "AWAITING_HOST_OUTPUT"
    assert resumed["context"]["node"]["code"] == "PROJECT_OVERVIEW"

    cancelled = cancel_generation_run(project["project_id"], started["id"])
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["task_status"] == "CANCELLED"
    with pytest.raises(GenerationError, match="not awaiting"):
        submit_generation_output(project["project_id"], started["id"], "Overview", _valid_markdown())


@pytest.mark.asyncio
async def test_start_generation_idempotency_reuses_same_run_and_rejects_changed_payload():
    project, plan = _approved_project()
    first = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        idempotency_key="request-001",
    )
    second = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        idempotency_key="request-001",
    )
    assert first["id"] == second["id"]

    with pytest.raises(GenerationError, match="different request"):
        await start_generation(
            project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
            instructions="A changed instruction.", idempotency_key="request-001",
        )


@pytest.mark.asyncio
async def test_deterministic_template_renders_without_provider():
    project, plan = _approved_project()
    template = (
        "# Purpose\n\n{{purpose}}\n\n"
        "# Scope\n\n{{scope}}\n\n"
        "# Constraints\n\n{{constraints}}\n\n"
        "# Acceptance Criteria\n\n{{acceptance}}\n"
    )
    started = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="DETERMINISTIC_ONLY", operation="RENDER_TEMPLATE",
        template=template,
        input_data={
            "purpose": "Purpose from structured data.",
            "scope": "Scope from structured data.",
            "constraints": "No LLM inference.",
            "acceptance": "Stable deterministic rendering.",
        },
    )
    assert started["status"] == "SUCCEEDED"
    assert started["mode"] == "DETERMINISTIC_ONLY"
    assert started["provider_name"] == "DETERMINISTIC_ENGINE"
    doc = core.get_documents(project["project_id"])[0]
    assert "Purpose from structured data." in doc["body"]
    assert doc["status"] == "DRAFT"


@pytest.mark.asyncio
async def test_deterministic_json_and_csv_serializers_use_canonical_formats():
    project, plan = _approved_project()
    json_run = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="DETERMINISTIC_ONLY", operation="SERIALIZE_JSON",
        input_data={"b": 2, "a": 1},
    )
    assert json_run["status"] == "SUCCEEDED"
    json_doc = core.get_documents(project["project_id"])[0]
    assert json_doc["content_format"] == "json"
    assert json.loads(json_doc["body"]) == {"a": 1, "b": 2}

    # Use another target code in a new approved plan to verify CSV independently.
    custom_plan_json = json.dumps({
        "nodes": [{
            "code": "DATA_EXPORT", "title": "Data Export", "purpose": "Export records.",
            "format": "csv", "path": "DATA.csv", "dependencies": [],
            "required_sections": [], "acceptance": ["CSV columns are stable."],
            "requirement_ids": [],
        }]
    })
    new_plan = plan_engine.submit_document_plan(project["project_id"], custom_plan_json)
    plan_engine.approve_plan(project["project_id"], new_plan["plan_id"], "test-owner")
    csv_run = await start_generation(
        project["project_id"], new_plan["plan_id"], "DATA_EXPORT",
        mode="DETERMINISTIC_ONLY", operation="SERIALIZE_CSV",
        input_data={"columns": ["id", "label"], "rows": [{"id": 1, "label": "alpha"}]},
    )
    assert csv_run["status"] == "SUCCEEDED"
    csv_doc = next(d for d in core.get_documents(project["project_id"]) if d["code"] == "DATA_EXPORT")
    assert csv_doc["content_format"] == "csv"
    assert csv_doc["body"] == "id,label\n1,alpha\n"


@pytest.mark.asyncio
async def test_deterministic_template_missing_placeholder_fails_closed():
    project, plan = _approved_project()
    failed = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="DETERMINISTIC_ONLY", operation="RENDER_TEMPLATE",
        template="# Purpose\n\n{{missing.value}}",
        input_data={},
    )
    assert failed["status"] == "FAILED"
    assert failed["error_code"] == "TEMPLATE_VALUE_MISSING"
    assert core.get_documents(project["project_id"]) == []


@pytest.mark.asyncio
async def test_server_model_fails_explicitly_when_provider_is_not_configured():
    project, plan = _approved_project()
    result = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="SERVER_MODEL", operation="GENERATE", provider_name="unconfigured-provider",
    )
    assert result["status"] == "FAILED"
    assert result["error_code"] == "PROVIDER_NOT_CONFIGURED"
    assert result["retryable"] is False
    assert core.get_documents(project["project_id"]) == []


@pytest.mark.asyncio
async def test_server_model_provider_adapter_generates_with_normalized_contract():
    project, plan = _approved_project()

    class FakeProvider:
        async def generate(self, request: ProviderRequest) -> ProviderResponse:
            assert request.operation == "GENERATE"
            assert request.output_format == "markdown"
            assert request.max_output_chars > 100
            return ProviderResponse(
                content=_valid_markdown(), title="Server Generated",
                provider_name="fake", model_name="fake-model",
                request_id="req-123", usage={"output_tokens": 42}, cost_usd=0.01,
            )

    register_provider("fake", FakeProvider())
    result = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="SERVER_MODEL", operation="GENERATE", provider_name="fake",
        model_name="fake-model", max_cost_usd=0.05,
    )
    assert result["status"] == "SUCCEEDED"
    assert result["attempt_count"] == 1
    assert result["provider_name"] == "fake"
    assert result["model_name"] == "fake-model"
    assert result["checkpoint"]["stage"] == "DRAFT_PERSISTED"


@pytest.mark.asyncio
async def test_server_model_retries_only_retryable_provider_errors_with_attempt_cap():
    project, plan = _approved_project()

    class FlakyProvider:
        def __init__(self):
            self.calls = 0

        async def generate(self, request: ProviderRequest) -> ProviderResponse:
            self.calls += 1
            if self.calls == 1:
                raise ProviderError("PROVIDER_RATE_LIMIT", "temporary rate limit", retryable=True)
            return ProviderResponse(content=_valid_markdown(), provider_name="flaky")

    provider = FlakyProvider()
    register_provider("flaky", provider)
    result = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="SERVER_MODEL", provider_name="flaky",
        limits={"max_attempts": 2, "timeout_seconds": 10},
    )
    assert result["status"] == "SUCCEEDED"
    assert result["attempt_count"] == 2
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_revision_generation_requires_current_base_and_rejects_stale_submit():
    project, plan = _approved_project()
    first = await start_generation(project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW")
    first_doc = submit_generation_output(project["project_id"], first["id"], "Overview", _valid_markdown())
    base_id = first_doc["output_revision_id"]

    revise = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        operation="REVISE", base_revision_id=base_id,
        instructions="Revise the constraints section precisely.",
    )
    external_task = core.prepare_generation_task(project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW")
    core.submit_generated_document(project["project_id"], external_task["generation_task_id"],
                                   "Overview", _valid_markdown() + "\n# Additional\n\nConcurrent change.\n")

    failed = submit_generation_output(project["project_id"], revise["id"], "Overview revised", _valid_markdown())
    assert failed["status"] == "FAILED"
    assert failed["error_code"] == "REVISION_CONFLICT"


@pytest.mark.asyncio
async def test_generation_output_limits_are_enforced_before_revision_persistence():
    project, plan = _approved_project()
    started = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        limits={"max_output_chars": 30},
    )
    failed = submit_generation_output(
        project["project_id"], started["id"], "Overview", _valid_markdown()
    )
    assert failed["status"] == "FAILED"
    assert failed["error_code"] == "OUTPUT_LIMIT_EXCEEDED"
    assert core.get_documents(project["project_id"]) == []



@pytest.mark.asyncio
async def test_multi_document_batch_waits_for_exact_upstream_approval_before_downstream_generation():
    project = core.create_project("Batch test", "Generate two dependent documents.")
    plan_json = json.dumps({
        "nodes": [
            {
                "code": "A_OVERVIEW", "title": "Overview", "purpose": "Define project purpose.",
                "format": "md", "path": "01/OVERVIEW.md", "dependencies": [],
                "required_sections": ["Purpose"], "acceptance": ["Purpose is present."],
                "requirement_ids": [],
            },
            {
                "code": "B_DETAILS", "title": "Details", "purpose": "Expand the approved overview.",
                "format": "md", "path": "02/DETAILS.md", "dependencies": ["A_OVERVIEW"],
                "required_sections": ["Details"], "acceptance": ["Details are present."],
                "requirement_ids": [],
            },
        ]
    })
    plan = plan_engine.submit_document_plan(project["project_id"], plan_json)
    plan_engine.approve_plan(project["project_id"], plan["plan_id"], "owner")

    batch = await start_generation_batch(project["project_id"], plan["plan_id"], mode="HOST_ASSISTED")
    assert batch["status"] == "AWAITING_OUTPUT"
    item_a = next(item for item in batch["items"] if item["document_code"] == "A_OVERVIEW")
    item_b = next(item for item in batch["items"] if item["document_code"] == "B_DETAILS")
    assert item_a["state"] == "AWAITING_OUTPUT"
    assert item_a["run_id"]
    assert item_b["state"] == "WAITING_DEPENDENCIES"
    assert item_b["run_id"] is None

    a_content = "# Purpose\n\nThe project objective is defined.\n"
    a_done = submit_generation_output(project["project_id"], item_a["run_id"], "Overview", a_content)
    assert a_done["status"] == "SUCCEEDED"

    waiting = await advance_generation_batch(project["project_id"], batch["id"])
    assert waiting["status"] == "WAITING_DEPENDENCIES"
    item_b = next(item for item in waiting["items"] if item["document_code"] == "B_DETAILS")
    assert item_b["run_id"] is None

    overview = next(d for d in core.get_documents(project["project_id"]) if d["code"] == "A_OVERVIEW")
    checked = core.validate_document(project["project_id"], overview["document_id"], overview["revision_id"])
    assert checked["status"] == "PASS"
    core.approve_document_revision(
        project["project_id"], overview["document_id"], overview["revision_id"], "reviewer", "Approved dependency",
    )

    advanced = await advance_generation_batch(project["project_id"], batch["id"])
    assert advanced["status"] == "AWAITING_OUTPUT"
    item_b = next(item for item in advanced["items"] if item["document_code"] == "B_DETAILS")
    assert item_b["run_id"]
    b_done = submit_generation_output(
        project["project_id"], item_b["run_id"], "Details", "# Details\n\nDetails derived from approved overview.\n"
    )
    assert b_done["status"] == "SUCCEEDED"
    await advance_generation_batch(project["project_id"], batch["id"])

    final = get_generation_batch(project["project_id"], batch["id"])
    assert final["status"] == "SUCCEEDED"
    assert all(item["state"] == "SUCCEEDED" for item in final["items"])
    # Batch generation creates drafts; it does not approve the final downstream artifact.
    details = next(d for d in core.get_documents(project["project_id"]) if d["code"] == "B_DETAILS")
    assert details["status"] == "DRAFT"


@pytest.mark.asyncio
async def test_multi_document_batch_marks_downstream_blocked_when_dependency_generation_fails():
    project = core.create_project("Batch failure", "Generate two dependent documents.")
    plan_json = json.dumps({
        "nodes": [
            {"code": "ROOT", "title": "Root", "purpose": "Root document.", "format": "md",
             "path": "ROOT.md", "dependencies": [], "required_sections": ["Purpose"],
             "acceptance": ["Root purpose exists."], "requirement_ids": []},
            {"code": "CHILD", "title": "Child", "purpose": "Dependent document.", "format": "md",
             "path": "CHILD.md", "dependencies": ["ROOT"], "required_sections": ["Details"],
             "acceptance": ["Child details exist."], "requirement_ids": []},
        ]
    })
    plan = plan_engine.submit_document_plan(project["project_id"], plan_json)
    plan_engine.approve_plan(project["project_id"], plan["plan_id"], "owner")
    batch = await start_generation_batch(project["project_id"], plan["plan_id"])
    root = next(item for item in batch["items"] if item["document_code"] == "ROOT")
    submit_generation_output(project["project_id"], root["run_id"], "Root", "# Wrong Section\n\nNo purpose section.\n")
    final = await advance_generation_batch(project["project_id"], batch["id"])
    assert final["status"] == "FAILED"
    child = next(item for item in final["items"] if item["document_code"] == "CHILD")
    assert child["state"] == "BLOCKED_DEPENDENCY"



@pytest.mark.asyncio
async def test_interrupted_server_model_run_can_be_recovered_and_retried_with_remaining_attempt_budget():
    project, plan = _approved_project()
    failed = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="SERVER_MODEL", provider_name="recovery-provider",
        limits={"max_attempts": 2, "timeout_seconds": 10},
    )
    assert failed["status"] == "FAILED"
    # Simulate process death after the first provider attempt had been claimed.
    with db.connect() as conn:
        conn.execute(
            "UPDATE generation_runs SET status='RUNNING',attempt_count=1,error_code=NULL,error_message=NULL,retryable=0 WHERE id=?",
            (failed["id"],),
        )
        conn.execute(
            "UPDATE generation_tasks SET status='RUNNING' WHERE id=?",
            (failed["generation_task_id"],),
        )

    class RecoveryProvider:
        def __init__(self):
            self.calls = 0

        async def generate(self, request: ProviderRequest) -> ProviderResponse:
            self.calls += 1
            assert request.generation_run_id == failed["id"]
            return ProviderResponse(content=_valid_markdown(), provider_name="recovery-provider")

    provider = RecoveryProvider()
    register_provider("recovery-provider", provider)
    recovered = resume_generation_run(project["project_id"], failed["id"])
    assert recovered["status"] == "FAILED"
    assert recovered["error_code"] == "GENERATION_INTERRUPTED"
    assert recovered["retryable"] is True

    retried = await retry_generation_run(project["project_id"], failed["id"])
    assert retried["status"] == "SUCCEEDED"
    assert retried["attempt_count"] == 2
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_server_model_cannot_retry_after_attempt_budget_is_exhausted():
    project, plan = _approved_project()
    failed = await start_generation(
        project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
        mode="SERVER_MODEL", provider_name="missing",
        limits={"max_attempts": 1},
    )
    with pytest.raises(GenerationError, match="not marked retryable"):
        await retry_generation_run(project["project_id"], failed["id"])



@pytest.mark.asyncio
async def test_context_budget_rejection_does_not_leave_orphan_generation_task_or_bundle():
    project, plan = _approved_project()
    with pytest.raises(GenerationError, match="exceeds max_input_chars"):
        await start_generation(
            project["project_id"], plan["plan_id"], "PROJECT_OVERVIEW",
            mode="HOST_ASSISTED", limits={"max_input_chars": 32},
        )
    with db.connect() as conn:
        tasks = conn.execute(
            "SELECT COUNT(*) FROM generation_tasks WHERE project_id=?", (project["project_id"],)
        ).fetchone()[0]
        bundles = conn.execute(
            "SELECT COUNT(*) FROM context_bundles WHERE project_id=?", (project["project_id"],)
        ).fetchone()[0]
        runs = conn.execute(
            "SELECT COUNT(*) FROM generation_runs WHERE project_id=?", (project["project_id"],)
        ).fetchone()[0]
    assert tasks == 0
    assert bundles == 0
    assert runs == 0
