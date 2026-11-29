"""Tests for the Redis-backed MCP event store (P1).

Uses fakeredis' async client, pointed at the store through its
``redis_url`` — no real Redis involved. The store is best-effort:
with no Redis it degrades to synthetic ids / no replay instead of
raising, and that fallback is tested too.
"""

from __future__ import annotations

import asyncio

import fakeredis.aioredis
import pytest
from mcp.types import JSONRPCMessage, JSONRPCNotification, Notification

from app.mcp.event_store import RedisEventStore


def _msg(text: str) -> JSONRPCMessage:
    return JSONRPCMessage(
        JSONRPCNotification(
            jsonrpc="2.0",
            method="notifications/message",
            params={"level": "info", "data": {"text": text}},
        )
    )


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def fake_redis():
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


@pytest.fixture
def store(fake_redis):
    s = RedisEventStore(redis_url="redis://unused/0")
    s._client = fake_redis
    return s


def test_store_and_replay_in_order(store):
    async def _body():
        stream = "stream-1"
        id1 = await store.store_event(stream, _msg("one"))
        id2 = await store.store_event(stream, _msg("two"))
        id3 = await store.store_event(stream, _msg("three"))
        assert str(id1) != str(id2) != str(id3)
        assert str(id1).startswith("stream-1:")

        seen = []

        async def _send(message):
            seen.append(message)

        replayed = await store.replay_events_after(id1, _send)
        assert replayed == "stream-1"
        # The SDK's callback contract is EventMessage (message +
        # original event id), not a bare JSONRPCMessage: the
        # transport's _create_event_data reads .message and
        # .event_id. Passing the bare message made the live replay
        # fail silently (live smoke, 29 Nov 2026).
        assert [m.message.root.params["data"]["text"] for m in seen] == [
            "two", "three"]
        assert [m.event_id for m in seen] == [str(id2), str(id3)]

        seen.clear()
        replayed = await store.replay_events_after(id3, _send)
        assert replayed is None  # nothing after the last event
        assert seen == []

    _run(_body())


def test_replay_unknown_or_synthetic_id_returns_none(store):
    async def _body():
        seen = []

        async def _send(message):
            seen.append(message)

        assert await store.replay_events_after("no-such-stream:123-0", _send) is None
        assert await store.replay_events_after("stream-1:local-abc", _send) is None
        assert await store.replay_events_after("garbage-no-colon", _send) is None
        assert seen == []

    _run(_body())


def test_store_caps_stream_length():
    async def _body():
        fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
        s = RedisEventStore(redis_url="redis://unused/0", max_events=5)
        s._client = fake
        for i in range(8):
            await s.store_event("capped", _msg(f"m{i}"))
        assert await fake.xlen("mcp:events:stream:capped") == 5
        # Only the last 5 survive.
        seen = []

        async def _send(message):
            seen.append(message.message.root.params["data"]["text"])

        entries = await fake.xrange("mcp:events:stream:capped", min="-", max="+")
        first_id = entries[0][0]
        await s.replay_events_after(f"capped:{first_id}", _send)
        assert seen == ["m4", "m5", "m6", "m7"]

    _run(_body())


def test_no_redis_degrades_instead_of_raising():
    async def _body():
        s = RedisEventStore(redis_url=None)
        event_id = await s.store_event("s1", _msg("x"))
        assert str(event_id).startswith("s1:local-")
        seen = []

        async def _send(message):
            seen.append(message)

        assert await s.replay_events_after(event_id, _send) is None
        assert seen == []

    _run(_body())


def test_unreachable_redis_degrades_instead_of_raising():
    async def _body():
        # A real client pointed at a dead port: every command fails.
        s = RedisEventStore(redis_url="redis://127.0.0.1:6399/0")
        event_id = await s.store_event("s1", _msg("x"))
        assert str(event_id).startswith("s1:local-")
        seen = []

        async def _send(message):
            seen.append(message)

        assert await s.replay_events_after("s1:1700000000000-0", _send) is None
        assert seen == []
        await s.close()

    _run(_body())
