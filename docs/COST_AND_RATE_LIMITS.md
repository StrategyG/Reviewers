# Cost tracking & shared rate limiting (Fase 4 — R3.3 + R1.7)

Two halves of the same promise: **never a silent overspend, never a
hammered provider.**

- **R3.3 (cost tracking)** — every provider call is accounted in
  tokens *and* USD, budgets are enforced before the call, 80%/100%
  alerts are recorded, and an operator can read the spend per
  project from MCP tools.
- **R1.7 (shared rate limit)** — a Redis token bucket shared across
  all worker processes paces provider calls; a 429 from the provider
  is honoured with `Retry-After` (capped) or exponential backoff
  instead of an immediate retry.

Both are MCP-only surfaces: no REST endpoint, no UI. The autonomy
ceiling is unchanged (G-3): generation results stay DRAFT until a
human approves them; none of this auto-approves or auto-releases
anything.

## 1. Cost accounting (R3.3)

### Where the money is recorded

Every successful provider call writes one row in `provider_usage`
(migration `0a27331ba8b6`):

| Column | Meaning |
|---|---|
| `provider_name`, `model_name` | Adapter + model that were called |
| `prompt_tokens`, `completion_tokens`, `total_tokens` | From `ProviderResponse.usage` |
| `cost_usd` | `prompt * input_rate + completion * output_rate`, `NUMERIC(12,6)`, rounded to 6 decimals — or `NULL` when the model is unpriced (never an invented price) |
| `pricing_version` | Version of the price table that priced the call, or `NULL` when unpriced |

The row is written in its own transaction right after the call
(`generation_service._call_provider_with_retry`), so tokens are
accounted even if the generation that used them later fails. The
write never raises: a metering failure is logged, never fatal to the
generation.

### The price table

`app/infra/providers/pricing.json`, version `2026-12-02`
(a dated snapshot, not a live feed):

- **Gemini** — 2.5 Pro $1.25/$10.00, 2.5 Flash $0.30/$2.50,
  2.5 Flash-Lite $0.10/$0.40 per 1M input/output tokens
  (source: Google Gemini API pricing,
  `ai.google.dev/gemini-api/docs/pricing`).
- **openai_compatible** — gpt-4o $2.50/$10.00, gpt-4o-mini
  $0.15/$0.60, gpt-4.1 $2.00/$8.00, gpt-4.1-mini $0.40/$1.60,
  gpt-4.1-nano $0.10/$0.40 per 1M (source: OpenAI API pricing,
  `openai.com/api/pricing`).

Rates were cross-checked against multiple trackers in November 2026.
**Only standard input/output text-token rates are modelled.**
Cached input, audio, image, batch and long-context surcharges are
NOT modelled: calls using them are costed at the standard rates, so
the figure is a **lower bound** for those calls.

**Unpriced models.** A provider/model with no entry is recorded
with `cost_usd NULL`. In particular the Gemini adapter's default
model (`gemini-3.6-flash`) has **no verified public rate** — add its
rate once confirmed from Google's pricing page. Other vendors served
by the `openai_compatible` adapter (DeepSeek, Groq, OpenRouter,
local models) are likewise unpriced until their rates are added.

### Updating the prices

1. Edit `app/infra/providers/pricing.json` (or point
   `PROVIDER_PRICING_FILE` at a JSON file with the same schema:
   `{"version": "<date>", "currency": "USD", "prices": {"<provider>":
   {"<model>": {"input_usd_per_1m": <n>, "output_usd_per_1m": <n>}}}}`).
2. Bump `version` to the update date.
3. Restart the server and the worker (the table is loaded once per
   process and cached per path).

Validation is strict and loud: a malformed custom file (bad JSON,
missing `version`, a non-positive rate) raises `ValueError` at first
use; a missing custom file falls back to the bundled table with a
warning. A rate is never silently ignored.

## 2. Budgets (R3.3)

