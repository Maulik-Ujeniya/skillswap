# Milestone 30 — branded transactional emails

## Scope

This upgrades presentation in the existing synchronous Django mail paths. It does
not introduce events, permissions, tables, migrations, SMTP configuration, queues,
retry behavior, attachments, tracking, or live email tests. The owner has approved the corrected real iPhone Gmail appearance and authorized
finalization. Historical QA entries below document earlier verification stages;
the current approval note at the end supersedes their pending-review status.

Brand colors are taken from `static/css/tokens.css`: forest `#103b2e`, emerald
`#145c46`, lime `#d4f287`, cream `#f6f6ef`, warm white `#fffef9`, apricot `#f0c6a8`,
ink `#162f26`, muted `#56665c`. Typography uses Segoe UI/Aptos/Arial/Helvetica,
with no web fonts. A 600px fluid table layout, solid-color fallbacks and inline
styles carry the design. Gradients, rounded corners, hover/focus treatments and
dark-mode media queries are enhancements, not dependencies.

## Existing outgoing mail inventory

| Type / unchanged subject | Trigger and recipient | Real presentation source |
| --- | --- | --- |
| Verify your SkillSwap email | Registration/resend via `accounts.email_services.send_code`; pending account address | Existing generated code, user display name, fixed ten-minute expiry and verification route |
| Welcome to SkillSwap | Successful local ownership verification or new verified Google signup; that account | Existing `friendly_name`, actual once-only welcome ledger entry, login/dashboard routes |
| Reset your SkillSwap password | Existing recovery form, only eligible unique active password account | Django user/UID/token and configured public origin; one-hour reset policy |
| SkillSwap account security code — new email | Existing authenticated email-change challenge; pending new address | Existing purpose-bound code and instructions; old address remains active until confirmation |
| Same subject — current email | Existing current-address ownership challenge; that current address | Existing verification purpose/code; does not authorize a password change |
| Same subject — password settings | Existing Method B challenge; current unique verified address | Existing password-purpose code; never a password or authorization grant |
| SkillSwap account email changed | Existing post-commit notice; previous verified address | Existing notice, account/recovery links; no new address, code or password |
| SkillSwap: New barter request | Successful request creation; receiving participant | Requested skill, participant display names, actual status |
| SkillSwap: Barter request accepted / rejected | Existing locked transition; original requester | Same barter's real skill/participants/status |
| SkillSwap: Barter request cancelled | Existing locked cancellation; recipient | Same barter; no new in-app cancellation event |
| SkillSwap: New chat message | Successful send; other participant | Skill and authorized chat URL; neither chat nor request body |
| SkillSwap: Session proposed | Existing proposal; other participant | Session skill snapshot, UTC start/end, agreed duration/roles when recorded |
| SkillSwap: Session confirmed / declined | Existing response; proposal author | Same session's actual status and terms |
| SkillSwap: Session completed and credits settled | Existing successful settlement; provider and learner independently | Validated committed earned/spent ledger pair, actual amount, UTC terms and settlement timestamp |

There are seven account/security variants and nine activity variants (16 total).
Google signup reuses the welcome email; it does not create another delivery flow.
The old `accounts/email/account_email.txt` exists but is not used by the active
account-challenge service; it is left untouched rather than creating another flow.

## Components and data flow

`core/emailing.py:attach_email_html` only renders and attaches one `text/html`
alternative to an existing `EmailMultiAlternatives`. It never sends, queries user
data, modifies recipients or creates events. The plain-text body remains the
primary part. The shared base includes header/footer, primary button with a
copyable URL, summary rows, status treatment and prominent six-digit code.

Account services pass their already-known user and generated challenge context.
Welcome presentation looks up the existing welcome ledger entry; if missing, it
omits the award instead of claiming five credits. This is an award, not a current
balance. The previous-address notice intentionally has a generic greeting because
its existing callback receives only the old address. Recovery retains Django's
UID/token and the same trusted URL in both alternatives.

Activity services enrich their already-authorized context with real participant
names, recorded session roles and explicit UTC timestamps. `activity_email_context`
is a presentation-only formatter. A session skill snapshot is used even when an
offered skill was delivered; missing history is called unavailable/not recorded.
Status badges show the status read at delivery. The event's headline retains its
original event meaning. Emails intentionally keep UTC, as before Milestone 29;
browser scheduling preferences do not silently change an email's instant.

