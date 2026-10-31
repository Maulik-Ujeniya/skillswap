# SkillSwap

## Shared platform design (Milestone 15)

The public website, member workflows and separate `/management/` portal now use
the same local design tokens, form components, status badges and navigation
patterns. Existing Django/PostgreSQL workflows, permissions, migrations and
settlement rules are preserved. The only view changes provide three recent
visible homepage listings and presentation-only management status tones.

Bootstrap 5.3.3 CSS is served locally with its upstream license; pages no longer
need a runtime CDN, external font or image service. No new dependency is added.
No original Stitch/prototype was available; this design refines SkillSwap's
existing teal/green identity.

See [the complete route/page audit and QA record](docs/UIUX_MILESTONE_15.md) for
access requirements, design components, verification evidence, local deployment
warnings and exact manual test steps. UI regression tests are in
`core/test_uiux.py`. Local development remains `http://127.0.0.1:8000/`.

## Custom platform management (Milestone 14)

The separate staff website is at `/management/`. It uses its own Django views,
templates, navigation and styles, while `/admin/` remains available for technical
administration. No new dependencies, models or migrations are required.

Management sections: `/management/users/`, `/management/profiles/`,
`/management/skills/`, `/management/barters/`, `/management/sessions/`,
`/management/wallets/`, `/management/transactions/`, `/management/reviews/`, and
`/management/notifications/`. Each record has a `/<id>/` detail page. Search,
allowlisted filters and pagination operate on real ORM records; page links retain
the active filters. Invalid declared filters return a helpful HTTP 400 response.

All pages require an active staff account. Section access and related-record links
reuse existing model-admin view permissions (including Django's view-or-change
permission convention). Overview counts and activity panels are only included for
authorized sections. A staff account without permissions gets an explanation,
not platform statistics. Passwords and private chat bodies are never presented or
searched here. Unrecognized ORM lookup parameters have no effect.

Skill/review detail pages support hide/restore only with existing moderation
permissions. User detail pages allow activation/deactivation with the existing
account protections; staff cannot act on privileged accounts, and nobody can
activate/deactivate their own account here. These single-record actions require
POST, CSRF and explicit confirmation, and call the existing locked/audited admin
operations. Original ratings, comments, terms and financial data are preserved.
Wallets, transactions, barters, sessions and notifications are read-only. Profile
editing, permission assignments and superuser-only chat moderation stay in
technical administration; this website does not add destructive operations.

Manual verification (use existing accounts; do not create real settlement data
solely for testing):

1. Visit `http://127.0.0.1:8000/management/` while signed out: login is required.
   A signed-in normal member must get HTTP 403. Log in with an existing superuser
   to see all nine sections; `/admin/` must still work.
2. Compare each overview count with its unfiltered list total. Search skills by
   a known title, combine category and visibility, then clear filters. If more
   than 25 records match, navigate pages and confirm filters remain selected.
3. On a disposable existing test skill, open its detail, select Hide, check the
   confirmation and apply. The marketplace must omit it. Restore it and check it
   appears again. Verify the two entries in the existing Django admin audit log.
   Repeat with an existing test review: its original stars/comment must survive.
4. With an existing staff account granted only a model's view permission, check
   that only permitted sections/counts appear and moderation is unavailable.
   Direct access to an unauthorized section must return 403. Do not change real
   account permissions merely to test; automated tests cover these scenarios.
5. Inspect a wallet, ledger entry and settled session: details only, no editing
   or deletion controls. Chat content must not appear on any management page.
6. At 390px and 768px viewport widths, check navigation disclosure, keyboard
   focus/labels, stacked cards, filter wrapping and horizontally scrollable
   tables. Verify the full desktop sidebar at 1280px. Sign out using the POST
   button and confirm management pages require login again.

Automated coverage: `.\.venv\Scripts\python.exe manage.py test core.test_management`
and the complete PostgreSQL suite with `manage.py test`. The established local
environment currently uses Python 3.11; the project's Python 3.12 target has not
been validated by this milestone.

