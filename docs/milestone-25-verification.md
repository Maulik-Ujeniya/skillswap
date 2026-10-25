# Milestone 25 verification and manual review

Branch: feature/milestone-25-email-verification.

## Current finalization status

The owner approved Milestone 25 for final commit and feature-branch push after
manually confirming live Gmail OTP delivery, email verification, welcome email,
password-reset delivery, new-password login, old-password rejection and reset-link
reuse rejection. This is owner-reported manual approval; no live email is sent
during release checks.

accounts.0003_email_verification was already applied with approval after a private
external pg_dump backup was validated. Existing business/session record counts
and integrity fingerprints were preserved. Do not reapply it or use --fake.
Backup files, user data, credentials and screenshots are not part of the commit.

The sections below preserve the implementation/verification history. References
to a pending migration, untested live Gmail, or awaiting approval describe earlier
stages and are superseded by this current status. Operational timing and SMTP
acknowledgement limitations remain applicable.

## Query regression correction

The unchanged accounts/test_dashboard.py test captured 9 queries instead of 8.
The additional query was:

```sql
SELECT "accounts_emailverification"."id", "accounts_emailverification"."user_id", "accounts_emailverification"."email", "accounts_emailverification"."legacy_access", "accounts_emailverification"."verified_at", "accounts_emailverification"."code_digest", "accounts_emailverification"."expires_at", "accounts_emailverification"."attempts", "accounts_emailverification"."sent_at", "accounts_emailverification"."send_window_start", "accounts_emailverification"."send_count", "accounts_emailverification"."welcome_sent_at"
FROM "accounts_emailverification"
WHERE "accounts_emailverification"."user_id" = 1
ORDER BY "accounts_emailverification"."id" ASC LIMIT 1;
```

This query was captured using disposable dashboard fixtures, not a real account.
The new VerificationStateBackend joins verification state into the normal user
lookup, on every request. can_access uses Django's reverse one-to-one relation
cache (including a cached missing relation). Nothing is cached in sessions or
across requests. Existing session hash checking and inactive-user handling remain
Django's responsibility. accounts/test_dashboard.py is unchanged.

The original ModelBackend remains configured so existing sessions are not
invalidated. Such sessions retain one extra fresh verification lookup per request
until the user logs out and logs in normally. No automatic session rewriting is
performed. Backend ordering can also cause a second password check on failed
login attempts because the original backend is retained for compatibility.

Fix files: accounts/backends.py, accounts/email_services.py,
config/settings.py, accounts/test_email.py. This document records the review.
Four additional tests check joined/missing state without further queries, fresh
state and email changes across requests, original sessions, inactive users and
invalidated session hashes. No existing test was weakened.

## Verification before the email-preflight blocker fixes

- Unchanged formerly failing dashboard test: 1 passed.
- Complete accounts suite: 114 passed, 0 failed, 0 skipped.
- Complete Django PostgreSQL suite: 517 passed, 0 failed, 0 skipped.
- Django system checks: no issues.
- makemigrations --check --dry-run: no changes detected.
- git diff --check: passed.
- Development pending migration plan: exactly accounts.0003_email_verification.
  It has NOT been applied to the real development database.
- Isolated test migrations applied and rolled back only in separate test/QA DBs.
- Browser: login, register, verification, recovery request, sent, valid reset
  form and complete pages at 390/768/1280/1440, both themes (56 combinations).
  No page overflow, missing labels, broken images or browser console errors.
- Invalid OTP feedback, resend by keyboard, and generic recovery response checked
  with disposable QA data and locmem email. Password changes, expiry, cooldown,
  CSRF and concurrency tested by automated tests, not real accounts.
- Screenshots and browser matrix: ignored work/m25-review/.

## Migration and compatibility

0003 creates EmailVerification and EmailRateLimit. Its backfill inserts only new
verification-state rows for pre-existing users. legacy_access=True preserves
access without asserting ownership: verified_at and welcome_sent_at remain NULL.
It never changes existing User rows, passwords, sessions, profiles or wallets,
merges duplicate email accounts, or sends historical emails. The backfill is
idempotent. Standard administrator/programmatic provisioning remains exempt
from the public-registration verification gate, without claiming verification.
New public registrations create inactive users and legacy_access=False state.
A successful OTP alone activates these accounts. Middleware still denies access
if an administrator manually activates a pending public signup.

### Account email write-path audit and lockout prevention

- Public /register/ sets an initial account email; it cannot edit another account.
- Profile edit uses an explicit allowlist of profile fields, not User.email.
- /management/users/... actions only activate/deactivate; detail records are read-only.
- Password recovery and Django's admin password form change passwords, not email.
- Django /admin/auth/user/<id>/change/ is the only existing web route that edits
  User.email. Its AccountChangeForm now rejects a different address for accounts
  with legacy_access=False, including pending signups. Case-only changes remain
  valid under the existing case-insensitive matching policy. Other admin fields
  remain editable with existing permissions.