Three budget dimensions, all per **UTC day**, all fail-closed (a
breach refuses the call with `[rate_limited]` (429) **before** the
provider is called, and is audited as `RATE_LIMITED`):

| Dimension | Setting (env var) | Default | Scope |
|---|---|---|---|
| Per-project tokens | `MCP_PROVIDER_TOKENS_PER_DAY_PER_PROJECT` | 0 (off) | one project |
| Per-provider tokens | `MCP_PROVIDER_DAILY_BUDGETS_JSON` | `""` (off) | all projects, one provider |
| Per-provider cost (USD) | `MCP_PROVIDER_DAILY_BUDGETS_JSON` | `""` (off) | all projects, one provider |

Per-provider budgets are one JSON object:

```bash
MCP_PROVIDER_DAILY_BUDGETS_JSON='{"gemini": {"tokens": 100000, "cost_usd": 5.00},
                                  "openai_compatible": {"cost_usd": 2.50}}'
```

Each provider entry may carry `tokens` (positive integer),
`cost_usd` (positive number), or both; unknown keys, non-positive
values, or malformed JSON raise `ValueError` at first use — a typo'd
budget must not silently disable a limit. (The parsed budgets are
cached per process; a config change needs a restart.)

**Check order.** Before any provider call the engine checks, in
order: per-project token budget, then per-provider token budget,
then per-provider cost budget. The checks run at three points in
`generation_service` (`_generate_one`, the `generate_single`
pre-flight, `_generate_section`) and in the provider semantic-review
path of `validation_service` — so a refused generation is recorded
as a FAILED job with `error_code == "rate_limited"`, never lost,
and the provider is never called. The per-project check also runs
before adapter resolution, so an over-budget project is refused
even with no provider configured.

**Which scope was hit.** The audit event's `detail.scope` says
`project_tokens`, `provider_tokens`, or `provider_cost`, with
`detail.provider`, `detail.used`, and `detail.limit`.

## 3. Alerts (R3.3)

Thresholds are fixed at **80% and 100%** (`ALERT_THRESHOLDS` in
`app/services/cost_service.py`). After each accounted call the
engine compares the day totals before vs after that call, so each
threshold fires **once per UTC day per budget** — even a single call
that jumps from 0% to 100% fires both the 80% and the 100% alert.
Dedup is enforced by the unique index
`uq_cost_alerts_scope_window` on
`(scope, project_id, provider_name, threshold_percent, window_date)`
(`NULLS NOT DISTINCT`, so the provider-scope rows with
`project_id NULL` dedup correctly); a concurrent worker firing the
same alert loses the race and gets `None` back.

An alert is:

- one row in `cost_alerts` (scope, project or provider, threshold,
  `window_date`, `used_*` / `limit_*` snapshot at firing time), and
- one audit event `COST_ALERT` (standalone transaction,
  `entity_type="cost_alert"`, detail with scope/provider/threshold/
  window/used/limit/request_id).

There is **no other channel**: no email, no webhook, no push.
Operators read alerts with the `list_cost_alerts` MCP tool (below)
or by querying `cost_alerts` directly.

Alert evaluation never raises: if it fails, the generation that
already spent is unaffected (the failure is logged).

## 4. Reading the spend (R3.3)

Two new MCP tools, both **read** (`READ_ROLES`, any project member),
both at `1.0.0` (`stable`); 68 tools total.

### `get_cost_report(project_id, day=None)`

Cost report for one project, one UTC day (default: today).
Non-members get `[not_found]` (404), never another project's spend.
A bad `day` is refused with a `YYYY-MM-DD` message.