Skill and service bartering platform for an MCA Semester 3 project, built with
Python 3.12, Django 5.2 LTS and PostgreSQL. Milestone 13 adds administration and moderation
to private barter chat, barter requests, marketplace search, filters, skill listings and user profiles,
registration, login, POST-only logout, the protected
dashboard, public homepage, admin routing, environment configuration and CI.
Email, SMS, background delivery and later features are not implemented.
The initial design is provisional; no UI prototype was available.

## Local setup

For new environments, use maintained Python 3.12 and PostgreSQL 17 patch releases
(CI currently pins Python 3.12.16 and PostgreSQL 17.11).
From the repository root, on Linux/macOS:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade -r requirements-tooling.txt
python -m pip install -r requirements.txt
python -m pip check
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Put the generated value in `DJANGO_SECRET_KEY` in `.env`; keep it private.
Replace all `<placeholders>` in `.env`. The file loads automatically; existing
process environment variables take precedence. `DJANGO_DEBUG` accepts only
`true` or `false` and defaults to `false`. Supply comma-separated hosts without
schemes or ports in `DJANGO_ALLOWED_HOSTS`.

With a local PostgreSQL administrator connection, create a dedicated role and
its database (choose your own names, replacing the example identifiers below):

```sh
createuser --pwprompt skillswap
createdb --owner=skillswap skillswap
```

These commands require your PostgreSQL administrator's authentication; on some
Linux installations run them as the PostgreSQL OS administrator. Enter your own
password interactively. Set `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`,
`POSTGRES_HOST` and `POSTGRES_PORT` accordingly. For a local server, the host is
usually `127.0.0.1` and the port `5432`. No database is created automatically.
`POSTGRES_SSLMODE=prefer` is suitable for local development; follow your database
provider's TLS requirements in production, preferably `verify-full` with trusted
CA configuration. There is no SQLite fallback.

```sh
python manage.py check
python manage.py migrate --noinput
python manage.py runserver
```

Open http://127.0.0.1:8000/ . Django serves static files with `DEBUG=true`.
The optional `python manage.py createsuperuser` command creates a local admin;
then visit http://127.0.0.1:8000/admin/ . Users can register at `/register/`,
log in with their username at `/login/`, and visit `/dashboard/` after login.
Logout is a CSRF-protected POST action in the navigation. Registration requires
a unique username (case-insensitive), a unique email (case-insensitive), and
matching passwords that meet Django's configured password validation rules.
Successful registration redirects to login. PostgreSQL transaction advisory
locking serializes registration validation and saving to prevent concurrent
public signups from creating duplicate emails on Django's built-in User model.

Signed-in users can view their own profile at `/profile/` and edit it at
`/profile/edit/`. Profiles include optional bio, city/location, skills,
interests and a picture. The server binds edits to the signed-in user; posted
user IDs cannot select another account. A one-to-one `UserProfile` is created
automatically for new users. Run migrations to create the profile table and
backfill existing users without changing their accounts or passwords.

Pillow is used by Django to validate picture uploads. JPEG, PNG and WebP uploads
are limited to 2 MB and 4,096 pixels per dimension. Pictures are resized to fit
1,024 × 1,024, re-encoded as PNG without source metadata, and saved under random
filenames in `media/profile_pictures/`. Pictures are optional and can be cleared
from the form. Existing image files are retained when replaced or cleared.
`media/` is ignored by Git; `.env` and database configuration are unchanged.

Anyone can view listings at `/skills/` and `/skills/<id>/`. Signed-in users can
add a listing at `/skills/add/` and manage their own listings at `/skills/my/`.
Only the owner can access `/skills/<id>/edit/` or `/skills/<id>/delete/`.
The delete page is a confirmation: deletion requires a CSRF-protected POST.
The skills admin also limits listings and bulk actions to the signed-in owner.
Owners are assigned from the session and cannot be changed through either form.

