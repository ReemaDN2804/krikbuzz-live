import asyncio
import contextlib
import logging

from redis.asyncio import Redis

logger = logging.getLogger(__name__)


class WebSocketHub:
    def __init__(self, redis: Redis | None = None, pubsub_enabled: bool = True) -> None:
        self._connections: dict[str, set[asyncio.Queue[str]]] = {}
        self._redis = redis if pubsub_enabled else None
        self._listener_task: asyncio.Task[None] | None = None

    def set_redis(self, redis: Redis | None, pubsub_enabled: bool = True) -> None:
        self._redis = redis if pubsub_enabled else None

    async def start(self) -> None:
        if self._redis is not None and self._listener_task is None:
            self._listener_task = asyncio.create_task(self._run_redis_listener())

    async def stop(self) -> None:
        if self._listener_task is not None:
            self._listener_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener_task
            self._listener_task = None

    async def _run_redis_listener(self) -> None:
        assert self._redis is not None
        pubsub = self._redis.pubsub()
        await pubsub.psubscribe("krikbuzz:match:*")
        try:
            async for item in pubsub.listen():
                if item.get("type") != "pmessage":
                    continue
                channel = str(item.get("channel", ""))
                data = item.get("data")
                if not isinstance(data, str):
                    continue
                match_id = channel.removeprefix("krikbuzz:match:")
                self._fanout_local(match_id, data)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Redis pubsub listener stopped: %s", exc)
        finally:
            with contextlib.suppress(Exception):
                await pubsub.punsubscribe("krikbuzz:match:*")
                await pubsub.aclose()  # type: ignore[no-untyped-call]

    def subscribe(self, match_id: str) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=500)
        self._connections.setdefault(match_id, set()).add(queue)
        return queue

    def unsubscribe(self, match_id: str, queue: asyncio.Queue[str]) -> None:
        queues = self._connections.get(match_id)
        if queues is None:
            return
        queues.discard(queue)
        if not queues:
            self._connections.pop(match_id, None)

    def _fanout_local(self, match_id: str, message: str) -> None:
        queues = self._connections.get(match_id)
        if not queues:
            return
        for queue in tuple(queues):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(message)

    async def broadcast(self, match_id: str, message: str) -> None:
        if self._redis is not None:
            try:
                await self._redis.publish(f"krikbuzz:match:{match_id}", message)
                return
            except Exception as exc:
                logger.warning("Redis publish failed, falling back to local fanout: %s", exc)
        self._fanout_local(match_id, message)
