# Live scores in Crease

Crease displays the officially offered [Cricket Pulse Live widget](https://cricketpulse.live/widgets)
on the dashboard, Live Center, and Matches page. It requires no API key. Scores are
loaded directly from the provider in an isolated iframe; this does not scrape a
score website, call the metered backend API, or import live scores into historical
statistics. The provider's built-in credit remains visible. Crease adds no second
attribution line; the separate toolbar link opens the feed if loading fails.

## Coverage

The feed shows the provider's all-match view, with no team selector or saved-team
preference. No match ID or tournament season is hardcoded. All surfaces request
the maximum supported limit of ten matches so compact cards do not impose an
additional two-match limit.

This is an **all-match feed across all formats**, independent of the global format
filter. It can include domestic and women's matches. The provider controls which
live matches, fixtures, and recent results it covers; an empty feed is possible. A
direct provider link is available if the frame cannot load. IPL-specific live
coverage needs a verified provider series ID before it can be selected explicitly.

The free widget does not expose status/date filters, pagination, or a custom
footer option. Consequently, it cannot enforce a next-72-hours fixture window or
exclude completed results, and ten entries are not a guarantee of complete global
live coverage. The user chose to retain the free widget with these limitations.
An API-backed integration is required for precise match selection. The iframe's
internal branding and app link are provider-controlled and remain intact.

## Refresh behavior

- Crease reloads the same iframe every 65 seconds while the browser tab and widget
  are visible. This also updates upcoming-only feeds when a fixture starts.
- Returning to the tab or scrolling back refreshes an overdue feed immediately.
- Background tabs and offscreen widgets do not keep reloading. Route changes
  dispose of timers and listeners.
- The provider may additionally refresh live scores inside the frame at its own
  documented 30-second interval. A fetch interval is not a guarantee of the
  provider's score freshness or availability.
- Resizing accepts only `cpl-embed-height` messages from the provider origin and
  the exact iframe window, with a finite height between 100 and 4,000 pixels.
  Reloading retains the last measured height to avoid collapsing the card.

No Vercel cron job, additional credential, database migration, or paid polling
quota is needed for this visitor-facing feed.

## Optional native API

The existing native scorecards and shared backend cache remain available. To use
them, configure `CRICKETDATA_API_KEY` on the backend and set the **build-time**
frontend environment variable `VITE_LIVE_SCORE_SOURCE=cricketdata`, then redeploy.
Native feed errors, stale snapshots, or a disconnected provider fall back to the
widget. With the default widget source, native `/api/live/` polling is disabled.

Historical results and player/team statistics retain their independent data
pipeline and update schedule. The embedded feed is not evidence that a match has
been backfilled into the catalog.

## Release checks

Run `npm run build` in `frontend/`. In a browser check `/live`, `/matches`, and `/`
at desktop and mobile widths, confirm there is no team selector or duplicate credit,
observe a 65-second reload,
and confirm offscreen and route-away frames stop reloading. On `/matches`, also
confirm the separate recently concluded match cards still open native scorecards.