Each `SkillListing` belongs to a Django User and stores a title (3–120
characters), category, description (10–3,000 characters), proficiency level,
availability status and automatic creation/update timestamps. Categories cover
technology, design, languages, music, academics, home/cooking, crafts, fitness
and other skills. Proficiency ranges from beginner to expert; availability is
available, limited or unavailable. All statuses remain visible on public pages.
Explore Skills supports GET-based keyword search and combined filters:
`/skills/?q=python&category=technology&proficiency_level=advanced&availability_status=available`.
`q` matches a case-insensitive substring in the title or description and accepts
up to 200 characters; leading/trailing keyword whitespace is ignored for matching.
The three dropdowns use the existing model choices and can be combined with
each other and the keyword. Form values remain visible after submission.
Clear Filters returns to `/skills/` without parameters. Invalid choice values
or invalid keywords show field errors and no results; unknown parameters are
ignored. If a parameter is repeated, its last value is used, matching Django's
GET form handling. Results are ordered newest first, with descending listing ID
breaking timestamp ties. Owners are fetched in the listing query to avoid
per-card database queries. No new model fields, tables or dependencies are needed.

## Barter requests

Signed-in users can request another user's skill using **Request this skill**
on its detail page or `/barters/request/<skill-id>/`. A message is required
(up to 500 characters); offering one of the sender's own skill listings is
optional. Sender, recipient, requested skill and initial Pending status are
derived server-side. Self-requests and offers owned by another user are rejected.
There can be only one Pending request per sender and requested skill, enforced
by a PostgreSQL conditional unique constraint as well as form/service validation.

`/barters/` shows the signed-in user's Incoming and Outgoing requests. Recipients
can Accept or Reject Pending requests; senders can Cancel their own Pending
requests. Actions use CSRF-protected POST endpoints at `/barters/<id>/accept/`,
`/barters/<id>/reject/` and `/barters/<id>/cancel/`. Accepted, Rejected and Cancelled
requests are final; repeated actions return HTTP 409 without changing status or
timestamps. Row locks serialize competing decisions. A new request may be sent
after an earlier request reaches a final status.

Requests store both participants, requested and optional offered skills, message,
status and creation/update timestamps. They are visible only to participants.
The admin provides read-only, participant-scoped inspection; creation and actions
use the same normal pages as other users. Deleting an offered listing clears
the optional offer; deleting a requested listing or participant removes its
dependent requests through Django's normal cascade behavior. Existing user,
profile and skill rows are not changed by the barter migration.

## Accepted barter chat

Accepted request cards include a **Chat** link to `/barters/<id>/chat/`.
Only that request's sender and recipient can view or send messages. Unrelated
users receive HTTP 404; participants receive HTTP 403 for Pending, Rejected or
Cancelled requests. Staff/superuser status does not bypass participation checks.

Messages are stored in PostgreSQL as `BarterMessage` rows linked to the request
and the authenticated sender, with a creation timestamp. The form and model
validate nonempty content and a 2,000-character maximum. Messages are shown
oldest first, with sender usernames and timestamps; message ID breaks timestamp
ties. Message content is escaped when rendered. Send uses a CSRF-protected POST
and redirects back to the chat; refresh normally to see replies. There is no
WebSocket, polling, AJAX, message editing, attachment or extra dependency.
Deleting a barter request removes its dependent messages. Chat migration adds
only the message table and does not change existing request or account data.

## Session scheduling

Accepted barter cards and their chat pages link to `/barters/<id>/sessions/`.
Both participants can view the proposals and suggest a future date and time.
The page labels its timezone explicitly (UTC with the current project settings);
the browser date/time field is interpreted in that displayed Django timezone.
Times are stored as timezone-aware PostgreSQL timestamps. No account timezone
settings or additional libraries are introduced.

`BarterSession` links each proposal to its barter and proposer, with the proposed
time, Pending/Confirmed/Declined status, and creation/update timestamps. Only
the other participant may Confirm or Decline a Pending proposal, using a
CSRF-protected POST to `/barters/sessions/<proposal-id>/confirm/` or `decline/`.
The server rechecks participant membership, accepted barter status, response
permissions and current proposal status. Concurrent responses are serialized
with a row lock so only one can succeed. Answered proposals cannot be changed;
submitted times are immutable, and either participant can propose a new time.

