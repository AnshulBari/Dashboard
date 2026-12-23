-- Additive migration: original player aggregates and ingestion baselines are
-- deliberately retained. Serving selects these full summaries when available.
CREATE TABLE IF NOT EXISTS public.player_career_records (
    player_id uuid NOT NULL REFERENCES public.players(id),
    format varchar(20) NOT NULL,
    scope varchar(30) NOT NULL,
    source varchar(40) NOT NULL,
    source_player_id varchar(50) NOT NULL,
    source_url text NOT NULL,
    source_name varchar(300) NOT NULL,
    source_country varchar(100),
    source_checked_at timestamptz NOT NULL,
    data_updated_at timestamptz NOT NULL,
    last_match_date date,
    fingerprint varchar(64) NOT NULL,
    matches integer NOT NULL CHECK (matches > 0),
    batting_innings integer NOT NULL CHECK (batting_innings >= 0),
    not_outs integer NOT NULL CHECK (not_outs BETWEEN 0 AND batting_innings),
    runs integer NOT NULL CHECK (runs >= 0),
    balls_faced integer, highest_score integer, fours integer, sixes integer,
    fifties integer, hundreds integer,
    bowling_innings integer NOT NULL CHECK (bowling_innings >= 0),
    balls_bowled integer, runs_conceded integer,
    wickets integer NOT NULL CHECK (wickets BETWEEN 0 AND 10 * bowling_innings),
    maidens integer, best_bowling varchar(20), four_wickets integer, five_wickets integer,
    missing_fields json NOT NULL DEFAULT '[]',
    impact_ready boolean NOT NULL DEFAULT true,
    PRIMARY KEY (player_id, format),
    CHECK (format IN ('Test', 'ODI', 'T20I', 'T20')),
    CHECK ((format = 'T20' AND scope = 'ipl') OR (format <> 'T20' AND scope = 'international'))
);
CREATE TABLE IF NOT EXISTS public.career_sync_players (
    player_id uuid PRIMARY KEY REFERENCES public.players(id),
    source_player_id varchar(50) NOT NULL,
    source_name varchar(300) NOT NULL,
    source_url text NOT NULL,
    identity_method varchar(80) NOT NULL,
    identity_evidence json NOT NULL DEFAULT '{}',
    last_checked_at timestamptz, last_success_at timestamptz, last_match_date date,
    next_check_at timestamptz NOT NULL,
    last_error text, attempts integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_career_sync_players_next_check_at ON public.career_sync_players(next_check_at);
CREATE INDEX IF NOT EXISTS ix_career_sync_players_source_player_id ON public.career_sync_players(source_player_id);
-- Public access is through FastAPI's existing read API, not anonymous SQL.
ALTER TABLE public.player_career_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.career_sync_players ENABLE ROW LEVEL SECURITY;
