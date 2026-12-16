-- Run after the production dry run succeeds. The token lives in Supabase Vault.
SELECT cron.schedule(
    'crease-completed-scorecards',
    '*/15 * * * *',
    $job$
    SELECT net.http_post(
        url := 'https://crease-iota.vercel.app/api/internal/completed-scorecards',
        headers := jsonb_build_object(
            'Authorization', 'Bearer ' || secret.decrypted_secret,
            'Content-Type', 'application/json'
        ),
        body := '{}'::jsonb,
        timeout_milliseconds := 180000
    )
    FROM vault.decrypted_secrets secret
    WHERE secret.name = 'crease_completed_scorecards_token';
    $job$
);