Settlement eligibility and its exact paired-ledger check are unchanged. The two
recipients retain their actual earned/spent wording and amounts. No wallet balance
is inferred from those amounts. Credits are time credits, never money or invoices.

## Security and delivery boundaries

- Existing active/verified/unique-recipient checks still run after commit.
- OTP expiry, attempts, cooldowns, hourly limits, proof purposes, old-address
  preservation, password validation and all authentication/CSRF controls remain.
- Existing `transaction.on_commit`, duplicate-event prevention and cancellation
  guards remain. SMTP failure cannot undo a committed settlement or activity.
  Account-code/welcome failures retain their existing rollback/fail-closed behavior.
- HTML autoescaping remains enabled. No `safe`/raw dynamic HTML, scripts, remote
  fonts, image dependencies, tracking pixels, external assets or private messages.
- Plain-text templates use plain text rather than HTML entities for readable names
  and skill titles. Codes/reset links occur only in their intended security email.
- No email content, address, code, token or SMTP exception detail is newly logged.
  Existing delivery limitations from `transactional-emails.md` still apply: SMTP
  submission does not prove inbox delivery and there is no external exactly-once
  guarantee or retry worker.

## Automated and visual verification

New tests cover multipart/plain alternatives, unchanged subjects/recipients,
trusted links, greeting logic, real welcome awards, all challenge purposes,
notice privacy, reset URLs, activity states, UTC times/duration/roles, paired
settlement data, optional legacy fallbacks, HTML escaping and SMTP failure.
Existing authentication, rollback, duplicate-event, permissions and financial
tests run unchanged. Tests use locmem and the separate PostgreSQL test database.

The first focused run had 156 passed/1 failed: a new notice assertion mistook the
CSS dark background `#152720` for a security code. It now checks textual content,
not styles. All 16 new tests subsequently passed. Final combined focused/full
results are recorded after execution below; no earlier failure is concealed.

Synthetic files are under ignored `work/m30-review/`; the generator blocks SQL
and `.send()` calls. It renders 17 samples (all variants plus the spent counterpart
of settlement), their plain-text alternatives and explicit light/dark CSS previews.
All names, codes, dates and IDs there are synthetic; links use `skillswap.example`.
The read-only loopback server imports no Django and rejects POST.

Browser checks: 68 category/width/theme cases (17 × 1440px/390px × light/dark),
with no horizontal overflow, clipped text or primary targets below 44px. Twenty-four
full-page screenshots cover verification, welcome, request, acceptance, confirmation
and settlement in both widths/themes. `layout-results.json` records measured sizes.
Dark variants force the email's dark CSS for inspection; they do not simulate
Gmail's automatic inversion. Preview scripts/screenshots stay outside Git.

Actual Gmail web/mobile, Outlook/Word engine and other email clients have **not**
been visually tested. Clients may ignore dark queries, gradients, radius or hover;
tables, inline colors, explicit links and plain text remain the fallback. A browser
preview is not an email-client compatibility certification. No live SMTP mail was sent.

## Owner-only real Gmail checklist — deferred until approval

These are instructions, not completed tests. First explicitly approve live delivery
and the related development-data writes. Privately confirm sender/SMTP and the
configured `DJANGO_PUBLIC_URL`; no secrets need to be shared in chat. Use two
consenting verified development accounts with distinct addresses. Start the normal
local server if needed; routes below are under the configured SkillSwap origin
(normally `http://localhost:8001`). Do not change clocks, old sessions or balances.

1. **Registration / verification:** visit `/register/` with an owner-approved unused
   address. Check the genuine inbox/spam email subject, personalized greeting,
   six-digit code, ten-minute wording and **Verify my email** link to `/verify-email/`.
   Enter the code privately. Confirm existing expiry/resend controls still apply;
   do not paste codes, tokens or credentials into chat.
2. **Welcome:** after successful verification, check exactly one welcome email,
   actual once-only five-credit award wording and **Explore my dashboard** link.
   It may first ask for login. Compare `/wallet/#transaction-history`; the email
   labels the welcome award, not a live balance. Refresh must not resend welcome.
3. **Recovery:** request `/password-reset/` for an eligible verified account. Check
   the branded email's trusted reset URL, one-hour explanation and plain-text
   alternative. Follow it privately, choose a password, and verify new-password
   login, old-password rejection and reset-link reuse rejection. The owner enters
   credentials; the agent does not perform this live test.
