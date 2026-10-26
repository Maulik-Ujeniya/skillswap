# Milestone 29: scheduling and timezone UX

## Scope and behavior

The accepted-barter scheduling page remains `/barters/<barter-id>/sessions/`.
No routes, models, migrations, credit rules or notification-email templates change.
The page uses the existing SkillSwap components and themes.

- The scheduling page defaults to `Asia/Kolkata` if there is no valid saved choice.
  Its CSRF-protected **Apply timezone** action remembers an IANA timezone only in
  the signed-in browser's Django session. Other users and browser sessions keep
  their own preferences. Logout ends that preference; no database profile field
  or global timezone setting is introduced.
- **Use device timezone** is an optional, local-only `Intl` suggestion. It never
  submits automatically, changes records or assumes browser detection is correct.
  Manual selection and submission work without JavaScript. A failed/unsupported
  detection keeps the existing selection. `Asia/Calcutta` maps to `Asia/Kolkata`.
- Apply the timezone before entering a proposal; applying it clears unsaved form
  entries, as explained on the page. A hidden, validated IANA zone binds each
  proposal to the timezone displayed in that tab, even if another tab later changes
  the saved preference. Invalid zones are rejected on submission.
- The datetime-local input is interpreted in that explicit zone and normalized to
  an aware UTC datetime before the unchanged proposal service runs. Inputs must
  use minute precision, without caller-supplied offsets. Django rejects skipped or
  repeated DST clock times instead of silently choosing an interpretation. Choose
  a different unambiguous local time if this occurs.
- Session cards show local start, duration, local end, status and completion
  eligibility, with IANA names and date-specific numeric UTC offsets. Instants
  remain unchanged. Elapsed duration across a DST transition is computed from
  stored aware UTC instants. Legacy missing terms remain explicitly unavailable.
- The existing completion service still rejects an attempt before the exact end
  instant, accepts at or after it, requires both participants and transfers once.
  No frontend timezone, clock or hint can bypass those server-side rules.
- Other pages and transactional emails retain their existing explicit timezone
  labels, including UTC email timestamps. Email recipients, delivery callbacks,
  provider/learner roles and financial logic are unchanged.

## Verification

Tests use the established isolated PostgreSQL test database and locmem mail.
Coverage includes India's half-hour offset and midnight rollover, a quarter-hour
offset, DST gaps/repeated times, correct seasonal offsets, malformed/offset-bearing
inputs, timezone preference validation, multi-tab input binding, permissions and
CSRF, exact completion boundaries, both skill-delivery directions, unchanged
balances before mutual confirmation, exactly-once ledger entries and UTC emails.

Existing scheduling/UI assertions now expect the deliberate Asia/Kolkata fallback
and convert expected displayed end times rather than assuming UTC. No business-rule
assertions were removed. The initial focused run exposed fixture assumptions (an
existing notification and a login expired by the mocked 2035 clock); those fixture
expectations were corrected. A transient test indentation error was also corrected.
The focused scheduling/credit/email suite then passed 129 tests.

Final verification: **642 passed, 0 failed, 0 skipped** in the complete isolated
PostgreSQL suite, including a subsequent regression for rejecting unknown actions
with HTTP 400. Django system checks, migration drift/pending checks and whitespace
checks passed. No migration was created or applied. Fingerprints of all 26 real
development tables and protected local files matched the starting snapshot.

Browser checks used six synthetic, token-redacted fixture states served by a
read-only loopback preview (no database connection or POST support). All 48
state/width/theme checks at 390, 768, 1280 and 1440px passed without horizontal
overflow, clipped controls, duplicate IDs or unlabeled inputs. Device detection
only suggested a timezone; manual selection and visible keyboard focus passed.
POST actions and security are covered by the isolated Django tests, not by the
static previews. No real record or live email was used. The preview server/tab were
closed and viewport override reset afterward.

Ignored screenshots and metrics are under `work/m29-review/`:
`confirmed-{390,1440}-{light,dark}.png`,
`states-kolkata-{390,1440}-{light,dark}.png` and `layout-results.json`.

The established `.venv` uses Python 3.11.9 and Django 5.2.18. The repository's
Python 3.12 target has not been separately verified; no runtime was replaced.

## Manual browser review

Use the existing server at `http://localhost:8001/`. Open **My Barter Requests**
at `/barters/`, then **Sessions & completion** on an accepted barter. Changing
actual proposals or preferences is an owner action; automated QA uses test fixtures.

1. With no saved preference, check Asia/Kolkata on the selector, date/time label,
   session starts, ends and completion guidance. Existing sessions must represent
   the same instant as before, displayed 5 hours 30 minutes ahead of UTC.
2. Choose UTC and apply; existing session instants and durations must be unchanged.
   Switch back to Asia/Kolkata. Use the optional device suggestion, review it and
   apply explicitly. Refresh and check the preference remains for this login.
3. In another participant's browser, choose a different timezone. Check that the
   same session shows that participant's local date/time and correct numeric offset.
