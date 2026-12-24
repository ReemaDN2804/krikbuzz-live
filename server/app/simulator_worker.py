import asyncio
import logging
import signal

import asyncpg
from redis.asyncio import Redis

from app.core.config import get_settings
from app.db.pool import create_pool
from app.db.store import PostgresStore
from app.services.ai import AIService
from app.services.simulator import MatchSimulator
from app.ws.hub import WebSocketHub


async def run() -> None:
    settings = get_settings()
    if settings.simulator_mode != "daemon":
        raise RuntimeError("SIMULATOR_MODE must be 'daemon' for the simulator worker")
    if not settings.simulator_enabled:
        raise RuntimeError("SIMULATOR_ENABLED must be true for the simulator worker")
    if settings.use_in_memory_db:
        raise RuntimeError("The simulator worker requires PostgreSQL")

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    pool: asyncpg.Pool | None = None
    hub = WebSocketHub(pubsub_enabled=settings.redis_pubsub_enabled)
    hub.set_redis(redis, pubsub_enabled=settings.redis_pubsub_enabled)
    simulator: MatchSimulator | None = None

    try:
        pool = await create_pool(settings.database_url)
        await redis.ping()
        simulator = MatchSimulator(
            store=PostgresStore(pool),
            hub=hub,
            ai=AIService(settings),
            settings=settings,
            redis=redis,
        )
        await simulator.start()

        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGINT, stopped.set)
        loop.add_signal_handler(signal.SIGTERM, stopped.set)
        await stopped.wait()
    finally:
        if simulator is not None:
            await simulator.stop()
        await hub.stop()
        await redis.aclose()
        if pool is not None:
            await pool.close()


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    asyncio.run(run())


if __name__ == "__main__":
    main()
