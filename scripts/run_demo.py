"""End-to-end sample workflow script for VoiceGuard.

Supports:
  --in-process : Runs against an isolated temporary SQLite DB + InMemoryRedisStreams
  --base-url   : Runs against a live API (default http://localhost:8000)
"""

import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile

import httpx
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
for _p in (str(ROOT_DIR), str(SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.api.deps import get_outbox_publisher, get_redis_client  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import get_db_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.evaluation_service import make_evaluation_call_handler  # noqa: E402
from app.services.outbox import RedisStreamOutboxPublisher  # noqa: E402
from app.worker.consumer import CallStreamWorker  # noqa: E402
from tests.redis_sim import InMemoryRedisStreams  # noqa: E402


async def run_in_process_demo(samples: list[dict]) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_file = Path(tmp_dir) / "demo.sqlite"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)

        @event.listens_for(engine.sync_engine, "connect")
        def _pragmas(dbapi_conn, _rec):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
        )
        redis_sim = InMemoryRedisStreams()
        settings = Settings(database_url=f"sqlite+aiosqlite:///{db_file}", worker_block_ms=50)
        publisher = RedisStreamOutboxPublisher(
            redis_client=redis_sim,  # type: ignore[arg-type]
            stream_name=settings.redis_stream_name,
            max_stream_len=settings.redis_max_stream_len,
        )
        app = create_app(settings=settings, redis_client=redis_sim)  # type: ignore[arg-type]

        async def override_db():
            async with session_factory() as s:
                yield s

        app.dependency_overrides[get_db_session] = override_db
        app.dependency_overrides[get_redis_client] = lambda: redis_sim
        app.dependency_overrides[get_outbox_publisher] = lambda: publisher

        worker = CallStreamWorker(
            redis_client=redis_sim,  # type: ignore[arg-type]
            session_factory=session_factory,
            settings=settings,
            consumer_name="demo-worker",
            call_handler=make_evaluation_call_handler(settings=settings),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://demo") as client:
            ingested_ids: list[str] = []
            for idx, sample in enumerate(samples):
                r = await client.post(
                    "/api/v1/calls",
                    json=sample,
                    headers={"Idempotency-Key": f"demo-key-{idx}"},
                )
                r.raise_for_status()
                ingested_ids.append(r.json()["call_id"])

            await worker.run_once()

            pending = (await client.get("/api/v1/reviews/pending")).json()
            assert pending["total"] == 2
            flagged_id = ingested_ids[1]

            rev = await client.post(
                f"/api/v1/calls/{flagged_id}/reviews",
                json={
                    "reviewer_id": "demo-reviewer",
                    "decision": "CONFIRMED_VIOLATION",
                    "reason": "Verified OTP disclosure and unauthorized guarantee in segment 0.",
                    "expected_version": 1,
                },
            )
            rev.raise_for_status()

            stats = (await client.get("/api/v1/statistics")).json()
            print(json.dumps({"ingested_calls": len(ingested_ids), "statistics": stats}, indent=2))

        await engine.dispose()


async def run_live_demo(base_url: str, samples: list[dict]) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
        for idx, sample in enumerate(samples):
            r = await client.post(
                "/api/v1/calls",
                json=sample,
                headers={"Idempotency-Key": f"demo-key-{idx}"},
            )
            r.raise_for_status()
            print(f"Ingested {sample['external_call_id']} -> {r.json()['call_id']}")

        await asyncio.sleep(2.0)
        stats = (await client.get("/api/v1/statistics")).json()
        print(json.dumps({"statistics": stats}, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="VoiceGuard End-to-End Sample Workflow")
    parser.add_argument("--in-process", action="store_true", help="Run without Docker/external services")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Live API base URL")
    args = parser.parse_args()

    samples_path = ROOT_DIR / "samples" / "sample_calls.json"
    samples = json.loads(samples_path.read_text(encoding="utf-8"))

    if args.in_process:
        asyncio.run(run_in_process_demo(samples))
    else:
        asyncio.run(run_live_demo(args.base_url, samples))


if __name__ == "__main__":
    main()