```json
{
  "project_id": "<uuid>",
  "day": "2026-12-02",
  "totals": {"calls": 12, "prompt_tokens": 8000, "completion_tokens": 4000,
             "total_tokens": 12000, "cost_usd": 0.042, "unpriced_calls": 1,
             "unpriced_tokens": 500},
  "by_provider": [{"provider": "gemini", "calls": 12, "total_tokens": 12000,
                   "cost_usd": 0.042,
                   "models": [{"model": "gemini-2.5-flash", "calls": 12, ...}]}],
  "by_model": [{"provider": "gemini", "model": "gemini-2.5-flash", ...}],
  "budgets": {
    "project_tokens": {"limit": 100000, "used": 12000, "percent": 12.0},
    "providers": {
      "gemini": {
        "tokens": {"limit": 100000, "used": 12000, "percent": 12.0},
        "cost_usd": {"limit": 5.0, "used": 0.042, "percent": 0.84}
      }
    }
  },
  "alerts": [{"scope": "provider_cost", "threshold_percent": 80, ...}]
}
```

`unpriced_calls` / `unpriced_tokens` are reported separately so an
operator can see how much spend has no price attached. `percent`
is `null` when a budget has no limit. The report is built from the
audited ledger (`provider_usage` + `cost_alerts` + audit events) —
there is no separate in-memory counter to drift.

### `list_cost_alerts(project_id=None, scope=None, day=None, limit=50)`

Alerts newest first. With `project_id` set, only that project's
alerts are returned (membership checked first); without it, only
provider-scope alerts are returned (project alerts never leak
across projects). `scope` filters to `project_tokens` /
`provider_tokens` / `provider_cost`. The response carries a
`summary` of `{scope:threshold%: count}`.

## 5. Shared rate limiting (R1.7)

### The bucket

`app/core/provider_rate_limit.py`. One Redis HASH per bucket
(`gde:provider:bucket:<provider>`, plus
`gde:provider:bucket:<provider>:project:<project_id>` when a
per-project bucket is configured), holding `tokens` + `updated_at`.
Refill is lazy — on every attempt the stored tokens are topped up
by `(now - updated_at) * refill`, capped at capacity. Consumption
is one optimistic transaction (WATCH/MULTI) over every bucket the
call needs: either all buckets lose their token or none does. No
Lua is used (`fakeredis` does not support `eval`; WATCH/MULTI is
verified to work).

Configure with one JSON object (env var
`MCP_PROVIDER_RATE_LIMITS_JSON`, `""` = no buckets):

```bash
MCP_PROVIDER_RATE_LIMITS_JSON='{"gemini": {"capacity": 10, "refill_per_second": 0.5,
  "per_project_capacity": 2, "per_project_refill_per_second": 0.1}}'
```

`capacity` and `refill_per_second` are positive numbers; the
per-project pair is both-or-neither; unknown keys and malformed
JSON raise `ValueError` at first use. A provider with no entry is
unthrottled. The per-project bucket is the fairness mechanism: one
project cannot starve the others by draining the shared provider
bucket.

**Fail-open by design (P4 philosophy).** With no Redis client, or
on any Redis error, the bucket allows the call (one warning per
process). A Redis outage must not take generation down — the
Postgres budgets in §2 are the hard stop that never fails open.

### Where the bucket is consulted

`generation_service._call_provider_with_retry` acquires one token
**before each attempt** (provider bucket, then per-project bucket).
If no token arrives within
`PROVIDER_RATE_LIMIT_MAX_WAIT_SECONDS` (default 30.0 s; 0 = do not
wait), the attempt raises a transient `ProviderError` with code
`provider_rate_limited` (429) and the job retries with backoff —
the provider is never called without a token. The semantic-review
path in `validation_service` acquires a token the same way before
calling the provider.

### 429 handling and backoff

Both adapters (`gemini`, `openai_compatible`) now map a provider
429 to `status_code=429` (5xx stays 503) and carry the provider's
`Retry-After` header (`parse_retry_after`: seconds, or an HTTP
date; `None` when absent/unparseable) on the error as
`retry_after_seconds`.

Between attempts `_call_provider_with_retry` sleeps
`provider_retry_delay(attempt, retry_after_seconds)`:

- provider `Retry-After` wins, capped at 60 s;
- otherwise exponential backoff from 0.5 s (`0.5 * 2**(attempt-1)`),
  capped at 30 s.

