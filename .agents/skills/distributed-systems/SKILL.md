---
name: distributed-systems
description: Redis Streams producer/consumer groups, XAUTOCLAIM crash recovery, DLQ routing, and bounded concurrency for VoiceGuard.
---

# Distributed Systems Skill (VoiceGuard)

## Queue Architecture
- Stream key: `voiceguard:calls` (bounded with `MAXLEN ~ MAX_STREAM_LEN`).
- Consumer group: `voiceguard-evaluators`.
- Dead-letter stream: `voiceguard:calls:dlq`.

## Mandatory Reliability Rules
1. **Transactional Persistence Before Enqueue:**
   - Commit `Call`, `TranscriptTurn[]`, and `Evaluation(PENDING)` to PostgreSQL *before* calling `XADD`.
   - If `XADD` fails after DB commit, log an error and rely on the reconciliation sweeper (or return `503` if configured strict) — never leave an unrecorded call in the queue.
2. **Bounded Concurrency:**
   - Worker MUST limit concurrent evaluations using `asyncio.Semaphore(MAX_CONCURRENT_EVALUATIONS)`.
   - Fetch bounded batches via `XREADGROUP ... COUNT <BATCH_SIZE> BLOCK <MS>`.
3. **Crash Recovery (`XAUTOCLAIM`):**
   - Periodically run `XAUTOCLAIM` for pending entries idle longer than `CLAIM_MIN_IDLE_MS`.
   - Because workers may crash after partial DB writes, evaluation processing MUST be idempotent: check `Evaluation.status` and use row-level locking (`SELECT ... FOR UPDATE SKIP LOCKED`) or atomic status transition `PENDING -> PROCESSING`.
4. **Retries & Dead-Letter Queue (DLQ):**
   - On transient error, increment `attempt_count`. If `attempt_count < MAX_RETRIES`, re-enqueue with exponential backoff metadata; otherwise move payload + `failure_reason` to `voiceguard:calls:dlq`, mark `Evaluation.status = FAILED`, and `XACK` the original entry.
5. **Graceful Shutdown:**
   - On `SIGTERM`/`SIGINT`, stop reading new messages, await in-flight semaphore tasks up to shutdown timeout, and close Redis/DB pools cleanly.
