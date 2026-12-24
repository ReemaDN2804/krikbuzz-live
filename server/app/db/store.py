import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

import asyncpg

from app.models.schemas import (
    BallRecord,
    Bucket,
    ChatMessageRecord,
    InningsSummaryRecord,
    LeaderboardEntry,
    MatchStatus,
    MatchSummary,
    PredictionRecord,
    Role,
    UserPublic,
)
from app.services.cricket import (
    compute_innings_scores,
    compute_match_phase,
    compute_run_rate,
    score_prediction,
)


class DuplicateError(Exception):
    pass


class NotFoundError(Exception):
    pass


class ConflictError(Exception):
    pass


class StoredUser(UserPublic):
    password_hash: str


class DataStore(Protocol):
    async def create_user(
        self,
        email: str,
        name: str,
        password_hash: str,
        role: Role = "fan",
    ) -> StoredUser: ...

    async def get_user_by_email(self, email: str) -> StoredUser | None: ...

    async def ensure_match(
        self,
        match_id: str,
        title: str,
        team_a: str,
        team_b: str,
        team_a_short: str,
        team_b_short: str,
        max_overs: int,
        status: MatchStatus = "live",
    ) -> MatchSummary: ...

    async def list_matches(self) -> list[MatchSummary]: ...

    async def get_match(self, match_id: str) -> MatchSummary | None: ...

    async def update_match_state(
        self,
        match_id: str,
        *,
        status: MatchStatus | None = None,
        current_innings: int | None = None,
        target_runs: int | None = None,
        winner: str | None = None,
    ) -> MatchSummary: ...

    async def add_innings_summary(self, match_id: str, summary: InningsSummaryRecord) -> None: ...

    async def reset_match(self, match_id: str) -> MatchSummary: ...

    async def append_ball(self, ball: BallRecord) -> BallRecord: ...

    async def update_ball_ai_commentary(
        self, match_id: str, seq: int, ai_commentary: str
    ) -> None: ...

    async def get_balls_since(self, match_id: str, since: int) -> list[BallRecord]: ...

    async def get_all_balls(self, match_id: str) -> list[BallRecord]: ...

    async def create_prediction(
        self,
        match_id: str,
        user_id: str,
        innings: int,
        over: int,
        bucket: Bucket,
    ) -> PredictionRecord: ...

    async def get_user_predictions(self, match_id: str, user_id: str) -> list[PredictionRecord]: ...

    async def score_over_predictions(
        self, match_id: str, innings: int, over: int, actual_runs: int
    ) -> list[PredictionRecord]: ...

    async def get_leaderboard(self, match_id: str) -> list[LeaderboardEntry]: ...

    async def create_chat_message(
        self, match_id: str, user_id: str, user_name: str, text: str
    ) -> ChatMessageRecord: ...

    async def list_chat_messages(
        self, match_id: str, limit: int = 50
    ) -> list[ChatMessageRecord]: ...


