-- Reviewed scope overlays preserve imported scorecards and their original format.
CREATE TABLE IF NOT EXISTS public.match_classification_reviews (
    match_id uuid PRIMARY KEY REFERENCES public.matches(id),
    reason text NOT NULL,
    scope varchar(30) NOT NULL DEFAULT 'unofficial_t20',
    evidence json NOT NULL DEFAULT '{}',
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT match_classification_review_scope CHECK (scope = 'unofficial_t20')
);
ALTER TABLE public.match_classification_reviews ENABLE ROW LEVEL SECURITY;
