from collections.abc import AsyncIterator
import os
from pathlib import Path
import uuid

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_outbox_publisher, get_redis_client
from app.core.config import Settings
from app.db.base import Base
from app.db.models import OutboxEvent
from app.db.session import get_db_session
from app.main import create_app


class FakeRedis:
    def __init__(self, healthy: bool = True, fail_xadd: bool = False, stream_len_override: int | None = None) -> None:
        self.healthy = healthy
        self.fail_xadd = fail_xadd
        self.stream_len_override = stream_len_override
        self.stream_entries: list[tuple[str, dict]] = []

    async def xlen(self, _name: str) -> int:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        if self.stream_len_override is not None:
            return self.stream_len_override
        return len(self.stream_entries)

    async def xinfo_groups(self, _name: str) -> list[dict]:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        lag = self.stream_len_override if self.stream_len_override is not None else len(self.stream_entries)
        return [{"name": "voiceguard-evaluators", "pending": 0, "lag": lag}]

    async def ping(self) -> bool:
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        return True

    async def xadd(self, name: str, fields: dict, maxlen: int | None = None, approximate: bool = True) -> str:
        if self.fail_xadd:
            raise ConnectionError("Redis XADD failed")
        msg_id = f"{len(self.stream_entries) + 1}-0"
        self.stream_entries.append((name, fields))
        return msg_id

    async def aclose(self) -> None:
        return None


class RecordingPublisher:
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.published: list[OutboxEvent] = []

    async def publish(self, event: OutboxEvent) -> str:
        if self.should_fail:
            raise RuntimeError("Simulated broker publish failure")
        self.published.append(event)
        return f"msg-{len(self.published)}"


@pytest.fixture
async def db_engine(tmp_path: Path):
    test_db_url = os.getenv("TEST_DATABASE_URL")
    if test_db_url:
        engine = create_async_engine(test_db_url, echo=False)
    else:
        db_file = tmp_path / f"voiceguard_test_{uuid.uuid4().hex}.sqlite"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _conn_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    async with engine.begin() as conn:
        if test_db_url:
            await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def session_factory(db_engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest.fixture
async def db_session(session_factory) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def recording_publisher() -> RecordingPublisher:
    return RecordingPublisher()


@pytest.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
    fake_redis: FakeRedis,
    recording_publisher: RecordingPublisher,
) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        database_url="sqlite+aiosqlite:///unused.db",
        max_payload_bytes=32_768,
        max_transcript_segments=50,
    )
    app = create_app(settings=settings, redis_client=fake_redis)

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_redis_client] = lambda: fake_redis
    app.dependency_overrides[get_outbox_publisher] = lambda: recording_publisher

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


def make_valid_call_payload(**overrides) -> dict:
    payload = {
        "external_call_id": "ext-call-001",
        "agent_id": "agent-loan-01",
        "source_id": "twilio-prod-us",
        "started_at": "2026-12-03T10:00:00Z",
        "ended_at": "2026-12-03T10:02:00Z",
        "consent_metadata": {
            "recording_consent": True,
            "consent_captured_at": "2026-12-03T10:00:01Z",
            "jurisdiction": "US-CA",
        },
        "segments": [
            {
                "sequence_number": 0,
                "speaker": "AGENT",
                "timestamp_ms": 100,
                "text": "Hello, this call is being recorded. How can I help you today?",
            },
            {
                "sequence_number": 1,
                "speaker": "USER",
                "timestamp_ms": 3400,
                "text": "I want to check my loan balance.",
            },
        ],
    }
    payload.update(overrides)
    return payload
