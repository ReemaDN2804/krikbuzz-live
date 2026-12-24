# Krikbuzz Live — Architecture

## System Overview

Krikbuzz Live is split into a mobile-first React PWA client (`client/`) and an asynchronous FastAPI service (`server/`) backed by PostgreSQL and Redis.

```
Client (React PWA + WS + Service Worker)
   │  HTTPS / WSS
   ▼
FastAPI API + WebSocket Hub
   ├── Auth & RBAC (JWT + bcrypt, roles: fan, admin)
   ├── Match Simulator (always-live `demo` match, 2.5s cadence)
   ├── Prediction & Leaderboard Engine (atomic over locking & scoring)
   ├── Chat Moderation + Sliding-Window Rate Limiter (5 msgs / 10s)
   ├── Grounded AI Service (Gemini / Groq / OpenRouter + deterministic fallback)
   ├── PostgreSQL (users, matches, balls, predictions, chat_messages)
   └── Redis (Pub/Sub `krikbuzz:match:*` + rate-limit sorted sets)
```

## 1. How a Reconnecting Fan Gets Missed Balls (Zero-Gap Replay)

When a client connects to `WS /ws?matchId=<id>&since=<seq>`:

1. **Subscribe First**: The server registers the client's bounded `asyncio.Queue` in `WebSocketHub` *before* querying the database. Any live ball broadcast during the database read is buffered in this queue.
2. **Replay**: The server queries `balls` where `match_id = id AND seq > since` ordered by `seq ASC`, and sends each missed ball over the socket, tracking `last_sent_seq`.
3. **Deduplicate & Drain**: Before entering the live loop, the server drains any items already buffered in the queue, skipping any `ball` event with `seq <= last_sent_seq`.
4. **Live Stream**: The server streams subsequent messages from the queue, maintaining strict monotonic `seq` ordering.

## 2. How We Stop the AI From Inventing Stats

- **Structured Fact Grounding**: `AIService.build_match_facts` computes exact totals, strike rates, economy rates, top scorer, top bowler, and recent deliveries directly from stored `balls` rows.
- **Strict Prompt & Temperature**: The LLM receives *only* this JSON payload with `temperature=0.2` and explicit instructions to never extrapolate or invent numbers, and to return a fixed refusal string if the data cannot answer the question.
- **Out-of-Scope Pre-Filter & Deterministic Fallback**: Questions about external facts (weather, pitch, career stats, betting odds) are rejected immediately before any LLM call. When no external LLM key is configured or an upstream call fails, a deterministic grounded QA engine answers directly from the computed `facts` dictionary.
- **Non-Blocking Ball Commentary**: The simulator broadcasts each `BallRecord` immediately (with instant rule-based commentary), then spawns a background task to generate 1-line AI commentary from *only* that ball's data and broadcasts a `commentary` patch event.

## 3. Multi-Instance Scaling & What Breaks First at 100,000 Fans

### Multi-Instance WebSocket Fan-Out
Each API instance runs a Redis `psubscribe("krikbuzz:match:*")` listener. Calling `hub.broadcast(match_id, payload)` publishes to Redis, and every instance fans the message out to its own local connection queues.

### What Breaks First at 100,000 Concurrent Fans
1. **Database Read Amplification**: If 100,000 clients each call `GET /api/matches/demo` after every ball or reconnect simultaneously, re-aggregating `balls` in Postgres on every request will saturate DB CPU/connections.
   - *Mitigation*: Cache the computed `MatchSummary` and recent balls in Redis (or serve via CDN/edge cache with 1s TTL) and update incrementally on each ball append.
2. **Single-Process File Descriptors & Event Loop**: One Uvicorn worker cannot hold 100k TLS/WebSocket connections or serialize 100k `send_text` calls in <1s.
   - *Mitigation*: Horizontally scale stateless WS gateway pods behind an L7 load balancer, each handling ~5k–10k connections, fed by Redis Pub/Sub (or NATS/Kafka for higher fan-out throughput).
3. **Reconnect Thundering Herd**: After a brief network blip, 100k clients reconnecting at once with `since=<seq>` will spike DB reads.
   - *Mitigation*: Exponential backoff with jitter on the client (`1s..8s`) and serving recent `balls?since=` windows from a Redis sorted set (`ZRANGEBYSCORE`) instead of hitting Postgres.
