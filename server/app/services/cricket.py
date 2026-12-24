from typing import Literal

from app.models.schemas import (
    BallRecord,
    BatterStat,
    BowlerStat,
    Bucket,
    FallOfWicket,
    InningsScore,
    Partnership,
)

BUCKET_ORDER: dict[Bucket, int] = {"0-5": 0, "6-10": 1, "11+": 2}


def format_overs(legal_balls: int) -> str:
    return f"{legal_balls // 6}.{legal_balls % 6}"


def compute_run_rate(runs: int, legal_balls: int) -> float:
    if legal_balls <= 0:
        return 0.0
    return round(runs / (legal_balls / 6.0), 2)


def compute_match_phase(
    current_over: int, max_overs: int
) -> Literal["Powerplay", "Middle", "Death"]:
    if max_overs <= 0:
        return "Powerplay"
    ratio = current_over / max_overs
    if ratio <= 0.4:
        return "Powerplay"
    if ratio <= 0.8:
        return "Middle"
    return "Death"


def bucket_for_runs(runs: int) -> Bucket:
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def score_prediction(predicted: Bucket, actual_runs: int) -> int:
    actual = bucket_for_runs(actual_runs)
    diff = abs(BUCKET_ORDER[predicted] - BUCKET_ORDER[actual])
    if diff == 0:
        return 10
    if diff == 1:
        return 3
    return 0


def compute_innings_scores(
    balls: list[BallRecord],
    team_a: str,
    team_b: str,
    max_overs: int,
) -> list[InningsScore]:
    by_innings: dict[int, list[BallRecord]] = {}
    for ball in balls:
        by_innings.setdefault(ball.innings, []).append(ball)

    scores: list[InningsScore] = []
    for innings_num in sorted(by_innings.keys()):
        innings_balls = by_innings[innings_num]
        batting_team = team_a if innings_num % 2 == 1 else team_b
        bowling_team = team_b if innings_num % 2 == 1 else team_a

        runs = 0
        wickets = 0
        legal_balls = 0
        extras = 0
        partnership_runs = 0
        partnership_balls = 0
        batters: dict[str, BatterStat] = {}
        bowlers: dict[str, BowlerStat] = {}
        fow: list[FallOfWicket] = []
        active_pair: tuple[str, str] = ("", "")

        for b in innings_balls:
            runs += b.total_runs
            extras += b.extras
            if b.is_legal:
                legal_balls += 1
            if b.extra_type != "wide":
                partnership_balls += 1
            partnership_runs += b.total_runs
            active_pair = (b.batter, b.non_striker)

            batter = batters.setdefault(b.batter, BatterStat(name=b.batter))
            if b.non_striker and b.non_striker not in batters:
                batters[b.non_striker] = BatterStat(name=b.non_striker)

            if b.extra_type != "wide":
                batter.balls += 1
            batter.runs += b.batter_runs
            if b.batter_runs == 4:
                batter.fours += 1
            elif b.batter_runs == 6:
                batter.sixes += 1
            batter.strike_rate = (
                round((batter.runs / batter.balls) * 100.0, 1) if batter.balls > 0 else 0.0
            )
            if b.is_wicket:
                wickets += 1
                dismissal_text = b.wicket_type or "out"
                batter.out = True
                batter.dismissal = dismissal_text
                fow.append(
                    FallOfWicket(
                        wicket_number=wickets,
                        runs=runs,
                        overs=format_overs(legal_balls),
                        batter=b.batter,
                        dismissal=dismissal_text,
                    )
                )
                partnership_runs = 0
                partnership_balls = 0

            bowler = bowlers.setdefault(b.bowler, BowlerStat(name=b.bowler))
            if b.is_legal:
                bowler.legal_balls += 1
                bowler.overs = format_overs(bowler.legal_balls)
            if b.extra_type not in ("bye", "legbye"):
                bowler.runs += b.total_runs
            if b.is_wicket and b.wicket_type != "runout":
                bowler.wickets += 1
            bowler.economy = compute_run_rate(bowler.runs, bowler.legal_balls)

        completed = wickets >= 10 or legal_balls >= max_overs * 6
        partnership = (
            Partnership(
                runs=partnership_runs,
                balls=partnership_balls,
                batter_a=active_pair[0],
                batter_b=active_pair[1],
            )
            if active_pair[0]
            else None
        )
        scores.append(
            InningsScore(
                innings=innings_num,
                batting_team=batting_team,
                bowling_team=bowling_team,
                runs=runs,
                wickets=wickets,
                legal_balls=legal_balls,
                overs=format_overs(legal_balls),
                run_rate=compute_run_rate(runs, legal_balls),
                extras=extras,
                completed=completed,
                partnership=partnership,
                fall_of_wickets=fow,
                batters=list(batters.values()),
                bowlers=list(bowlers.values()),
            )
        )
    return scores
