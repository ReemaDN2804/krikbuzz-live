import asyncio
import contextlib
import json
import logging
import random
from datetime import UTC, datetime

from redis.asyncio import Redis

from app.core.config import Settings
from app.db.store import DataStore
from app.models.schemas import BallRecord, MatchSummary
from app.services.ai import AIService
from app.services.cricket import compute_match_phase, compute_run_rate, format_overs
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)
SIMULATOR_CONTROL_KEY = "krikbuzz:simulator:enabled"

TEAM_A_BATTERS = [
    "Rohit Sharma",
    "Yashasvi Jaiswal",
    "Virat Kohli",
    "Suryakumar Yadav",
    "Rishabh Pant",
    "Hardik Pandya",
    "Ravindra Jadeja",
    "Axar Patel",
    "Kuldeep Yadav",
    "Jasprit Bumrah",
    "Arshdeep Singh",
]

TEAM_B_BATTERS = [
    "Travis Head",
    "Mitchell Marsh",
    "Steve Smith",
    "Glenn Maxwell",
    "Marcus Stoinis",
    "Tim David",
    "Josh Inglis",
    "Pat Cummins",
    "Mitchell Starc",
    "Adam Zampa",
    "Josh Hazlewood",
]

TEAM_A_PACE = ["Jasprit Bumrah", "Arshdeep Singh", "Hardik Pandya"]
TEAM_A_SPIN = ["Kuldeep Yadav", "Axar Patel", "Ravindra Jadeja"]

TEAM_B_PACE = ["Mitchell Starc", "Josh Hazlewood", "Pat Cummins"]
TEAM_B_SPIN = ["Adam Zampa", "Glenn Maxwell", "Marcus Stoinis"]

WICKET_TYPES = ["caught", "bowled", "lbw", "caught", "runout"]
SHOT_FOUR = ["crisp cover drive", "timed pull shot", "flick off the pads", "late cut past point"]
SHOT_SIX = ["lofted straight drive", "monstrous slog sweep", "picked up over deep mid-wicket"]
DOT_DESC = ["sharp yorker", "good-length seam movement", "tight slower ball", "flighted off-break"]


