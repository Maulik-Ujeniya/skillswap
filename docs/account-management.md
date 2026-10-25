# Milestone 28: account and profile management

## Implementation and security boundaries

- Existing Django User first/last-name fields provide an optional public display
  name, edited together with the existing private profile. Existing usernames and
  user IDs are never renamed. Bio, location, skills, interests and sanitized image
  upload behavior remain intact.
- A shared name renderer prefers the stored name, then a validated Google name
  during onboarding, then a readable local-part fallback for generated IDs. It
  never uses an entire email address as a public display name. Member-facing name
  labels, new notifications and activity-email greetings use it; technical admin
  identity fields and immutable historical ledger descriptions remain unchanged.
- Verified Google claims populate only the existing name fields. Raw provider
  names, pictures and tokens are not retained in SocialAccount extra_data. Repeat
  Google login does not replace an explicitly edited name or the canonical email,
  link a different identity, or award welcome credits again.
- Password login accepts a case-insensitive email or the original exact username.
  Ambiguous duplicate emails and username/email cross-collisions fail closed with
  the same generic error, including through the fallback backend chain. A distinct
  unambiguous username remains available for legacy accounts. Existing backend
  paths remain configured so old sessions are not invalidated by deployment.
  Login is throttled by server-observed IP and keyed identifier buckets.
- Private account pages use the authenticated user only. Target-user form/query
  values cannot select another account. POST forms retain CSRF, no-cache headers,
  sensitive-parameter masking and fixed internal redirect destinations.

## Email ownership and password changes

`/account/email/` explicitly asks for a **New email address**, initially blank.
Submitting the current address is rejected without sending an OTP. The current
address and its truthful verification status remain visible; pending new addresses
are masked. Password-enabled accounts must supply the current password. Google-only
accounts first use Method B below as trusted current-email reauthentication.

A separate, explicitly labelled current-email verification action is available
for legacy password accounts whose current address is not yet proven. It requires
the current password and a code to that current address; it does not authorize a
password change. Legacy access is never treated as verified ownership. Google-only
accounts without a verified current address cannot use email reauthentication;
secure recovery/support is required rather than bypassing ownership checks.

Challenges reuse EmailVerification's existing hashed-code, expiry, attempt and
resend fields with separate HMAC purposes for new-email verification, current-email
verification, password OTP and password authorization. They are bound to the user,
current password hash and destination. Codes last 10 minutes, permit five incorrect
attempts, share a 60-second resend cooldown and five-code hourly limit, and have
additional IP/user request limits. One active account-security challenge is allowed:
requesting another replaces the previous challenge/authorization. SMTP failure
rolls back challenge state. No plaintext OTP is stored, logged or put in a URL.

Confirmation locks the user and verification record under the signup advisory lock.
It rechecks canonical user/allauth ownership and active pending-address reservations.
Pending reservations expire and are not proof of ownership; signup still performs
its own canonical collision checks. An address claimed before confirmation cannot
be activated. On success the new address becomes canonical and verified atomically,
pending state is cleared, and only that user's allauth email evidence is replaced.
SocialAccount identities, names, profile, permissions, wallet and credits stay intact.
Password-reset tokens tied to the previous address become invalid. A security notice
to the previous verified address is queued with transaction.on_commit. It contains
no code/token/password. Failure is logged without transport details and cannot undo
the change; automatic retries/durable email outbox are outside this scope.

`/account/password/` exposes two methods:

- **Method A:** Django PasswordChangeForm with current password and both new-password
  fields, revalidated under the user lock.
- **Method B:** send a purpose-bound six-digit code to the unique CURRENT VERIFIED
  address only; verify it before showing SetPasswordForm. No caller-provided or
  pending address can become the destination. Successful code verification consumes
  the OTP and creates a random session-bound authorization whose HMAC and fixed
  10-minute expiry are stored in the existing verification record. Atomic password
  saving consumes it globally, so copying/replaying a session grant cannot authorize
  a second change. The same one-use proof can instead authorize a Google-only
  new-email challenge. It cannot be reused for both operations.

Both methods use Django's validators, rotate/preserve the current session through
update_session_auth_hash, invalidate other sessions and clear account challenges.
Google login remains available. Public signup verification, password recovery and
M27 transactional activity-email behavior are untouched by this correction.

## Migration and deployment limitation

`accounts.0004_pending_account_email` adds exactly one blank/default-empty,
non-editable EmailField (maximum 254 characters) to the existing EmailVerification
table. It adds no user/verification table, uniqueness constraint or data backfill,
and does not modify existing email evidence, identities or application records.
An isolated migration test verifies preservation of identity, password value,
profile, verification evidence and welcome-credit history.

The owner-approved accounts.0004 migration was applied in the earlier controlled
backup/migration task. This security correction adds no schema changes and applies
no migration. The existing NOT NULL/default-empty pending_email field is preserved.

## Verification results and limitations

- Baseline main/PR #26: `aeeed528e69f8906db54b70e1038dc65a4b9b2ee`.
  All 40 existing uncommitted M28 files remain preserved and unstaged.
