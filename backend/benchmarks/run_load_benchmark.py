"""Reproducible VoiceGuard load & fault-injection benchmark script.

Supports in-process ASGI + isolated SQLite + InMemoryRedisStreams execution so
benchmarks can run deterministically on hosts without Docker/PostgreSQL/Redis,
and outputs exact JSON measurements for BENCHMARK_RESULTS.md.
"""

import asyncio
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
import uuid

import httpx
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.deps import get_outbox_publisher, get_redis_client  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import Call, CallEvaluation  # noqa: E402
from app.db.session import get_db_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.evaluation_service import make_evaluation_call_handler  # noqa: E402
from app.services.outbox import RedisStreamOutboxPublisher  # noqa: E402
from app.worker.consumer import CallStreamWorker  # noqa: E402
from app.worker.outbox_dispatcher import OutboxDispatcher  # noqa: E402
from tests.redis_sim import InMemoryRedisStreams  # noqa: E402


def percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 3)


def make_payload(idx: int) -> dict:
    # Realistic ~12-turn transcript (~1.5 KB) mixing clean and violation turns
    segments = []
    for t in range(10):
        speaker = "AGENT" if t % 2 == 0 else "USER"
        text = f"Turn {t}: Standard account verification and loan repayment inquiry."
        if idx % 5 == 0 and t == 4:
            text = "Your one-time OTP is 482910 and we guarantee 100% loan approval."
        elif idx % 7 == 0 and t == 6:
            text = "Don't worry about the fine print, rates never really go up."
        segments.append(
            {
                "sequence_number": t,
                "speaker": speaker,
                "timestamp_ms": t * 1500,
                "text": text,
            }
        )
    return {
        "external_call_id": f"bench-call-{idx}-{uuid.uuid4().hex[:6]}",
        "agent_id": f"agent-bench-{idx % 4}",
        "source_id": "load-generator",
        "started_at": "2026-12-03T10:00:00Z",
        "ended_at": "2026-12-03T10:02:00Z",
        "consent_metadata": {"recording_consent": True, "jurisdiction": "US-CA"},
        "segments": segments,
    }


