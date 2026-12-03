"""Cost budgets, cost alerts, and the cost report (Fase 4 / R3.3).

This module owns everything money-adjacent except the price table
itself (``app.infra.providers.pricing``) and the per-call ledger
write (``provider_usage.record_provider_usage``):

- :func:`get_provider_budgets` — the per-provider daily budgets
  from ``MCP_PROVIDER_DAILY_BUDGETS_JSON`` (parsed once, cached;
  malformed JSON fails loudly at first use).
- :func:`check_provider_budgets` — the fail-closed hard stop, called
  next to ``check_token_budget`` before every provider call: refuse
  with ``rate_limited`` (429) and audit the refusal when a
  per-provider daily token or cost budget is already reached.
- :func:`evaluate_cost_alerts` — after a usage row is recorded,
  fire the 80% / 100% alerts for every budget the new spend crossed
  (project token budget + per-provider token/cost budgets). One
  firing per (scope, project, provider, threshold, UTC day): a
  concurrent worker that loses the unique-index race simply does
  not fire twice. Never raises.
- :func:`cost_report` / :func:`list_alerts` — the operator-facing
  reads behind the ``get_cost_report`` / ``list_cost_alerts`` MCP
  tools. Every figure comes from the audited ledger
  (``provider_usage`` + ``cost_alerts`` + audit events); no number
  is computed from memory.

Money is ``Decimal`` throughout the service (the ledger column is
``NUMERIC(12, 6)``); the MCP boundary converts to ``float``.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.enums import AuditEventType
from app.domain.errors import DomainError, ValidationError
from app.infra.db.session import SessionLocal
from app.models.cost_alert import CostAlert
from app.models.provider_usage import ProviderUsage
from app.services import audit_service

logger = logging.getLogger(__name__)

# Alert thresholds, percent of the budget (R3.3: alerts at 80%/100%).
ALERT_THRESHOLDS: tuple[int, int] = (80, 100)

SCOPE_PROJECT_TOKENS = "project_tokens"
SCOPE_PROVIDER_TOKENS = "provider_tokens"
SCOPE_PROVIDER_COST = "provider_cost"

_provider_budgets_cache: dict | None = None


def reset_provider_budgets() -> None:
    """Drop the cached budget parse (tests)."""
    global _provider_budgets_cache
    _provider_budgets_cache = None


def get_provider_budgets() -> dict[str, dict]:
    """Parse ``MCP_PROVIDER_DAILY_BUDGETS_JSON``.

    Shape: ``{"<provider>": {"tokens": <positive int>,
    "cost_usd": <positive number>}}`` — either key optional, absent
    = unlimited for that dimension. ``""`` (default) = no
    per-provider budgets. Raises ``ValueError`` on malformed JSON or
    a non-positive limit: a typo'd budget must fail loudly, never
    silently disable a limit.
    """
    global _provider_budgets_cache
    if _provider_budgets_cache is not None:
        return _provider_budgets_cache
    raw = (settings.mcp_provider_daily_budgets_json or "").strip()
    if not raw:
        _provider_budgets_cache = {}
        return _provider_budgets_cache
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "MCP_PROVIDER_DAILY_BUDGETS_JSON is not valid JSON: "
            f"{exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from exc
    if not isinstance(parsed, dict):
        raise ValueError(
            "MCP_PROVIDER_DAILY_BUDGETS_JSON must be a JSON object "
            "mapping provider name to {\"tokens\", \"cost_usd\"}"
        )
    budgets: dict[str, dict] = {}
    for provider, entry in parsed.items():
        if not isinstance(provider, str) or not provider:
            raise ValueError(
                "MCP_PROVIDER_DAILY_BUDGETS_JSON: provider names must be "
                "non-empty strings"
            )
        if not isinstance(entry, dict):
            raise ValueError(
                f"MCP_PROVIDER_DAILY_BUDGETS_JSON[{provider!r}]: value must "
                "be an object with optional \"tokens\" / \"cost_usd\""
            )
        clean: dict = {}
        tokens = entry.get("tokens")
        if tokens is not None:
            if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
                raise ValueError(
                    f"MCP_PROVIDER_DAILY_BUDGETS_JSON[{provider!r}][\"tokens\"] "
                    "must be a positive integer"
                )
            clean["tokens"] = tokens
        cost = entry.get("cost_usd")
        if cost is not None:
            if (
                not isinstance(cost, (int, float))
                or isinstance(cost, bool)
                or cost <= 0
            ):
                raise ValueError(
                    f"MCP_PROVIDER_DAILY_BUDGETS_JSON[{provider!r}][\"cost_usd\"] "
                    "must be a positive number"
                )
            clean["cost_usd"] = Decimal(str(cost))
        if entry.keys() - {"tokens", "cost_usd"}:
            raise ValueError(
                f"MCP_PROVIDER_DAILY_BUDGETS_JSON[{provider!r}]: unknown "
                f"keys {sorted(entry.keys() - {'tokens', 'cost_usd'})!r} "
                "(allowed: \"tokens\", \"cost_usd\")"
            )
        budgets[provider] = clean
    _provider_budgets_cache = budgets
    return budgets


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    end = datetime.combine(day, time.max, tzinfo=timezone.utc)
    return start, end


def project_day_totals(
    db: Session, *, project_id: uuid.UUID, day: date,
) -> tuple[int, Decimal]:
    """(total tokens, total USD cost) a project spent on ``day`` (UTC)."""
    start, end = _day_bounds(day)
    row = db.execute(
        select(
            func.coalesce(func.sum(ProviderUsage.total_tokens), 0),
            func.coalesce(func.sum(ProviderUsage.cost_usd), 0),
        ).where(
            ProviderUsage.project_id == project_id,
            ProviderUsage.created_at >= start,
            ProviderUsage.created_at <= end,
        )
    ).one()
    return int(row[0] or 0), Decimal(str(row[1] or 0))


def provider_day_totals(
    db: Session, *, provider_name: str, day: date,
) -> tuple[int, Decimal]:
    """(total tokens, total USD cost) a provider spent on ``day`` (UTC)."""
    start, end = _day_bounds(day)
    row = db.execute(
        select(
            func.coalesce(func.sum(ProviderUsage.total_tokens), 0),
            func.coalesce(func.sum(ProviderUsage.cost_usd), 0),
        ).where(
            ProviderUsage.provider_name == provider_name,
            ProviderUsage.created_at >= start,
            ProviderUsage.created_at <= end,
        )
    ).one()
    return int(row[0] or 0), Decimal(str(row[1] or 0))


def check_provider_budgets(
    db: Session, *, provider_name: str | None, project_id: uuid.UUID,
    actor_id: uuid.UUID | None, job_id: uuid.UUID | None = None,
) -> None:
    """Refuse when a per-provider daily budget is already reached.

    Same fail-closed shape as ``check_token_budget``: called BEFORE
    the adapter is resolved, so an over-budget provider is refused
    even when no provider is configured. A falsy ``provider_name``
    (no provider will be called) skips the check. Raises
    ``DomainError`` (code ``rate_limited``, HTTP 429) and audits the
    refusal in its own transaction.
    """
    if not provider_name:
        return
    budgets = get_provider_budgets().get(provider_name)
    if not budgets:
        return
    today = datetime.now(timezone.utc).date()
    tokens_used, cost_used = provider_day_totals(db, provider_name=provider_name, day=today)
    for dimension, used, limit in (
        ("tokens", tokens_used, budgets.get("tokens")),
        ("cost", cost_used, budgets.get("cost_usd")),
    ):
        if limit is None or used < limit:
            continue
        scope = f"provider_{dimension}"
        detail = {
            "scope": scope,
            "provider": provider_name,
            "limit": str(limit),
            "used": str(used),
            "window": "day",
            "request_id": _request_id(),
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
            f"provider budget exhausted for {provider_name}: "
            f"{used} of {limit} {dimension} used today; "
            "no provider call was made",
            code="rate_limited",
            status_code=429,
        )


def _request_id() -> str | None:
    from app.core.logging import get_request_id

    return get_request_id()


def _crossed(
    before: Decimal, after: Decimal, limit: Decimal, threshold: int,
) -> bool:
    """True when ``after`` reaches ``threshold``% of ``limit`` and
    ``before`` had not (the crossing happened in this call)."""
    line = limit * Decimal(threshold) / Decimal(100)
    return before < line <= after


def _fire_alert(
    *, scope: str, project_id: uuid.UUID | None, provider_name: str | None,
    threshold: int, day: date, used_tokens: int | None, used_cost: Decimal | None,
    limit_tokens: int | None, limit_cost: Decimal | None,
    user_id: uuid.UUID | None, job_id: uuid.UUID | None,
) -> dict | None:
    """Insert one alert row (once per day per scope) + audit it.

    Returns the alert dict, or ``None`` when the row already existed
    (a concurrent worker fired it first) or the insert failed.
    Never raises.
    """
    db = SessionLocal()
    try:
        alert = CostAlert(
            scope=scope,
            project_id=project_id,
            provider_name=provider_name,
            threshold_percent=threshold,
            window_date=day,
            used_tokens=used_tokens,
            used_cost_usd=used_cost,
            limit_tokens=limit_tokens,
            limit_cost_usd=limit_cost,
        )
        db.add(alert)
        db.commit()
        # Read everything the audit event and the return value need
        # WHILE the instance is still bound: commit expires the
        # attributes and close() detaches the instance, so reading
        # alert.id / alert_to_dict(alert) afterwards raises
        # DetachedInstanceError and the audit event is lost.
        alert_id = alert.id
        result = alert_to_dict(alert)
    except IntegrityError:
        db.rollback()
        return None
    except Exception:
        logger.warning("cost alert row not recorded", exc_info=True)
        db.rollback()
        return None
    finally:
        db.close()
    audit_service.record_event_standalone(
        event_type=AuditEventType.COST_ALERT,
        user_id=user_id,
        project_id=project_id,
        entity_type="cost_alert",
        entity_id=alert_id,
        detail={
            "scope": scope,
            "provider": provider_name,
            "threshold_percent": threshold,
            "window": str(day),
            "used_tokens": used_tokens,
            "used_cost_usd": str(used_cost) if used_cost is not None else None,
            "limit_tokens": limit_tokens,
            "limit_cost_usd": str(limit_cost) if limit_cost is not None else None,
            "request_id": _request_id(),
        },
    )
    return result


def evaluate_cost_alerts(
    *, project_id: uuid.UUID, provider_name: str,
    tokens_added: int, cost_added: Decimal | None,
    user_id: uuid.UUID | None = None, job_id: uuid.UUID | None = None,
) -> list[dict]:
    """Fire the 80% / 100% alerts this call's spend just crossed.

    Called after a ``provider_usage`` row is committed, with that
    row's tokens + cost. Compares the new day totals against the
    totals before this row, so each threshold fires once per day per
    budget. Covers the per-project token budget and the
    per-provider token / cost budgets (when configured). Never
    raises: alerting must not fail a generation that already spent.
    """
    fired: list[dict] = []
    try:
        today = datetime.now(timezone.utc).date()
        db = SessionLocal()
        try:
            proj_tokens, _ = project_day_totals(db, project_id=project_id, day=today)
            prov_tokens, prov_cost = provider_day_totals(
                db, provider_name=provider_name, day=today
            )
        finally:
            db.close()
        project_budget = settings.mcp_provider_tokens_per_day_per_project
        checks: list[tuple] = []
        if project_budget > 0:
            checks.append((
                SCOPE_PROJECT_TOKENS, project_id, None,
                proj_tokens - tokens_added, proj_tokens,
                Decimal(project_budget), None,
            ))
        provider_budgets = get_provider_budgets().get(provider_name) or {}
        token_limit = provider_budgets.get("tokens")
        if token_limit is not None:
            checks.append((
                SCOPE_PROVIDER_TOKENS, None, provider_name,
                prov_tokens - tokens_added, prov_tokens,
                Decimal(token_limit), None,
            ))
        cost_limit = provider_budgets.get("cost_usd")
        if cost_limit is not None and cost_added is not None:
            checks.append((
                SCOPE_PROVIDER_COST, None, provider_name,
                prov_cost - cost_added, prov_cost,
                None, Decimal(cost_limit),
            ))
        for scope, pid, prov, before, after, limit_tokens, limit_cost in checks:
            limit = limit_tokens if limit_tokens is not None else limit_cost
            assert limit is not None
            before_d = Decimal(before)
            after_d = Decimal(after)
            for threshold in ALERT_THRESHOLDS:
                if not _crossed(before_d, after_d, limit, threshold):
                    continue
                fired_alert = _fire_alert(
                    scope=scope, project_id=pid, provider_name=prov,
                    threshold=threshold, day=today,
                    used_tokens=after if scope != SCOPE_PROVIDER_COST else None,
                    used_cost=(
                        after_d if scope == SCOPE_PROVIDER_COST else None
                    ),
                    limit_tokens=(
                        int(limit_tokens) if limit_tokens is not None else None
                    ),
                    limit_cost=limit_cost,
                    user_id=user_id, job_id=job_id,
                )
                if fired_alert is not None:
                    fired.append(fired_alert)
    except Exception:
        logger.warning("cost alert evaluation failed", exc_info=True)
    return fired


def parse_day(value: str | None) -> date:
    """Parse a ``YYYY-MM-DD`` day (UTC) or default to today."""
    if value is None:
        return datetime.now(timezone.utc).date()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError(
            f"day must be YYYY-MM-DD, got {value!r}"
        ) from None


def _money(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def alert_to_dict(alert: CostAlert) -> dict:
    return {
        "id": str(alert.id),
        "scope": alert.scope,
        "project_id": str(alert.project_id) if alert.project_id else None,
        "provider": alert.provider_name,
        "threshold_percent": alert.threshold_percent,
        "window": str(alert.window_date),
        "used_tokens": alert.used_tokens,
        "used_cost_usd": _money(alert.used_cost_usd),
        "limit_tokens": alert.limit_tokens,
        "limit_cost_usd": _money(alert.limit_cost_usd),
        "fired_at": alert.created_at.isoformat() if alert.created_at else None,
    }


def cost_report(db: Session, *, project_id: uuid.UUID, day: date) -> dict:
    """One UTC day of spend for one project, from the ledger.

    Totals count priced and unpriced calls together for tokens;
    ``cost_usd`` sums priced calls only, and ``unpriced_calls`` /
    ``unpriced_tokens`` say how much spend has no money figure
    (unknown model — never an invented price). Budgets show the
    configured limits next to the same-day usage, so the operator
    sees the headroom, not just the spend.
    """
    start, end = _day_bounds(day)
    rows = db.execute(
        select(
            ProviderUsage.provider_name,
            ProviderUsage.model_name,
            func.count(ProviderUsage.id),
            func.coalesce(func.sum(ProviderUsage.prompt_tokens), 0),
            func.coalesce(func.sum(ProviderUsage.completion_tokens), 0),
            func.coalesce(func.sum(ProviderUsage.total_tokens), 0),
            func.coalesce(func.sum(ProviderUsage.cost_usd), 0),
            func.count().filter(ProviderUsage.cost_usd.is_(None)),
            func.coalesce(
                func.sum(ProviderUsage.total_tokens).filter(
                    ProviderUsage.cost_usd.is_(None)), 0),
        ).where(
            ProviderUsage.project_id == project_id,
            ProviderUsage.created_at >= start,
            ProviderUsage.created_at <= end,
        ).group_by(
            ProviderUsage.provider_name, ProviderUsage.model_name,
        ).order_by(
            ProviderUsage.provider_name, ProviderUsage.model_name,
        )
    ).all()
    by_provider: dict[str, dict] = {}
    total_calls = 0
    total_prompt = 0
    total_completion = 0
    total_tokens = 0
    total_cost = Decimal(0)
    unpriced_calls = 0
    unpriced_tokens = 0
    for (provider, model, calls, prompt, completion, tokens, cost,
         unpriced_c, unpriced_t) in rows:
        total_calls += int(calls)
        total_prompt += int(prompt)
        total_completion += int(completion)
        total_tokens += int(tokens)
        total_cost += Decimal(str(cost or 0))
        unpriced_calls += int(unpriced_c)
        unpriced_tokens += int(unpriced_t)
        entry = by_provider.setdefault(provider, {
            "provider": provider, "calls": 0, "prompt_tokens": 0,
            "completion_tokens": 0, "total_tokens": 0,
            "cost_usd": Decimal(0), "unpriced_calls": 0,
            "models": [],
        })
        entry["calls"] += int(calls)
        entry["prompt_tokens"] += int(prompt)
        entry["completion_tokens"] += int(completion)
        entry["total_tokens"] += int(tokens)
        entry["cost_usd"] += Decimal(str(cost or 0))
        entry["unpriced_calls"] += int(unpriced_c)
        entry["models"].append({
            "model": model, "calls": int(calls),
            "prompt_tokens": int(prompt),
            "completion_tokens": int(completion),
            "total_tokens": int(tokens),
            "cost_usd": _money(Decimal(str(cost or 0))),
            "unpriced_calls": int(unpriced_c),
        })
    providers_out = []
    for entry in by_provider.values():
        entry["cost_usd"] = _money(entry["cost_usd"])
        providers_out.append(entry)
    project_budget = settings.mcp_provider_tokens_per_day_per_project
    budgets: dict = {
        "project_tokens": {
            "limit": project_budget if project_budget > 0 else None,
            "used": total_tokens,
            "percent": (
                round(total_tokens / project_budget * 100, 2)
                if project_budget > 0 else None
            ),
        },
        "providers": {},
    }
    for provider, entry in by_provider.items():
        provider_budgets = get_provider_budgets().get(provider) or {}
        prov_tokens, prov_cost = provider_day_totals(
            db, provider_name=provider, day=day
        )
        item: dict = {}
        token_limit = provider_budgets.get("tokens")
        if token_limit is not None:
            item["tokens"] = {
                "limit": token_limit, "used": prov_tokens,
                "percent": round(prov_tokens / token_limit * 100, 2),
            }
        cost_limit = provider_budgets.get("cost_usd")
        if cost_limit is not None:
            item["cost_usd"] = {
                "limit": _money(cost_limit), "used": _money(prov_cost),
                "percent": (
                    round(float(prov_cost) / float(cost_limit) * 100, 2)
                    if cost_limit else None
                ),
            }
        if item:
            budgets["providers"][provider] = item
    alerts = [
        alert_to_dict(a) for a in db.execute(
            select(CostAlert).where(
                CostAlert.window_date == day,
            ).where(
                (CostAlert.project_id == project_id)
                | (
                    (CostAlert.scope != SCOPE_PROJECT_TOKENS)
                    & (CostAlert.provider_name.in_(
                        [p for p in by_provider] or ["__none__"]
                    ))
                ),
            ).order_by(CostAlert.created_at)
        ).scalars().all()
    ]
    return {
        "project_id": str(project_id),
        "window": str(day),
        "source": "provider_usage ledger + cost_alerts (audited)",
        "totals": {
            "calls": total_calls,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "total_tokens": total_tokens,
            "cost_usd": _money(total_cost),
            "unpriced_calls": unpriced_calls,
            "unpriced_tokens": unpriced_tokens,
        },
        "by_provider": providers_out,
        "budgets": budgets,
        "alerts": alerts,
    }


def list_alerts(
    db: Session, *, project_id: uuid.UUID | None = None,
    scope: str | None = None, day: date | None = None, limit: int = 50,
) -> list[dict]:
    """Alerts, newest first.

    With ``project_id`` set, only that project's alerts (membership
    is enforced by the caller). Without it, only provider-scope
    alerts — project alerts never leak across projects.
    """
    query = select(CostAlert)
    if project_id is not None:
        query = query.where(CostAlert.project_id == project_id)
    else:
        query = query.where(CostAlert.scope != SCOPE_PROJECT_TOKENS)
    if scope is not None:
        if scope not in (SCOPE_PROJECT_TOKENS, SCOPE_PROVIDER_TOKENS, SCOPE_PROVIDER_COST):
            raise ValidationError(
                "scope must be one of 'project_tokens', "
                "'provider_tokens', 'provider_cost'"
            )
        query = query.where(CostAlert.scope == scope)
    if day is not None:
        query = query.where(CostAlert.window_date == day)
    query = query.order_by(CostAlert.created_at.desc()).limit(limit)
    return [alert_to_dict(a) for a in db.execute(query).scalars().all()]