- Security-correction focused account/authentication suite: **188 passed, 0 failed,
  0 skipped**. Complete isolated PostgreSQL suite: **623 passed, 0 failed, 0 skipped**.
  Django system checks, migration drift/pending checks and git diff --check passed.
- An initial 43-test account run had one failure caused by the editing command's
  Windows encoding corrupting an existing Unicode fixture. The fixture was restored
  with explicit UTF-8; its individual rerun, focused suite and complete suite passed.
- Seven synthetic account-security states were rendered using the separate test
  database and locmem email. A loopback-only static preview served these rendered
  fixtures without database access or POST support. All 56 page/width/theme checks
  at 390, 768, 1280 and 1440 pixels passed with no horizontal overflow, unlabeled
  inputs or duplicate IDs. Keyboard focus was visible. Token-redacted fixture HTML,
  screenshots and layout results are ignored under `work/m28-security-review/`.
  The temporary browser tab/server were closed and viewport override reset.
- Real development database fingerprints (all 26 tables, UTC canonical serialization)
  and private environment/venv-metadata/upload file hashes matched the starting
  snapshot exactly. No development migrations, record changes, live emails or OAuth
  calls were made during the correction. M27 activity-notification code was untouched.
- Credential-changing submissions were exercised through isolated Django tests;
  live Gmail delivery and real account changes remain owner-only manual follow-up.
- Verification used the established .venv (Python 3.11.9, Django 5.2.18). The
  repository's Python 3.12 target was not separately tested or installed.
- Security-notice sending is best-effort after commit; there is no new durable retry
  queue. Account challenges share one slot/cooldown, explained on both pages.

## Owner manual tests (live mail requires separate approval)

Use two consenting accounts on the established local server. Do not share passwords
or codes in chat. Automated checks use isolated PostgreSQL and locmem mail only.

1. `http://localhost:8001/profile/`: check private current email and Verified/Pending.
2. `http://localhost:8001/account/email/`: submit the current email as the new address;
   expect a clear rejection and no mail. Submit a different owned address plus the
   current password; expect masked pending state while old email/login remains active.
   Try an invalid code, then the correct code. Expect new verified address, cleared
   pending state, one security notice at the old verified inbox and no replay.
3. For a legacy Pending account, use the separate **Verify your current email**
   action and its current-password field. This marks only the proven current address
   verified; it does not itself grant password-change authorization.
4. `http://localhost:8001/account/password/`: Method A rejects an incorrect current
   password and validates new passwords. On success current session remains; another
   signed-in session must authenticate again. Old-password login fails, new succeeds.
5. On that page, Method B sends only to the current Verified inbox. A Pending state
   makes it unavailable. Verify the emailed code, then enter/confirm a strong new
   password. Check wrong/expired/reused codes, expired/consumed authorization and
   resend cooldown. New-password fields for Method B appear only after proof.
6. For Google-only accounts with a verified email, use Method B to set a password,
   or return to `/account/email/` with the fresh proof and wait the shared 60-second
   cooldown before requesting a NEW-address code. Confirm both ownership steps;
   Google identity, username and wallet remain unchanged. Repeat Google sign-in.
7. Check both pages at mobile/tablet/desktop sizes in light/dark themes, keyboard
   focus, validation summaries and private-user isolation. Existing routes:
   `/login/`, `/profile/edit/`, `/profiles/<user-id>/` and password recovery remain.

## Exact source-file inventory

The list below includes identity-label-only template changes; those pages were
not otherwise redesigned. QA screenshots, environment files and generated caches
are excluded.

- `accounts/account_forms.py`
- `accounts/account_services.py`
- `accounts/account_views.py`
- `accounts/backends.py`
- `accounts/forms.py`
- `accounts/google_auth.py`
- `accounts/identity.py`
- `accounts/migrations/0004_pending_account_email.py`
- `accounts/models.py`
- `accounts/profile_forms.py`
- `accounts/profile_views.py`
- `accounts/templatetags/account_identity.py`
- `accounts/test_account_management.py`
- `accounts/test_google_auth.py`
- `accounts/urls.py`
- `docs/account-management.md`
- `notifications/email_services.py`
- `notifications/services.py`
- `static/css/profiles.css`
- `templates/account/messages/logged_in.txt`
- `templates/accounts/account_email.html`
- `templates/accounts/account_password.html`
- `templates/accounts/dashboard.html`
- `templates/accounts/email/account_email.txt`
- `templates/accounts/login.html`
- `templates/accounts/profile_detail.html`
- `templates/accounts/profile_edit.html`
- `templates/barters/_request_card.html`
- `templates/barters/_session_workflow.html`
- `templates/barters/chat.html`
- `templates/barters/request_form.html`
- `templates/barters/sessions.html`
- `templates/core/_home_skill_card.html`
- `templates/credits/wallet.html`
- `templates/reviews/form.html`
- `templates/reviews/public_profile.html`
- `templates/skills/_listing_card.html`
- `templates/skills/_marketplace_card.html`
- `templates/skills/skill_detail.html`
- `templates/ui/navigation.html`