async def run_benchmark() -> dict:
    tracemalloc.start()
    proc_start = time.process_time()

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_file = Path(tmp_dir) / "bench.sqlite"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)

        @event.listens_for(engine.sync_engine, "connect")
        def _pragmas(dbapi_conn, _rec):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
        )
        redis_sim = InMemoryRedisStreams()
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{db_file}",
            outbox_batch_size=50,
            worker_batch_size=25,
            worker_max_concurrency=8,
            worker_block_ms=50,
            worker_claim_min_idle_ms=60000,
            contextual_enabled=True,
            contextual_provider="mock",
        )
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

        transport = httpx.ASGITransport(app=app)
        results: dict = {
            "environment": {
                "os": platform.platform(),
                "python": platform.python_version(),
                "cpu_count": os.cpu_count(),
                "backend_mode": "in-process ASGI + SQLite WAL (aiosqlite) + InMemoryRedisStreams",
            },
            "scenarios": {},
        }

        async with httpx.AsyncClient(transport=transport, base_url="http://bench") as client:
            # 1. Sustained traffic (~10 calls/sec for 30 calls)
            sustained_latencies: list[float] = []
            sustained_errors = 0
            t0 = time.perf_counter()
            for i in range(30):
                s0 = time.perf_counter()
                r = await client.post("/api/v1/calls", json=make_payload(i))
                sustained_latencies.append((time.perf_counter() - s0) * 1000.0)
                if r.status_code not in (200, 202):
                    sustained_errors += 1
                await asyncio.sleep(0.05)
            sustained_wall = time.perf_counter() - t0
            sustained_sorted = sorted(sustained_latencies)
            results["scenarios"]["sustained_ingestion"] = {
                "calls": 30,
                "wall_seconds": round(sustained_wall, 3),
                "throughput_rps": round(30 / sustained_wall, 2),
                "p50_ms": percentile(sustained_sorted, 50),
                "p95_ms": percentile(sustained_sorted, 95),
                "p99_ms": percentile(sustained_sorted, 99),
                "error_rate": round(sustained_errors / 30, 4),
            }

            # 2. Burst concurrent ingestion (100 calls in 10-way concurrent waves)
            burst_latencies: list[float] = []
            burst_errors = 0
            t1 = time.perf_counter()
            sem = asyncio.Semaphore(10)

            async def send_one(idx: int):
                nonlocal burst_errors
                async with sem:
                    s0 = time.perf_counter()
                    r = await client.post("/api/v1/calls", json=make_payload(1000 + idx))
                    burst_latencies.append((time.perf_counter() - s0) * 1000.0)
                    if r.status_code not in (200, 202):
                        burst_errors += 1

            await asyncio.gather(*(send_one(i) for i in range(100)))
            burst_wall = time.perf_counter() - t1
            burst_sorted = sorted(burst_latencies)
            results["scenarios"]["burst_concurrent_ingestion"] = {
                "calls": 100,
                "concurrency": 10,
                "wall_seconds": round(burst_wall, 3),
                "throughput_rps": round(100 / burst_wall, 2),
                "p50_ms": percentile(burst_sorted, 50),
                "p95_ms": percentile(burst_sorted, 95),
                "p99_ms": percentile(burst_sorted, 99),
                "error_rate": round(burst_errors / 100, 4),
            }

            # 3. Multiple competing workers draining all 130 calls end-to-end
            eval_handler = make_evaluation_call_handler(settings=settings)
            w1 = CallStreamWorker(
                redis_client=redis_sim,  # type: ignore[arg-type]
                session_factory=session_factory,
                settings=settings,
                consumer_name="bench-worker-1",
                call_handler=eval_handler,
            )
            w2 = CallStreamWorker(
                redis_client=redis_sim,  # type: ignore[arg-type]
                session_factory=session_factory,
                settings=settings,
                consumer_name="bench-worker-2",
                call_handler=eval_handler,
            )
            wt0 = time.perf_counter()
            while True:
                n1, n2 = await asyncio.gather(w1.run_once(), w2.run_once())
                if n1 + n2 == 0:
                    break
            worker_wall = time.perf_counter() - wt0

            async with session_factory() as s:
                total_calls = (await s.execute(select(func.count(Call.id)))).scalar_one()
                total_evals = (
                    await s.execute(select(func.count(CallEvaluation.id)))
                ).scalar_one()

            results["scenarios"]["competing_workers_evaluation"] = {
                "workers": 2,
                "worker_max_concurrency": settings.worker_max_concurrency,
                "total_calls_in_db": total_calls,
                "total_evaluations_completed": total_evals,
                "wall_seconds": round(worker_wall, 3),
                "throughput_calls_per_sec": round(total_evals / max(worker_wall, 0.001), 2),
            }

            # 4. Redis outage & recovery during outbox dispatch
            redis_sim.fail_xadd = True
            r_out = await client.post("/api/v1/calls", json=make_payload(9001))
            assert r_out.status_code == 202
            dispatcher = OutboxDispatcher(
                session_factory=session_factory, publisher=publisher, settings=settings
            )
            assert await dispatcher.dispatch_once() == 0

            rec_t0 = time.perf_counter()
            redis_sim.fail_xadd = False
            await asyncio.sleep(1.05)  # wait past 1.0s base backoff
            dispatched = await dispatcher.dispatch_once()
            processed = await w1.run_once()
            recovery_ms = (time.perf_counter() - rec_t0) * 1000.0
            results["scenarios"]["redis_outage_recovery"] = {
                "dispatched_after_recovery": dispatched,
                "processed_after_recovery": processed,
                "recovery_wall_ms": round(recovery_ms, 2),
            }

            # 5. Live statistics endpoint latency under populated DB
            stat_t0 = time.perf_counter()
            r_stat = await client.get("/api/v1/statistics")
            stat_ms = (time.perf_counter() - stat_t0) * 1000.0
            assert r_stat.status_code == 200
            results["scenarios"]["statistics_query"] = {
                "total_calls": r_stat.json()["total_calls"],
                "latency_ms": round(stat_ms, 2),
            }

        await engine.dispose()

    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    results["resources"] = {
        "cpu_time_seconds": round(time.process_time() - proc_start, 3),
        "current_python_heap_mib": round(current_mem / (1024 * 1024), 2),
        "peak_python_heap_mib": round(peak_mem / (1024 * 1024), 2),
    }
    return results