4. **Barter request:** as A, open `/skills/`, choose B's permitted skill and submit
   the existing request form. B alone receives the request email, with the actual
   skill, participants, Pending status and `/barters/#barter-<id>` destination.
   Private request text must be absent from both parts.
5. **Acceptance:** B accepts that pending request through `/barters/`. Only A gets
   the accepted email. On separate approved requests, also check reject/cancel.
   Normal refreshes must not send duplicate event emails.
6. **Chat:** on an accepted barter, send an owner-approved message through
   `/barters/<id>/chat/`. The other participant gets only a safe notification and
   chat link; no message body or preview text in the HTML/plain alternatives.
7. **Session proposal:** on `/barters/<id>/sessions/`, propose a legitimate future
   time, actual delivered skill and 1–8 whole hours. The other participant receives
   the proposal with the correct provider/learner and explicitly UTC start/end.
   Compare the same instant in the web UI's selected timezone; do not expect its
   local display preference to relabel email times.
8. **Session confirmation:** the other participant confirms through the existing
   POST form. The proposal author gets the confirmed email with matching terms.
   A separate proposal may be declined normally to inspect that variant.
9. **Settlement:** wait until an approved confirmed session really ends. Both
   participants confirm completion normally. No email/transfer after only one
   confirmation. After both, compare each wallet/ledger and each email: learner
   spent exactly the duration's credits, provider earned the same amount, UTC
   terms and settlement timestamp match. Repeat/refresh cannot transfer again.
   This live end-to-end check is still outstanding; automated tests do not complete it.
10. **Account security:** use `/account/password/` → Method B → **Send password
    code**. Check the purpose, current verified recipient, prominent code and
    ten-minute expiry; **Continue securely** returns to password settings. On
    `/account/email/`, **Send code to new email** must send only to the pending
    address and leave the old address active until proof. After confirmation,
    check the previous verified address's separate notice has no new address/code.
    For an eligible password account with pending current-email ownership, the
    separate **Verify current email** flow must describe ownership rather than
    password authorization. These purpose-bound flows remain distinct.
11. In Gmail web and Gmail mobile, inspect every representative category with
    images blocked, light/dark settings and narrow layout. Check copy/paste of
    codes and fallback URLs. Use **Show original** to confirm both MIME alternatives
    without sharing raw messages containing codes or tokens. Inspect Outlook if
    available; record any radius/font/dark-mode differences honestly.

No new live Gmail QA is claimed for Milestone 30. Previous M25/M27/M28 observations
do not count as approval of this new presentation. Stop for owner review before
any commit, push, PR, merge or live delivery test.

## Final results and file inventory

- Focused email/authentication regressions: **157 passed, 0 failed, 0 skipped**.
- Complete isolated PostgreSQL suite: **662 passed, 0 failed, 0 skipped**.
- Django system check, migration drift/pending checks and git diff --check passed.
- No models, migrations, configuration or schema were changed/applied.
- All 26 development-table counts/content fingerprints and protected-file hashes
  matched the pre-implementation snapshot. No real record or live email was used.
- Existing runtime: Python 3.11.9 / Django 5.2.18. The repository's Python 3.12
  target was not independently executed; no runtime/dependency was replaced.
- Browser previews: 68 measured layout cases passed; 24 screenshots saved.
- No actual Gmail/Outlook rendering or M30 live SMTP delivery is claimed.
- Branch: feature/milestone-30-branded-emails. All work is unstaged/uncommitted.

The exact changed/new source, templates, tests and documentation are:

- `accounts/account_services.py`
- `accounts/email_services.py`
- `accounts/forms.py`
- `accounts/google_auth.py`
- `core/emailing.py`
- `core/test_branded_emails.py`
- `docs/branded-emails.md`
- `docs/transactional-emails.md`
- `notifications/email_services.py`
- `templates/accounts/email/email_changed.html`
- `templates/accounts/email/email_changed.txt`
- `templates/accounts/email/password_reset.html`
- `templates/accounts/email/security_code.html`
- `templates/accounts/email/security_code.txt`
- `templates/accounts/email/verification.html`
- `templates/accounts/email/verification.txt`
- `templates/accounts/email/welcome.html`
- `templates/accounts/email/welcome.txt`
- `templates/emails/_button.html`
- `templates/emails/_code.html`
- `templates/emails/_footer.html`
- `templates/emails/_header.html`
- `templates/emails/_status.html`
- `templates/emails/_summary.html`
- `templates/emails/base.html`
- `templates/notifications/email/activity.html`
- `templates/notifications/email/activity.txt`