def _build_match_summary(
    row: dict[str, Any],
    balls: list[BallRecord],
) -> MatchSummary:
    innings_scores = compute_innings_scores(
        balls=balls,
        team_a=row["team_a"],
        team_b=row["team_b"],
        max_overs=row["max_overs"],
    )
    current_innings = int(row["current_innings"])
    current_over = 1
    innings_balls = [b for b in balls if b.innings == current_innings]
    if innings_balls:
        last_b = innings_balls[-1]
        legal_in_over = sum(1 for b in innings_balls if b.over == last_b.over and b.is_legal)
        current_over = last_b.over + 1 if legal_in_over >= 6 else last_b.over

    raw_summaries = row.get("innings_summaries") or []
    if isinstance(raw_summaries, str):
        raw_summaries = json.loads(raw_summaries)
    summaries = [InningsSummaryRecord.model_validate(s) for s in raw_summaries]

    max_overs = int(row["max_overs"])
    phase = compute_match_phase(min(current_over, max_overs), max_overs)
    target_runs = row.get("target_runs")
    required_run_rate: float | None = None
    if current_innings == 2 and target_runs is not None:
        inn2 = next((s for s in innings_scores if s.innings == 2), None)
        runs_2 = inn2.runs if inn2 else 0
        legal_2 = inn2.legal_balls if inn2 else 0
        rem_balls = max(0, max_overs * 6 - legal_2)
        needed = max(0, int(target_runs) - runs_2)
        required_run_rate = compute_run_rate(needed, rem_balls) if rem_balls > 0 else None

    return MatchSummary(
        id=row["id"],
        title=row["title"],
        team_a=row["team_a"],
        team_b=row["team_b"],
        team_a_short=row["team_a_short"],
        team_b_short=row["team_b_short"],
        format=row["format"],
        max_overs=max_overs,
        status=row["status"],
        current_innings=current_innings,
        current_over=current_over,
        phase=phase,
        target_runs=target_runs,
        required_run_rate=required_run_rate,
        winner=row.get("winner"),
        last_seq=balls[-1].seq if balls else 0,
        innings_scores=innings_scores,
        innings_summaries=summaries,
    )