async def run_live_benchmark(api_url: str) -> dict:
    """Run sustained, burst, and queue-recovery benchmarks against a live Docker stack."""
    results: dict = {
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "backend_mode": f"live Docker stack ({api_url} + PostgreSQL 16 + Redis 7)",
        },
        "scenarios": {},
    }
    async with httpx.AsyncClient(base_url=api_url, timeout=30.0) as client:
        # 1. Sustained ingestion (30 calls)
        sustained_latencies: list[float] = []
        sustained_errors = 0
        ingested_ids: list[str] = []
        t0 = time.perf_counter()
        for i in range(30):
            s0 = time.perf_counter()
            r = await client.post("/api/v1/calls", json=make_payload(i))
            sustained_latencies.append((time.perf_counter() - s0) * 1000.0)
            if r.status_code in (200, 202):
                ingested_ids.append(r.json()["call_id"])
            else:
                sustained_errors += 1
            await asyncio.sleep(0.05)
        sustained_wall = time.perf_counter() - t0
        sustained_sorted = sorted(sustained_latencies)
        results["scenarios"]["sustained_ingestion"] = {
            "calls": 30,
            "wall_seconds": round(sustained_wall, 3),
            "throughput_rps": round(30 / sustained_wall, 2),
            "p50_ms": percentile(sustained_sorted, 50),
            "p95_ms": percentile(sustained_sorted, 95),
            "p99_ms": percentile(sustained_sorted, 99),
            "error_rate": round(sustained_errors / 30, 4),
        }

        # 2. Burst concurrent ingestion (100 calls, concurrency 10)
        burst_latencies: list[float] = []
        burst_errors = 0
        t1 = time.perf_counter()
        sem = asyncio.Semaphore(10)

        async def send_one(idx: int):
            nonlocal burst_errors
            async with sem:
                s0 = time.perf_counter()
                r = await client.post("/api/v1/calls", json=make_payload(1000 + idx))
                burst_latencies.append((time.perf_counter() - s0) * 1000.0)
                if r.status_code in (200, 202):
                    ingested_ids.append(r.json()["call_id"])
                else:
                    burst_errors += 1

        await asyncio.gather(*(send_one(i) for i in range(100)))
        burst_wall = time.perf_counter() - t1
        burst_sorted = sorted(burst_latencies)
        results["scenarios"]["burst_concurrent_ingestion"] = {
            "calls": 100,
            "concurrency": 10,
            "wall_seconds": round(burst_wall, 3),
            "throughput_rps": round(100 / burst_wall, 2),
            "p50_ms": percentile(burst_sorted, 50),
            "p95_ms": percentile(burst_sorted, 95),
            "p99_ms": percentile(burst_sorted, 99),
            "error_rate": round(burst_errors / 100, 4),
        }

        # 3. Wait for live worker to drain all ingested calls
        drain_t0 = time.perf_counter()
        last_id = ingested_ids[-1] if ingested_ids else None
        completed_count = 0
        for _ in range(120):
            if last_id:
                chk = await client.get(f"/api/v1/calls/{last_id}")
                if chk.status_code == 200 and chk.json().get("latest_evaluation") is not None:
                    # Verify all ingested calls via statistics
                    st = (await client.get("/api/v1/statistics")).json()
                    completed_count = st.get("processed_calls", 0)
                    if completed_count >= len(ingested_ids):
                        break
            await asyncio.sleep(0.25)
        drain_wall = time.perf_counter() - drain_t0
        results["scenarios"]["live_worker_drain"] = {
            "ingested_calls": len(ingested_ids),
            "total_processed_in_db": completed_count,
            "drain_after_burst_seconds": round(drain_wall, 3),
            "effective_end_to_end_cps": round(len(ingested_ids) / max(burst_wall + drain_wall, 0.001), 2),
        }

        # 4. Statistics latency
        stat_t0 = time.perf_counter()
        r_stat = await client.get("/api/v1/statistics")
        stat_ms = (time.perf_counter() - stat_t0) * 1000.0
        results["scenarios"]["statistics_query"] = {
            "total_calls": r_stat.json().get("total_calls", 0),
            "latency_ms": round(stat_ms, 2),
        }

    return results


if __name__ == "__main__":
    if "--live" in sys.argv:
        api_url = os.getenv("BENCH_API_URL", "http://localhost:8000")
        output = asyncio.run(run_live_benchmark(api_url))
    else:
        output = asyncio.run(run_benchmark())
    print(json.dumps(output, indent=2))
