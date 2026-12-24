import pytest

from app.core.config import Settings
from app.db.store import InMemoryStore
from app.services.ai import AIService
from app.services.simulator import MatchSimulator
from app.ws.hub import WebSocketHub


class RedisControlStub:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def set(self, key: str, value: str) -> None:
        self.values[key] = value


@pytest.mark.asyncio
async def test_daemon_simulator_controls_are_written_to_redis() -> None:
    settings = Settings(simulator_mode="daemon", llm_provider="none")
    redis = RedisControlStub()
    simulator = MatchSimulator(
        store=InMemoryStore(),
        hub=WebSocketHub(),
        ai=AIService(settings),
        settings=settings,
        redis=redis,  # type: ignore[arg-type]
    )

    await simulator.pause()
    assert redis.values["krikbuzz:simulator:enabled"] == "false"
    assert not simulator.is_running

    await simulator.resume()
    assert redis.values["krikbuzz:simulator:enabled"] == "true"
    assert simulator.is_running