- A trusted admin can restore the address already bound in EmailVerification
  after an unsupported out-of-band edit. This restores consistency; it does not
  assert ownership of any new address or change verified_at.
- Legacy and administrator-provisioned accounts without gated state retain their
  previous admin email-edit behavior and are never automatically marked verified.

No self-service email-change feature or token rebind was introduced. Direct ORM,
SQL or shell edits bypass form validation; operators must not replace a gated
account's email with an unproven address. Authentication still rejects mismatched
state. A future genuine address-change feature would require ownership proof.

Do not test the running development app against its unmigrated database yet.
After explicit approval to apply this schema/backfill, the owner can run privately:

```powershell
Set-Location D:\skillswap
.\.venv\Scripts\python.exe manage.py migrate --plan
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py migrate --check
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001
```

These commands were NOT executed against the real development database in this
verification task. Do not run flush, reset or test commands against that database.

## Private email configuration (owner only)

The agent has not opened .env, inspected credential values, or used live Gmail.
The application and .env.example now default to
EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend. This stores mail only
in process memory: no network delivery, no console content and no persistent
mailbox. Supplying a Gmail host/username/password alone does not enable SMTP.
The standard Django test runner independently forces locmem delivery.

Only when approving a real delivery test, explicitly select SMTP and privately
configure the following variables. Keep values private; never paste credentials
into chat. Do not replace unrelated existing .env settings:

- EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
- EMAIL_HOST=smtp.gmail.com
- EMAIL_PORT=587
- EMAIL_USE_TLS=true
- EMAIL_HOST_USER: owner's Gmail sender address
- EMAIL_HOST_PASSWORD: owner-entered Google App Password, never a normal password
- DEFAULT_FROM_EMAIL: SkillSwap <the same sender address>
- EMAIL_TIMEOUT=10
- DJANGO_PUBLIC_URL=http://127.0.0.1:8001 (trusted HTTPS origin in production)

Use a quoted value for DEFAULT_FROM_EMAIL in .env, for example
`DEFAULT_FROM_EMAIL="SkillSwap <your-gmail-address>"`. This example contains only
a placeholder. To return to offline operation, select the locmem backend and
restart. Explicit SMTP selection in the existing private environment is respected;
the default does not override an owner-configured EMAIL_BACKEND value.

Restart the development process after changing settings. The test runner and
isolated browser preview use locmem: no email leaves the machine. Do not use the
console backend with real codes/tokens because it prints message contents. An
SMTP delivery failure leaves a new signup inactive and permits a resend. A
welcome-email failure rolls back verification/activation and allows retry.

## Manual checks after migration approval

Use a separate recipient email you control, different from the SMTP sender.
Never use another person's address or share received codes/reset links.

1. http://127.0.0.1:8001/register/ : choose a new username and recipient email.
   Expect redirect to /verify-email/, no authenticated session, and no protected
   dashboard access. The initial code expires after ten minutes.
2. http://127.0.0.1:8001/verify-email/ : try an incorrect code, then the delivered
   code. Expect verification and one welcome email, then a login link. Five wrong
   attempts invalidate that code. Request another through Need a new code?.
3. Test resend immediately (no extra email), then after 60 seconds (new code).
   The preceding code must stop working. At most five sends per hour per account;
   endpoint IP/email limits apply too. Never change database timestamps manually.
4. http://127.0.0.1:8001/login/ : login with the verified account. Confirm the
   dashboard, profile and wallet still work. Existing accounts retain access;
   they are not automatically called verified or sent welcome emails.
5. http://127.0.0.1:8001/password-reset/ : submit the recipient email. Expect
   /password-reset/sent/ with the same public response as an unknown address.
   Follow the private email link /password-reset/<uid>/<token>/; Django replaces
   the token in the displayed URL with set-password. Choose a new password.
6. Expect /password-reset/complete/. Log in with the new password. Confirm the
   old password and used reset link fail. Reset links expire in one hour.
   Reset does not change verification evidence. Pending public signups cannot
   recover into an activated account; legacy duplicate-email accounts receive
   no reset email (administrator assistance required; never automatically merge).
7. Check desktop/mobile, light/dark, Tab/Shift+Tab, resend Enter, input labels,
   errors, and all recovery/login links. Do not share screenshots of real codes.

## Remaining limitations and release considerations

- Live Gmail delivery is deliberately untested and depends on owner configuration,
  provider policy, network reachability and spam filtering.
- SMTP is synchronous. Generic HTTP responses and rate limits prevent direct
  response-content enumeration, but SMTP timing can still distinguish delivery
  paths. No asynchronous outbox/worker was introduced. Treat this as a remaining
  production security limitation, not a claim of complete timing resistance.
- Row locks and welcome_sent_at prevent concurrent/replayed application sends in
  tested successful operation. Plain SMTP cannot promise exactly-once delivery:
  acknowledgement loss after provider acceptance or a database commit failure
  can result in another email on retry. No exactly-once transport claim is made.
