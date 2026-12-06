"""Reproducible VoiceGuard load & recovery benchmark script.

Supports:
  - In-process ASGI + isolated SQLite WAL + InMemoryRedisStreams (`--output benchmarks/results/in_process.json`)
  - Live Docker Compose stack (`--live --output benchmarks/results/compose_live.json`)

Implements:
  1. Open-loop sustained load at a fixed target rate (default: 25 req/s for 60s = 1,500 calls)
  2. Closed-loop max-throughput sweep at concurrency [1, 5, 10, 25, 50] (200 calls each = 1,000 calls)
  3. Worker drain latency & throughput after load
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import time
import tracemalloc
import uuid

import httpx
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
for _p in (str(ROOT_DIR), str(SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.api.deps import get_outbox_publisher, get_redis_client  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import Call, CallEvaluation  # noqa: E402
from app.db.session import get_db_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.evaluation_service import make_evaluation_call_handler  # noqa: E402
from app.services.outbox import RedisStreamOutboxPublisher  # noqa: E402
from app.worker.consumer import CallStreamWorker  # noqa: E402
from tests.redis_sim import InMemoryRedisStreams  # noqa: E402


def percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 3)


def make_payload(idx: int) -> dict:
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
        "external_call_id": f"bench-call-{idx}-{uuid.uuid4().hex[:8]}",
        "agent_id": f"agent-bench-{idx % 4}",
        "source_id": "load-generator",
        "started_at": "2026-12-06T10:00:00Z",
        "ended_at": "2026-12-06T10:02:00Z",
        "consent_metadata": {"recording_consent": True, "jurisdiction": "US-CA"},
        "segments": segments,
    }


async def run_open_loop(
    client: httpx.AsyncClient,
    target_rps: float,
    duration_seconds: float,
    start_idx: int,
) -> tuple[dict, list[str]]:
    total_requests = int(target_rps * duration_seconds)
    latencies: list[float] = []
    errors = 0
    ingested_ids: list[str] = []
    inflight_sem = asyncio.Semaphore(200)

    t0 = time.perf_counter()

    async def fire(i: int) -> None:
        nonlocal errors
        target_time = t0 + (i / target_rps)
        delay = target_time - time.perf_counter()
        if delay > 0:
            await asyncio.sleep(delay)
        async with inflight_sem:
            s0 = time.perf_counter()
            try:
                r = await client.post("/api/v1/calls", json=make_payload(start_idx + i))
                latencies.append((time.perf_counter() - s0) * 1000.0)
                if r.status_code in (200, 202):
                    ingested_ids.append(r.json()["call_id"])
                else:
                    errors += 1
            except Exception:
                latencies.append((time.perf_counter() - s0) * 1000.0)
                errors += 1

    await asyncio.gather(*(fire(i) for i in range(total_requests)))
    wall = time.perf_counter() - t0
    sorted_lat = sorted(latencies)
    return (
        {
            "target_rps": target_rps,
            "target_duration_seconds": duration_seconds,
            "requests": total_requests,
            "wall_seconds": round(wall, 3),
            "achieved_rps": round(total_requests / max(wall, 0.001), 2),
            "p50_ms": percentile(sorted_lat, 50),
            "p95_ms": percentile(sorted_lat, 95),
            "p99_ms": percentile(sorted_lat, 99),
            "error_rate": round(errors / max(total_requests, 1), 4),
            "errors": errors,
        },
        ingested_ids,
    )


async def run_closed_loop_sweep(
    client: httpx.AsyncClient,
    concurrencies: list[int],
    requests_per_level: int,
    start_idx: int,
) -> tuple[list[dict], list[str]]:
    sweep_results: list[dict] = []
    all_ids: list[str] = []
    idx_cursor = start_idx

    for conc in concurrencies:
        latencies: list[float] = []
        errors = 0
        sem = asyncio.Semaphore(conc)
        t0 = time.perf_counter()

        async def send_one(req_idx: int) -> None:
            nonlocal errors
            async with sem:
                s0 = time.perf_counter()
                try:
                    r = await client.post("/api/v1/calls", json=make_payload(req_idx))
                    latencies.append((time.perf_counter() - s0) * 1000.0)
                    if r.status_code in (200, 202):
                        all_ids.append(r.json()["call_id"])
                    else:
                        errors += 1
                except Exception:
                    latencies.append((time.perf_counter() - s0) * 1000.0)
                    errors += 1

        await asyncio.gather(*(send_one(idx_cursor + i) for i in range(requests_per_level)))
        idx_cursor += requests_per_level
        wall = time.perf_counter() - t0
        sorted_lat = sorted(latencies)
        sweep_results.append(
            {
                "concurrency": conc,
                "requests": requests_per_level,
                "wall_seconds": round(wall, 3),
                "throughput_rps": round(requests_per_level / max(wall, 0.001), 2),
                "p50_ms": percentile(sorted_lat, 50),
                "p95_ms": percentile(sorted_lat, 95),
                "p99_ms": percentile(sorted_lat, 99),
                "error_rate": round(errors / max(requests_per_level, 1), 4),
                "errors": errors,
            }
        )

    return sweep_results, all_ids


async def run_in_process_benchmark(target_rps: float, duration_seconds: float, per_level: int) -> dict:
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
            worker_batch_size=50,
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
            open_res, ids1 = await run_open_loop(client, target_rps, duration_seconds, start_idx=0)
            results["scenarios"]["open_loop_sustained"] = open_res

            sweep_res, ids2 = await run_closed_loop_sweep(
                client, [1, 5, 10, 25, 50], per_level, start_idx=len(ids1) + 100
            )
            results["scenarios"]["closed_loop_sweep"] = sweep_res

            total_ingested = len(ids1) + len(ids2)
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

            results["scenarios"]["worker_drain"] = {
                "workers": 2,
                "worker_max_concurrency": settings.worker_max_concurrency,
                "ingested_calls": total_ingested,
                "total_calls_in_db": total_calls,
                "total_evaluations_completed": total_evals,
                "drain_wall_seconds": round(worker_wall, 3),
                "drain_calls_per_sec": round(total_evals / max(worker_wall, 0.001), 2),
            }

            stat_t0 = time.perf_counter()
            r_stat = await client.get("/api/v1/statistics")
            stat_ms = (time.perf_counter() - stat_t0) * 1000.0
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


async def run_live_benchmark(
    api_url: str, target_rps: float, duration_seconds: float, per_level: int
) -> dict:
    results: dict = {
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "backend_mode": f"live Docker Compose stack ({api_url} + PostgreSQL 16 + Redis 7)",
        },
        "scenarios": {},
    }
    async with httpx.AsyncClient(base_url=api_url, timeout=30.0) as client:
        open_res, ids1 = await run_open_loop(client, target_rps, duration_seconds, start_idx=100000)
        results["scenarios"]["open_loop_sustained"] = open_res

        sweep_res, ids2 = await run_closed_loop_sweep(
            client, [1, 5, 10, 25, 50], per_level, start_idx=200000
        )
        results["scenarios"]["closed_loop_sweep"] = sweep_res

        all_ids = ids1 + ids2
        drain_t0 = time.perf_counter()
        last_id = all_ids[-1] if all_ids else None
        for _ in range(240):
            if last_id:
                chk = await client.get(f"/api/v1/calls/{last_id}")
                if chk.status_code == 200 and chk.json().get("latest_evaluation") is not None:
                    break
            await asyncio.sleep(0.25)
        drain_wall = time.perf_counter() - drain_t0
        r_stat = await client.get("/api/v1/statistics")
        results["scenarios"]["worker_drain"] = {
            "ingested_calls": len(all_ids),
            "post_load_drain_seconds": round(drain_wall, 3),
            "total_calls_in_db": r_stat.json().get("total_calls", 0),
        }

        stat_t0 = time.perf_counter()
        r_stat2 = await client.get("/api/v1/statistics")
        stat_ms = (time.perf_counter() - stat_t0) * 1000.0
        results["scenarios"]["statistics_query"] = {
            "total_calls": r_stat2.json().get("total_calls", 0),
            "latency_ms": round(stat_ms, 2),
        }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="VoiceGuard Load Benchmark")
    parser.add_argument("--live", action="store_true", help="Run against live Docker Compose API")
    parser.add_argument("--api-url", default=os.getenv("BENCH_API_URL", "http://localhost:8000"))
    parser.add_argument("--target-rps", type=float, default=25.0)
    parser.add_argument("--duration", type=float, default=60.0)
    parser.add_argument("--per-level", type=int, default=200)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    if args.live:
        output = asyncio.run(
            run_live_benchmark(args.api_url, args.target_rps, args.duration, args.per_level)
        )
    else:
        output = asyncio.run(
            run_in_process_benchmark(args.target_rps, args.duration, args.per_level)
        )

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
