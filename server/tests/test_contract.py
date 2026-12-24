import asyncio
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


def _test_settings() -> Settings:
    return Settings(
        use_in_memory_db=True,
        simulator_enabled=False,
        llm_provider="none",
        demo_max_overs=2,
        jwt_secret="test-secret-key-at-least-32-characters-long",
    )


@pytest_asyncio.fixture
async def app_instance() -> AsyncIterator[FastAPI]:
    app = create_app(_test_settings())
    async with app.router.lifespan_context(app):
        yield app


@pytest.mark.asyncio
async def test_health_and_matches_contract(app_instance: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app_instance), base_url="http://test"
    ) as client:
        h = await client.get("/api/health")
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        m = await client.get("/api/matches")
        assert m.status_code == 200
        matches = m.json()["matches"]
        assert any(item["id"] == "demo" for item in matches)


@pytest.mark.asyncio
async def test_auth_roles_and_admin_simulate_guard(app_instance: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app_instance), base_url="http://test"
    ) as client:
        # Unauthenticated simulate -> 401
        unauth = await client.post("/api/matches/demo/simulate", json={"action": "step"})
        assert unauth.status_code == 401

        # Signup fan
        signup = await client.post(
            "/api/auth/signup",
            json={"email": "fan1@example.com", "password": "password123", "name": "Fan One"},
        )
        assert signup.status_code == 201
        fan_data = signup.json()
        assert fan_data["user"]["role"] == "fan"
        fan_headers = {"Authorization": f"Bearer {fan_data['token']}"}

        # Duplicate signup -> 409
        dup = await client.post(
            "/api/auth/signup",
            json={"email": "fan1@example.com", "password": "password123", "name": "Fan One"},
        )
        assert dup.status_code == 409

        # Fan cannot simulate -> 403
        forbidden = await client.post(
            "/api/matches/demo/simulate", json={"action": "step"}, headers=fan_headers
        )
        assert forbidden.status_code == 403

        # Admin login & simulate -> 200
        admin_login = await client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        assert admin_login.status_code == 200
        admin_token = admin_login.json()["token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        sim = await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "batter_runs": 4},
            headers=admin_headers,
        )
        assert sim.status_code == 200
        assert sim.json()["ball"]["seq"] == 1
        assert sim.json()["ball"]["batter_runs"] == 4


@pytest.mark.asyncio
async def test_predictions_locking_scoring_and_leaderboard(app_instance: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app_instance), base_url="http://test"
    ) as client:
        fan = await client.post(
            "/api/auth/signup",
            json={"email": "pred@example.com", "password": "password123", "name": "Predictor"},
        )
        fan_headers = {"Authorization": f"Bearer {fan.json()['token']}"}

        admin = await client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        admin_headers = {"Authorization": f"Bearer {admin.json()['token']}"}

        # Predict over 1 before it starts (bucket 6-10)
        p1 = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "6-10"},
            headers=fan_headers,
        )
        assert p1.status_code == 201

        # Double prediction on same over -> 409
        p_dup = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=fan_headers,
        )
        assert p_dup.status_code == 409

        # Bowl 1 ball (2 runs) -> over 1 is now started & locked
        await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "batter_runs": 2},
            headers=admin_headers,
        )

        fan2 = await client.post(
            "/api/auth/signup",
            json={"email": "late@example.com", "password": "password123", "name": "Late Fan"},
        )
        late_headers = {"Authorization": f"Bearer {fan2.json()['token']}"}
        locked = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=late_headers,
        )
        assert locked.status_code == 409

        # Bowl 5 more legal balls (1 run each -> total 7 runs in over 1 => bucket 6-10!)
        # Also include 1 wide (1 extra) -> total 8 runs => still bucket 6-10!
        await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "extra_type": "wide"},
            headers=admin_headers,
        )
        for _ in range(5):
            await client.post(
                "/api/matches/demo/simulate",
                json={"action": "step", "batter_runs": 1},
                headers=admin_headers,
            )

        # Check balls?since=2
        balls_resp = await client.get("/api/matches/demo/balls?since=2")
        assert balls_resp.status_code == 200
        seqs = [b["seq"] for b in balls_resp.json()["balls"]]
        assert seqs == [3, 4, 5, 6, 7]

        # Check leaderboard scored 10 points for exact bucket
        lb = await client.get("/api/matches/demo/leaderboard")
        assert lb.status_code == 200
        entries = lb.json()["leaderboard"]
        assert len(entries) == 1
        assert entries[0]["name"] == "Predictor"
        assert entries[0]["points"] == 10
        assert entries[0]["exact_hits"] == 1


