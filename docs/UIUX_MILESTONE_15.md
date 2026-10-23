# Milestone 15: UI/UX audit and verification

Baseline: clean synchronized main `23911284010355b08786a1b16e25b8f25d570b96`;
branch `feature/milestone-15-uiux`. Django check, migration check and all **386
PostgreSQL tests passed** before presentation changes. Existing environment:
Python 3.11.9, Django 5.2.18, PostgreSQL 17. Python 3.12 remains the project target.
No original Stitch, Figma, prototype or design specification was found in the
project. The existing teal/green identity is the source, not an asserted match to
an unavailable prototype.

## Route and page inventory

`<id>` below means the actual record ID. Access checks remain server-side.

| Role | Route / destination | Screen or action; access and method |
|---|---|---|
| Guest/public | `/` | Landing, GET |
| Guest/public | `/#how-it-works` | Existing landing section; no separate route |
| Guest/public | `/skills/` | Marketplace, GET search + category/proficiency/availability |
| Guest/public | `/skills/<id>/` | Skill detail; hidden listing visible only to its owner |
| Guest/public | `/profiles/<id>/` | Active member's public ratings/reviews, GET; private bio/email excluded |
| Guest/public | `/register/` | Registration GET/POST; existing username/email/password checks |
| Guest/public | `/login/` | Login GET/POST, safe `next` preserved |
| Member | `/logout/` | CSRF-protected POST only |
| Member | `/dashboard/` | User-specific real counts and upcoming sessions, GET |
| Member | `/profile/`, `/profile/edit/` | Own private profile GET; own edit GET/POST + multipart upload |
| Member | `/skills/my/`, `/skills/add/` | Own skills GET; new skill GET/POST |
| Member/owner | `/skills/<id>/edit/`, `/skills/<id>/delete/` | Owner-only edit GET/POST; delete confirmation GET and destructive POST |
| Member | `/barters/` | Incoming/outgoing requests, participant data only, GET |
| Member | `/barters/request/<skill-id>/` | Request another user's visible skill, GET/POST |
| Member/participant | `/barters/<id>/accept/`, `reject/`, `cancel/` | POST only; existing recipient/sender + pending rules |
| Member/participant | `/barters/<id>/chat/` | Accepted-barter chat GET/POST; no staff bypass |
| Member/participant | `/barters/<id>/sessions/` | Accepted-barter proposals and next actions, GET/POST |
| Member/participant | `/barters/sessions/<id>/confirm/`, `decline/` | POST, other participant, existing transition rules |
| Member/participant | `/wallet/sessions/<id>/complete/` | POST completion; exactly-once settlement rules unchanged |
| Member | `/wallet/` | Own balance + paginated transaction history, GET |
| Member/participant | `/reviews/sessions/<id>/` | Eligible settled session review GET/POST, immutable after submission |
| Member | `/notifications/` | Own inbox GET + pagination |
| Member | `/notifications/<id>/read/` | Own record, POST only |
| Member | `/notifications/<id>/open/` | Own record, GET safe redirect; unavailable destination returns 410 |
| Staff | `/management/` | Separate overview GET; statistics limited by existing model permissions |
| Authorized staff | `/management/<section>/` | GET lists/search/filter/pagination; sections enumerated below |
| Authorized staff | `/management/<section>/<id>/` | GET read-only details + permitted action controls |
| Authorized staff | `/management/<section>/<id>/action/` | CSRF + confirmed POST; existing audited moderation/account operations only |
| Technical admin | `/admin/` and Django-generated model/auth/history routes | Existing Django admin, independent interface and permissions; no redesign of its internals |
| Local development | `/media/<path>` and static asset serving | Existing DEBUG media/static serving; unchanged, not product screens |

Management sections: `users`, `profiles`, `skills`, `barters`, `sessions`, `wallets`,
`transactions`, `reviews`, `notifications`. The same list/detail URLs are expanded
for all nine sections. Financial/session/history data remains read-only.

Existing rendered alternate states are part of the audit: invalid auth/profile/
skill/search/request/chat/session/review forms; request/session conflicts (409);
ineligible reviews (409); unavailable notification destinations (410); empty
marketplace, owned skills, requests, chat, sessions, wallet, ratings and inbox;
management invalid filters (400), forbidden routes (403) and missing records
(404). Framework-generated 403/404 pages are not new product features.

## Design foundation and implementation boundaries

One shared token sheet defines deep teal, warm neutrals, readable semantic colors,
system typography, spacing, radii, borders, shadows, focus rings and z-index.
Responsive breakpoints are documented beside the CSS queries (375, 576, 768,
992, 1200, 1440px). Shared partials cover navigation/footer, alerts, form fields,
badges, page headers, breadcrumbs, empty states and the barter journey.

