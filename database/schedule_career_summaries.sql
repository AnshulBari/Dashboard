-- Reuse the existing scheduled-job credential in Supabase Vault. Refresh batches
-- are bounded; active careers are checked daily and older careers monthly.
SELECT cron.schedule(
    'crease-career-summaries',
    '7,22,37,52 * * * *',
    $job$
    SELECT net.http_post(
        url := 'https://crease-iota.vercel.app/api/internal/career-summaries?limit=40',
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