Additional browser fallback QA passed six cases (verification, confirmation and
settlement at both widths) with style blocks/gradient removed from synthetic
copies: information and usable primary links remained visible without overflow.
Keyboard focus on the mobile dark verification CTA was visibly outlined. Twelve
essential light/dark foreground-background palette pairs measured at least
5.84:1 contrast (above 4.5:1). These checks do not replace real client rendering.
The static gallery was left open for owner review with the temporary viewport
reset; the unrelated application browser tab was not used. The loopback preview
server has no Django/database connection and sends no email.


## Mobile and dark-mode presentation follow-up

Owner feedback: the initial desktop/light Gmail rendering was acceptable, but
real iPhone/mobile dark rendering needed improvement. That feedback is not a
claim that the revised emails have already passed real-client review.

The follow-up changes only presentation and regression/preview support:

- `templates/emails/base.html`: 27px mobile heading, distinct footer spacing,
  full-width mobile action, coordinated charcoal/green dark surfaces, explicit
  highlight/code/status colors and readable links.
- `templates/emails/_button.html`: lime background with forest text, paired
  inline colors and bgcolor fallback, border-box sizing and generous tap area.
- `templates/emails/_code.html`: common dark highlight classes; code, expiry
  and instructions remain unchanged.
- `templates/emails/_footer.html`: separate responsive footer component.
- `templates/emails/_status.html`: explicit positive/negative/neutral styles
  and a visible border; statuses retain their text meaning.
- `templates/emails/_summary.html`: larger labels/values and bgcolor fallback.
- `templates/accounts/email/welcome.html` and
  `templates/notifications/email/activity.html`: shared credit-panel styling,
  without changing award/settlement values or conditional behavior.
- `core/test_branded_emails.py`: three additional presentation regressions.
- This document.

All sending/security/business Python files are byte-identical to the start of
this follow-up. No subject, recipient, token, destination or trigger was edited.
Existing plain-text alternatives are unchanged. No database migration or live
email was performed.

Verification of the follow-up:

- Focused account/auth/Google/notification/branded-email suite: 160 passed,
  0 failed, 0 skipped (including the three new presentation tests).
- Django system check, migration drift/pending checks and git diff --check pass.
- Synthetic 17-variant matrix: 68 browser layout checks passed at actual 390px
  and 1440px CSS widths, in explicit light and dark CSS previews.
- Six inline-only fallback checks passed without overflow; primary CTA height
  exceeded 53px. Sixteen fresh full-page screenshots are in ignored
  `work/m30-review/followup-*.png`.
- Representative rendered text contrast: minimum 5.27:1 in light and 7.11:1
  in dark. Keyboard focus on the mobile CTA is visible.
- The ignored preview generator now also emits inline-only fallback copies for
  every variant. Its SQL and email-send guards remain enabled.

Limitations and manual acceptance still required:

These are browser previews, not Apple Mail or Gmail render-engine tests. Gmail
lists width/orientation/resolution media queries as supported, and may ignore
unsupported CSS; do not depend on prefers-color-scheme to control Gmail's forced
color transformations. Source: https://developers.google.com/workspace/gmail/design/css
Color-scheme metadata and dark component styles are progressive enhancements,
not an inversion lock. No fragile text-hiding/blend-mode hack was introduced.

1. Compare newly delivered verification, welcome, reset and settlement emails
   in desktop Gmail light mode. Check hierarchy, logo, code, summary and footer.
2. Open the same new messages in iPhone Apple Mail and Gmail mobile, in both
   light and dark modes. Confirm all text remains readable, badge meaning is
   clear, and the CTA retains contrast and a comfortable tap area.
3. Check a long title and fallback URL, portrait orientation and larger system
   text. There must be no clipping or horizontal scrolling.
4. In owner-controlled QA only, verify the CTA and fallback link reach the same
   expected existing destination. Do not share OTPs/reset links/screenshots of
   private mail in public review artifacts.

All milestone work remains unstaged and uncommitted pending owner approval.


## Real iPhone Gmail correction (supersedes previous preview-only approval)

The owner reported that real Gmail iOS still inverted the forest header to pale
mint and the lime action to dark green. No device screenshot was attached to
this correction request; these symptoms are owner-reported, not independently
observed by the agent. They match documented luminance inversion. The previous
browser dark preview exercised authored CSS, not Gmail's conversion algorithm.
The previous `light dark` metadata did not opt out of that conversion.