Past proposals and confirmations are rejected. An expired Pending proposal may
still be declined; past Confirmed/Declined records remain visible as history.
Unrelated users receive HTTP 404, including staff/superusers; participants of
non-accepted barters receive HTTP 403. Stale or repeated responses return HTTP
409 without changing the proposal. This milestone does not add rescheduling,
cancellation, calendar integrations or booking-conflict detection.
Deleting a barter removes its dependent session proposals. The scheduling
migration adds only the proposal table and preserves all existing data.

### Time credits and session completion (Milestone 9)

New proposals must choose either the requested or offered skill and a whole-hour
duration from 1 to 8. The chosen skill's owner is the provider; the other barter
participant is the learner. The server validates ownership and derives these
roles, regardless of who proposed the session. Skill, roles, duration and start
time cannot be edited after submission. The other participant must confirm the
proposal to agree to these terms before completion is available.

Each user has a wallet at `/wallet/`, showing their balance and paginated
transaction history. New registrations receive 5 welcome credits once, recorded
in the ledger. The idempotent `credits.0002_welcome_credits` data migration gives
existing users the same grant without changing their account data.

After the scheduled end time, each participant confirms completion with a
CSRF-protected POST to `/wallet/sessions/<session-id>/complete/`. Only after both
confirm does one credit per hour move from the learner to the provider, with
separate debit/credit history entries. Completion and ledger writes occur in a
single PostgreSQL transaction. Session locks, consistently ordered wallet locks,
unique ledger constraints and a nonnegative balance constraint prevent repeated
payments and concurrent overspending. There are no payment or top-up features.

Credits are checked at settlement, not reserved at scheduling time. If funds are
insufficient, the last confirmation and entire transfer roll back. That participant
can retry after the learner earns enough credits through another completed session.
The first participant's confirmation remains recorded. Already settled sessions
and repeated confirmations are rejected without changing any balances.

Existing session rows keep their original fields and status. Their new credit
terms remain empty because no skill or duration was agreed previously. They are
visible but cannot transfer credits; participants must agree to a new proposal.
Deleting a barter/skill follows existing deletion behavior. Ledger amounts and
descriptions survive deleted sessions, with the optional session link cleared.
If an offered skill is deleted before completion, its session cannot settle.
Wallets and their history are private to their owner, and no balance-editing
route or writable credit admin is provided. Database migrations are additive;
rolling back a welcome grant does not withdraw credits that may have been spent.

### Reviews and ratings (Milestone 10)

Completed, settled session cards show **Review the other participant**. Each
participant may submit one 1–5 star rating and an optional written review of up
to 2,000 characters at `/reviews/sessions/<session-id>/`. The recipient is derived
from the session's provider and learner, never from submitted form data. Reviews
require both completion confirmations and matching successful debit/credit ledger
entries. Pending, declined, uncompleted and unsuccessfully settled sessions are
ineligible; unrelated users receive HTTP 404. Duplicate submissions return HTTP 409.

Reviews are public and immutable after submission. The form explains this before
publishing. POST requests require login and CSRF protection. Session row locks and
a database uniqueness constraint prevent concurrent duplicates; database checks
also enforce the rating range and prevent self-reviews. The review admin is
read-only. No review edit or delete routes exist.

Public member pages at `/profiles/<user-id>/` show usernames, received reviews,
their count and arithmetic average rating, with 20 reviews per page. Skill cards,
skill detail pages and the private profile link to these public pages. Existing
profile biography, location, interests, photos, email, wallet data and session
details remain private and are not added to the public review page. Published
review text is escaped. Deleting an existing barter/session preserves published
reviews with their optional session reference cleared, retaining the current
skill and barter deletion behavior. The migration adds only the reviews table;
it never changes wallet balances, settlement rules or existing records.

### In-app notifications (Milestone 11)

Logged-in users open `/notifications/` from the shared navigation. The badge
counts only their unread notifications. The inbox shows 20 updates per page,
newest first, with event type, timestamp, read state and a relevant-record link.
Opening an update does not mark it read; **Mark as read** sends a CSRF-protected
POST to `/notifications/<id>/read/`. Repeating that action preserves the original
read timestamp. Caller-supplied redirects and recipient fields are ignored.