4. On an owner-approved disposable barter, propose a future local time with an
   existing skill and duration. The other participant must still confirm or decline.
   Verify the selected timezone and entered values survive validation errors.
5. Completion must be unavailable before the local end time. Never modify real
   session timestamps or the system clock to test this: isolated tests cover the
   exact boundary. After an eligible session actually ends, both participants must
   independently confirm; a repeated click cannot transfer credits twice.
6. Check 390, 768, 1280 and 1440px in both themes. Use keyboard focus on timezone,
   device suggestion, apply, date/time and existing session actions. Confirm no
   overflow, clipped labels or inaccessible controls.

Live emails and real session/credit changes are not part of agent verification.

## Owner approval and remaining manual QA

The owner visually approved the existing completed session in Asia/Kolkata and
Canada/Central: dates and times converted correctly, its one-hour duration and
completed state were preserved, and its existing one-credit settlement remained
visible. This approval does not claim a new settlement was performed during QA.

UTC switching through the live browser UI and new-session scheduling have **not**
yet been manually confirmed. Keep both as explicit follow-up items, even when the
isolated automated conversion, validation, preference-persistence, proposal and
settlement tests pass. No live email or real-record changes are authorized as part
of finalization. The owner authorized committing/pushing this milestone only after
all automated checks pass; pull-request creation and merging remain manual.

## Final-verification blocker investigation

