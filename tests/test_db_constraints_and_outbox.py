from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import Call, OutboxEvent, OutboxStatus, TranscriptSegment, utc_now
from app.schemas.calls import CallIngestRequest
from app.services.call_ingestion import CallIngestionService
from tests.conftest import RecordingPublisher, make_valid_call_payload


async def test_db_constraints_reject_invalid_speaker_and_duplicate_call(db_session):
    call = Call(
        id=uuid.uuid4(),
        external_call_id="ext-constraint-1",
        agent_id="agent-1",
        source_id="src-1",
        idempotency_key="key-constraint-1",
        payload_hash="a" * 64,
        received_at=utc_now(),
        consent_metadata={"recording_consent": True},
    )
    db_session.add(call)
    await db_session.commit()

    # Invalid speaker check constraint
    bad_seg = TranscriptSegment(
        call_id=call.id,
        sequence_number=0,
        speaker="INVALID_SPEAKER",
        timestamp_ms=10,
        text="Hello",
    )
    db_session.add(bad_seg)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Duplicate (agent_id, external_call_id) unique constraint
    dup_call = Call(
        id=uuid.uuid4(),
        external_call_id="ext-constraint-1",
        agent_id="agent-1",
        source_id="src-1",
        idempotency_key="key-constraint-2",
        payload_hash="b" * 64,
        received_at=utc_now(),
        consent_metadata={"recording_consent": True},
    )
    db_session.add(dup_call)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_transaction_rollback_leaves_no_partial_rows(db_session):
    call_id = uuid.uuid4()
    call = Call(
        id=call_id,
        external_call_id="ext-rollback-1",
        agent_id="agent-rb",
        source_id="src-1",
        idempotency_key="key-rollback-1",
        payload_hash="c" * 64,
        received_at=utc_now(),
        consent_metadata={"recording_consent": True},
    )
    bad_segment = TranscriptSegment(
        call_id=call_id,
        sequence_number=-1,  # Violates ck_transcript_segments_sequence_non_negative
        speaker="AGENT",
        timestamp_ms=0,
        text="Hello",
    )
    db_session.add(call)
    db_session.add(bad_segment)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    call_count = (await db_session.execute(select(func.count()).select_from(Call))).scalar_one()
    seg_count = (
        await db_session.execute(select(func.count()).select_from(TranscriptSegment))
    ).scalar_one()
    assert call_count == 0
    assert seg_count == 0


async def test_outbox_publish_failure_keeps_event_pending_with_error(db_session):
    failing_pub = RecordingPublisher(should_fail=True)
    service = CallIngestionService(session=db_session, publisher=failing_pub)
    req = CallIngestRequest.model_validate(make_valid_call_payload(external_call_id="ext-pub-fail"))

    result = await service.ingest_call(req, idempotency_key="idem-pub-fail")
    assert result.call.id is not None
    assert result.outbox_event is not None

    refreshed = (
        await db_session.execute(
            select(OutboxEvent).where(OutboxEvent.id == result.outbox_event.id)
        )
    ).scalar_one()
    assert refreshed.status == OutboxStatus.PENDING.value
    assert refreshed.publish_attempts == 1
    assert "Simulated broker publish failure" in (refreshed.last_error or "")


async def test_outbox_mark_published_failure_does_not_lose_call(db_session, monkeypatch):
    pub = RecordingPublisher(should_fail=False)
    service = CallIngestionService(session=db_session, publisher=pub)

    async def fail_mark_published(_outbox_id):
        raise RuntimeError("Simulated DB failure after broker XADD")

    monkeypatch.setattr(service.repo, "mark_outbox_published", fail_mark_published)
    req = CallIngestRequest.model_validate(
        make_valid_call_payload(external_call_id="ext-mark-fail")
    )

    result = await service.ingest_call(req, idempotency_key="idem-mark-fail")
    assert len(pub.published) == 1
    assert result.call.id is not None

    # Call is persisted, outbox remains PENDING with dedupe_key intact for safe redelivery
    refreshed = (
        await db_session.execute(
            select(OutboxEvent).where(OutboxEvent.id == result.outbox_event.id)
        )
    ).scalar_one()
    assert refreshed.status == OutboxStatus.PENDING.value
    assert refreshed.dedupe_key == f"call:{result.call.id}:ingested"


def test_alembic_upgrade_and_downgrade(tmp_path: Path):
    db_file = tmp_path / "alembic_test.sqlite"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_file}")

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