Existing services create notifications for the other participant after a new
barter request, acceptance/rejection, chat message, session proposal/response,
or successful session settlement. Cancellation, first completion confirmation,
welcome credits and reviews do not generate additional events. The actor never
receives their own notification; after settlement, the final confirmer sees the
existing success message while the other participant receives the notification.

Notifications are written after the relevant service writes, inside the same
PostgreSQL transaction. They become visible with the successful commit, and an
outer rollback removes both event and notification. A recipient/event-key unique
constraint prevents repeat delivery of the same event. POST/redirect/GET refreshes
do not repeat actions. The migration creates only the notifications table: it
neither backfills historical events nor modifies existing application records.

Every inbox, open and read action is scoped to the authenticated recipient, even
for staff/superusers. The read-only admin has the same recipient scope. Stored
destinations must match server-generated internal paths. The open endpoint
`/notifications/<id>/open/` rechecks recipient membership and record availability
before redirecting. Deleted or unavailable records keep their notification with
a helpful unavailable state (HTTP 410 when opened), rather than an unsafe or
broken link. Notification messages contain the actor's username and event summary,
never private chat/request text. Existing destination views still enforce their
own permissions. No email, polling, WebSockets, tasks or extra dependencies are used.

Manual checks: use two accounts in separate browser sessions. Send a barter
request and inspect the recipient's inbox/badge. Accept it and inspect the sender's
inbox. Send chat messages, propose a future session, then confirm or decline it
from the other account. For a confirmed session, wait until its scheduled end and
confirm completion from both accounts with sufficient learner credits. Only the
successful settlement notifies the participant who confirmed first. Open an
update, mark it read, and refresh to check state and badge counts. A third account
must receive 404 when trying another recipient's open/read URL. Delete a test
barter through the existing skill deletion flow and check the unavailable state.

### Administration and moderation (Milestone 13)

Use `/admin/` with an existing authorized staff or superuser account. No accounts
or permissions are automatically granted. Django's standard model permissions
control model access; ordinary users cannot use admin. App labels, list columns,
search, filters, 50-row pagination and stable ordering organize accounts, profiles,
skills, barter history, messages, sessions, wallets, transactions, reviews and
notification delivery records. Public page templates and styling are unchanged.

User/profile lists show account and join information. Account details provide
related admin links only where the viewer has permission; wallet summaries need
`credits.view_wallet`. Stored passwords and password hashes are omitted. Staff
with `auth.change_user` can edit and activate/deactivate ordinary accounts, but
cannot edit privileged accounts, change their passwords, assign roles/permissions,
or deactivate themselves. Superusers manage roles and groups through standard
Django forms. Group permission editing is superuser-only to prevent staff from
granting themselves privileges. Profile edits reuse the existing validated
`ProfileForm`, including image validation, with the user relationship read-only.

Skill and review model details are read-only. Their **Hide selected records** and
**Restore selected records** actions require the corresponding `change` model
permission, use POST/CSRF and create Django admin audit entries. `view` permission
alone cannot moderate. Two additive migrations introduce `is_hidden` flags with
both Python and PostgreSQL defaults of false: existing records remain visible,
and older model code can still insert records safely during deployment.

Hidden skills disappear from marketplace discovery and non-owner detail views;
they cannot be requested or offered in new barter requests. Owners can still
manage their existing listing, but cannot change its moderation state. Existing
barters, chat, sessions and credit settlement remain functional and referenced
records are retained. Hiding reviews preserves their reviewer, recipient, rating,
comment, session and timestamp; only public visibility changes. Hidden reviews
do not contribute to public averages/counts. Restoring reverses this. Reviews
remain immutable, and hidden reviews still count toward the one-review limit.

Barter requests, sessions, wallets, transactions and notification delivery records
are read-only in admin, including for superusers. Chat metadata requires message
model permission; message bodies are restricted to superusers for legitimate
moderation. Staff cannot search message bodies or retrieve them through detail
forms. Authorized notification administrators can inspect platform delivery
records, while the public notification inbox/actions remain recipient-only.

Admin record creation and deletion are disabled for skills and historical/
financial models. User deletion is disabled because it would cascade into barter
and financial history. Destructive bulk actions are disabled. Balances, credit
grants, transaction amounts, session terms, status transitions and settlement
cannot be edited or replayed in admin. Existing owner-facing skill CRUD remains
the authoring workflow; administration uses reversible moderation instead.

