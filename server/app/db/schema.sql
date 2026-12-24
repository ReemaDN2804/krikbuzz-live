CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'fan'
        CHECK (role IN ('fan', 'admin')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    team_a TEXT NOT NULL DEFAULT 'India',
    team_b TEXT NOT NULL DEFAULT 'Australia',
    team_a_short TEXT NOT NULL DEFAULT 'IND',
    team_b_short TEXT NOT NULL DEFAULT 'AUS',
    format TEXT NOT NULL DEFAULT 'T20',
    max_overs SMALLINT NOT NULL DEFAULT 20 CHECK (max_overs > 0),
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled', 'live', 'completed', 'abandoned')),
    current_innings SMALLINT NOT NULL DEFAULT 1,
    target_runs INTEGER,
    winner TEXT,
    innings_summaries JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS balls (
    match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    seq BIGINT NOT NULL CHECK (seq > 0),
    innings SMALLINT NOT NULL CHECK (innings > 0),
    over_number SMALLINT NOT NULL CHECK (over_number >= 0),
    ball_number SMALLINT NOT NULL CHECK (ball_number BETWEEN 1 AND 12),
    batter_runs SMALLINT NOT NULL DEFAULT 0 CHECK (batter_runs BETWEEN 0 AND 6),
    total_runs SMALLINT NOT NULL DEFAULT 0 CHECK (total_runs >= 0),
    extras SMALLINT NOT NULL DEFAULT 0 CHECK (extras >= 0),
    extra_type TEXT,
    is_legal BOOLEAN NOT NULL DEFAULT TRUE,
    is_wicket BOOLEAN NOT NULL DEFAULT FALSE,
    wicket_type TEXT,
    batter TEXT NOT NULL DEFAULT '',
    non_striker TEXT NOT NULL DEFAULT '',
    bowler TEXT NOT NULL DEFAULT '',
    commentary TEXT NOT NULL DEFAULT '',
    ai_commentary TEXT,
    event JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (match_id, seq)
);

CREATE INDEX IF NOT EXISTS balls_match_created_idx
    ON balls (match_id, created_at DESC);

CREATE TABLE IF NOT EXISTS predictions (
    id TEXT PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    innings SMALLINT NOT NULL CHECK (innings > 0),
    over_number SMALLINT NOT NULL CHECK (over_number > 0),
    bucket TEXT NOT NULL CHECK (bucket IN ('0-5', '6-10', '11+')),
    points SMALLINT,
    actual_runs SMALLINT,
    scored_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (match_id, user_id, innings, over_number)
);

CREATE INDEX IF NOT EXISTS predictions_match_user_idx
    ON predictions (match_id, user_id);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_name TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS chat_messages_match_created_idx
    ON chat_messages (match_id, created_at DESC);