The additional Canada/Central assertion used an obsolete seasonal assumption.
This environment uses Python tzdata 2026.5 (IANA 2026e), with no system TZPATH.
Canada/Central aliases America/Winnipeg. Its installed rules change Manitoba to
permanent UTC-05 after October 2026. Accordingly, 11 January 2035 at 12:00 is
17:00 UTC, not 18:00 UTC; July 2035 is also UTC-05. Historical January 2025 is
UTC-06 and July 2025 is UTC-05. ZoneInfo, Django localtime and the actual selected
form field agree. The conversion implementation needs no offset correction.
See the [IANA 2026e release](https://www.iana.org/time-zones/releases/2026e).
New isolated regressions cover those seasons, historical Canada/Central DST gaps
and folds, ordinary 2035 clock times, Kolkata and UTC, and persisted proposal/end
instants with unchanged wallet balances. Offsets are not hardcoded in application
logic. Future legal timezone changes require current timezone data.

The earlier all-table preservation claim applies to the initial verification,
not every later run. A subsequent finalization observed django_session fall from
one row to zero while the other 25 table fingerprints matched. At the start of
this investigation django_session still had zero rows. No session payload, cookie
or user credentials were read, and no real session was recreated or modified.

**Historical deletion remains unattributed.** Available saved HTTP logs stop at
Milestone 24, before this event; Django has no configured application logging,
and PostgreSQL reports log_statement=none and log_min_duration_statement=-1.
Reading log_directory was denied to the application role; no permissions were
changed. Source inspection shows that ordinary database-session expiry/loading
does not physically delete an expired row. Explicit logout calls session.flush(),
which deletes it; the existing verification middleware can also log out a user
who fails can_access(), and Django clearsessions can delete expired rows. None
of these possible causes is proved for this event. No session-cleanup call was
found in the scheduling changes. Test-client logout is confined to the isolated
test database. To attribute the historical event needs the contemporaneous server
terminal/request log or a pre-existing database audit containing the deletion and
its actor. Do not infer logout merely from the count change.

This remains a documented historical uncertainty, not proof of a scheduling
data-integrity defect. The owner requested one bounded follow-up review rather
than indefinite investigation; manual approval remains required. Live UTC
switching and new-session scheduling remain manually unverified as noted above.
No live browser workflow was exercised during this blocker investigation.

Blocker-investigation verification: **22 focused timezone tests passed** and
**645 full-suite tests passed, 0 failed, 0 skipped** (326.635 seconds), all using
Django's separate PostgreSQL test database and locmem email. The first new
persistence-test run exposed my incorrect assumption of two fixture wallets;
the shared fixture has three. The test now compares every wallet against its
captured starting balance; no production behavior was changed to satisfy it.
Django checks, migration drift/pending checks and git diff --check passed. All
26 development-table fingerprints matched this investigation's starting snapshot,
including django_session remaining at zero; protected .env, virtual-environment
metadata and uploaded-file fingerprints also matched. This confirms preservation
during this run, not an explanation of the earlier session deletion. All ten
Milestone 29 files remain unstaged and uncommitted; only this document and the
new timezone test file were edited during this investigation.

## Bounded final safety review

A single follow-up read-only log/code inspection found 42 saved log files, with
the latest file modification on 24 October 2026 (UTC), and 46 older successful
POST /logout/ responses. Those entries establish that logout occurred in earlier
QA, but do not correlate a particular request with the later one-to-zero session
count. They cannot prove the historical cause. Logout, verification-enforcement
logout and explicit expired-session cleanup remain possible explanations; merely
reaching expire_date is not a physical deletion. The current scheduling code
contains no logout, flush or clearsessions path. No real session was reconstructed,
cleared or modified. The investigation ends here unless new historical evidence
becomes available. Do not describe the event as proven logout or proven test damage.

Only this document is updated during the final safety review. Application code,
tests, existing work and all protected local files are preserved. Real business
records are checked using counts and UTC-normalized content fingerprints, without
printing personal data, credentials, session payloads or ledger contents.

### Exact remaining owner browser checklist

These are instructions, not claims of completed live QA. Agent verification does
not create proposals, change login sessions or send live email. Use only an
owner-approved disposable barter for the write steps below; normal proposal and
confirmation notifications may be delivered by the privately configured backend.
Do not alter completed Session #8, session timestamps, wallets or verification flags.

1. Sign in privately at http://localhost:8001/login/ and open
   http://localhost:8001/barters/. Choose **Sessions & completion** on an existing
   accepted barter in which you participate. Its real destination is
   /barters/<barter-id>/sessions/; use the link rather than guessing an ID.
2. Before changing anything, record an existing card's start, end, duration,
   provider, learner, state and settled/completed indication. Choose **UTC** and
   **Apply timezone**. Expect the selector, input label, start/end and eligibility
   text to say UTC, with UTC+0000 offsets. Duration, participants, state and existing
   settlement must not change. Applying clears unsaved proposal fields as explained.
3. Refresh and revisit the page: UTC must remain selected for that login browser
   session. Apply **Asia/Kolkata**: the same instants must display 5 hours 30 minutes
   ahead of UTC, including the correct day rollover, with UTC+0530 labels. Apply
   **Canada/Central**: use the date-specific installed rule; for 11 January 2035,
   12:00 there corresponds to 17:00 UTC. Do not assume all Canadian zones share
   an offset. Return to the preferred timezone.
4. Press **Use device timezone**, if available. Expect a suggested selection and
   explanatory status only; the card times must not change until **Apply timezone**.
   Manual selection must remain usable even if detection is unavailable.
5. In a separate browser signed in as the other participant, choose another zone.
   Expect the same session instant, duration and roles in that participant's zone,
   without changing the first browser's saved selection.
6. Only on the approved disposable barter, first apply **UTC**, then propose an
   unambiguous future date/time, a valid existing delivered skill and duration
   **1 hour**. Record the submitted UTC date/time. Expect exactly one pending
   proposal with matching UTC start, end exactly one elapsed hour later, correct
   provider/learner and no settlement. Refresh: no duplicate proposal.
7. Switch that proposal to Asia/Kolkata: start/end must both move +05:30 while
   duration stays one hour. View it in the other participant's chosen zone and
   confirm it there. Expect the same agreed instant and terms, with confirmed
   status visible to both. Do not confirm completion or change balances for this QA.
8. Invalid/past local times and duration outside 1–8 must show errors without a
   new proposal; entered values and the selected input timezone must remain visible.
   DST gaps/folds and exact completion boundaries are covered by isolated tests;
   do not change clocks or real session dates to reproduce them. A future confirmed
   session must not expose an enabled completion action before its local end.
9. At 390, 768, 1280 and 1440px in both themes, check readable offsets, no horizontal
   overflow and visible keyboard focus on the selector, device button, Apply,
   proposal controls and existing actions. Ordinary nonparticipants must not gain
   access; the isolated permissions/CSRF tests provide the automated evidence.
10. If you explicitly test logout, expect the login session and its saved timezone
    preference to end. Re-login should use Asia/Kolkata until a new choice is saved.
    This expected new behavior must not be presented as proof of the earlier event.

Final safety-review results: **645 passed, 0 failed, 0 skipped** in 421.298 seconds
on isolated PostgreSQL, with locmem email. Django check, migration drift and pending
migration checks passed. No migrations were created or applied. All 26 real-table
counts/content fingerprints and protected-file hashes matched the review baseline;
django_session remained zero throughout this review. A separate read-only aggregate
found zero wallet-versus-ledger mismatches. Nine non-documentation M29 source/test
files matched their starting hashes; only this document changed in this review.
No new functional blocker was found. Historical session attribution remains unknown,
and UTC/new-proposal live QA remains for the owner. Nothing is staged or committed.

Preserved M29 working-tree inventory (six modified, four untracked):
- barters/scheduling_forms.py
- barters/scheduling_views.py
- barters/test_scheduling.py
- credits/test_workflow_navigation.py
- static/css/sessions.css
- templates/barters/sessions.html
- barters/scheduling_timezones.py (untracked)
- barters/test_scheduling_timezones.py (untracked)
- docs/scheduling-timezone.md (untracked)
- static/js/scheduling-timezone.js (untracked)

## Owner finalization approval

The owner subsequently manually verified existing Session #8 in UTC,
Asia/Kolkata and Canada/Central. All three displays represent the same underlying
instant, and the existing session remains completed. This supersedes the earlier
UTC-display manual-QA limitation. No new settlement is claimed. New-session
scheduling across two accounts remains manually unverified. The historical login-
session deletion remains unattributed; no cause is asserted. The owner authorized
final automated verification, an M29-only commit/push and a pull request to main,
with no automatic merge.
