# Crease UI contract

The shared workspace uses a centered 1280px container including gutters of
24px on desktop and 16px on phones. PageHeader contains a 38px desktop title,
14px subtitle, contextual actions and the applicable format control. Phone
titles are 32px. The stadium photograph is restricted to the overview spotlight.

Shared CSS tokens in `frontend/src/crease.css` define body14, caption12,
card-title17, hero56 maximum, radius16, border and shadow. True section eyebrows
may use11px. Mint is the interaction accent; other colors describe actual status
or a cricket format. Numeric tables use tabular figures and right alignment.

The header has one row. Mobile navigation uses a bottom dock with More for
secondary destinations. All interactive targets should be at least44px.
FormatFilter and Rankings read the same URL-derived outlet context. Live,
coverage, methodology, fixed tournament editions and individual scorecards
have no global format control. Legacy uppercase format links are normalized.

Keep user-readable copy on solid surfaces. Repeated directory cards have no
backdrop filter; primary frosted modules use10px desktop /6px mobile. Avoid
nested blur surfaces, layout transitions and unnecessary third-party scripts.
Respect reduced-motion preferences and keep focus-visible mint outlines.

Use shared card empty states with a recovery action where possible. Preserve
previous player search results during refresh, marking them pending; never
relabel results from a different format. Table skeletons should use the same
column count as loaded tables.

The official Cricket Pulse iframe is a framed external source, not a native
Crease scorecard. Its attribution and provider controls must remain intact.
The feed-loaded age is a host observation, not an asserted score update time.
Do not remove provider app prompts without a documented option or permission.

Impact, team momentum and venue conditions are explained at `/methodology`.
Verified published player names may replace source initials by catalog UUID.
Venue alias grouping is presentation-only: never sum separate venue aggregates
or imply that a representative record includes every alias's coverage.
