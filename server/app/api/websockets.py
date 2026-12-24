import asyncio
import contextlib
import json

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.db.store import DataStore, NotFoundError
from app.ws.hub import WebSocketHub

router = APIRouter()


@router.websocket("/ws")
async def match_socket(
    socket: WebSocket,
    match_id: str = Query(alias="matchId", min_length=1, max_length=100),
    since: int = Query(default=0, ge=0),
) -> None:
    hub: WebSocketHub = socket.app.state.hub
    store: DataStore = socket.app.state.store

    await socket.accept()
    # Subscribe BEFORE reading DB so no live ball is missed between replay query and stream.
    queue = hub.subscribe(match_id)
    last_sent_seq = since

    async def _send_text_safe(payload: str) -> None:
        await socket.send_text(payload)

    try:
        await socket.send_json({"type": "hello", "matchId": match_id, "since": since})

        # Replay all missed balls in order
        try:
            missed_balls = await store.get_balls_since(match_id, since)
        except NotFoundError:
            missed_balls = []

        for ball in missed_balls:
            if ball.seq > last_sent_seq:
                await _send_text_safe(ball.model_dump_json())
                last_sent_seq = ball.seq

        # Drain any live messages queued during replay without duplicating balls
        while not queue.empty():
            raw = queue.get_nowait()
            try:
                parsed = json.loads(raw)
                if parsed.get("type") == "ball" and int(parsed.get("seq", 0)) <= last_sent_seq:
                    continue
                if parsed.get("type") == "ball":
                    last_sent_seq = int(parsed["seq"])
            except Exception:
                pass
            await _send_text_safe(raw)

        # Stream live events while also draining incoming client frames (pings/keepalives)
        async def _reader() -> None:
            while True:
                await socket.receive_text()

        reader_task = asyncio.create_task(_reader())
        try:
            while True:
                get_task = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    {reader_task, get_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if reader_task in done:
                    get_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await get_task
                    # Propagate disconnect if reader finished
                    reader_task.result()
                    break
                raw = get_task.result()
                try:
                    parsed = json.loads(raw)
                    if parsed.get("type") == "ball":
                        seq = int(parsed.get("seq", 0))
                        if seq <= last_sent_seq:
                            continue
                        last_sent_seq = seq
                except Exception:
                    pass
                await _send_text_safe(raw)
        finally:
            reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect):
                await reader_task
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(match_id, queue)
