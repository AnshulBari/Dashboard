-- Additive metadata only: career-impact-v4 and scorecard baselines stay intact.
ALTER TABLE public.player_career_records ADD COLUMN IF NOT EXISTS first_match_date date;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'career_date_order') THEN
        ALTER TABLE public.player_career_records ADD CONSTRAINT career_date_order
          CHECK (first_match_date IS NULL OR last_match_date IS NULL OR first_match_date <= last_match_date);
    END IF;
END $$;
CREATE TABLE IF NOT EXISTS public.player_profile_records (
    player_id uuid PRIMARY KEY REFERENCES public.players(id),
    fields json NOT NULL DEFAULT '{}', field_sources json NOT NULL DEFAULT '{}',
    fingerprint varchar(64) NOT NULL,
    source_checked_at timestamptz NOT NULL, data_updated_at timestamptz NOT NULL
);
ALTER TABLE public.player_profile_records ENABLE ROW LEVEL SECURITY;
-- Ambiguous merged identities are held, never assigned another person's totals.
CREATE TABLE IF NOT EXISTS public.player_identity_reviews (
    player_id uuid PRIMARY KEY REFERENCES public.players(id),
    reason text NOT NULL, evidence json NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.player_identity_reviews ENABLE ROW LEVEL SECURITY;