@pytest.mark.asyncio
async def test_chat_moderation_rate_limit_and_ask_guardrails(app_instance: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app_instance), base_url="http://test"
    ) as client:
        fan = await client.post(
            "/api/auth/signup",
            json={"email": "chat@example.com", "password": "password123", "name": "Chatter"},
        )
        fan_headers = {"Authorization": f"Bearer {fan.json()['token']}"}

        # 5 valid messages allowed, 6th -> 429
        for i in range(5):
            ok = await client.post(
                "/api/matches/demo/chat",
                json={"text": f"Go India! #{i}"},
                headers=fan_headers,
            )
            assert ok.status_code == 201

        rate_limited = await client.post(
            "/api/matches/demo/chat",
            json={"text": "One too many"},
            headers=fan_headers,
        )
        assert rate_limited.status_code == 429

        # Abusive message -> 422 (using a fresh fan so rate limit isn't hit)
        fan2 = await client.post(
            "/api/auth/signup",
            json={"email": "abuser@example.com", "password": "password123", "name": "Abuser"},
        )
        abusive = await client.post(
            "/api/matches/demo/chat",
            json={"text": "You are an idiot"},
            headers={"Authorization": f"Bearer {fan2.json()['token']}"},
        )
        assert abusive.status_code == 422

        # Bowl 1 ball (6 runs) then test Ask the match
        admin = await client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        admin_headers = {"Authorization": f"Bearer {admin.json()['token']}"}
        await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "batter_runs": 6},
            headers=admin_headers,
        )

        ask_ok = await client.post(
            "/api/matches/demo/ask",
            json={"question": "Who is the top scorer?"},
        )
        assert ask_ok.status_code == 200
        assert "6 runs" in ask_ok.json()["answer"]

        ask_refuse = await client.post(
            "/api/matches/demo/ask",
            json={"question": "What is the weather forecast at the stadium?"},
        )
        assert ask_refuse.status_code == 200
        assert "cannot answer" in ask_refuse.json()["answer"].lower()


def test_websocket_replay_and_live_fanout() -> None:
    app = create_app(_test_settings())
    with TestClient(app) as client:
        admin = client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        admin_headers = {"Authorization": f"Bearer {admin.json()['token']}"}

        # Bowl 2 balls before connecting
        client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "batter_runs": 1},
            headers=admin_headers,
        )
        client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "batter_runs": 4},
            headers=admin_headers,
        )

        # Reconnect with since=1 -> should receive hello, then seq=2, then live seq=3
        with client.websocket_connect("/ws?matchId=demo&since=1") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello"
            assert hello["since"] == 1

            replayed = ws.receive_json()
            assert replayed["type"] == "ball"
            assert replayed["seq"] == 2
            assert replayed["batter_runs"] == 4

            # Trigger live ball 3
            client.post(
                "/api/matches/demo/simulate",
                json={"action": "step", "batter_runs": 6},
                headers=admin_headers,
            )
            live_ball = ws.receive_json()
            assert live_ball["type"] == "ball"
            assert live_ball["seq"] == 3
            assert live_ball["batter_runs"] == 6


@pytest.mark.asyncio
async def test_innings_summary_generated_on_innings_end(app_instance: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app_instance), base_url="http://test"
    ) as client:
        admin = await client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        admin_headers = {"Authorization": f"Bearer {admin.json()['token']}"}

        # demo_max_overs=2 -> 12 legal balls ends innings 1
        for _ in range(12):
            await client.post(
                "/api/matches/demo/simulate",
                json={"action": "step", "batter_runs": 1},
                headers=admin_headers,
            )
            await asyncio.sleep(0)

        m = await client.get("/api/matches/demo")
        assert m.status_code == 200
        data = m.json()
        assert data["current_innings"] == 2
        assert data["target_runs"] == 13
        assert len(data["innings_summaries"]) == 1
        assert len(data["innings_summaries"][0]["highlights"]) == 3


def test_50_clients_websocket_fanout_under_1s() -> None:
    import contextlib
    import time

    app = create_app(_test_settings())
    with TestClient(app) as client:
        admin = client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        admin_headers = {"Authorization": f"Bearer {admin.json()['token']}"}

        with contextlib.ExitStack() as stack:
            sockets = [
                stack.enter_context(client.websocket_connect("/ws?matchId=demo&since=0"))
                for _ in range(50)
            ]
            for ws in sockets:
                hello = ws.receive_json()
                assert hello["type"] == "hello"

            start = time.monotonic()
            sim = client.post(
                "/api/matches/demo/simulate",
                json={"action": "step", "batter_runs": 6},
                headers=admin_headers,
            )
            assert sim.status_code == 200

            for ws in sockets:
                msg = ws.receive_json()
                assert msg["type"] == "ball"
                assert msg["seq"] == 1
                assert msg["batter_runs"] == 6
            elapsed = time.monotonic() - start
            assert elapsed < 1.0


@pytest.mark.asyncio
async def test_realistic_free_hit_partnership_and_fow(app_instance: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app_instance), base_url="http://test"
    ) as client:
        admin = await client.post(
            "/api/auth/login",
            json={"email": "admin@krikbuzz.live", "password": "admin12345"},
        )
        admin_headers = {"Authorization": f"Bearer {admin.json()['token']}"}

        # 1) No-ball -> next ball must have is_free_hit=True
        nb = await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "extra_type": "noball"},
            headers=admin_headers,
        )
        assert nb.status_code == 200
        assert nb.json()["ball"]["is_free_hit"] is False

        fh = await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "batter_runs": 4},
            headers=admin_headers,
        )
        assert fh.status_code == 200
        assert fh.json()["ball"]["is_free_hit"] is True

        # 2) Wicket -> recorded in fall_of_wickets and resets partnership
        wk = await client.post(
            "/api/matches/demo/simulate",
            json={"action": "step", "is_wicket": True, "wicket_type": "bowled"},
            headers=admin_headers,
        )
        assert wk.status_code == 200

        m = await client.get("/api/matches/demo")
        assert m.status_code == 200
        inn = m.json()["innings_scores"][0]
        assert inn["runs"] == 5
        assert inn["wickets"] == 1
        assert len(inn["fall_of_wickets"]) == 1
        assert inn["fall_of_wickets"][0]["runs"] == 5
        assert inn["partnership"]["runs"] == 0
