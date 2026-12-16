-- Additive, backwards-compatible scheduling and review metadata. No source
-- deliveries are retained and existing catalog/career baselines are untouched.
ALTER TABLE crease_ingest.scorecard_imports
    ADD COLUMN IF NOT EXISTS analytics_version integer NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_job_state (
    job_name text PRIMARY KEY,
    start_after text,
    consecutive_failures integer NOT NULL DEFAULT 0,
    next_retry_at timestamptz,
    last_attempt_at timestamptz,
    last_success_at timestamptz,
    last_data_at timestamptz,
    last_status text
);
ALTER TABLE crease_ingest.scorecard_job_state
    ADD COLUMN IF NOT EXISTS analytics_date date;

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_job_runs (
    id uuid PRIMARY KEY,
    job_name text NOT NULL,
    mode text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'running',
    counts jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_code text
);
CREATE INDEX IF NOT EXISTS scorecard_job_runs_started_idx
    ON crease_ingest.scorecard_job_runs (started_at DESC);

CREATE TABLE IF NOT EXISTS crease_ingest.scorecard_import_reviews (
    external_id text PRIMARY KEY,
    fingerprint text NOT NULL,
    attempts integer NOT NULL,
    reason text NOT NULL,
    first_seen_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    next_retry_at timestamptz NOT NULL,
    resolved_at timestamptz
);
CREATE INDEX IF NOT EXISTS scorecard_import_reviews_pending_idx
    ON crease_ingest.scorecard_import_reviews (next_retry_at)
    WHERE resolved_at IS NULL;

REVOKE ALL ON crease_ingest.scorecard_job_state,
    crease_ingest.scorecard_job_runs, crease_ingest.scorecard_import_reviews
    FROM PUBLIC, anon, authenticated;
