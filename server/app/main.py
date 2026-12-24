from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.matches import router as matches_router
from app.api.websockets import router as websocket_router
from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.db.pool import create_pool
from app.db.store import DataStore, DuplicateError, InMemoryStore, PostgresStore
from app.services.ai import AIService
from app.services.ratelimit import SlidingWindowRateLimiter
from app.services.simulator import MatchSimulator
from app.ws.hub import WebSocketHub


async def _seed_admin(store: DataStore, settings: Settings) -> None:
    existing = await store.get_user_by_email(settings.admin_email)
    if existing is None:
        try:
            await store.create_user(
                email=settings.admin_email,
                name=settings.admin_name,
                password_hash=hash_password(settings.admin_password),
                role="admin",
            )
        except DuplicateError:
            pass


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool: asyncpg.Pool | None = None
        redis: Redis | None = None
        store: DataStore
        hub: WebSocketHub = app.state.hub

        try:
            if app_settings.use_in_memory_db:
                store = InMemoryStore()
            else:
                pool = await create_pool(app_settings.database_url)
                redis = Redis.from_url(app_settings.redis_url, decode_responses=True)
                await redis.ping()
                app.state.db_pool = pool
                app.state.redis = redis
                store = PostgresStore(pool)
                hub.set_redis(redis, pubsub_enabled=app_settings.redis_pubsub_enabled)

            ai = AIService(app_settings)
            rate_limiter = SlidingWindowRateLimiter(redis=redis)
            simulator = MatchSimulator(
                store=store,
                hub=hub,
                ai=ai,
                settings=app_settings,
                redis=redis,
            )

            app.state.store = store
            app.state.ai = ai
            app.state.rate_limiter = rate_limiter
            app.state.simulator = simulator

            await _seed_admin(store, app_settings)
            await hub.start()
            if app_settings.simulator_mode == "embedded":
                await simulator.start()
            else:
                if app_settings.use_in_memory_db or redis is None:
                    raise RuntimeError("Daemon simulator mode requires PostgreSQL and Redis")
                await simulator.ensure_demo_match()
            yield
        finally:
            sim: MatchSimulator | None = getattr(app.state, "simulator", None)
            if sim is not None:
                await sim.stop()
            await hub.stop()
            if redis is not None:
                await redis.aclose()
            if pool is not None:
                await pool.close()

    app = FastAPI(title=app_settings.app_name, lifespan=lifespan)
    app.state.settings = app_settings
    app.state.hub = WebSocketHub(pubsub_enabled=app_settings.redis_pubsub_enabled)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(matches_router)
    app.include_router(websocket_router)
    return app


app = create_app()