Admin entry points: `/admin/auth/user/`, `/admin/accounts/userprofile/`,
`/admin/skills/skilllisting/`, `/admin/barters/barterrequest/`,
`/admin/barters/bartermessage/`, `/admin/barters/bartersession/`,
`/admin/credits/wallet/`, `/admin/credits/credittransaction/`,
`/admin/reviews/review/`, `/admin/notifications/notification/`.

Deferred: content-authoring shortcuts, financial adjustments, permanent historical
record deletion, moderation case/ticket workflows and analytics dashboards.
These are not part of this foundation. No manual browser verification is claimed;
the regression suite exercises actual admin pages and permission boundaries.

On Windows, create the environment with `py -3.12 -m venv .venv`, activate it
with `.venv\Scripts\Activate.ps1`, and copy the example using
`Copy-Item .env.example .env`; subsequent `python` commands are the same.

## Tests and checks

```sh
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
python manage.py collectstatic --noinput
```

Tests use PostgreSQL and create/drop a separate test database. Use a dedicated
local/test role with `CREATEDB`, never production credentials. A PostgreSQL
administrator can grant this with `ALTER ROLE skillswap CREATEDB;` and revoke it
when no longer needed. Tests cover the homepage, registration validation and
duplicates (including concurrent submissions), login, logout, CSRF protection,
safe login redirects, navigation, dashboard permissions, profile ownership,
validation, image uploads, the existing-user backfill migration, and skill-listing
CRUD, field validation, timestamps, public access, owner-only edits/deletion,
CSRF and admin ownership restrictions, keyword search, individual and combined
filters, invalid GET parameters, safe escaping, ordering and query efficiency.
Barter tests cover creation, optional offers, self-requests, ownership, privacy,
duplicate Pending requests, participant roles, terminal states, POST/CSRF,
read-only admin access and concurrent submissions/actions.
Chat tests cover accepted-only access, participant permissions, message limits,
CSRF, safe rendering, chronological ordering, conversation isolation, refresh
behavior and simultaneous sends. Scheduling tests cover future-time validation,
timezone interpretation, proposal creation, participant permissions, confirm/
decline workflows, expired and answered proposals, POST/CSRF, data preservation
and concurrent responses. Image tests
use temporary media directories. Authentication still uses Django's built-in
User model, with profile information in the separate `UserProfile` model.

`.github/workflows/django.yml` runs checks, migration drift/pending checks and the
complete suite on Python 3.12.16 / Ubuntu 24.04 with an isolated PostgreSQL 17.11
service. It installs pinned tooling before the unchanged application requirements,
checks dependency consistency, and checks packaged IANA timezone fallback data.
Both requirement files participate in the pip cache key. The service uses trust authentication
only on the ephemeral CI runner; generated runtime values avoid committed
passwords. Never use trust authentication for a shared or production server.

### Runtime and dependency maintenance (Milestone 35B)

The supported runtime is Python 3.12. The existing Windows development environment
still uses Python 3.11.9, pip 24.0 and setuptools 65.5.0; this milestone does not
replace it. Earlier Linux CI passed on Python 3.12.15; the newly pinned 3.12.16
workflow requires its own GitHub run after approval. Local Windows execution does
not substitute for that Linux runtime verification.