- Original backend sessions retain the extra query until normal re-login.
- Rate-limit identifiers are keyed digests in PostgreSQL. REMOTE_ADDR is trusted;
  configure a trusted proxy/network boundary correctly before deployment. No
  forwarding-header trust or automatic rate-bucket cleanup job was added.
- Current existing virtual environment is Python 3.11.9, Django 5.2.18; repository
  target is Python 3.12. No runtime/dependency upgrade was performed in this task.
- Real development migration remains pending; real-app testing requires separate
  approval. Secrets, .venv, uploads, local configuration and real records untouched.

Awaiting manual approval. Nothing staged, committed, pushed or merged.

## Complete unstaged Milestone 25 file inventory

| File | Purpose |
| --- | --- |
| .env.example | Placeholder-only SMTP and trusted-origin configuration |
| config/settings.py | Strict SMTP parsing, recovery expiry, middleware and backend selection |
| accounts/admin.py | Use guarded account-email change form without altering permissions |
| accounts/backends.py | Joined per-request session user/verification lookup |
| accounts/email_services.py | Hashed OTP, attempt/send limits, transactions, welcome mail, access predicate |
| accounts/email_views.py | Verification, resend and Django recovery views |
| accounts/middleware.py | Verification enforcement without invalidating existing sessions |
| accounts/models.py | Verification and shared rate-limit state |
| accounts/migrations/0003_email_verification.py | New tables and truthful legacy-access backfill |
| accounts/forms.py | OTP/resend/recovery, guarded admin email edits and duplicate-email registration policy |
| accounts/views.py | Pending signup with inactive public accounts and safe duplicate response |
| accounts/urls.py | Namespaced verification and recovery routes |
| accounts/test_email.py | Verification, recovery, throttling, compatibility, settings, migration, concurrency and query tests |
| accounts/tests.py | Existing signup tests updated to require OTP rather than immediate access |
| accounts/test_profiles.py | Registration destination and restoring latest migration after isolated migration test |
| templates/accounts/auth_form.html | Reusable auth-content/action blocks |
| templates/accounts/login.html | Forgot-password and verification navigation |
| templates/accounts/verify_email.html | OTP and POST resend UI |
| templates/accounts/password_reset_form.html | Recovery request UI |
| templates/accounts/password_reset_done.html | Generic recovery confirmation |
| templates/accounts/password_reset_confirm.html | Django validated password form/invalid-link UI |
| templates/accounts/password_reset_complete.html | Completion and login navigation |
| templates/accounts/email/verification.txt | Branded plain-text OTP email |
| templates/accounts/email/welcome.txt | Post-verification welcome email |
| templates/accounts/email/password_reset.txt | Django token reset email |
| docs/milestone-25-verification.md | Query evidence, verification results, configuration and manual test instructions |

All 26 files are unstaged. Temporary browser_qa.py, screenshots and preview
metadata are ignored under work/. The disposable QA database was removed through
its own test runner teardown. No real PostgreSQL records were changed.

## Email-preflight blocker fixes (2026-10-25)

Both identified blockers are resolved without changing models, migrations,
verification evidence, permissions, or real account data:

1. EMAIL_BACKEND now defaults to locmem, and .env.example selects locmem with
   explicit SMTP opt-in instructions and placeholder-only configuration.
2. The existing Django user admin uses AccountChangeForm to reject a different
   email for gated (non-legacy) accounts. It permits case-only edits and restoring
   the previously bound address after an unsupported external edit. Legacy and
   administrator-provisioned account behavior is preserved. No new email-change
   feature or automatic verification/rebinding was introduced.

Files modified for these fixes only:
- config/settings.py
- .env.example
- accounts/forms.py
- accounts/admin.py
- accounts/test_email.py
- docs/milestone-25-verification.md

Validation after the fixes:
- accounts + core.test_admin + core.test_management: 170 passed, 0 failed, 0 skipped.
- Entire isolated PostgreSQL suite: 526 passed, 0 failed, 0 skipped.
- Django system checks: no issues.
- Migration drift: no changes detected; no new migration generated.
- Read-only development migration plan: only accounts.0003_email_verification.
- git diff --check: passed.
- The development migration was NOT applied. No live email was sent. Private
  .env was not opened or modified. Real records and local assets were untouched.

Nine additional regressions cover the default transport not connecting/printing;
rejected verified and pending email edits; case-only edits; restoration after
external mismatch; legacy and no-state compatibility; and ignored email fields
in profile and management actions. Existing dashboard query and mismatch-access
assertions were retained unchanged. SMTP acknowledgement/timing limitations above
remain; real Gmail delivery still requires separate owner configuration/approval.

Before manual real-email testing: approve and apply only the planned migration,
then privately opt into the SMTP backend and supply the documented sender/App
Password variables. Restart the local server. Use a separate recipient address
you control; do not expose codes, reset links or credentials in chat or logs.

Final work remains on feature/milestone-25-email-verification: 26 unstaged files,
no commits/pushes/merges. Awaiting approval before migration or real-email testing.
