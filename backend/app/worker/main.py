import asyncio
import logging
import os
import signal
import socket

from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import init_db
from app.services.evaluation_service import make_evaluation_call_handler
from app.services.outbox import RedisStreamOutboxPublisher
from app.worker.consumer import CallStreamWorker
from app.worker.outbox_dispatcher import OutboxDispatcher

logger = logging.getLogger(__name__)


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, service_name="worker")

    engine, session_factory = init_db(settings)
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    consumer_name = f"{socket.gethostname()}-{os.getpid()}"

    publisher = RedisStreamOutboxPublisher(
        redis_client=redis_client,
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )
    dispatcher = OutboxDispatcher(
        session_factory=session_factory,
        publisher=publisher,
        settings=settings,
    )
    worker = CallStreamWorker(
        redis_client=redis_client,
        session_factory=session_factory,
        settings=settings,
        consumer_name=consumer_name,
        call_handler=make_evaluation_call_handler(settings=settings),
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("worker_starting", extra={"extra_fields": {"consumer": consumer_name}})
    try:
        await asyncio.gather(
            dispatcher.run_forever(stop_event),
            worker.run_forever(stop_event),
        )
    finally:
        await redis_client.aclose()
        await engine.dispose()
        logger.info("worker_stopped", extra={"extra_fields": {"consumer": consumer_name}})


if __name__ == "__main__":
    asyncio.run(run_worker())
