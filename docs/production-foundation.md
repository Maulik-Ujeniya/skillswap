# Production configuration foundation (Milestone 36B)

This is not a deployment. No hosting provider, domain, production database or media
store has been provisioned. Never point production at the shared local PostgreSQL
service. Local database patching remains a separately approved maintenance task.

## Server and installation

Use a separate Linux Python 3.12 environment. Install `requirements-tooling.txt`,
then `requirements.txt`, and run `python -m pip check`. Gunicorn 26.2.0 is pinned
only on non-Windows platforms; WhiteNoise 6.12.0 serves collected static assets.
The existing Windows `.venv` is not upgraded by this milestone. Development still
uses `manage.py runserver`; new dependencies are verified in disposable environments.

After separately approved provisioning/configuration, run from the repository root:
`python -m gunicorn --config gunicorn.conf.py`. This loads `config.wsgi:application`,
binds to loopback by default and uses two sync workers with a 60-second timeout.
Review worker sizing for the selected host. Set `GUNICORN_BIND` only for a reviewed
backend network address/port. HTTPS terminates at the approved frontend, not
runserver. Docker, Redis, Celery and an ASGI worker are unnecessary here.

Access logs contain method, status and elapsed time only, omitting URL paths,
queries and headers because OAuth/reset credentials can occur there. Provider and
proxy access logs and error handling still require a separate sensitive-data review.

## Security settings

- Production is the default when `DJANGO_DEBUG` is absent. Supply a separate random
  `DJANGO_SECRET_KEY` of at least 50 characters and explicit `DJANGO_ALLOWED_HOSTS`
  without schemes, paths, ports or wildcard hosts.
- Set `DJANGO_PUBLIC_URL` to the actual trusted HTTPS origin. No public domain is
  selected here. This origin supplies security and transactional email links.
- `DJANGO_CSRF_TRUSTED_ORIGINS` accepts comma-separated explicit origins, HTTPS
  only in production. Same-origin hosting can leave it empty. Wildcards, embedded
  credentials and URL paths are rejected.
- HTTPS redirects, secure cookies and existing HttpOnly/Lax session defaults remain.
  HSTS defaults to one year in production and zero locally. `DJANGO_HSTS_SECONDS`
  allows a deliberate shorter rollout (0 through 31536000). Subdomain/preload
  flags default false; enable only after reviewing HTTPS for every affected domain.
- `DJANGO_TRUST_PROXY_SSL_HEADER` defaults false. Enable only after confirming the
  frontend strips forged forwarded headers and direct backend access is restricted.
  This trusts X-Forwarded-Proto for HTTPS, not forwarded client IPs. Gunicorn does
  not independently trust scheme headers. Provider-specific real client-IP handling
  for throttling remains a launch requirement; never blindly trust X-Forwarded-For.
- PostgreSQL is mandatory. Production requires `POSTGRES_SSLMODE=verify-full`, also
  its default when unset. Set `POSTGRES_SSLROOTCERT` to the mounted provider CA
  bundle when required; validate hostname/certificate compatibility before launch.
  Development retains `prefer`. Do not weaken TLS to bypass connection errors.

The development `.env.example` retains local defaults. Never copy it unchanged to
production or commit the private development `.env`.

## Static files and uploads

With DEBUG=false, WhiteNoise sits immediately after SecurityMiddleware and serves
STATIC_ROOT. Run `python manage.py collectstatic --noinput` in the approved build
environment. Verification uses disposable directories instead of writing the local
`staticfiles/` or `media/` trees.

CompressedStaticFilesStorage provides gzip without renaming URLs. This preserves
the existing frontend and avoids rewriting Bootstrap's optional source-map reference
(the map is not shipped). It does not claim manifest-hashed immutable caching.
No stylesheet, script, font, imagery or template design is changed.

WhiteNoise does not serve or preserve uploads. The existing MEDIA_ROOT/file storage
remains unchanged for development. Production must obtain persistent media storage,
separate untrusted-upload serving, backups and a tested restore procedure. Ephemeral
application disks are unsafe for profile pictures. No provider integration or media
migration is implemented here.

## Verification and launch gates

Use synthetic configuration, mock/locmem mail and isolated PostgreSQL test data.
Run Django checks, migration drift/pending checks, `test core.test_deployment`, the
full suite and `git diff --check`. Run `check --deploy` using temporary production
environment values; HSTS subdomain/preload warnings require domain-specific choices.

Before launch: select hosting/domain, provision independent PostgreSQL with limited
credentials, validate CA/TLS and proxy/IP trust, provide persistent media, configure
SMTP and production Google OAuth, and set up monitored backups, health checks,
restoration and authorized throttle retention scheduling. Gunicorn still requires
an actual Linux startup/signal test; Windows configuration tests do not prove it
runs. Staging verification and owner launch approval remain mandatory.
