import json
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import Settings
from app.models.schemas import (
    BallRecord,
    InningsScore,
    InningsSummaryRecord,
    MatchSummary,
)

# Deterministic local blocklist for fast, reliable moderation even without an LLM key.
_ABUSIVE_PATTERNS = [
    re.compile(r"\b(fuck|shit|bitch|asshole|bastard|dick|cunt|whore|slut|retard)\b", re.I),
    re.compile(r"\b(idiot|moron|stupid\s+fan|kill\s+yourself|kys|die\s+loser)\b", re.I),
    re.compile(r"\b(hate\s+all|scam\s+link|buy\s+crypto)\b", re.I),
]

_REFUSAL_MSG = (
    "I cannot answer that from the stored match data. "
    "I can only answer questions about the current match scorecard, batters, bowlers, "
    "run rate, extras, and ball-by-ball events."
)


class AIService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _active_provider(self) -> str:
        pref = self._settings.llm_provider.lower()
        if pref == "none":
            return "none"
        if pref in ("gemini", "groq", "openrouter"):
            return pref
        if self._settings.gemini_api_key:
            return "gemini"
        if self._settings.groq_api_key:
            return "groq"
        if self._settings.openrouter_api_key:
            return "openrouter"
        return "none"

    async def _call_llm(
        self, system_prompt: str, user_prompt: str, max_tokens: int = 180
    ) -> str | None:
        provider = self._active_provider()
        if provider == "none":
            return None

        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                if provider == "gemini" and self._settings.gemini_api_key:
                    key = self._settings.gemini_api_key.get_secret_value()
                    model = self._settings.gemini_model
                    url = (
                        f"https://generativelanguage.googleapis.com/v1beta/models/"
                        f"{model}:generateContent?key={key}"
                    )
                    resp = await client.post(
                        url,
                        json={
                            "systemInstruction": {"parts": [{"text": system_prompt}]},
                            "contents": [{"parts": [{"text": user_prompt}]}],
                            "generationConfig": {
                                "temperature": 0.2,
                                "maxOutputTokens": max_tokens,
                            },
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        text = (
                            data.get("candidates", [{}])[0]
                            .get("content", {})
                            .get("parts", [{}])[0]
                            .get("text", "")
                        )
                        return str(text).strip() or None

                elif provider == "groq" and self._settings.groq_api_key:
                    key = self._settings.groq_api_key.get_secret_value()
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": self._settings.groq_model,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.2,
                            "max_tokens": max_tokens,
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        text = data["choices"][0]["message"]["content"]
                        return str(text).strip() or None

                elif provider == "openrouter" and self._settings.openrouter_api_key:
                    key = self._settings.openrouter_api_key.get_secret_value()
                    resp = await client.post(
                        "https://openrouter.ai/api/v1/chat/completions",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": self._settings.openrouter_model,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.2,
                            "max_tokens": max_tokens,
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        text = data["choices"][0]["message"]["content"]
                        return str(text).strip() or None
        except Exception:
            return None
        return None

    async def generate_ball_commentary(self, ball: BallRecord) -> str:
        fallback = self._fallback_ball_commentary(ball)
        if self._active_provider() == "none":
            return fallback

        ball_facts = {
            "over": ball.display_over,
            "bowler": ball.bowler,
            "batter": ball.batter,
            "batter_runs": ball.batter_runs,
            "total_runs": ball.total_runs,
            "extra_type": ball.extra_type,
            "is_wicket": ball.is_wicket,
            "wicket_type": ball.wicket_type,
            "team_score": f"{ball.score}/{ball.wickets}",
        }
        llm_text = await self._call_llm(
            system_prompt=(
                "You are a cricket commentator. Write exactly ONE crisp sentence (max 22 words) "
                "describing this delivery using ONLY the JSON facts provided. Never invent any "
                "other numbers, player history, or match context."
            ),
            user_prompt=json.dumps(ball_facts),
            max_tokens=70,
        )
        return llm_text or fallback

    @staticmethod
    def _fallback_ball_commentary(ball: BallRecord) -> str:
        if ball.is_wicket:
            wtype = ball.wicket_type or "out"
            return (
                f"OUT! {ball.bowler} removes {ball.batter} ({wtype}) on {ball.display_over}; "
                f"score moves to {ball.score}/{ball.wickets}."
            )
        if ball.extra_type:
            return (
                f"{ball.bowler} delivers a {ball.extra_type} to {ball.batter}, "
                f"adding {ball.total_runs} run(s) ({ball.score}/{ball.wickets})."
            )
        if ball.batter_runs == 6:
            return (
                f"SIX! {ball.batter} launches {ball.bowler} over the ropes on {ball.display_over} "
                f"({ball.score}/{ball.wickets})."
            )
        if ball.batter_runs == 4:
            return (
                f"FOUR! {ball.batter} finds the boundary off {ball.bowler} on {ball.display_over} "
                f"({ball.score}/{ball.wickets})."
            )
        if ball.batter_runs == 0:
            return (
                f"Dot ball from {ball.bowler} to {ball.batter} on {ball.display_over}; "
                f"tight bowling at {ball.score}/{ball.wickets}."
            )
        return (
            f"{ball.batter} works {ball.bowler} for {ball.batter_runs} run(s) on "
            f"{ball.display_over} ({ball.score}/{ball.wickets})."
        )

    async def moderate_chat_message(self, text: str) -> tuple[bool, str | None]:
        cleaned = text.strip()
        if not cleaned:
            return False, "Message cannot be empty."

        for pattern in _ABUSIVE_PATTERNS:
            if pattern.search(cleaned):
                return False, "Message blocked by moderation policy for abusive language."

        if self._active_provider() != "none":
            verdict = await self._call_llm(
                system_prompt=(
                    "You are a strict chat moderator for a sports fan chat. "
                    "Reply with ONLY 'ALLOW' or 'BLOCK: <short reason>'. "
                    "Block hate speech, slurs, profanity, harassment, threats, or spam."
                ),
                user_prompt=cleaned,
                max_tokens=30,
            )
            if verdict and verdict.upper().startswith("BLOCK"):
                reason = verdict.split(":", 1)[1].strip() if ":" in verdict else "Abusive content"
                return False, f"Message blocked by AI moderation: {reason}"

        return True, None

    @staticmethod
    def build_match_facts(match: MatchSummary, balls: list[BallRecord]) -> dict[str, Any]:
        innings_list: list[dict[str, Any]] = []
        all_batters: list[dict[str, Any]] = []
        all_bowlers: list[dict[str, Any]] = []

        for inn in match.innings_scores:
            innings_list.append(
                {
                    "innings": inn.innings,
                    "batting_team": inn.batting_team,
                    "bowling_team": inn.bowling_team,
                    "runs": inn.runs,
                    "wickets": inn.wickets,
                    "overs": inn.overs,
                    "run_rate": inn.run_rate,
                    "extras": inn.extras,
                    "completed": inn.completed,
                    "batters": [b.model_dump() for b in inn.batters],
                    "bowlers": [bw.model_dump() for bw in inn.bowlers],
                }
            )
            for b in inn.batters:
                all_batters.append(
                    {"innings": inn.innings, "team": inn.batting_team, **b.model_dump()}
                )
            for bw in inn.bowlers:
                all_bowlers.append(
                    {"innings": inn.innings, "team": inn.bowling_team, **bw.model_dump()}
                )

        top_scorer = max(all_batters, key=lambda x: (x["runs"], -x["balls"]), default=None)
        top_bowler = max(all_bowlers, key=lambda x: (x["wickets"], -x["runs"]), default=None)

        return {
            "match_id": match.id,
            "title": match.title,
            "status": match.status,
            "teams": [match.team_a, match.team_b],
            "current_innings": match.current_innings,
            "target_runs": match.target_runs,
            "winner": match.winner,
            "total_balls_recorded": len(balls),
            "innings": innings_list,
            "top_scorer": top_scorer,
            "top_bowler": top_bowler,
            "recent_balls": [
                {
                    "seq": b.seq,
                    "innings": b.innings,
                    "over": b.display_over,
                    "batter": b.batter,
                    "bowler": b.bowler,
                    "total_runs": b.total_runs,
                    "is_wicket": b.is_wicket,
                    "commentary": b.commentary,
                }
                for b in balls[-6:]
            ],
        }

    async def answer_match_question(
        self, question: str, match: MatchSummary, balls: list[BallRecord]
    ) -> str:
        facts = self.build_match_facts(match, balls)
        if not balls:
            return "No balls have been bowled in this match yet, so no match stats are available."

        q = question.strip().lower()
        # Reject clearly out-of-scope questions before even calling an LLM.
        out_of_scope = (
            "weather",
            "rain",
            "pitch",
            "toss",
            "stadium",
            "umpire",
            "crowd",
            "age",
            "birthday",
            "salary",
            "net worth",
            "career",
            "world cup",
            "ipl",
            "betting",
            "odds",
            "predict who will win",
            "tomorrow",
        )
        if any(term in q for term in out_of_scope):
            return _REFUSAL_MSG

        if self._active_provider() != "none":
            llm_answer = await self._call_llm(
                system_prompt=(
                    "You are Krikbuzz Match Analyst. Answer the fan's question using ONLY the "
                    "JSON match facts below. NEVER invent, estimate, or extrapolate any number, "
                    "player, or event. If the JSON does not contain enough information to answer "
                    f"with 100% certainty, reply verbatim with: {_REFUSAL_MSG}"
                ),
                user_prompt=f"Match facts:\n{json.dumps(facts)}\n\nQuestion: {question}",
                max_tokens=180,
            )
            if llm_answer:
                return llm_answer

        return self._deterministic_qa(q, facts)

    @staticmethod
    def _deterministic_qa(q: str, facts: dict[str, Any]) -> str:
        innings = facts["innings"]
        latest_inn = innings[-1] if innings else None

        if any(
            k in q
            for k in ("top scorer", "highest scorer", "most runs", "leading scorer", "best batter")
        ):
            top = facts.get("top_scorer")
            if not top:
                return _REFUSAL_MSG
            return (
                f"The top scorer so far is {top['name']} ({top['team']}) with "
                f"{top['runs']} runs off {top['balls']} balls "
                f"({top['fours']} fours, {top['sixes']} sixes, SR {top['strike_rate']})."
            )

        if any(k in q for k in ("top bowler", "most wickets", "leading wicket", "best bowler")):
            bw = facts.get("top_bowler")
            if not bw:
                return _REFUSAL_MSG
            return (
                f"The leading bowler is {bw['name']} ({bw['team']}) with "
                f"{bw['wickets']} wicket(s) for {bw['runs']} runs in {bw['overs']} overs "
                f"(Econ {bw['economy']})."
            )

        if any(k in q for k in ("score", "wickets", "overs", "run rate", "target", "status")):
            if not latest_inn:
                return _REFUSAL_MSG
            parts = [
                f"{latest_inn['batting_team']} are {latest_inn['runs']}/{latest_inn['wickets']} "
                f"in {latest_inn['overs']} overs (Run Rate {latest_inn['run_rate']})."
            ]
            if facts.get("target_runs"):
                needed = max(0, int(facts["target_runs"]) - int(latest_inn["runs"]))
                parts.append(f"Target is {facts['target_runs']} ({needed} needed).")
            if facts.get("winner"):
                parts.append(f"Result: {facts['winner']}.")
            return " ".join(parts)

        if any(k in q for k in ("last ball", "recent", "latest ball", "what happened")):
            recent = facts.get("recent_balls", [])
            if not recent:
                return _REFUSAL_MSG
            last = recent[-1]
            return f"Last ball ({last['over']}): {last['commentary']}"

        if "extras" in q and latest_inn:
            return f"Extras in innings {latest_inn['innings']}: {latest_inn['extras']}."

        # Check if a specific batter or bowler name is mentioned in the question
        for inn in innings:
            for b in inn["batters"]:
                if b["name"].lower() in q:
                    status_str = f"out ({b['dismissal']})" if b["out"] else "not out"
                    return (
                        f"{b['name']}: {b['runs']} runs off {b['balls']} balls "
                        f"({b['fours']}x4, {b['sixes']}x6, SR {b['strike_rate']}, {status_str})."
                    )
            for bw in inn["bowlers"]:
                if bw["name"].lower() in q:
                    return (
                        f"{bw['name']}: {bw['overs']} overs, {bw['runs']} runs, "
                        f"{bw['wickets']} wicket(s), economy {bw['economy']}."
                    )

        return _REFUSAL_MSG

    async def generate_innings_summary(
        self,
        innings_score: InningsScore,
        balls: list[BallRecord],
    ) -> InningsSummaryRecord:
        top_batter = max(innings_score.batters, key=lambda b: (b.runs, -b.balls), default=None)
        top_bowler = max(innings_score.bowlers, key=lambda bw: (bw.wickets, -bw.runs), default=None)
        inn_balls = [b for b in balls if b.innings == innings_score.innings]
        boundaries = sum(1 for b in inn_balls if b.batter_runs in (4, 6))

        fallback_highlights = [
            (
                f"Team total: {innings_score.batting_team} posted "
                f"{innings_score.runs}/{innings_score.wickets} in {innings_score.overs} overs "
                f"(RR {innings_score.run_rate})."
            ),
            (
                f"Top batter: {top_batter.name} scored {top_batter.runs} ({top_batter.balls}b)."
                if top_batter
                else "No batter recorded runs."
            ),
            (
                f"Key bowler: {top_bowler.name} took {top_bowler.wickets}/{top_bowler.runs} "
                f"with {boundaries} total boundaries in the innings."
                if top_bowler
                else f"Innings featured {boundaries} boundaries."
            ),
        ]

        highlights = fallback_highlights
        if self._active_provider() != "none":
            facts = {
                "innings": innings_score.innings,
                "batting_team": innings_score.batting_team,
                "score": f"{innings_score.runs}/{innings_score.wickets}",
                "overs": innings_score.overs,
                "run_rate": innings_score.run_rate,
                "boundaries": boundaries,
                "top_batter": top_batter.model_dump() if top_batter else None,
                "top_bowler": top_bowler.model_dump() if top_bowler else None,
            }
            llm_resp = await self._call_llm(
                system_prompt=(
                    "Summarize this cricket innings as a JSON array of exactly 3 short highlight "
                    "strings using ONLY the provided facts. No markdown, just JSON array."
                ),
                user_prompt=json.dumps(facts),
                max_tokens=180,
            )
            if llm_resp:
                try:
                    parsed = json.loads(llm_resp)
                    if isinstance(parsed, list) and len(parsed) == 3:
                        highlights = [str(item) for item in parsed]
                except Exception:
                    pass

        return InningsSummaryRecord(
            innings=innings_score.innings,
            batting_team=innings_score.batting_team,
            score=f"{innings_score.runs}/{innings_score.wickets} ({innings_score.overs} ov)",
            highlights=highlights,
            generated_at=datetime.now(UTC),
        )