Previously attempts retried immediately, which re-triggered the
same 429. Non-transient errors still raise immediately with no
retry. (The job-level backoff `worker_backoff_seconds`, default
"5,15,45", still applies to redelivery of a failed run.)

## 6. What is deliberately NOT here

- **No Prometheus cost series.** The ledger + report already cover
  R3.3; an in-process metric would duplicate the ledger and could
  drift from it. Token/latency series from P5 are unchanged.
- **No alert channel beyond the audit log + `cost_alerts` table +
  MCP tool.** Email/webhook/push is a later decision, not smuggled
  in here.
- **No auto-action on alerts.** An alert never pauses, cancels, or
  throttles anything by itself; the hard stop is the budget, and
  the operator decides what to do about an 80% alert.
- **No live vendor verification.** Provider live remains
  NOT_VERIFIED (needs the operator's endpoint + model + key and a
  spend approval). All Fase 4 verification used the local stub /
  `LocalDraftGenerator`.

## 7. Operator runbook

**"How much did project X spend today?"**

```
get_cost_report {"project_id": "<uuid>"}
```

**"Which budgets are about to trip?"**

```
list_cost_alerts {}
```

(80% alerts are the early warning; 100% means the next call in
that dimension is refused.)

**"Why was my generation refused with `[rate_limited]`?"**

Check the audit trail (`export_audit_trail` or the `audit_events`
table): a `RATE_LIMITED` event whose `detail.scope` is
`project_tokens` / `provider_tokens` / `provider_cost` names the
dimension, the provider, `used`, and `limit`. The refused
generation is a FAILED job with `error_code == "rate_limited"` —
re-queue it (or wait for the next UTC day) after raising the
budget; the provider was never called for it.

**"A model shows up unpriced — what do I do?"**

`get_cost_report` shows it under `unpriced_calls`. Add the rate to
`app/infra/providers/pricing.json` (or `PROVIDER_PRICING_FILE`),
bump `version`, restart server + worker. Past calls stay unpriced
(the price is snapshotted per call); only new calls pick the rate
up.

**"The provider is 429-ing us — what do I tune?"**

- Short term: lower `refill_per_second` / `capacity` in
  `MCP_PROVIDER_RATE_LIMITS_JSON` so workers pace themselves
  below the vendor's limit (restart needed — the config is cached
  per process).
- The 80%/100% provider alerts tell you whether the spend budget
  or the rate is the binding constraint.

**"Redis is down — are we still generating?"**

Yes, fail-open: the bucket allows calls and logs one warning per
process. The Postgres budgets still enforce the hard stop. Restore
Redis to get pacing back.

## 8. Verification (Fase 4)

- New tests: `tests/test_fase4_cost_tracking.py` (25 tests: price
  table, ledger cost, budget parse + enforcement, alerts 80%/100%
  + dedup, provider-budget end-to-end refusal with the stub
  adapter, both MCP tools) and `tests/test_fase4_rate_limit.py`
  (22 tests: `parse_retry_after`, `provider_retry_delay`, bucket
  capacity/refill/sharing/fairness/fail-open, `acquire_provider_slot`
  wait/give-up, adapter 429 + `Retry-After`, backoff + bucket gate
  in `_call_provider_with_retry`). New tests alone: **47 passed, 0
  failed**. Full suite on the branch: **489 passed, 1 skipped,
  0 failed** (984.49 s) — main's 442 + 47 new.
- Live smoke `~/workspace/gde-smoke/gde-fase4-live-smoke.py` (21 checks):
  **21/21 passed** — real API + worker + Redis + stub OpenAI-compatible
  provider; one stub call costs exactly $0.020000 (flow A: two calls =
  $0.04, the third refused on the provider cost budget); token-budget
  flow likewise (42 tokens total); two independent Redis clients share
  one bucket.
- Live vendor: NOT_VERIFIED (stub only).
