# Milestone 33C — bounded notification display names

Valid profile names allow 150 characters in each name field. A combined display
name can therefore occupy 301 characters before an event description is added.
Previously, request creation produced a 328-character notification, failed
Notification.full_clean() against its 300-character field, and rolled back the
request. The same centralized construction affected all eight notification events,
including chat, session responses and final credit settlement.

The formatter in notifications/services.py reads the actual message field limit,
reserves the complete existing event suffix (including punctuation), and shortens
only an overlong display name with a one-character ellipsis. Short names are
unchanged. It slices Unicode characters rather than encoded bytes and backs off
when the cut falls before a combining mark; it does not claim full linguistic or
Unicode grapheme-cluster segmentation. If a future description cannot fit even
with a one-character name, validation fails rather than silently removing event
meaning. Existing descriptions all fit.

There are no schema, name-validation, permission, URL, email-template, delivery,
event-identity or financial-rule changes. Existing notification rows are not
rewritten. Duplicate prevention and atomic business transactions remain in place.

Regression coverage uses disposable PostgreSQL fixtures: maximum names, both
participants, all notification-producing workflows, Unicode and boundary cases,
short-name compatibility, permissions, private content, duplicates and exactly-once
settlement. An end-to-end HTTP integration test exercises request, acceptance,
chat, proposal, confirmation and time-mocked completion with locmem email. No real
users, clocks, records or SMTP deliveries are used for QA. Live browser and live
mail-client rendering are not verified by this milestone.