class MatchSimulator:
    def __init__(
        self,
        store: DataStore,
        hub: WebSocketHub,
        ai: AIService,
        settings: Settings,
        redis: Redis | None = None,
    ) -> None:
        self._store = store
        self._hub = hub
        self._ai = ai
        self._settings = settings
        self._redis = redis
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._rng = random.Random()
        self._bg_tasks: set[asyncio.Task[None]] = set()

    @property
    def is_running(self) -> bool:
        return self._running

    async def ensure_demo_match(self) -> None:
        await self._store.ensure_match(
            match_id=self._settings.demo_match_id,
            title="India vs Australia · T20 Live Demo",
            team_a="India",
            team_b="Australia",
            team_a_short="IND",
            team_b_short="AUS",
            max_overs=self._settings.demo_max_overs,
            status="live",
        )

    async def start(self) -> None:
        await self.ensure_demo_match()
        if self._settings.simulator_enabled and self._task is None:
            self._running = True
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        for t in tuple(self._bg_tasks):
            t.cancel()
        self._bg_tasks.clear()

    async def pause(self) -> None:
        self._running = False
        if self._settings.simulator_mode == "daemon":
            if self._redis is None:
                raise RuntimeError("Redis is required to control the daemon simulator")
            await self._redis.set(SIMULATOR_CONTROL_KEY, "false")

    async def resume(self) -> None:
        if self._settings.simulator_mode == "daemon":
            if self._redis is None:
                raise RuntimeError("Redis is required to control the daemon simulator")
            await self._redis.set(SIMULATOR_CONTROL_KEY, "true")
        self._running = True
        if self._settings.simulator_mode == "embedded" and self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        cooldown_ticks = 0
        try:
            while True:
                await asyncio.sleep(self._settings.simulator_interval_seconds)
                try:
                    if self._settings.simulator_mode == "daemon" and self._redis is not None:
                        enabled = await self._redis.get(SIMULATOR_CONTROL_KEY)
                        self._running = (
                            self._settings.simulator_enabled
                            if enabled is None
                            else enabled == "true"
                        )
                    if not self._running:
                        continue
                    match = await self._store.get_match(self._settings.demo_match_id)
                    if match is None:
                        continue
                    if match.status == "completed":
                        cooldown_ticks += 1
                        if cooldown_ticks >= 3:
                            cooldown_ticks = 0
                            reset_match = await self._store.reset_match(match.id)
                            await self._hub.broadcast(
                                match.id,
                                json.dumps(
                                    {
                                        "type": "match_reset",
                                        "match_id": match.id,
                                        "match": reset_match.model_dump(mode="json"),
                                    }
                                ),
                            )
                        continue
                    cooldown_ticks = 0
                    await self.step_match(match.id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Simulator tick error: %s", exc)
        except asyncio.CancelledError:
            return

    def _select_bowler(self, innings: int, over_num: int, max_overs: int) -> str:
        phase = compute_match_phase(over_num, max_overs)
        pace = TEAM_B_PACE if innings % 2 == 1 else TEAM_A_PACE
        spin = TEAM_B_SPIN if innings % 2 == 1 else TEAM_A_SPIN
        if phase == "Middle":
            return spin[(over_num - 1) % len(spin)]
        return pace[(over_num - 1) % len(pace)]

    def _pick_realistic_outcome(
        self,
        *,
        phase: str,
        is_free_hit: bool,
        batter_balls: int,
        batter_pos: int,
        required_rr: float | None,
    ) -> tuple[int, str | None, bool, str | None]:
        # Base weights: [0, 1, 2, 4, 6, extra, wicket]
        if phase == "Powerplay":
            weights = [0.24, 0.30, 0.10, 0.18, 0.08, 0.05, 0.05]
        elif phase == "Middle":
            weights = [0.26, 0.38, 0.12, 0.10, 0.05, 0.04, 0.05]
        else:  # Death
            weights = [0.20, 0.25, 0.11, 0.18, 0.13, 0.05, 0.08]

        # Set batter bonus (6+ balls faced) vs tailender adjustment (pos >= 7)
        if batter_pos >= 7:
            weights[0] += 0.10
            weights[3] = max(0.04, weights[3] - 0.06)
            weights[4] = max(0.02, weights[4] - 0.04)
            weights[6] += 0.04
        elif batter_balls >= 6:
            weights[0] = max(0.14, weights[0] - 0.05)
            weights[3] += 0.03
            weights[4] += 0.02

        # 2nd innings chase pressure adjustment
        if required_rr is not None:
            if required_rr >= 12.0:
                weights[0] = max(0.12, weights[0] - 0.06)
                weights[4] += 0.04
                weights[6] += 0.02
            elif required_rr <= 6.5:
                weights[1] += 0.08
                weights[4] = max(0.02, weights[4] - 0.04)
                weights[6] = max(0.02, weights[6] - 0.04)

        if is_free_hit:
            # On a free hit, batters swing hard and only runout is possible
            weights[4] += 0.06
            weights[6] = 0.01

        outcomes = ["0", "1", "2", "4", "6", "extra", "wicket"]
        choice = self._rng.choices(outcomes, weights=weights, k=1)[0]

        if choice == "extra":
            return 0, self._rng.choice(["wide", "noball"]), False, None
        if choice == "wicket":
            wtype = "runout" if is_free_hit else self._rng.choice(WICKET_TYPES)
            return 0, None, True, wtype
        return int(choice), None, False, None

    async def step_match(
        self,
        match_id: str,
        *,
        batter_runs: int | None = None,
        extra_type: str | None = None,
        is_wicket: bool = False,
        wicket_type: str | None = None,
    ) -> BallRecord | None:
        async with self._lock:
            match = await self._store.get_match(match_id)
            if match is None:
                return None
            if match.status == "completed":
                return None

            balls = await self._store.get_all_balls(match_id)
            seq = (balls[-1].seq + 1) if balls else 1
            innings = match.current_innings
            innings_balls = [b for b in balls if b.innings == innings]

            batters_pool = TEAM_A_BATTERS if innings % 2 == 1 else TEAM_B_BATTERS
            fielding_pool = TEAM_B_BATTERS if innings % 2 == 1 else TEAM_A_BATTERS

            legal_balls_total = sum(1 for b in innings_balls if b.is_legal)
            wickets_total = sum(1 for b in innings_balls if b.is_wicket)
            runs_total = sum(b.total_runs for b in innings_balls)

            if wickets_total >= 10 or legal_balls_total >= match.max_overs * 6:
                return None

            over_num = (legal_balls_total // 6) + 1
            balls_in_over_all = [b for b in innings_balls if b.over == over_num]
            ball_num = len(balls_in_over_all) + 1

            # Determine active batters and positions from innings history
            striker = batters_pool[0]
            non_striker = batters_pool[1]
            next_batter_idx = 2
            for idx, b in enumerate(innings_balls):
                striker = b.batter
                non_striker = b.non_striker
                if b.is_wicket:
                    if next_batter_idx < len(batters_pool):
                        striker = batters_pool[next_batter_idx]
                        next_batter_idx += 1
                elif b.batter_runs % 2 == 1:
                    striker, non_striker = non_striker, striker
                legal_after = sum(1 for x in innings_balls[: idx + 1] if x.is_legal)
                if b.is_legal and legal_after % 6 == 0:
                    striker, non_striker = non_striker, striker

            bowler = self._select_bowler(innings, over_num, match.max_overs)
            is_free_hit = bool(innings_balls and innings_balls[-1].extra_type == "noball")

            # Choose outcome if not explicitly overridden
            if batter_runs is None and extra_type is None and not is_wicket:
                phase = compute_match_phase(over_num, match.max_overs)
                striker_balls = sum(
                    1 for b in innings_balls if b.batter == striker and b.extra_type != "wide"
                )
                striker_pos = batters_pool.index(striker) if striker in batters_pool else 0
                req_rr: float | None = None
                if innings == 2 and match.target_runs is not None:
                    rem_balls = max(1, match.max_overs * 6 - legal_balls_total)
                    req_rr = compute_run_rate(max(0, match.target_runs - runs_total), rem_balls)
                batter_runs, extra_type, is_wicket, wicket_type = self._pick_realistic_outcome(
                    phase=phase,
                    is_free_hit=is_free_hit,
                    batter_balls=striker_balls,
                    batter_pos=striker_pos,
                    required_rr=req_rr,
                )

            b_runs = batter_runs or 0
            if extra_type in ("wide", "noball"):
                extras = 1
            elif extra_type in ("bye", "legbye"):
                extras = b_runs
            else:
                extras = 0
            if extra_type in ("bye", "legbye"):
                b_runs = 0
            total_runs = b_runs + extras
            is_legal = extra_type not in ("wide", "noball")

            # Format realistic dismissal with fielder if caught/runout
            formatted_wicket = wicket_type
            if is_wicket and wicket_type == "caught":
                fielder = self._rng.choice([p for p in fielding_pool if p != bowler])
                formatted_wicket = f"c {fielder} b {bowler}"
            elif is_wicket and wicket_type == "runout":
                fielder = self._rng.choice(fielding_pool)
                formatted_wicket = f"run out ({fielder})"

            new_runs = runs_total + total_runs
            new_wickets = wickets_total + (1 if is_wicket else 0)
            new_legal = legal_balls_total + (1 if is_legal else 0)
            overs_str = format_overs(new_legal)
            rr = compute_run_rate(new_runs, new_legal)
            if is_legal:
                display_over = f"{over_num - 1}.{((new_legal - 1) % 6) + 1}"
            else:
                display_over = f"{over_num - 1}.{(legal_balls_total % 6)}*"

            ball = BallRecord(
                match_id=match_id,
                seq=seq,
                innings=innings,
                over=over_num,
                ball=ball_num,
                display_over=display_over,
                batter_runs=b_runs,
                total_runs=total_runs,
                extras=extras,
                extra_type=extra_type,
                is_legal=is_legal,
                is_free_hit=is_free_hit,
                is_wicket=is_wicket,
                wicket_type=formatted_wicket if is_wicket else None,
                batter=striker,
                non_striker=non_striker,
                bowler=bowler,
                commentary="",
                ai_commentary=None,
                score=new_runs,
                wickets=new_wickets,
                overs=overs_str,
                run_rate=rr,
                created_at=datetime.now(UTC),
            )
            ball = ball.model_copy(update={"commentary": self._build_rich_commentary(ball)})

            await self._store.append_ball(ball)
            await self._hub.broadcast(match_id, ball.model_dump_json())

            self._spawn_ai_commentary(ball)

            legal_in_over_now = sum(
                1 for b in innings_balls if b.over == over_num and b.is_legal
            ) + (1 if is_legal else 0)
            innings_ended = (
                new_wickets >= 10
                or new_legal >= match.max_overs * 6
                or (
                    innings == 2
                    and match.target_runs is not None
                    and new_runs >= match.target_runs
                )
            )

            if legal_in_over_now >= 6 or innings_ended:
                over_runs = (
                    sum(b.total_runs for b in innings_balls if b.over == over_num)
                    + total_runs
                )
                scored = await self._store.score_over_predictions(
                    match_id, innings, over_num, over_runs
                )
                if scored:
                    lb = await self._store.get_leaderboard(match_id)
                    await self._hub.broadcast(
                        match_id,
                        json.dumps(
                            {
                                "type": "leaderboard",
                                "match_id": match_id,
                                "innings": innings,
                                "over": over_num,
                                "actual_runs": over_runs,
                                "leaderboard": [e.model_dump(mode="json") for e in lb],
                            }
                        ),
                    )

            if innings_ended:
                await self._handle_innings_end(match, innings, new_runs)

            return ball

    def _build_rich_commentary(self, ball: BallRecord) -> str:
        prefix = "FREE HIT! " if ball.is_free_hit else ""
        if ball.is_wicket:
            return (
                f"{prefix}OUT! {ball.bowler} strikes — {ball.batter} departs "
                f"({ball.wicket_type or 'out'}) on {ball.display_over}! "
                f"Score: {ball.score}/{ball.wickets}."
            )
        if ball.extra_type == "noball":
            return (
                f"NO BALL! {ball.bowler} oversteps to {ball.batter}; "
                f"free hit coming up ({ball.score}/{ball.wickets})."
            )
        if ball.extra_type:
            return (
                f"{ball.bowler} bowls a {ball.extra_type} to {ball.batter}, "
                f"+{ball.total_runs} extra ({ball.score}/{ball.wickets})."
            )
        if ball.batter_runs == 6:
            shot = self._rng.choice(SHOT_SIX)
            return (
                f"{prefix}SIX! {ball.batter} connects with a {shot} off {ball.bowler} "
                f"on {ball.display_over} ({ball.score}/{ball.wickets})."
            )
        if ball.batter_runs == 4:
            shot = self._rng.choice(SHOT_FOUR)
            return (
                f"{prefix}FOUR! {ball.batter} threads a {shot} off {ball.bowler} "
                f"on {ball.display_over} ({ball.score}/{ball.wickets})."
            )
        if ball.batter_runs == 0:
            desc = self._rng.choice(DOT_DESC)
            return (
                f"{prefix}Dot ball — {desc} from {ball.bowler} to {ball.batter} "
                f"on {ball.display_over} ({ball.score}/{ball.wickets})."
            )
        return (
            f"{prefix}{ball.batter} rotates strike off {ball.bowler} for "
            f"{ball.batter_runs} run(s) on {ball.display_over} ({ball.score}/{ball.wickets})."
        )

    def _spawn_ai_commentary(self, ball: BallRecord) -> None:
        async def _task() -> None:
            try:
                ai_text = await self._ai.generate_ball_commentary(ball)
                await self._store.update_ball_ai_commentary(ball.match_id, ball.seq, ai_text)
                await self._hub.broadcast(
                    ball.match_id,
                    json.dumps(
                        {
                            "type": "commentary",
                            "match_id": ball.match_id,
                            "seq": ball.seq,
                            "ai_commentary": ai_text,
                        }
                    ),
                )
            except Exception:
                pass

        t = asyncio.create_task(_task())
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)

    async def _handle_innings_end(
        self, match: MatchSummary, innings: int, innings_runs: int
    ) -> None:
        updated_match = await self._store.get_match(match.id)
        if updated_match is None:
            return
        balls = await self._store.get_all_balls(match.id)
        inn_score = next(
            (s for s in updated_match.innings_scores if s.innings == innings), None
        )
        if inn_score is not None:
            summary = await self._ai.generate_innings_summary(inn_score, balls)
            await self._store.add_innings_summary(match.id, summary)
            await self._hub.broadcast(
                match.id,
                json.dumps(
                    {
                        "type": "innings_summary",
                        "match_id": match.id,
                        "summary": summary.model_dump(mode="json"),
                    }
                ),
            )

        if innings == 1:
            await self._store.update_match_state(
                match.id,
                current_innings=2,
                target_runs=innings_runs + 1,
            )
        else:
            target = match.target_runs or 0
            if innings_runs >= target:
                winner = f"{match.team_b} won"
            elif innings_runs == target - 1:
                winner = "Match Tied"
            else:
                winner = f"{match.team_a} won by {target - 1 - innings_runs} runs"
            await self._store.update_match_state(
                match.id,
                status="completed",
                winner=winner,
            )
            await self._hub.broadcast(
                match.id,
                json.dumps(
                    {
                        "type": "match_completed",
                        "match_id": match.id,
                        "winner": winner,
                    }
                ),
            )