class InMemoryStore:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._users_by_id: dict[str, StoredUser] = {}
        self._users_by_email: dict[str, StoredUser] = {}
        self._matches: dict[str, dict[str, Any]] = {}
        self._balls: dict[str, list[BallRecord]] = {}
        self._predictions: dict[str, list[PredictionRecord]] = {}
        self._chat: dict[str, list[ChatMessageRecord]] = {}

    async def create_user(
        self,
        email: str,
        name: str,
        password_hash: str,
        role: Role = "fan",
    ) -> StoredUser:
        norm_email = email.strip().lower()
        async with self._lock:
            if norm_email in self._users_by_email:
                raise DuplicateError("Email already registered")
            user = StoredUser(
                id=str(uuid.uuid4()),
                email=norm_email,
                name=name.strip(),
                password_hash=password_hash,
                role=role,
            )
            self._users_by_id[user.id] = user
            self._users_by_email[norm_email] = user
            return user

    async def get_user_by_email(self, email: str) -> StoredUser | None:
        return self._users_by_email.get(email.strip().lower())

    async def ensure_match(
        self,
        match_id: str,
        title: str,
        team_a: str,
        team_b: str,
        team_a_short: str,
        team_b_short: str,
        max_overs: int,
        status: MatchStatus = "live",
    ) -> MatchSummary:
        async with self._lock:
            if match_id not in self._matches:
                self._matches[match_id] = {
                    "id": match_id,
                    "title": title,
                    "team_a": team_a,
                    "team_b": team_b,
                    "team_a_short": team_a_short,
                    "team_b_short": team_b_short,
                    "format": "T20",
                    "max_overs": max_overs,
                    "status": status,
                    "current_innings": 1,
                    "target_runs": None,
                    "winner": None,
                    "innings_summaries": [],
                }
                self._balls.setdefault(match_id, [])
                self._predictions.setdefault(match_id, [])
                self._chat.setdefault(match_id, [])
            return _build_match_summary(self._matches[match_id], self._balls[match_id])

    async def list_matches(self) -> list[MatchSummary]:
        async with self._lock:
            return [
                _build_match_summary(row, self._balls.get(mid, []))
                for mid, row in self._matches.items()
            ]

    async def get_match(self, match_id: str) -> MatchSummary | None:
        async with self._lock:
            row = self._matches.get(match_id)
            if row is None:
                return None
            return _build_match_summary(row, self._balls.get(match_id, []))

    async def update_match_state(
        self,
        match_id: str,
        *,
        status: MatchStatus | None = None,
        current_innings: int | None = None,
        target_runs: int | None = None,
        winner: str | None = None,
    ) -> MatchSummary:
        async with self._lock:
            row = self._matches.get(match_id)
            if row is None:
                raise NotFoundError(f"Match {match_id} not found")
            if status is not None:
                row["status"] = status
            if current_innings is not None:
                row["current_innings"] = current_innings
            if target_runs is not None:
                row["target_runs"] = target_runs
            if winner is not None:
                row["winner"] = winner
            return _build_match_summary(row, self._balls.get(match_id, []))

    async def add_innings_summary(self, match_id: str, summary: InningsSummaryRecord) -> None:
        async with self._lock:
            row = self._matches.get(match_id)
            if row is None:
                return
            existing: list[dict[str, Any]] = row["innings_summaries"]
            filtered = [s for s in existing if s.get("innings") != summary.innings]
            filtered.append(summary.model_dump(mode="json"))
            row["innings_summaries"] = filtered

    async def reset_match(self, match_id: str) -> MatchSummary:
        async with self._lock:
            row = self._matches.get(match_id)
            if row is None:
                raise NotFoundError(f"Match {match_id} not found")
            row["status"] = "live"
            row["current_innings"] = 1
            row["target_runs"] = None
            row["winner"] = None
            row["innings_summaries"] = []
            self._balls[match_id] = []
            self._predictions[match_id] = []
            return _build_match_summary(row, [])

    async def append_ball(self, ball: BallRecord) -> BallRecord:
        async with self._lock:
            if ball.match_id not in self._matches:
                raise NotFoundError(f"Match {ball.match_id} not found")
            balls = self._balls.setdefault(ball.match_id, [])
            balls.append(ball)
            return ball

    async def update_ball_ai_commentary(self, match_id: str, seq: int, ai_commentary: str) -> None:
        async with self._lock:
            for idx, b in enumerate(self._balls.get(match_id, [])):
                if b.seq == seq:
                    self._balls[match_id][idx] = b.model_copy(
                        update={"ai_commentary": ai_commentary}
                    )
                    break

    async def get_balls_since(self, match_id: str, since: int) -> list[BallRecord]:
        async with self._lock:
            if match_id not in self._matches:
                raise NotFoundError(f"Match {match_id} not found")
            return [b for b in self._balls.get(match_id, []) if b.seq > since]

    async def get_all_balls(self, match_id: str) -> list[BallRecord]:
        return await self.get_balls_since(match_id, 0)

    async def create_prediction(
        self,
        match_id: str,
        user_id: str,
        innings: int,
        over: int,
        bucket: Bucket,
    ) -> PredictionRecord:
        async with self._lock:
            if match_id not in self._matches:
                raise NotFoundError(f"Match {match_id} not found")
            preds = self._predictions.setdefault(match_id, [])
            for p in preds:
                if p.user_id == user_id and p.innings == innings and p.over == over:
                    raise DuplicateError("Prediction already submitted for this over")
            record = PredictionRecord(
                id=str(uuid.uuid4()),
                match_id=match_id,
                user_id=user_id,
                innings=innings,
                over=over,
                bucket=bucket,
                created_at=datetime.now(UTC),
            )
            preds.append(record)
            return record

    async def get_user_predictions(self, match_id: str, user_id: str) -> list[PredictionRecord]:
        async with self._lock:
            return [p for p in self._predictions.get(match_id, []) if p.user_id == user_id]

    async def score_over_predictions(
        self, match_id: str, innings: int, over: int, actual_runs: int
    ) -> list[PredictionRecord]:
        async with self._lock:
            preds = self._predictions.get(match_id, [])
            updated: list[PredictionRecord] = []
            now = datetime.now(UTC)
            for idx, p in enumerate(preds):
                if p.innings == innings and p.over == over and p.points is None:
                    pts = score_prediction(p.bucket, actual_runs)
                    scored = p.model_copy(
                        update={
                            "points": pts,
                            "actual_runs": actual_runs,
                            "scored_at": now,
                        }
                    )
                    preds[idx] = scored
                    updated.append(scored)
            return updated

    async def get_leaderboard(self, match_id: str) -> list[LeaderboardEntry]:
        async with self._lock:
            if match_id not in self._matches:
                raise NotFoundError(f"Match {match_id} not found")
            stats: dict[str, dict[str, int]] = {}
            for p in self._predictions.get(match_id, []):
                entry = stats.setdefault(p.user_id, {"points": 0, "count": 0, "exact": 0})
                entry["count"] += 1
                if p.points is not None:
                    entry["points"] += p.points
                    if p.points == 10:
                        entry["exact"] += 1
            rows: list[LeaderboardEntry] = []
            for uid, st in stats.items():
                user = self._users_by_id.get(uid)
                name = user.name if user else "Fan"
                rows.append(
                    LeaderboardEntry(
                        rank=0,
                        user_id=uid,
                        name=name,
                        points=st["points"],
                        predictions_count=st["count"],
                        exact_hits=st["exact"],
                    )
                )
            rows.sort(key=lambda r: (-r.points, -r.exact_hits, r.name))
            return [r.model_copy(update={"rank": idx + 1}) for idx, r in enumerate(rows)]

    async def create_chat_message(
        self, match_id: str, user_id: str, user_name: str, text: str
    ) -> ChatMessageRecord:
        async with self._lock:
            if match_id not in self._matches:
                raise NotFoundError(f"Match {match_id} not found")
            msg = ChatMessageRecord(
                id=str(uuid.uuid4()),
                match_id=match_id,
                user_id=user_id,
                user_name=user_name,
                text=text,
                created_at=datetime.now(UTC),
            )
            self._chat.setdefault(match_id, []).append(msg)
            return msg

    async def list_chat_messages(self, match_id: str, limit: int = 50) -> list[ChatMessageRecord]:
        async with self._lock:
            if match_id not in self._matches:
                raise NotFoundError(f"Match {match_id} not found")
            msgs = self._chat.get(match_id, [])
            return msgs[-limit:]


