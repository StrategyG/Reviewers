"""Fase 4 (R1.7): shared Redis token bucket, Retry-After parsing,
provider backoff, and 429 handling in the adapters.

The bucket is tested against fakeredis (``fake_redis``) — the same
fixture the worker redelivery tests use — and the live smoke
re-checks sharing between two real Redis clients.
"""
from __future__ import annotations

import json
import time
from email.utils import formatdate
from unittest import mock

import httpx
import pytest

from app.core.config import settings
from app.core.provider_rate_limit import (
    RedisTokenBucket,
    acquire_provider_slot,
    get_rate_limit_config,
    provider_retry_delay,
    reset_rate_limit_config,
)
from app.domain.errors import ProviderError
from app.infra.providers.base import parse_retry_after
from app.infra.providers.gemini import GeminiAdapter
from app.infra.providers.openai_compatible import OpenAICompatibleAdapter
from app.services.generation_service import _call_provider_with_retry
from tests.test_provider_gemini import _adapter as _gemini_adapter, _ok_handler
from tests.test_provider_openai_compatible import (
    _adapter as _oc_adapter,
    _ok_handler as _oc_handler,
)
from tests.test_worker_redelivery import fake_redis

__all__ = ["fake_redis"]


# --- parse_retry_after -------------------------------------------------------

def test_parse_retry_after_seconds():
    assert parse_retry_after({"Retry-After": "120"}) == 120.0
    assert parse_retry_after({"retry-after": "0"}) == 0.0
    assert parse_retry_after({"Retry-After": "garbage"}) is None
    assert parse_retry_after({"Retry-After": "-5"}) == 0.0  # clamped: retry now
    assert parse_retry_after({}) is None
    assert parse_retry_after(None) is None


def test_parse_retry_after_http_date():
    future = formatdate(time.time() + 3600, usegmt=True)
    value = parse_retry_after({"Retry-After": future})
    assert value is not None
    assert 3590 < value < 3600
    past = formatdate(time.time() - 60, usegmt=True)
    assert parse_retry_after({"Retry-After": past}) == 0.0


# --- provider_retry_delay ----------------------------------------------------

def test_provider_retry_delay_exponential_capped():
    assert provider_retry_delay(attempt=1, retry_after_seconds=None) == 0.5
    assert provider_retry_delay(attempt=2, retry_after_seconds=None) == 1.0
    assert provider_retry_delay(attempt=3, retry_after_seconds=None) == 2.0
    assert provider_retry_delay(attempt=10, retry_after_seconds=None) == 30.0


def test_provider_retry_delay_retry_after_wins_capped():
    assert provider_retry_delay(attempt=1, retry_after_seconds=5.0) == 5.0
    assert provider_retry_delay(attempt=1, retry_after_seconds=120.0) == 60.0
    assert provider_retry_delay(attempt=1, retry_after_seconds=-3.0) == 0.0  # clamped: retry now


# --- rate-limit config ---------------------------------------------------------

def test_get_rate_limit_config_empty(monkeypatch):
    monkeypatch.setattr(settings, "mcp_provider_rate_limits_json", "")
    reset_rate_limit_config()
    assert get_rate_limit_config() == {}


def test_get_rate_limit_config_valid(monkeypatch):
    monkeypatch.setattr(
        settings, "mcp_provider_rate_limits_json",
        '{"gemini": {"capacity": 5, "refill_per_second": 0.5, '
        '"per_project_capacity": 2, "per_project_refill_per_second": 0.2}}')
    reset_rate_limit_config()
    cfg = get_rate_limit_config()
    assert cfg["gemini"]["capacity"] == 5
    assert cfg["gemini"]["refill_per_second"] == 0.5
    assert cfg["gemini"]["per_project_capacity"] == 2
    assert cfg["gemini"]["per_project_refill_per_second"] == 0.2


def test_get_rate_limit_config_malformed(monkeypatch):
    for bad in ('{oops', '[]',
                '{"g": {"capacity": 0, "refill_per_second": 1}}',
                '{"g": {"capacity": 1, "refill_per_second": 0}}',
                '{"g": {"capacity": 1, "refill_per_second": 1, '
                '"per_project_capacity": 1}}',
                '{"g": {"capacity": 1, "refill_per_second": 1, '
                '"per_project_refill_per_second": 1}}',
                '{"g": {"capacity": 1, "refill_per_second": 1, "extra": 1}}'):
        monkeypatch.setattr(settings, "mcp_provider_rate_limits_json", bad)
        reset_rate_limit_config()
        with pytest.raises(ValueError):
            get_rate_limit_config()


