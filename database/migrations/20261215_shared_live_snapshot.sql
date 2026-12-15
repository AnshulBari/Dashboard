CREATE TABLE IF NOT EXISTS crease_ingest.live_snapshot (
    id integer PRIMARY KEY CHECK (id = 1),
    payload jsonb,
    fetched_at timestamptz,
    attempted_at timestamptz,
    budget_date date,
    calls integer NOT NULL DEFAULT 0
);