class PostgresStore:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create_user(
        self,
        email: str,
        name: str,
        password_hash: str,
        role: Role = "fan",
    ) -> StoredUser:
        norm_email = email.strip().lower()
        uid = str(uuid.uuid4())
        try:
            row = await self._pool.fetchrow(
                """
                INSERT INTO users (id, email, name, password_hash, role)
                VALUES ($1, $2, $3, $4, $5)
                RETURNING id, email, name, password_hash, role
                """,
                uid,
                norm_email,
                name.strip(),
                password_hash,
                role,
            )
        except asyncpg.UniqueViolationError as error:
            raise DuplicateError("Email already registered") from error
        return StoredUser(**dict(row))

    async def get_user_by_email(self, email: str) -> StoredUser | None:
        row = await self._pool.fetchrow(
            "SELECT id, email, name, password_hash, role FROM users WHERE email = $1",
            email.strip().lower(),
        )
        return StoredUser(**dict(row)) if row else None

    async def ensure_match(
        self,
        match_id: str,
        title: str,
        team_a: str,
        team_b: str,
        team_a_short: str,
        team_b_short: str,
        max_overs: int,
        status: MatchStatus = "live",
    ) -> MatchSummary:
        await self._pool.execute(
            """
            INSERT INTO matches (
                id, title, team_a, team_b, team_a_short, team_b_short, max_overs, status
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (id) DO NOTHING
            """,
            match_id,
            title,
            team_a,
            team_b,
            team_a_short,
            team_b_short,
            max_overs,
            status,
        )
        match = await self.get_match(match_id)
        if match is None:
            raise NotFoundError(f"Match {match_id} not found")
        return match

    async def _balls_for_match(self, match_id: str, since: int = 0) -> list[BallRecord]:
        rows = await self._pool.fetch(
            """
            SELECT match_id, seq, innings, over_number, ball_number, batter_runs, total_runs,
                   extras, extra_type, is_legal, is_wicket, wicket_type, batter, non_striker,
                   bowler, commentary, ai_commentary, event, created_at
            FROM balls
            WHERE match_id = $1 AND seq > $2
            ORDER BY seq ASC
            """,
            match_id,
            since,
        )
        result: list[BallRecord] = []
        for r in rows:
            ev = r["event"]
            if isinstance(ev, str):
                ev = json.loads(ev)
            result.append(
                BallRecord(
                    match_id=r["match_id"],
                    seq=int(r["seq"]),
                    innings=int(r["innings"]),
                    over=int(r["over_number"]),
                    ball=int(r["ball_number"]),
                    display_over=str(
                        ev.get(
                            "display_over",
                            f"{int(r['over_number']) - 1}.{int(r['ball_number'])}",
                        )
                    ),
                    batter_runs=int(r["batter_runs"]),
                    total_runs=int(r["total_runs"]),
                    extras=int(r["extras"]),
                    extra_type=r["extra_type"],
                    is_legal=bool(r["is_legal"]),
                    is_free_hit=bool(ev.get("is_free_hit", False)),
                    is_wicket=bool(r["is_wicket"]),
                    wicket_type=r["wicket_type"],
                    batter=r["batter"],
                    non_striker=r["non_striker"],
                    bowler=r["bowler"],
                    commentary=r["commentary"],
                    ai_commentary=r["ai_commentary"],
                    score=int(ev.get("score", 0)),
                    wickets=int(ev.get("wickets", 0)),
                    overs=str(ev.get("overs", "0.0")),
                    run_rate=float(ev.get("run_rate", 0.0)),
                    created_at=r["created_at"],
                )
            )
        return result

    async def list_matches(self) -> list[MatchSummary]:
        rows = await self._pool.fetch("SELECT * FROM matches ORDER BY created_at ASC")
        result: list[MatchSummary] = []
        for r in rows:
            balls = await self._balls_for_match(r["id"])
            result.append(_build_match_summary(dict(r), balls))
        return result

    async def get_match(self, match_id: str) -> MatchSummary | None:
        row = await self._pool.fetchrow("SELECT * FROM matches WHERE id = $1", match_id)
        if row is None:
            return None
        balls = await self._balls_for_match(match_id)
        return _build_match_summary(dict(row), balls)

    async def update_match_state(
        self,
        match_id: str,
        *,
        status: MatchStatus | None = None,
        current_innings: int | None = None,
        target_runs: int | None = None,
        winner: str | None = None,
    ) -> MatchSummary:
        row = await self._pool.fetchrow(
            """
            UPDATE matches
            SET status = COALESCE($2, status),
                current_innings = COALESCE($3, current_innings),
                target_runs = COALESCE($4, target_runs),
                winner = COALESCE($5, winner),
                updated_at = now()
            WHERE id = $1
            RETURNING *
            """,
            match_id,
            status,
            current_innings,
            target_runs,
            winner,
        )
        if row is None:
            raise NotFoundError(f"Match {match_id} not found")
        balls = await self._balls_for_match(match_id)
        return _build_match_summary(dict(row), balls)

    async def add_innings_summary(self, match_id: str, summary: InningsSummaryRecord) -> None:
        row = await self._pool.fetchrow(
            "SELECT innings_summaries FROM matches WHERE id = $1", match_id
        )
        if row is None:
            return
        raw = row["innings_summaries"] or []
        if isinstance(raw, str):
            raw = json.loads(raw)
        filtered = [s for s in raw if s.get("innings") != summary.innings]
        filtered.append(summary.model_dump(mode="json"))
        await self._pool.execute(
            "UPDATE matches SET innings_summaries = $2::jsonb, updated_at = now() WHERE id = $1",
            match_id,
            json.dumps(filtered),
        )

    async def reset_match(self, match_id: str) -> MatchSummary:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    UPDATE matches
                    SET status = 'live', current_innings = 1, target_runs = NULL,
                        winner = NULL, innings_summaries = '[]'::jsonb, updated_at = now()
                    WHERE id = $1
                    RETURNING *
                    """,
                    match_id,
                )
                if row is None:
                    raise NotFoundError(f"Match {match_id} not found")
                await conn.execute("DELETE FROM balls WHERE match_id = $1", match_id)
                await conn.execute("DELETE FROM predictions WHERE match_id = $1", match_id)
        return _build_match_summary(dict(row), [])

    async def append_ball(self, ball: BallRecord) -> BallRecord:
        ev = {
            "display_over": ball.display_over,
            "score": ball.score,
            "wickets": ball.wickets,
            "overs": ball.overs,
            "run_rate": ball.run_rate,
            "is_free_hit": ball.is_free_hit,
        }
        await self._pool.execute(
            """
            INSERT INTO balls (
                match_id, seq, innings, over_number, ball_number, batter_runs, total_runs,
                extras, extra_type, is_legal, is_wicket, wicket_type, batter, non_striker,
                bowler, commentary, ai_commentary, event, created_at
            ) VALUES (
                $1, $2, $3, $4, $5, $6, $7,
                $8, $9, $10, $11, $12, $13, $14,
                $15, $16, $17, $18::jsonb, $19
            )
            """,
            ball.match_id,
            ball.seq,
            ball.innings,
            ball.over,
            ball.ball,
            ball.batter_runs,
            ball.total_runs,
            ball.extras,
            ball.extra_type,
            ball.is_legal,
            ball.is_wicket,
            ball.wicket_type,
            ball.batter,
            ball.non_striker,
            ball.bowler,
            ball.commentary,
            ball.ai_commentary,
            json.dumps(ev),
            ball.created_at,
        )
        return ball

    async def update_ball_ai_commentary(self, match_id: str, seq: int, ai_commentary: str) -> None:
        await self._pool.execute(
            "UPDATE balls SET ai_commentary = $3 WHERE match_id = $1 AND seq = $2",
            match_id,
            seq,
            ai_commentary,
        )

    async def get_balls_since(self, match_id: str, since: int) -> list[BallRecord]:
        exists = await self._pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
        if not exists:
            raise NotFoundError(f"Match {match_id} not found")
        return await self._balls_for_match(match_id, since)

    async def get_all_balls(self, match_id: str) -> list[BallRecord]:
        return await self.get_balls_since(match_id, 0)

    async def create_prediction(
        self,
        match_id: str,
        user_id: str,
        innings: int,
        over: int,
        bucket: Bucket,
    ) -> PredictionRecord:
        pid = str(uuid.uuid4())
        try:
            row = await self._pool.fetchrow(
                """
                INSERT INTO predictions (id, match_id, user_id, innings, over_number, bucket)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING id, match_id, user_id, innings, over_number, bucket,
                          points, actual_runs, scored_at, created_at
                """,
                pid,
                match_id,
                user_id,
                innings,
                over,
                bucket,
            )
        except asyncpg.UniqueViolationError as error:
            raise DuplicateError("Prediction already submitted for this over") from error
        except asyncpg.ForeignKeyViolationError as error:
            raise NotFoundError(f"Match {match_id} not found") from error
        return PredictionRecord(
            id=row["id"],
            match_id=row["match_id"],
            user_id=row["user_id"],
            innings=int(row["innings"]),
            over=int(row["over_number"]),
            bucket=row["bucket"],
            points=row["points"],
            actual_runs=row["actual_runs"],
            scored_at=row["scored_at"],
            created_at=row["created_at"],
        )

    async def get_user_predictions(self, match_id: str, user_id: str) -> list[PredictionRecord]:
        rows = await self._pool.fetch(
            """
            SELECT id, match_id, user_id, innings, over_number, bucket,
                   points, actual_runs, scored_at, created_at
            FROM predictions
            WHERE match_id = $1 AND user_id = $2
            ORDER BY innings ASC, over_number ASC
            """,
            match_id,
            user_id,
        )
        return [
            PredictionRecord(
                id=r["id"],
                match_id=r["match_id"],
                user_id=r["user_id"],
                innings=int(r["innings"]),
                over=int(r["over_number"]),
                bucket=r["bucket"],
                points=r["points"],
                actual_runs=r["actual_runs"],
                scored_at=r["scored_at"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def score_over_predictions(
        self, match_id: str, innings: int, over: int, actual_runs: int
    ) -> list[PredictionRecord]:
        rows = await self._pool.fetch(
            """
            SELECT id, match_id, user_id, innings, over_number, bucket, created_at
            FROM predictions
            WHERE match_id = $1 AND innings = $2 AND over_number = $3 AND points IS NULL
            """,
            match_id,
            innings,
            over,
        )
        updated: list[PredictionRecord] = []
        now = datetime.now(UTC)
        for r in rows:
            pts = score_prediction(r["bucket"], actual_runs)
            await self._pool.execute(
                """
                UPDATE predictions
                SET points = $2, actual_runs = $3, scored_at = $4
                WHERE id = $1
                """,
                r["id"],
                pts,
                actual_runs,
                now,
            )
            updated.append(
                PredictionRecord(
                    id=r["id"],
                    match_id=r["match_id"],
                    user_id=r["user_id"],
                    innings=int(r["innings"]),
                    over=int(r["over_number"]),
                    bucket=r["bucket"],
                    points=pts,
                    actual_runs=actual_runs,
                    scored_at=now,
                    created_at=r["created_at"],
                )
            )
        return updated

    async def get_leaderboard(self, match_id: str) -> list[LeaderboardEntry]:
        exists = await self._pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
        if not exists:
            raise NotFoundError(f"Match {match_id} not found")
        rows = await self._pool.fetch(
            """
            SELECT u.id AS user_id, u.name AS name,
                   COALESCE(SUM(p.points), 0) AS points,
                   COUNT(p.id) AS predictions_count,
                   COUNT(p.id) FILTER (WHERE p.points = 10) AS exact_hits
            FROM predictions p
            JOIN users u ON u.id = p.user_id
            WHERE p.match_id = $1
            GROUP BY u.id, u.name
            ORDER BY points DESC, exact_hits DESC, u.name ASC
            """,
            match_id,
        )
        return [
            LeaderboardEntry(
                rank=idx + 1,
                user_id=r["user_id"],
                name=r["name"],
                points=int(r["points"]),
                predictions_count=int(r["predictions_count"]),
                exact_hits=int(r["exact_hits"]),
            )
            for idx, r in enumerate(rows)
        ]

    async def create_chat_message(
        self, match_id: str, user_id: str, user_name: str, text: str
    ) -> ChatMessageRecord:
        mid = str(uuid.uuid4())
        try:
            row = await self._pool.fetchrow(
                """
                INSERT INTO chat_messages (id, match_id, user_id, user_name, text)
                VALUES ($1, $2, $3, $4, $5)
                RETURNING id, match_id, user_id, user_name, text, created_at
                """,
                mid,
                match_id,
                user_id,
                user_name,
                text,
            )
        except asyncpg.ForeignKeyViolationError as error:
            raise NotFoundError(f"Match {match_id} not found") from error
        return ChatMessageRecord(**dict(row))

    async def list_chat_messages(self, match_id: str, limit: int = 50) -> list[ChatMessageRecord]:
        exists = await self._pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
        if not exists:
            raise NotFoundError(f"Match {match_id} not found")
        rows = await self._pool.fetch(
            """
            SELECT id, match_id, user_id, user_name, text, created_at
            FROM chat_messages
            WHERE match_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            match_id,
            limit,
        )
        return [ChatMessageRecord(**dict(r)) for r in reversed(rows)]