The existing Bootstrap 5.3.3 CSS is vendored locally, verified against the original
template's SHA-384 value and accompanied by its upstream MIT license. No framework
upgrade, font service, image service, paid asset or new Python/JS dependency.

Presentation changes only, except narrowly scoped home-page context for recent
visible listings if used. No schema, service, permission, auth, session timing,
settlement or review-eligibility changes. Historical hidden/inactive references
must show readable text rather than links that are inaccessible to that viewer.

## Verification plan

- Repeat Django check, deploy check (report local DEBUG/HTTP warnings separately),
  migration drift/pending checks, and full PostgreSQL suite.
- UI regressions: local assets, real links and form methods/CSRF, field error/help
  associations, role-aware navigation, hidden-reference links, and complete journey.
- Isolated PostgreSQL fixture browser checks for guest, member, view-only staff,
  moderator and superuser. Never modify real accounts/balances for testing.
- Test widths 320, 375, 390, 768, 1024 and 1440px, including long content, empty and
  invalid form states. Assert no page overflow; tables may scroll inside labeled,
  keyboard-focusable regions. Check visible focus and reduced motion.
- Reconcile existing data/file fingerprints, inspect Git diff and secret exclusions.
- Keep all milestone work uncommitted; no push, PR, merge or next milestone.

Final measured results, screenshots and exact manual steps are recorded below
after execution, not assumed from this plan.

## Executed final results

- Django system check: no issues. Migration drift check: no changes detected.
  Pending-migration check: none. No model/migration/service/settings files changed.
- Complete PostgreSQL suite: **398 passed, 0 failures, 0 errors, 0 skipped**
  (386 baseline + 12 new presentation/accessibility/real-link regressions).
- `check --deploy` ran: **five warnings** from the unchanged local HTTP/DEBUG
  configuration: W004 HSTS, W008 SSL redirect, W012 session-cookie secure flag,
  W016 CSRF-cookie secure flag, W018 DEBUG. These are not production deployment
  approval; local configuration was intentionally preserved.
- Final browser matrix: **162 screen/viewport checks**, plus **12 final auth
  heading-order/label rechecks**, across 320, 375, 390, 768, 1024 and 1440px.
  Roles: guest, member, view-only staff and superuser. Moderator hide/restore was
  additionally exercised. No page-level overflow, duplicate IDs or missing labels
  in the checked screens. Labeled tables scroll within their regions.
- Browser text-contrast checks on seven public/member/admin screens and final
  registration found no AA text-threshold failures. Visible keyboard focus,
  native mobile-menu disclosure, account-menu Escape and sign-out were exercised.
  Reduced-motion CSS is present; no blocking animation is used.
- Browser interactions against disposable PostgreSQL fixtures: invalid and valid
  registration; one 5-credit welcome award; login/logout; barter acceptance;
  sending chat; proposing/confirming a session in UTC; each participant confirming
  completion; learner 3→2/provider 7→8; exactly two ledger entries (-1/+1) for one
  transfer; immutable public review submission; notification mark-read; four
  audited skill/review hide/restore entries with originals preserved.
  Elapsed time was simulated only on that isolated session by the QA harness;
  no application timing or settlement rule changed.
- Direct unauthorized staff Users access returned 403; view-only staff saw no
  moderation controls. Anonymous management redirected to login. Existing tests
  also verify ordinary-user denial, POST/CSRF, private chat, financial read-only
  enforcement and immutable historical data. `/admin/` remains independent.
- The real PostgreSQL database and `.env`, `.venv`, media/uploads matched their
  pre-edit fingerprints. Disposable browser/test databases were cleaned up.
  Private helpers/screenshots/logs are ignored under `work/`. Secret scan passed.
- Normal local server refreshed at `http://127.0.0.1:8000/`; public pages, protected
  admin login redirects and local static assets passed HTTP smoke checks.
- Feature branch remains `feature/milestone-15-uiux`, based on main
  `23911284010355b08786a1b16e25b8f25d570b96`. All 45 files remain uncommitted,
  nothing staged; main unchanged. No commit, push, PR, merge or Milestone 16.

## Exact manual review steps

1. Open `http://127.0.0.1:8000/`. Follow Explore Skills, the category links,
   How it works (`/#how-it-works`) and the real signup/login CTAs. At `/skills/`,
   combine a known title keyword with category, proficiency and availability;
   values must persist. Search for an impossible phrase: helpful empty state,
   working Clear Filters. Open an actual listing and its available public ratings.