References reviewed:
- https://developers.google.com/workspace/gmail/design/css
- https://emailmarkup.org/en/blog/2026/gmail-app-dark-mode-update

Presentation correction:
- Mobile-only neutral header with explicit wordmark/motto colors instead of a
  large dark-green block; the desktop header and inline dimensions are retained.
- Restrained peach mobile CTA, matching td and anchor colors, visible border,
  46px rendered minimum height, and full available width. Desktop stays lime.
- Phone headline 25px/31px, code 30px/38px, compact header/footer/highlight pads,
  9px summary-row vertical padding and safely wrapping label/value columns.
- `color-scheme` metadata now uses `light only`, with root `light dark` CSS for
  clients that support the authored dark theme. EMC's September 2026 research
  reports newer Gmail iOS/Android honor this metadata for Google mailboxes.
  This is progressive enhancement, not a guarantee for every build/account.
  It may keep the light presentation inside Gmail's dark UI. That trade-off
  prioritizes the approved desktop colors over destructive automatic inversion.
- No image-based text, external assets, JavaScript, blend-mode tricks or forced
  text-fill hacks were introduced. Plain text and security content are unchanged.

Exactly nine repository files changed during this correction:
- `templates/emails/base.html`
- `templates/emails/_header.html`
- `templates/emails/_button.html`
- `templates/emails/_code.html`
- `templates/emails/_summary.html`
- `templates/accounts/email/welcome.html`
- `templates/notifications/email/activity.html`
- `core/test_branded_emails.py`
- `docs/branded-emails.md`

The ignored `work/m30-review/build_previews.py` was also updated to handle both
mobile/general authored dark queries and add a synthetic long-content fixture.
No service, model, settings, migration, plain-text template or business Python
file changed during this correction. All earlier M30 work is preserved.

Executed verification:
- Focused branded-email tests: 21 passed, 0 failed, 0 skipped.
- Complete isolated PostgreSQL suite: 667 passed, 0 failed, 0 skipped.
- Django system check: no issues. Migration drift: none. Pending migrations:
  none. git diff --check: passed. No migration applied.
- 136 browser checks: all 17 variants at actual 320/375/390/1440 CSS pixels,
  both explicit authored themes; no horizontal overflow/clipped content and
  primary tap targets above 44px.
- 16 additional long-name/long-title/long-URL and inline-only fallback checks:
  passed. Preview SQL and mail-transport guards remain enabled.
- 16 representative contrast checks: minimum 5.14:1. Keyboard focus visible.
- Twelve full-page screenshots: ignored `work/m30-review/iphone-*.png`.
- Existing environment remains Python 3.11.9 / Django 5.2.18; the instructed
  Python 3.12 target was not independently executed or substituted.

Real-client follow-up remains OPEN, not passed:
1. Send fresh owner-controlled verification/welcome/reset/settlement examples;
   inspect desktop Gmail light mode for unchanged desktop hierarchy and colors.
2. Open those NEW messages in iPhone Gmail light mode: compact neutral header,
   readable wrapping, aligned summaries, peach CTA, complete footer, no zoom or
   horizontal scroll needed. Old received messages cannot reflect new HTML.
3. Open the same messages in Gmail dark mode. Record app/iOS version and mailbox
   type. A light email in the dark app can mean the metadata was honored; on
   older clients inspect the recolored fallback for readable text and CTA.
4. Check a longer title/name and enlarged text; tap CTA and compare its destination
   with the unchanged fallback link. Keep codes/reset links/private screenshots
   out of public artifacts. No live mail was sent by this task.

These browser results do NOT prove Gmail iOS or Apple Mail rendering. No exact
cross-client hex-color guarantee is made. Stop for owner device approval.
Everything remains unstaged/uncommitted on feature/milestone-30-branded-emails.


## Owner approval and finalization

The owner manually reviewed and approved the corrected real iPhone Gmail emails:
readable light rendering inside Gmail dark mode, compact typography/spacing,
visible peach CTA, branded header/footer, and no obvious overflow in the reviewed
screenshots. This is owner-reported device approval, not an agent claim of having
operated or tested every physical client. Desktop approval remains recorded.

The feature is authorized for a single M30 commit, normal feature-branch push,
and an open pull request targeting main. It is not authorized for automatic
merge. Client-specific color overrides and localhost/public-link deployment
configuration remain the limitations described above. No new live-email test,
application feature, database change or migration is part of finalization.
