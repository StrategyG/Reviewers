"""Provider token accounting + daily budget (P4; minimal R3.3).

Two responsibilities, both small and explicit:

- :func:`record_provider_usage` — one ``provider_usage`` row per
  provider call that returned a response, written from its own
  short transaction: the tokens were spent even when the generation
  that used them later fails, so the spend must survive the
  caller's rollback. Never raises. Fase 4 (R3.3): the row also
  carries the USD cost from the price table (NULL when the
  provider/model is unpriced) and, after the commit, evaluates the
  80%/100% cost alerts for the budgets this spend crossed.
- :func:`check_token_budget` — the hard stop. Before a provider
  call, sums this project's ``total_tokens`` since UTC midnight and
  refuses (``DomainError`` ``rate_limited``, HTTP 429) when the
  configured daily budget is already reached. A budget ``<= 0``
  (the default) disables the check. The refusal is audited in its
  own transaction (``audit_service.record_event_standalone``) so it
  survives the caller's rollback too.

The budget is per-project, per UTC day, across providers: the
ledger does not distinguish providers, because the budget is about
total spend, not about which adapter spent it.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, time, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_request_id
from app.domain.enums import AuditEventType
from app.domain.errors import DomainError
from app.infra.db.session import SessionLocal
from app.models.provider_usage import ProviderUsage
from app.services import audit_service

logger = logging.getLogger(__name__)


def daily_tokens(db: Session, *, project_id: uuid.UUID) -> int:
    """Total tokens this project spent since UTC midnight."""
    start_of_day = datetime.combine(
        datetime.now(timezone.utc).date(), time.min, tzinfo=timezone.utc
    )
    total = db.execute(
        select(func.coalesce(func.sum(ProviderUsage.total_tokens), 0)).where(
            ProviderUsage.project_id == project_id,
            ProviderUsage.created_at >= start_of_day,
        )
    ).scalar_one()
    return int(total or 0)


def check_token_budget(
    db: Session, *, project_id: uuid.UUID, actor_id: uuid.UUID | None,
    job_id: uuid.UUID | None = None,
) -> None:
    """Refuse when the project's daily token budget is exhausted.

    Raises ``DomainError`` (code ``rate_limited``, HTTP 429) and
    audits the refusal. Makes no provider call — the caller checks
    this BEFORE resolving the adapter, so an over-budget project is
    refused even when no provider is configured.
    """
    budget = settings.mcp_provider_tokens_per_day_per_project
    if budget <= 0:
        return
    used = daily_tokens(db, project_id=project_id)
    if used < budget:
        return
    detail = {
        "scope": "project_tokens",
        "limit": budget,
        "used": used,
        "window": "day",
        "request_id": get_request_id(),
    }
    audit_service.record_event_standalone(
        event_type=AuditEventType.RATE_LIMITED,
        user_id=actor_id,
        project_id=project_id,
        entity_type="generation_job",
        entity_id=job_id,
        detail=detail,
    )
    raise DomainError(
        f"provider token budget exhausted for project {project_id}: "
        f"{used} of {budget} tokens used today; no provider call was made",
        code="rate_limited",
        status_code=429,
    )


def record_provider_usage(
    *, project_id: uuid.UUID, user_id: uuid.UUID | None,
    job_id: uuid.UUID | None, provider_name: str, model_name: str,
    usage: dict | None,
) -> bool:
    """Write one usage row in its own transaction. Returns True when
    the row was committed. Never raises."""
    usage = usage or {}

    def _tokens(key: str) -> int:
        value = usage.get(key)
        return int(value) if isinstance(value, (int, float)) and value else 0

    prompt = _tokens("prompt_tokens")
    completion = _tokens("completion_tokens")
    total = _tokens("total_tokens") or (prompt + completion)
    # Fase 4 (R3.3): price the call; unpriced models cost NULL.
    cost_usd = None
    pricing_version = None
    try:
        from app.infra.providers import pricing as pricing_table

        cost_usd, pricing_version = pricing_table.price_call(
            provider_name, model_name, prompt, completion,
        )
    except Exception:
        logger.warning(
            "pricing failed for provider %s model %s; call recorded "
            "with cost NULL", provider_name, model_name, exc_info=True,
        )
    db = SessionLocal()
    try:
        db.add(ProviderUsage(
            project_id=project_id,
            user_id=user_id,
            job_id=job_id,
            provider_name=provider_name,
            model_name=model_name,
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
            cost_usd=cost_usd,
            pricing_version=pricing_version,
        ))
        db.commit()
        recorded = True
    except Exception:
        logger.warning(
            "provider usage row not recorded for project %s", project_id,
            exc_info=True,
        )
        db.rollback()
        return False
    finally:
        db.close()
    if recorded:
        # Alert evaluation never raises and never blocks the caller:
        # the spend is already recorded; a missed alert is a logging
        # problem, not a generation failure.
        try:
            from app.services import cost_service

            cost_service.evaluate_cost_alerts(
                project_id=project_id, provider_name=provider_name,
                tokens_added=total, cost_added=cost_usd,
                user_id=user_id, job_id=job_id,
            )
        except Exception:
            logger.warning(
                "cost alert evaluation failed for project %s", project_id,
                exc_info=True,
            )
    return True