# --- shared token bucket -------------------------------------------------------

def test_bucket_capacity_enforced(fake_redis):
    bucket = RedisTokenBucket()
    acquire = lambda **kw: bucket.try_acquire(
        fake_redis, provider="gemini", **kw)
    assert acquire(capacity=2, refill_per_second=0, tokens=1) == (True, 0.0)
    assert acquire(capacity=2, refill_per_second=0, tokens=1) == (True, 0.0)
    ok, wait = acquire(capacity=2, refill_per_second=0, tokens=1)
    assert ok is False
    assert wait is None  # no refill configured: never recovers


def test_bucket_refills_over_time(fake_redis):
    bucket = RedisTokenBucket()
    assert bucket.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=10, tokens=1) == (True, 0.0)
    ok, _ = bucket.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=10, tokens=1)
    assert ok is False
    time.sleep(0.15)
    assert bucket.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=10, tokens=1) == (True, 0.0)


def test_bucket_shared_across_clients(fake_redis):
    # Two bucket objects on the same Redis: the second process sees
    # the first process's consumption (shared state lives in Redis).
    first = RedisTokenBucket()
    second = RedisTokenBucket()
    assert first.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=0, tokens=1) == (True, 0.0)
    ok, _ = second.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=0, tokens=1)
    assert ok is False


def test_bucket_per_project_fairness(fake_redis):
    bucket = RedisTokenBucket()

    def acquire(project_id):
        return bucket.try_acquire(
            fake_redis, provider="gemini", project_id=project_id,
            capacity=10, refill_per_second=100,
            per_project_capacity=1, per_project_refill_per_second=100,
            tokens=1)

    assert acquire("project-a") == (True, 0.0)
    ok, _ = acquire("project-a")
    assert ok is False  # project A exhausted its own bucket
    assert acquire("project-b") == (True, 0.0)


def test_bucket_fail_open_without_redis():
    bucket = RedisTokenBucket()
    assert bucket.try_acquire(
        None, provider="gemini", capacity=1,
        refill_per_second=1, tokens=1) == (True, 0.0)


def test_acquire_provider_slot_unconfigured(monkeypatch):
    monkeypatch.setattr(settings, "mcp_provider_rate_limits_json", "")
    reset_rate_limit_config()
    sleeps = []
    assert acquire_provider_slot(
        provider_name="gemini", project_id="p1", client=None,
        max_wait_seconds=1.0,
        sleep=lambda s: sleeps.append(s)) is True
    assert sleeps == []


def test_acquire_provider_slot_waits_then_gives_up(fake_redis, monkeypatch):
    monkeypatch.setattr(
        settings, "mcp_provider_rate_limits_json",
        '{"gemini": {"capacity": 1, "refill_per_second": 0.001}}')
    monkeypatch.setattr(settings, "provider_rate_limit_max_wait_seconds", 0.25)
    reset_rate_limit_config()
    bucket = RedisTokenBucket()
    assert bucket.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=0.001, tokens=1) == (True, 0.0)
    # The injected sleep is a recorder, not a real wait: advance a
    # fake monotonic clock with it, or the wait loop would spin
    # forever (no real time passes).
    clock = [0.0]
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    assert acquire_provider_slot(
        provider_name="gemini", project_id="p1", client=fake_redis,
        sleep=fake_sleep) is False
    assert sleeps == [0.25]
    assert sum(sleeps) <= 0.3


def test_acquire_provider_slot_zero_wait_fails_fast(fake_redis, monkeypatch):
    monkeypatch.setattr(
        settings, "mcp_provider_rate_limits_json",
        '{"gemini": {"capacity": 1, "refill_per_second": 0.001}}')
    reset_rate_limit_config()
    bucket = RedisTokenBucket()
    assert bucket.try_acquire(
        fake_redis, provider="gemini", capacity=1,
        refill_per_second=0.001, tokens=1) == (True, 0.0)
    sleeps = []
    assert acquire_provider_slot(
        provider_name="gemini", project_id="p1", client=fake_redis,
        max_wait_seconds=0.0,
        sleep=lambda s: sleeps.append(s)) is False
    assert sleeps == []


# --- adapters: 429 carries Retry-After -----------------------------------------

