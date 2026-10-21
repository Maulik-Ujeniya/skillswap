# SkillSwap

Skill and service bartering platform for an MCA Semester 3 project, built with
Python 3.12, Django 5.2 LTS and PostgreSQL. Milestone 2 adds registration,
login, POST-only logout and a protected dashboard to the public homepage,
admin routing, environment configuration and CI. Profiles, listings,
exchanges and all later features are not implemented.
The initial design is provisional; no UI prototype was available.

## Local setup

Install Python 3.12 and PostgreSQL 16 (or another supported PostgreSQL release).
From the repository root, on Linux/macOS:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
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
safe login redirects, navigation, and dashboard permissions. The built-in
Django User model is used; no additional application models or migrations are needed.

`.github/workflows/django.yml` runs checks, migrations and tests on Python 3.12
with an isolated PostgreSQL 16 service. The service uses trust authentication
only on the ephemeral CI runner; generated runtime values avoid committed
passwords. Never use trust authentication for a shared or production server.

## Production configuration (no deployment included)

Provide secrets through the hosting environment, set `DJANGO_DEBUG=false`, and
set explicit `DJANGO_ALLOWED_HOSTS` (wildcard hosts are rejected).
Use a long random production secret, a dedicated PostgreSQL role, database TLS,
and HTTPS. HTTPS redirection, secure cookies and one-year HSTS are enabled when
debug is false; enable this only on a domain that supports HTTPS. Terminate TLS
at a correctly configured server. If a trusted reverse proxy is added later,
configure forwarded HTTPS headers only after confirming it strips client-supplied
headers. Never blindly trust forwarded headers.

Run migrations and `collectstatic`, serve `staticfiles/` via your web server,
and use a production WSGI/ASGI server with `config.wsgi:application` or
`config.asgi:application`. A production server dependency and deployment are
outside this milestone. Run `python manage.py check --deploy` with production
environment values before release. Bootstrap 5.3.3 CSS is loaded from jsDelivr
with an integrity hash; page styling therefore requires access to that CDN.
Navigation uses ordinary links and does not require Bootstrap JavaScript.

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
  tests.py
  urls.py
  views.py
core/
  __init__.py
  apps.py
  tests.py
  urls.py
  views.py
templates/
  base.html
  accounts/
    auth_form.html
    dashboard.html
    login.html
    register.html
  core/home.html
static/
  css/main.css
  js/main.js
```
