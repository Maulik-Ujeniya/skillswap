# Login throttle hardening (Milestone 34C)

Both login forms now throttle their cleaned UsernameField value: Django applies
NFKC normalization before authentication. Existing strip/casefold bucket rules,
generic errors, the 30/IP and 10/identifier hourly login limits remain in place.
An invalid username field still consumes the IP budget and cannot authenticate.
Username and email are distinct supported login identifiers; this change does not
look up accounts to merge those aliases or disclose their existence.

An exhausted IP budget stops before any identifier bucket lookup or write.
Existing buckets use a locked get-or-create to serialize updates and safely
coexist with expired-bucket removal.

## Retention operation

After separate authorization for the target environment, operators should schedule
`python manage.py cleanup_throttle_buckets --batch-size 1000` regularly using
their existing scheduler. Each invocation removes at most one batch (maximum
10000) whose window started at least 24 hours ago, well beyond the one-hour
enforcement window. Repeat/schedule sufficiently often to drain the backlog.
Locked rows are skipped until a later invocation. Active buckets are never
removed. No scheduler or automatic development cleanup is enabled by this change.

This bounds maintenance transactions and supplies retention, not a hard global
table-size cap. Distributed traffic from previously unseen IPs can still create
records; production edge limits, trusted proxy/IP configuration and operational
cleanup monitoring remain necessary. Never trust arbitrary forwarded headers.
