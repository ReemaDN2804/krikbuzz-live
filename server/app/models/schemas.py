from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Bucket = Literal["0-5", "6-10", "11+"]
Role = Literal["fan", "admin"]
MatchStatus = Literal["scheduled", "live", "completed", "abandoned"]


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(min_length=1, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    id: str
    email: str
    name: str
    role: Role


class AuthResponse(BaseModel):
    token: str
    user: UserPublic


class BatterStat(BaseModel):
    name: str
    runs: int = 0
    balls: int = 0
    fours: int = 0
    sixes: int = 0
    strike_rate: float = 0.0
    out: bool = False
    dismissal: str | None = None


class BowlerStat(BaseModel):
    name: str
    overs: str = "0.0"
    legal_balls: int = 0
    runs: int = 0
    wickets: int = 0
    economy: float = 0.0


class Partnership(BaseModel):
    runs: int = 0
    balls: int = 0
    batter_a: str = ""
    batter_b: str = ""


class FallOfWicket(BaseModel):
    wicket_number: int
    runs: int
    overs: str
    batter: str
    dismissal: str


class InningsScore(BaseModel):
    innings: int
    batting_team: str
    bowling_team: str
    runs: int = 0
    wickets: int = 0
    legal_balls: int = 0
    overs: str = "0.0"
    run_rate: float = 0.0
    extras: int = 0
    completed: bool = False
    partnership: Partnership | None = None
    fall_of_wickets: list[FallOfWicket] = Field(default_factory=list)
    batters: list[BatterStat] = Field(default_factory=list)
    bowlers: list[BowlerStat] = Field(default_factory=list)


class InningsSummaryRecord(BaseModel):
    innings: int
    batting_team: str
    score: str
    highlights: list[str]
    generated_at: datetime


class BallRecord(BaseModel):
    type: Literal["ball"] = "ball"
    match_id: str
    seq: int
    innings: int
    over: int
    ball: int
    display_over: str
    batter_runs: int
    total_runs: int
    extras: int = 0
    extra_type: str | None = None
    is_legal: bool = True
    is_free_hit: bool = False
    is_wicket: bool = False
    wicket_type: str | None = None
    batter: str
    non_striker: str
    bowler: str
    commentary: str
    ai_commentary: str | None = None
    score: int
    wickets: int
    overs: str
    run_rate: float
    created_at: datetime


class BallsResponse(BaseModel):
    balls: list[BallRecord]


class MatchSummary(BaseModel):
    id: str
    title: str
    team_a: str
    team_b: str
    team_a_short: str
    team_b_short: str
    format: str
    max_overs: int
    status: MatchStatus
    current_innings: int
    current_over: int
    phase: Literal["Powerplay", "Middle", "Death"] = "Powerplay"
    target_runs: int | None = None
    required_run_rate: float | None = None
    winner: str | None = None
    last_seq: int = 0
    innings_scores: list[InningsScore] = Field(default_factory=list)
    innings_summaries: list[InningsSummaryRecord] = Field(default_factory=list)


class MatchesResponse(BaseModel):
    matches: list[MatchSummary]


class PredictionRequest(BaseModel):
    innings: int = Field(ge=1, le=4)
    over: int = Field(ge=1, le=50)
    bucket: Bucket


class PredictionRecord(BaseModel):
    id: str
    match_id: str
    user_id: str
    innings: int
    over: int
    bucket: Bucket
    points: int | None = None
    actual_runs: int | None = None
    scored_at: datetime | None = None
    created_at: datetime


class LeaderboardEntry(BaseModel):
    rank: int
    user_id: str
    name: str
    points: int
    predictions_count: int
    exact_hits: int


class LeaderboardResponse(BaseModel):
    match_id: str
    leaderboard: list[LeaderboardEntry]


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class ChatMessageRecord(BaseModel):
    type: Literal["chat"] = "chat"
    id: str
    match_id: str
    user_id: str
    user_name: str
    text: str
    created_at: datetime


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class AskResponse(BaseModel):
    answer: str


class SimulateRequest(BaseModel):
    action: Literal["step", "start", "stop", "reset"] = "step"
    batter_runs: int | None = Field(default=None, ge=0, le=6)
    extra_type: Literal["wide", "noball", "bye", "legbye"] | None = None
    is_wicket: bool = False
    wicket_type: str | None = None
