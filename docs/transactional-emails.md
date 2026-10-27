# Transactional activity emails (Milestone 27)

Milestone 30 presentation and current email-rendering QA are documented in
[`branded-emails.md`](branded-emails.md). The event/delivery guarantees below remain
applicable; their original manual-QA notes describe Milestone 27, not new HTML QA.

Activity mail uses the existing Django email backend and sender settings. There
are no new dependencies, URLs, database tables, migrations or page changes.
Authentication verification, welcome and password-reset email services remain
unchanged.

## Events and recipients

| Successful operation | Recipient | Existing event point |
| --- | --- | --- |
| New barter request | Receiving user | `barters.services.create_barter_request` |
| Accept or reject request | Request sender | `barters.services.transition_barter_request` |
| Cancel pending request | Request recipient | `barters.services.transition_barter_request` |
| Send chat message | Other participant | `barters.services.send_barter_message` |
| Propose session | Other participant | `barters.scheduling_services.propose_session` |
| Confirm or decline proposal | Proposal author | `barters.scheduling_services.respond_to_session` |
| Complete and settle session | Both provider and learner | `credits.services.confirm_completion` |

Except cancellation, these operations already create unique in-app notifications.
`notifications.services.notify_participant` schedules mail only when it creates a
new notification row. Cancellation schedules mail from its existing locked,
one-way status transition; it does not introduce an in-app cancellation event.
No mail is scheduled by reads, unrelated saves or direct administrative edits.

Sessions support proposal, confirmation and decline. They have no reschedule or
cancellation transition, so neither is added here. One completion confirmation
does not send settlement mail. Both confirmations and successful settlement are
required. Settlement mail checks the committed paired ledger entries and reports
the actual duration-based amount earned or spent, not a guessed wallet balance.

## Recipient eligibility and privacy

The current active account must have a valid address matching its M25/M26
`EmailVerification.email`, with `verified_at` set. The address must not belong to
another local account. Verification is checked again after commit. Missing
verification records, login-only legacy exemptions, changed addresses and
ambiguous duplicate addresses do not qualify. M26 Google-created accounts qualify
through their existing verified-email record; having an unusable local password
does not exclude them. This feature never verifies or changes an account.

Mail contains the relevant skill, session terms where applicable, and a trusted
internal link prefixed by `PUBLIC_BASE_URL` (configured by `DJANGO_PUBLIC_URL`).
Chat bodies and barter messages are omitted. The shared plain-text template is
`templates/notifications/email/activity.txt`. Deleted or unavailable notification
destinations are skipped. Logs contain event identifiers and record IDs only,
without exception text, email addresses, credentials, tokens or message bodies.

## Delivery guarantees and limitations

Callbacks use `transaction.on_commit`: rollback discards them and SMTP failure
cannot roll back saved activity. Each settlement recipient is attempted
independently. Existing unique event records prevent normal repeated event
processing from sending again; cancelled requests cannot transition twice.

Sending is synchronous after commit and can delay the response. There is no
outbox, delivery receipt, retry worker or historical backfill. Process termination
after commit or SMTP failure can lose an email while preserving the activity and
in-app notification. SMTP acceptance is not proof of inbox delivery; a connection
failure after remote acceptance can also leave delivery uncertain. This does not
claim exactly-once external delivery. Internal queue helpers are event hooks, not
a public replay or retry API.

## QA status and remaining manual follow-up

Final automated verification passed: **580 PostgreSQL tests passed, 0 failed,
0 skipped**. Django system checks, migration drift/pending checks and
`git diff --check` passed. Automated tests use the in-memory email backend;
they do not contact Gmail or change development records.

The owner manually observed real Gmail delivery for a barter request,
acceptance, session proposal and session confirmation.

**Remaining manual QA follow-up — not complete:** post-session completion,
wallet balance transfer and settlement-email delivery have automated coverage,
including clock-mocked timing, both confirmation orders, exactly-once transfers,
correct earned/spent amounts, and SMTP failure handling. They have **not yet been
manually browser-verified** end to end. After a real confirmed session ends, both
participants must confirm through the normal interface, compare their balances
and ledger entries, and verify both settlement emails. Do not mark this follow-up
complete based on automated tests or successful SMTP submission alone.

## Safe manual verification after owner approval

The following checklist is available for the remaining live follow-up and any
additional event review. Automated verification sends no live emails.

For a later owner-approved test, use two consenting, verified accounts and confirm
the intended backend and trusted public URL privately before starting the server.
If retaining the in-memory backend, emails are not delivered to an inbox. Enabling
SMTP and triggering actions sends real mail and requires explicit approval.

1. Sign in at `/login/`, open `/skills/`, and use an existing permitted skill's
   request action. Check `/barters/` and the recipient's inbox.
2. Exercise accept/reject and a separate pending request's cancel action. Only
   the affected other participant should receive each email.
3. For an accepted barter, open `/barters/<id>/chat/`; send a message and verify
   that mail contains a chat link but no message body.
4. Open `/barters/<id>/sessions/`; propose and confirm/decline actual supported
   terms. Verify the other participant's email and the displayed UTC time.
5. For a legitimately ended confirmed session, follow the existing two-party
   completion workflow. Only successful settlement sends both credit emails;
   compare their earned/spent amounts with `/wallet/#transaction-history`.
6. Refresh pages and verify that no extra mail appears. Do not bypass timing,
   ownership, balance, verification or completion rules for testing.

These manual workflows change records. The outstanding settlement follow-up
remains deferred for owner testing; the observed events above do not imply that
every checklist item has passed manually. No responsive browser check is needed
for this change, because no screen or shared UI asset was modified.