2. Signed out, `/dashboard/`, `/wallet/` and `/management/` must require login.
   Use an existing member account at `/login/`. Its dashboard skills/request/
   notification counts must match its own `/skills/my/`, `/barters/` and
   `/notifications/`; wallet must match `/wallet/`. A normal member visiting
   `/management/` must get 403. Open the account menu, profile, edit profile,
   own skill management and wallet links. Invalid fields must be labeled with
   actionable errors and preserve entered data. Do not delete existing records.
3. To repeat the full journey, use two designated test accounts and a test skill:
   requester sends a request; recipient accepts; both use Chat and Sessions &
   completion. Propose a future time in the displayed UTC timezone and 1–8 whole
   hours; the other participant confirms. Completion must remain unavailable
   before the end time. After the real end time (or using an existing ended test
   session), both confirm from their own accounts. Verify one transfer of the
   duration in credits, matching wallet history and an eligible Review action.
   Never edit real timestamps or balances to speed up manual testing.
4. Open `/notifications/`, follow a related-record link and use Mark as read;
   the unread count should fall by one. Open `/profiles/<actual-user-id>/` and
   confirm public ratings expose no private email or profile biography. Hidden
   listings and inactive public profiles must not have inaccessible reference links.
5. With existing authorized staff credentials, open `/management/`. Its menu and
   totals must match assigned model permissions. View-only staff must not have
   moderation actions or access to `/management/users/` without its permission.
   With a moderator, hide/restore only a designated test skill/review, confirm
   public visibility and technical-admin audit entries, and retain original content.
   Wallets, transactions and sessions must provide no editing/deletion controls.
   Superuser `/admin/` must still operate separately.
6. Repeat representative pages at **320, 375, 390, 768, 1024 and 1440px**. Use
   keyboard Tab/Shift+Tab, Enter/Space on native navigation disclosures, Escape
   on the account menu, and arrow keys in a focused wide table. Expect visible
   focus, readable wrapped text and no whole-page horizontal scrolling. Test
   actual touch devices, a screen reader, zoom and the native upload picker in
   the browsers you intend to support; these were not fully certified by IAB QA.
7. Sign out through the actual POST button. Protected pages must require login
   again. If editing code later, restart the `--noreload` local server to pick up
   cached templates.

## Narrow view/context changes

`core/views.py` selects at most three newest, visible listings with their owners
for truthful landing discovery. `core/management_views.py` adds only a presentation
status-tone value to existing cells. Historical link guards are template-only;
underlying visibility/permission rules are unchanged. No changes to authentication,
permissions, services, database fields, UTC storage or settlement eligibility.

## Assets and reference provenance

The pinned CSS was checked against its existing SHA-384 integrity value before
vendoring. Bootstrap [5.3.3 MIT license](https://github.com/twbs/bootstrap/blob/v5.3.3/LICENSE)
is retained at `static/vendor/bootstrap-5.3.3/LICENSE`. No external font/image
service or runtime CDN is used. Original prototype unavailable; visual fidelity
claims apply to the existing SkillSwap identity only.

## Changed files (45)

- `README.md`
- `core/management_views.py`
- `core/test_uiux.py`
- `core/views.py`
- `docs/UIUX_MILESTONE_15.md`
- `static/css/main.css`
- `static/css/management.css`
- `static/css/tokens.css`
- `static/js/main.js`
- `static/vendor/bootstrap-5.3.3/LICENSE`
- `static/vendor/bootstrap-5.3.3/bootstrap.min.css`
- `templates/403.html`
- `templates/404.html`
- `templates/accounts/auth_form.html`
- `templates/accounts/dashboard.html`
- `templates/accounts/profile_edit.html`
- `templates/barters/_request_card.html`
- `templates/barters/chat.html`
- `templates/barters/request_form.html`
- `templates/barters/sessions.html`
- `templates/base.html`
- `templates/core/home.html`
- `templates/credits/wallet.html`
- `templates/management/base.html`
- `templates/management/detail.html`
- `templates/management/list.html`
- `templates/notifications/inbox.html`
- `templates/reviews/form.html`
- `templates/reviews/public_profile.html`
- `templates/skills/_listing_card.html`
- `templates/skills/my_skills.html`
- `templates/skills/skill_detail.html`
- `templates/skills/skill_form.html`
- `templates/skills/skill_list.html`
- `templates/ui/alerts.html`
- `templates/ui/badge.html`
- `templates/ui/breadcrumbs.html`
- `templates/ui/empty_state.html`
- `templates/ui/field.html`
- `templates/ui/footer.html`
- `templates/ui/form_fields.html`
- `templates/ui/journey.html`
- `templates/ui/navigation.html`
- `templates/ui/page_header.html`
- `templates/ui/skill_reference.html`
