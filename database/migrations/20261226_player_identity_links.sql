-- A reviewed, flat alias layer. Never rewrites original scorecard player IDs.
CREATE TABLE IF NOT EXISTS public.player_identity_links (
    alias_player_id uuid PRIMARY KEY REFERENCES public.players(id),
    canonical_player_id uuid NOT NULL REFERENCES public.players(id),
    evidence json NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT player_identity_link_not_self CHECK (alias_player_id <> canonical_player_id)
);
CREATE INDEX IF NOT EXISTS ix_player_identity_links_canonical
    ON public.player_identity_links(canonical_player_id);
ALTER TABLE public.player_identity_links ENABLE ROW LEVEL SECURITY;
