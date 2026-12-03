"""Application configuration.

Reads settings from environment variables / .env (see .env.example).
Secrets are never hard-coded and never logged.
"""

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "change-me-in-env"
# Minimum effective signing-key length enforced in production (M1).
MIN_PRODUCTION_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """Runtime settings for the Generative Document Engine."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_secret_key: str = DEFAULT_SECRET_KEY  # overridden by APP_SECRET_KEY in .env
    # Application version stamped on every export manifest (spec 11)
    # and reported by GET /api/v1/ops/status (Fase 5, D27).
    app_version: str = "0.5.0"
    database_url: str = "postgresql+psycopg://gde_app@localhost:5432/gde"

    # --- Auth (Fase 1) ---
    # JWT signing key defaults to APP_SECRET_KEY; override with JWT_SECRET_KEY
    # to rotate independently.
    jwt_secret_key: str | None = None
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 1440  # 24 hours

    # --- Source storage (Fase 1) ---
    storage_dir: str = "storage"  # local storage adapter root (gitignored)
    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB per uploaded source file

    # --- Google Drive export sync ---
    # When BOTH are set, every created export package is also uploaded
    # to this Drive folder (service-account credentials; the folder
    # must be shared with the service account's email). When either
    # is unset, exports stay local-only — no behaviour change.
    # The credential file is a service-account JSON key; it is read
    # from disk at upload time and never logged or stored in the DB.
    # drive_upload_on_export=False keeps the local export but skips
    # the automatic upload (manual upload via MCP still works).
    drive_service_account_file: str | None = None
    drive_folder_id: str | None = None
    drive_upload_on_export: bool = True

    @property
    def drive_enabled(self) -> bool:
        """True when a Drive upload target is fully configured."""
        return bool(
            (self.drive_service_account_file or "").strip()
            and (self.drive_folder_id or "").strip()
        )

    # --- AI provider (Fase 3) ---
    # No provider is configured by default (spec section 0.6). When
    # unset, provider-engine generation fails with a clear
    # provider_not_configured error; the local template-draft engine
    # (engine='template') works without any provider.
    ai_provider: str | None = None
    ai_model: str | None = None
    # Gemini API key (Item 1 roadmap: real Gemini provider adapter).
    # Read from GEMINI_API_KEY first, falling back to GOOGLE_API_KEY
    # (the same key Google AI Studio issues). Never logged, never sent
    # as a URL query parameter — the adapter sends it only as the
    # ``x-goog-api-key`` header. Unset means the gemini provider is
    # not configured (generation/validation via provider fail with
    # provider_not_configured, never with mock content).
    gemini_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    # Base URL for the Gemini API. Default is the real Google endpoint;
    # override ONLY to point the adapter at a local stub server for
    # live smoke tests (GEMINI_API_BASE_URL). Never set in production.
    gemini_api_base_url: str = "https://generativelanguage.googleapis.com"
    # Generic OpenAI-compatible provider API key (Fase 1 / G-1:
    # universal provider — user decision 2 Des 2026: the API does not
    # have to be Gemini). One key works with any OpenAI-compatible
    # endpoint: OpenAI, DeepSeek, Groq, OpenRouter, Together, Mistral,
    # or a local Ollama / vLLM / LM Studio server. Never logged, never
    # sent as a URL query parameter — the adapter sends it only as the
    # ``Authorization: Bearer`` header. Unset means the
    # openai_compatible provider is not configured (generation via
    # provider fails with provider_not_configured, never with mock
    # content). A local server may accept any non-empty value (or
    # none at all — but the adapter still requires the setting to be
    # present, so set a placeholder for keyless local servers).
    openai_compat_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_COMPAT_API_KEY"),
    )
    # Base URL for the OpenAI-compatible API. Default is the real
    # OpenAI endpoint; override to point the adapter at any other
    # vendor or a local server (OPENAI_COMPAT_BASE_URL). The adapter
    # appends ``/chat/completions``. No trailing-slash handling is
    # needed from the caller — the adapter strips it.
    openai_compat_base_url: str = "https://api.openai.com/v1"
    # Bounded retry for transient provider errors only (spec 7/14).
    generation_max_attempts: int = 3

    # --- Batch worker queue (Item A roadmap) ---
    # Redis URL for the background batch worker. When unset (the
    # default) — or when Redis is unreachable — batch generation runs
    # synchronously in-process exactly as before (fallback, no
    # behaviour change). When set and reachable, a new batch job is
    # created QUEUED and its id is pushed onto ``redis_queue_key``;
    # ``python -m app.worker`` pops it and runs the job.
    # Single-document generation is async-first too (P3): with a
    # queue available it returns a QUEUED batch job for the one node;
    # otherwise it runs synchronously in-process behind the
    # ``mcp_sync_generation_timeout_seconds`` guard, which returns
    # the still-RUNNING job instead of blocking past the timeout.
    # Callers that need the revision in the same call (REST,
    # self-validation, provider feedback) pass run_async=False.
    redis_url: str | None = None
    redis_queue_key: str = "gde:jobs:queue"
    # Sorted set holding delayed worker retries: member = job id,
    # score = epoch seconds when the job becomes eligible again
    # (``job_queue.schedule_retry`` / ``promote_due_retries``).
    redis_retry_key: str = "gde:jobs:retry"
    # Worker-level redelivery: max delivery attempts for one job
    # (distinct from ``generation_max_attempts``, which bounds
    # provider-call retries inside a single delivery). After the last
    # attempt fails the job goes to the dead-letter queue — never an
    # automatic retry from there; only a human requeues it.
    worker_max_attempts: int = 3
    # Backoff between worker delivery attempts, comma-separated
    # seconds: delay after failure #k (1-based, k < max attempts) is
    # backoff[k-1]. Default 5/15/45: after the 1st failure wait 5s,
    # after the 2nd wait 15s; the 3rd entry applies if
    # ``worker_max_attempts`` is raised above 3.
    worker_backoff_seconds: str = "5,15,45"
    # A RUNNING job untouched longer than this is presumed orphaned by
    # A RUNNING job untouched for this long is presumed orphaned by
    # a worker that died mid-job. The R1.6 watchdog loop (started by
    # ``python -m app.worker``) reconciles it automatically once it
    # is this stale — retry with backoff, or dead-letter when its
    # attempts are exhausted; the manual ``worker reconcile`` command
    # does the same on demand.
    worker_stale_running_minutes: int = 15
    # R1.6 watchdog loop: how often the worker sweeps for stale
    # RUNNING jobs and promotes due retries (``--watchdog-interval``
    # is not a CLI flag; set WORKER_WATCHDOG_INTERVAL_SECONDS to
    # change it, e.g. a few seconds in a live smoke test).
    worker_watchdog_interval_seconds: float = 60.0
    # Worker concurrency (R1.1): how many jobs one ``python -m
    # app.worker`` process runs at once (``--concurrency`` overrides
    # this). 1 is the historical single-job behaviour; raise it for
    # an I/O-bound provider workload, or run several worker processes
    # instead — both are safe once claiming is atomic in PostgreSQL
    # (see ``generation_service.claim_job_for_worker``). Per-project
    # fairness is structural (round-robin over per-project queues),
    # not a separate knob.
    worker_concurrency: int = 1

    @property
    def worker_backoff(self) -> tuple[int, ...]:
        """Parsed ``worker_backoff_seconds`` (at least one entry)."""
        values = tuple(int(p.strip()) for p in self.worker_backoff_seconds.split(",") if p.strip())
        return values or (5,)

    # --- Seed admin (Fase 1) ---
    # Read by `python -m app.scripts.seed_admin`. Never hard-code here.
    gde_admin_email: str | None = None
    gde_admin_password: str | None = None

    # --- MCP rate limits + provider quotas (P4) ---
    # Per-hour tool-call limits, enforced on the MCP server (both
    # transports) with a shared Redis counter (minimal slice of
    # ROADMAP R1.7). A limit <= 0 disables that check. Without
    # REDIS_URL the checks fail open (allowed, warned once per
    # process) — the hard stop that never fails open is the
    # provider-token budget below, which lives in Postgres.
    mcp_tool_calls_per_hour_per_user: int = 600
    mcp_tool_calls_per_hour_per_project: int = 1200
    # Daily provider-token budget per project (UTC day), enforced
    # before every provider call (minimal slice of ROADMAP R3.3).
    # 0 (default) = unlimited. Counts prompt + completion tokens
    # from the recorded usage rows (``provider_usage``).
    mcp_provider_tokens_per_day_per_project: int = 0
    # Fase 4 (R3.3): price table for per-call cost accounting.
    # None (default) = the bundled ``app/infra/providers/pricing.json``
    # (a dated snapshot of vendor list prices — see that file and
    # ``docs/COST_AND_RATE_LIMITS.md``). Point at a JSON file with the
    # same schema to price other models/vendors or correct a rate.
    provider_pricing_file: str | None = None
    # Fase 4 (R3.3): per-provider DAILY budgets (UTC day), enforced
    # before every provider call, next to the per-project token
    # budget above. JSON object: {"<provider>": {"tokens": <int>,
    # "cost_usd": <number>}} — either key optional, absent = unlimited
    # for that dimension. "" (default) = no per-provider budgets.
    # A breach refuses with rate_limited (429) and is audited, the
    # same as the project budget. Malformed JSON fails loudly at
    # first use (a typo'd budget must not silently disable a limit).
    mcp_provider_daily_budgets_json: str = ""
    # Fase 4 (R1.7): shared provider rate limits — one Redis token
    # bucket per provider (+ one per project per provider for
    # fairness), enforced before every provider call in the worker
    # path. JSON object: {"<provider>": {"capacity": <number>,
    # "refill_per_second": <number>, "per_project_capacity":
    # <number>, "per_project_refill_per_second": <number>}} —
    # per_project_* optional (omit = no per-project bucket). A
    # provider with no entry is unthrottled. "" (default) = no
    # buckets. Without REDIS_URL the buckets fail open (allowed,
    # warned once per process) — the Postgres budgets above are the
    # hard stop that never fails open.
    mcp_provider_rate_limits_json: str = ""
    # Fase 4 (R1.7): longest a provider call waits for a bucket token
    # before giving up with a transient provider_rate_limited error
    # (the job then retries with backoff). 0 = do not wait at all.
    provider_rate_limit_max_wait_seconds: float = 30.0
    # P3: synchronous generations (a single-document call, or the
    # no-Redis fallback of a batch / long-document run) execute in a
    # worker thread and are waited on for at most this many seconds.
    # Past the timeout the call returns the still-RUNNING job with
    # ``parameters.backgrounded=true`` instead of blocking the
    # transport past its timeout; the thread finishes the job
    # in-process and the caller polls ``get_job`` for the result.
    # 0 means "do not wait at all" (the call always returns
    # backgrounded) — a smoke-test lever, not a production value.
    mcp_sync_generation_timeout_seconds: int = 120

    # --- MCP server (stdio transport) ---
    # The single user the MCP server acts as. The server fails fast at
    # startup when unset or when no such user exists in the database.
    # Every MCP action is recorded in the audit log as this user, and
    # the user's project roles are enforced exactly like the REST API.
    # NOTE: the env var is GDE_MCP_USER_EMAIL (validation_alias) —
    # pydantic-settings would otherwise look for MCP_USER_EMAIL.
    mcp_user_email: str | None = Field(default=None, validation_alias="GDE_MCP_USER_EMAIL")

    # --- MCP streamable-HTTP transport (app/mcp/http.py) ---
    # Hosts the DNS-rebinding protection of the MCP streamable-HTTP
    # transport accepts (Host header allowlist). The SDK compares the
    # Host header EXACTLY (including port), so each loopback host is
    # listed both bare and with a wildcard port ("host:*" matches any
    # port on that host — without it a real client on 127.0.0.1:8123
    # gets 421 Misdirected Request; found by the live smoke test,
    # 29 Nov 2026). "testserver" is the host Starlette's TestClient
    # sends; no production deployment answers as "testserver", so
    # listing it does not weaken the protection for real hosts.
    # Override with MCP_ALLOWED_HOSTS (JSON list) when serving under
    # a public hostname.
    mcp_allowed_hosts: list[str] = [
        "localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "testserver",
    ]

    @property
    def jwt_key(self) -> str:
        return self.jwt_secret_key or self.app_secret_key

    @model_validator(mode="after")
    def _fail_fast_on_weak_production_secret(self) -> "Settings":
        """Fail fast at startup (M1): in production the effective
        signing key (JWT_SECRET_KEY, else APP_SECRET_KEY) must not be
        the shipped default and must be at least
        MIN_PRODUCTION_SECRET_LENGTH characters. Development keeps the
        default so local work still boots; rotate with
        ``openssl rand -hex 32`` and set APP_SECRET_KEY (see README)."""
        if self.app_env.strip().lower() == "production":
            validate_production_secret(self.jwt_key)
        return self


def validate_production_secret(effective_key: str) -> None:
    """Raise ValueError when a production signing key is unsafe.

    Kept as a free function so the app lifespan (app/main.py) can
    re-check it at startup even if settings were constructed before
    the environment changed.
    """
    if effective_key == DEFAULT_SECRET_KEY:
        raise ValueError(
            "refusing to start in production: APP_SECRET_KEY is still the "
            "default 'change-me-in-env'. Set APP_SECRET_KEY (or "
            "JWT_SECRET_KEY) to a random secret of at least "
            f"{MIN_PRODUCTION_SECRET_LENGTH} characters; generate one with "
            "'openssl rand -hex 32' and rotate it as described in the README."
        )
    if len(effective_key) < MIN_PRODUCTION_SECRET_LENGTH:
        raise ValueError(
            "refusing to start in production: the effective signing key "
            "(JWT_SECRET_KEY or APP_SECRET_KEY) is shorter than "
            f"{MIN_PRODUCTION_SECRET_LENGTH} characters "
            f"({len(effective_key)} given). Set a random secret of at least "
            f"{MIN_PRODUCTION_SECRET_LENGTH} characters; generate one with "
            "'openssl rand -hex 32'."
        )


settings = Settings()
