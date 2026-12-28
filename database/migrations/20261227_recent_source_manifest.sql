-- Compact source metadata is a denominator for published fixtures, not a claim
-- that Cricsheet has published every official match. No deliveries are stored.
CREATE TABLE IF NOT EXISTS public.scorecard_source_manifest (
    source varchar(40) NOT NULL,
    external_id varchar(100) NOT NULL,
    match_date date NOT NULL,
    format varchar(20) NOT NULL,
    team_a varchar(200) NOT NULL,
    team_b varchar(200) NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'available',
    expected_innings integer,
    fingerprint varchar(64),
    source_url text,
    checked_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, external_id),
    CONSTRAINT scorecard_source_status CHECK (status IN ('available','pending','review','unavailable')),
    CONSTRAINT scorecard_source_innings CHECK (expected_innings IS NULL OR expected_innings BETWEEN 0 AND 4)
);
CREATE INDEX IF NOT EXISTS idx_scorecard_source_window
    ON public.scorecard_source_manifest (format, match_date);
CREATE INDEX IF NOT EXISTS idx_scorecard_source_revision
    ON public.scorecard_source_manifest (updated_at);
ALTER TABLE public.scorecard_source_manifest ENABLE ROW LEVEL SECURITY;