`requirements-tooling.txt` pins pip 26.2.2 and setuptools 84.2.1 separately so
installation tools can be maintained without changing application dependencies.
Their upstream releases address security issues in older installation/build paths.
Review official release notes and advisories before every pin update:
[pip](https://pip.pypa.io/en/stable/news/),
[setuptools](https://setuptools.pypa.io/en/latest/history.html), and
[Python 3.12.16](https://www.python.org/downloads/release/python-31216/).

For an approved validation, create a separate disposable virtual environment using
the exact candidate interpreter and run the installation commands above through
that environment's Python executable. Do not run tooling upgrades through the
current `.venv` during maintenance review. On Windows, Python 3.12.16 has no
upstream binary installer: choose an approved maintained build or controlled build
procedure, not the older 3.12.10 installer as a security-equivalent substitute.
Keep private settings outside Git and point tests at their isolated PostgreSQL
test database. Run `pip check`, Django/migration checks and the full test suite;
use mock/locmem email. Delete only explicitly created disposable resources.

These are exact direct-package, tooling and CI runtime pins, not a fully locked
build: transitive dependencies, action tags and container/runner contents can
still change. A future reviewed hash-locked dependency set and image/action digest
policy can strengthen reproducibility; do not claim identical dependency trees.

The local PostgreSQL 17.10 server and client tools remain unchanged. CI's disposable
17.11 service does not patch the installed Windows database. Local patching needs
separate owner approval, a fresh verified private backup, an isolated restore test,
a downtime/rollback plan and post-update integrity checks. No database restart,
role change, migration or cleanup of real records is part of this milestone.
See the [PostgreSQL minor-upgrade policy](https://www.postgresql.org/support/versioning/).

## Production configuration (no deployment included)

Provide secrets through the hosting environment, set `DJANGO_DEBUG=false`, and
set explicit `DJANGO_ALLOWED_HOSTS` (wildcard hosts are rejected).
Use a long random production secret, a dedicated PostgreSQL role, database TLS,
and HTTPS. HTTPS redirection, secure cookies and one-year HSTS are enabled when
debug is false; enable this only on a domain that supports HTTPS. Terminate TLS
at a correctly configured server. If a trusted reverse proxy is added later,
configure forwarded HTTPS headers only after confirming it strips client-supplied
headers. Never blindly trust forwarded headers.

Milestone 36B adds a provider-independent Linux Gunicorn configuration and
production-only WhiteNoise static serving. Run approved production migrations and
`collectstatic` only in the target environment, then start with
`python -m gunicorn --config gunicorn.conf.py`. Existing WSGI/ASGI entry points and
local `runserver` behavior remain. Bootstrap and application assets are vendored
locally. No frontend styling changed and no deployment was performed.
Run `python manage.py check --deploy` with production environment values before
release. See [production foundation](docs/production-foundation.md) for strict
PostgreSQL certificate verification, explicit proxy trust, HSTS rollout controls,
new environment variables and remaining staging/hosting requirements.
The local development URL configuration serves uploaded media only when
`DJANGO_DEBUG=true`. Production hosting must serve media as untrusted uploads
from a separate origin and back up `MEDIA_ROOT`; production hosting is outside
this milestone.

## Structure

```text
.github/workflows/django.yml
.env.example
.gitignore
AGENTS.md
README.md
requirements.txt
manage.py
config/
  __init__.py
  asgi.py
  settings.py
  urls.py
  wsgi.py
accounts/
  __init__.py
  apps.py
  forms.py
  migrations/
    __init__.py
    0001_initial.py
    0002_backfill_user_profiles.py
  models.py
  profile_forms.py
  profile_views.py
  signals.py
  test_profiles.py
  tests.py
  urls.py
  validators.py
  views.py
core/
  __init__.py
  apps.py
  tests.py
  urls.py
  views.py
skills/
  __init__.py
  admin.py
  apps.py
  forms.py
  migrations/
    __init__.py
    0001_initial.py
  models.py
  test_search.py
  tests.py
  urls.py
  views.py
barters/
  __init__.py
  admin.py
  apps.py
  forms.py
  migrations/
    __init__.py
    0001_initial.py
    0002_bartermessage.py
    0003_bartersession.py
  models.py
  services.py
  chat_views.py
  scheduling_forms.py
  scheduling_services.py
  scheduling_views.py
  test_scheduling.py
  test_chat.py
  tests.py
  urls.py
  views.py
templates/
  base.html
  accounts/
    auth_form.html
    dashboard.html
    login.html
    profile_detail.html
    profile_edit.html
    register.html
  core/home.html
  skills/
    _listing_card.html
    my_skills.html
    skill_confirm_delete.html
    skill_detail.html
    skill_form.html
    skill_list.html
  barters/
    _request_card.html
    action_error.html
    chat.html
    my_requests.html
    request_form.html
    session_error.html
    sessions.html
static/
  css/main.css
  js/main.js
```
