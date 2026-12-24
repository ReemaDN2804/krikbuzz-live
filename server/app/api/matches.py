from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.security import get_current_user, require_admin
from app.db.store import DataStore, DuplicateError, NotFoundError
from app.models.schemas import (
    AskRequest,
    AskResponse,
    BallRecord,
    BallsResponse,
    ChatMessageRecord,
    ChatRequest,
    LeaderboardResponse,
    MatchesResponse,
    MatchSummary,
    PredictionRecord,
    PredictionRequest,
    SimulateRequest,
)
from app.services.ai import AIService
from app.services.ratelimit import SlidingWindowRateLimiter
from app.services.simulator import MatchSimulator
from app.ws.hub import WebSocketHub

router = APIRouter(prefix="/api/matches", tags=["matches"])


@router.get("", response_model=MatchesResponse)
async def list_matches(request: Request) -> MatchesResponse:
    store: DataStore = request.app.state.store
    matches = await store.list_matches()
    return MatchesResponse(matches=matches)


@router.get("/{match_id}", response_model=MatchSummary)
async def get_match(match_id: str, request: Request) -> MatchSummary:
    store: DataStore = request.app.state.store
    match = await store.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")
    return match


@router.get("/{match_id}/balls", response_model=BallsResponse)
async def get_balls(
    match_id: str,
    request: Request,
    since: int = Query(default=0, ge=0),
) -> BallsResponse:
    store: DataStore = request.app.state.store
    try:
        balls = await store.get_balls_since(match_id, since)
    except NotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Match not found"
        ) from error
    return BallsResponse(balls=balls)


@router.post(
    "/{match_id}/predictions",
    response_model=PredictionRecord,
    status_code=status.HTTP_201_CREATED,
)
async def create_prediction(
    match_id: str,
    payload: PredictionRequest,
    request: Request,
    user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> PredictionRecord:
    store: DataStore = request.app.state.store
    match = await store.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")
    if match.status in ("completed", "abandoned"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Match is no longer accepting predictions",
        )
    if payload.over > match.max_overs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Over must be <= {match.max_overs}",
        )

    # Lock predictions once the target over has started (at least 1 ball bowled in that over)
    balls = await store.get_all_balls(match_id)
    if payload.innings < match.current_innings:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Innings already completed",
        )
    over_started = any(b.innings == payload.innings and b.over == payload.over for b in balls)
    if over_started:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Over has already started; predictions are locked",
        )

    try:
        return await store.create_prediction(
            match_id=match_id,
            user_id=str(user["sub"]),
            innings=payload.innings,
            over=payload.over,
            bucket=payload.bucket,
        )
    except DuplicateError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already submitted a prediction for this over",
        ) from error


@router.get("/{match_id}/predictions/me", response_model=list[PredictionRecord])
async def my_predictions(
    match_id: str,
    request: Request,
    user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> list[PredictionRecord]:
    store: DataStore = request.app.state.store
    match = await store.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")
    return await store.get_user_predictions(match_id, str(user["sub"]))


@router.get("/{match_id}/leaderboard", response_model=LeaderboardResponse)
async def get_leaderboard(match_id: str, request: Request) -> LeaderboardResponse:
    store: DataStore = request.app.state.store
    try:
        lb = await store.get_leaderboard(match_id)
    except NotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Match not found"
        ) from error
    return LeaderboardResponse(match_id=match_id, leaderboard=lb)


@router.get("/{match_id}/chat", response_model=list[ChatMessageRecord])
async def list_chat(
    match_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ChatMessageRecord]:
    store: DataStore = request.app.state.store
    try:
        return await store.list_chat_messages(match_id, limit=limit)
    except NotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Match not found"
        ) from error


@router.post(
    "/{match_id}/chat",
    response_model=ChatMessageRecord,
    status_code=status.HTTP_201_CREATED,
)
async def post_chat(
    match_id: str,
    payload: ChatRequest,
    request: Request,
    user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> ChatMessageRecord:
    store: DataStore = request.app.state.store
    ai: AIService = request.app.state.ai
    hub: WebSocketHub = request.app.state.hub
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter

    match = await store.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    user_id = str(user["sub"])
    allowed_rate = await limiter.allow(f"chat:{match_id}:{user_id}", limit=5, window_seconds=10)
    if not allowed_rate:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded: max 5 messages per 10 seconds",
        )

    allowed_mod, reason = await ai.moderate_chat_message(payload.text)
    if not allowed_mod:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=reason or "Message blocked by AI moderation",
        )

    msg = await store.create_chat_message(
        match_id=match_id,
        user_id=user_id,
        user_name=str(user["name"]),
        text=payload.text.strip(),
    )
    await hub.broadcast(match_id, msg.model_dump_json())
    return msg


@router.post("/{match_id}/ask", response_model=AskResponse)
async def ask_match(
    match_id: str,
    payload: AskRequest,
    request: Request,
) -> AskResponse:
    store: DataStore = request.app.state.store
    ai: AIService = request.app.state.ai
    match = await store.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")
    balls = await store.get_all_balls(match_id)
    answer = await ai.answer_match_question(payload.question, match, balls)
    return AskResponse(answer=answer)


@router.post("/{match_id}/simulate")
async def simulate_match(
    match_id: str,
    payload: SimulateRequest,
    request: Request,
    _admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    simulator: MatchSimulator = request.app.state.simulator
    store: DataStore = request.app.state.store

    match = await store.get_match(match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    if payload.action == "stop":
        await simulator.pause()
        return {"status": "paused", "match_id": match_id}
    if payload.action == "start":
        await simulator.resume()
        return {"status": "running", "match_id": match_id}
    if payload.action == "reset":
        reset = await store.reset_match(match_id)
        return {"status": "reset", "match": reset.model_dump(mode="json")}

    ball: BallRecord | None = await simulator.step_match(
        match_id,
        batter_runs=payload.batter_runs,
        extra_type=payload.extra_type,
        is_wicket=payload.is_wicket,
        wicket_type=payload.wicket_type,
    )
    return {
        "status": "stepped",
        "ball": ball.model_dump(mode="json") if ball else None,
    }
