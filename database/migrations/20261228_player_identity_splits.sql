-- A composite identity cannot be redirected to one of several people.
-- Preserve its anchor and attach separately verified registry-owned profiles.
CREATE TABLE IF NOT EXISTS public.player_identity_splits (
    anchor_player_id uuid NOT NULL REFERENCES public.players(id),
    registry_id varchar(100) NOT NULL,
    canonical_player_id uuid NOT NULL REFERENCES public.players(id),
    reference text NOT NULL,
    evidence json NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (anchor_player_id, registry_id),
    CONSTRAINT player_identity_split_not_self CHECK (anchor_player_id <> canonical_player_id)
);
CREATE INDEX IF NOT EXISTS idx_player_identity_split_owner
    ON public.player_identity_splits (canonical_player_id);
ALTER TABLE public.player_identity_splits ENABLE ROW LEVEL SECURITY;
