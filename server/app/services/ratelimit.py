import time
from collections import defaultdict, deque

from redis.asyncio import Redis


class SlidingWindowRateLimiter:
    def __init__(self, redis: Redis | None = None) -> None:
        self._redis = redis
        self._memory: dict[str, deque[float]] = defaultdict(deque)

    async def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.time()
        cutoff = now - window_seconds

        if self._redis is not None:
            try:
                redis_key = f"rl:{key}"
                pipe = self._redis.pipeline()
                pipe.zremrangebyscore(redis_key, 0, cutoff)
                pipe.zcard(redis_key)
                _, current_count = await pipe.execute()
                if int(current_count) >= limit:
                    return False
                member = f"{now}:{time.monotonic_ns()}"
                pipe2 = self._redis.pipeline()
                pipe2.zadd(redis_key, {member: now})
                pipe2.expire(redis_key, window_seconds + 1)
                await pipe2.execute()
                return True
            except Exception:
                pass

        bucket = self._memory[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True
