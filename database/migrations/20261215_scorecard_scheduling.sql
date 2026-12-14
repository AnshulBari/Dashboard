CREATE SCHEMA IF NOT EXISTS crease_ingest;
REVOKE ALL ON SCHEMA crease_ingest FROM PUBLIC, anon, authenticated;

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_imports (
    external_id varchar(100) PRIMARY KEY REFERENCES public.matches(external_id),
    revision integer NOT NULL,
    fingerprint text NOT NULL
);

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_player_ids (
    source_id text PRIMARY KEY,
    player_id uuid NOT NULL UNIQUE REFERENCES public.players(id)
);

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_lineups (
    match_id uuid NOT NULL REFERENCES public.matches(id),
    player_id uuid NOT NULL REFERENCES public.players(id),
    team_id uuid NOT NULL REFERENCES public.teams(id),
    PRIMARY KEY (match_id, player_id)
);

CREATE INDEX IF NOT EXISTS scorecard_lineups_player_idx
    ON crease_ingest.scorecard_lineups(player_id, match_id);

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_career_baselines (
    stat_table text NOT NULL,
    player_id uuid NOT NULL REFERENCES public.players(id),
    format text NOT NULL,
    totals text NOT NULL,
    PRIMARY KEY (stat_table, player_id, format)
);