def test_gemini_429_carries_retry_after(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    handler, _ = _ok_handler(
        payload={"error": {"message": "quota"}}, status=429)
    adapter = _gemini_adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hello.")
    err = excinfo.value
    assert err.transient is True
    assert err.status_code == 429


def test_gemini_429_retry_after_header_parsed(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429, json={"error": {"message": "quota"}},
            headers={"Retry-After": "7"})

    adapter = _gemini_adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hello.")
    assert excinfo.value.retry_after_seconds == 7.0
    assert excinfo.value.status_code == 429


def test_gemini_500_still_transient_without_retry_after(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    handler, _ = _ok_handler(
        payload={"error": {"message": "boom"}}, status=500)
    adapter = _gemini_adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hello.")
    assert excinfo.value.transient is True
    assert excinfo.value.status_code == 503
    assert excinfo.value.retry_after_seconds is None


def test_openai_429_carries_retry_after(monkeypatch):
    handler, _ = _oc_handler(payload={"error": {"message": "quota"}}, status=429)
    adapter = _oc_adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hello.")
    assert excinfo.value.transient is True
    assert excinfo.value.status_code == 429
    assert excinfo.value.code == "provider_error"


# --- _call_provider_with_retry: bucket gate + backoff -------------------------

class _StubAdapter:
    def __init__(self, plan):
        self.plan = list(plan)
        self.calls = 0
        self.provider_name = "stub"
        self.model_name = "stub-model"

    def generate(self, prompt, *, parameters=None):
        self.calls += 1
        step = self.plan.pop(0)
        if isinstance(step, ProviderError):
            raise step
        return step


class _FakeJob:
    def __init__(self, max_attempts=3):
        self.id = "job-1"
        self.project_id = "project-1"
        self.status = None
        self.max_attempts = max_attempts
        self.attempts = 0
        self.error = None
        self.error_code = None


class _FakeResponse:
    def __init__(self, content="ok"):
        self.content = content
        self.usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        self.provider_name = "stub"
        self.model_name = "stub-model"


def _retry_setup(monkeypatch):
    """Monkeypatch the seams _call_provider_with_retry uses."""
    from app.services import generation_service as gen

    monkeypatch.setattr(
        gen, "acquire_provider_slot", lambda *a, **k: True)
    monkeypatch.setattr(
        gen.provider_usage, "record_provider_usage",
        lambda *a, **k: True)


def _transient(retry_after=None, status_code=429):
    return ProviderError(
        "rate limited", code="provider_rate_limited", transient=True,
        status_code=status_code, retry_after_seconds=retry_after)


def test_call_provider_with_retry_backoff_respects_retry_after(monkeypatch):
    adapter = _StubAdapter([
        _transient(retry_after=7.0),
        _transient(retry_after=None),
        _FakeResponse("ok"),
    ])
    _retry_setup(monkeypatch)
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    job = _FakeJob(max_attempts=3)
    out = _call_provider_with_retry(
        adapter, "prompt", parameters={}, job=job, db=mock.Mock())
    assert out.content == "ok"
    assert adapter.calls == 3
    assert job.attempts == 3
    assert sleeps == [7.0, 1.0]  # Retry-After first, then 0.5 * 2**1


def test_call_provider_with_retry_bucket_gate_blocks_call(monkeypatch):
    from app.services import generation_service as gen

    adapter = _StubAdapter([_FakeResponse("ok")])
    monkeypatch.setattr(
        gen, "acquire_provider_slot", lambda *a, **k: False)
    monkeypatch.setattr(
        gen.provider_usage, "record_provider_usage",
        lambda *a, **k: True)
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    job = _FakeJob(max_attempts=2)
    with pytest.raises(ProviderError) as excinfo:
        _call_provider_with_retry(
            adapter, "prompt", parameters={}, job=job, db=mock.Mock())
    assert excinfo.value.code == "provider_rate_limited"  # the bucket gate's own code
    assert adapter.calls == 0  # provider never called
    assert sleeps == [0.5]  # one backoff between the two attempts


def test_call_provider_with_retry_non_transient_no_retry(monkeypatch):
    adapter = _StubAdapter([
        ProviderError("fatal", code="provider_error", transient=False)])
    _retry_setup(monkeypatch)
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    job = _FakeJob(max_attempts=3)
    with pytest.raises(ProviderError):
        _call_provider_with_retry(
            adapter, "prompt", parameters={}, job=job, db=mock.Mock())
    assert adapter.calls == 1
    assert sleeps == []
