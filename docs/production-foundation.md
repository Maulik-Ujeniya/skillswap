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

## Milestone 36D: Render-style preparation (not provisioned)

`deploy.py` now supplies explicit, portable command entry points. It is inert on
import. No manifest is provided that would accidentally provision a database or
select a paid plan before owner approval. No settings, dependencies or business
rules changed in this milestone.

In a separately approved Linux Python 3.12 service configured with production
environment variables, use these dashboard commands:

```
python deploy.py build
python deploy.py start
```

Build requires an explicit production DEBUG environment setting before installing
pinned tooling/application requirements, loads the validated production settings,
runs deployment checks and collects static assets. It stops on subprocess failure.
Start validates production settings and the provider's PORT, then replaces itself
with Gunicorn using the existing configuration and an explicit provider-port bind.
Neither command runs migrations. Neither command is run against the local working
environment during QA; subprocess effects are mocked in unit tests. Existing
runserver behavior and the loopback Gunicorn default remain unchanged.

### TLS and proxy launch gates

Render's documented internal PostgreSQL connection does not support verify-full.
Its external endpoint uses managed TLS certificates, but documentation alone does
not prove our hostname/CA configuration works. Keep POSTGRES_SSLMODE verification
unchanged. Once authorized, validate the selected external hostname and trusted CA
with a read-only connection, restrict external access to approved application and
administration sources, and use least-privilege runtime credentials. If verification
cannot succeed, choose a compatible database service; do not weaken SSL policy.
See https://render.com/docs/postgresql-creating-connecting.

Forwarded client-IP processing is deliberately not implemented. All existing
throttles continue using REMOTE_ADDR; arbitrary forwarded headers remain untrusted.
Before launch, establish the actual proxy chain, header overwrite behavior and
backend network boundary. Verify two external clients get independent budgets and
forged headers cannot change attribution. Review member/admin login and recovery
paths together. Enable forwarded HTTPS trust only after verifying its separate
boundary; enabling it does not fix client-IP attribution. No HSTS subdomain or
preload changes are made.

### Media decision and required configuration

Recommended smallest integration: a Django storage backend for an approved
S3-compatible object store, with a separate upload origin, scoped credentials,
restricted CORS, correct image content types and independent backups. Provider,
bucket, region, retention, access policy and endpoint are undecided; no SDK or
integration is installed. Current profile validation re-encodes accepted images
as PNG, limits size/dimensions and strips metadata. Local upload paths and existing
images are untouched. Replacement/deletion storage lifecycle and orphan retention
must be validated against the chosen backend. A Render disk alone provides neither
separate-origin media serving nor a complete backup strategy.

Existing configuration names: DJANGO_DEBUG, DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS,
DJANGO_PUBLIC_URL, DJANGO_CSRF_TRUSTED_ORIGINS, DJANGO_TRUST_PROXY_SSL_HEADER,
DJANGO_HSTS_SECONDS, DJANGO_HSTS_INCLUDE_SUBDOMAINS, DJANGO_HSTS_PRELOAD,
POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST, POSTGRES_PORT,
POSTGRES_SSLMODE, POSTGRES_SSLROOTCERT, EMAIL_BACKEND, EMAIL_HOST, EMAIL_PORT,
EMAIL_USE_TLS, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, DEFAULT_FROM_EMAIL,
EMAIL_TIMEOUT, GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, GUNICORN_BIND.
PORT is consumed by the new start command. Configure the provider Python runtime
explicitly; no new application variables or credentials are introduced.

### Controlled release, smoke tests and recovery

After separate resource approval, connect only the authorized GitHub repository,
pin Python 3.12, choose the reviewed region/plan, supply secrets through provider
configuration and keep automatic deployment off until launch gates are resolved.
Validate application startup, SIGTERM handling, health checks and HTTPS redirects
in isolated Linux/staging resources. No Linux environment is created by these files.

Before each release, obtain verified independent database/media backups. Review
`python manage.py migrate --plan`, then run approved migrations exactly once with
release credentials, outside web workers. Do not import development data or copy
local environment files. Provision the administrator privately with createsuperuser.
Review provider/proxy logs for URL tokens; configure error alerts without request
secrets. Define backup retention, off-provider copies and isolated restore drills.

Smoke-test static assets, restart-persistent uploads, secure cookies/CSRF, member
and admin throttling, signup/verification/recovery, OAuth callback, two-party
barter/chat/scheduling and exactly-once settlement using disposable staging users.
Live email and cloud provisioning require separate approval. Verify authorization
denials as well as successful paths. The OAuth callback must match the selected
HTTPS origin plus /auth/google/callback/.

For rollback, redeploy the last compatible application commit only after checking
schema compatibility. For data recovery, restore into a new isolated database and
media destination, validate integrity, then perform an approved connection switch.
Do not assume code rollback undoes migrations or restore over live data. Media,
TLS, proxy trust, real Linux startup, monitoring and owner launch approval remain
unresolved deployment gates.

## Milestone 36E: provider-independent security checks

Production now rejects Unix/abstract socket database hosts, including socket entries
in failover host lists. libpq ignores sslmode for sockets, so accepting them would
not enforce the intended TLS policy. Production also sets gssencmode to disable:
libpq can otherwise prefer GSS encryption over TLS. Certificate/hostname verification
remains verify-full. Development connection options are unchanged.

When POSTGRES_SSLROOTCERT is supplied in production, use an absolute mounted CA
bundle path or libpq's system trust option. Relative paths and placeholders are
rejected. Certificate files are not read during settings import: secret mounts may
be available only at runtime. An unset option retains libpq's default CA lookup;
it does not disable verification. Missing, unreadable, invalid or untrusted roots
must fail at connection time, without retrying a weaker SSL mode. The selected
runtime's libpq/system trust support and the real server certificate remain untested.
Obtain CA material from the approved provider through a trusted channel; never
commit it or private credentials. Do not connect to a speculative endpoint.
References: https://www.postgresql.org/docs/current/libpq-connect.html and
https://www.postgresql.org/docs/current/libpq-ssl.html.

No new proxy-trust setting or forwarded-IP parser is introduced. Default HTTPS
scheme detection ignores forged forwarding headers, and HTTP regressions cover
both member and admin login using the existing shared IP budget. A configured
HTTPS-trust flag is an operator choice, not evidence that a provider strips
spoofed headers. Client-IP attribution remains BLOCKED pending documented proxy
chains, overwrite behavior and backend access restrictions.

### Provider-neutral media acceptance checklist (pending)

- Approve a persistent storage provider; establish read/write permissions scoped
  to the required objects and operations. Keep credentials outside Git.
- Preserve existing database file references and development upload paths. Plan
  any later migration separately; do not assume local filesystem durability.
- Verify upload, retrieval and replacement with disposable images across restart,
  redeployment and storage failure. Define deletion/orphan retention explicitly.
- Serve images over HTTPS from the reviewed media origin with safe content types,
  CORS/cache policies and no application secrets or script execution exposure.
- Verify database and media backups together, restore into isolated destinations,
  check reference integrity and record retention, recovery time and data-loss limits.

Predeployment sequence: approve providers/domain and budget; validate real TLS/CA;
verify proxy scheme and client-IP boundaries with two external clients plus forged
headers; complete this media checklist; validate Linux startup/shutdown, release
migrations, monitoring and restore procedures; rerun deployment/security tests;
obtain explicit launch approval. Production routing still does not serve local
media, and WhiteNoise remains limited to static files. None of these pending
provider checks is proven by local unit tests.

## Milestone 36F: offline readiness preflight

Run `python manage.py production_preflight` in the intended environment. It reads
effective Django settings and checks representative collected static-file paths;
it never opens a database connection, sends mail, instantiates remote storage,
uploads files, applies migrations or probes a provider. It changes no settings.
Existing settings-import validation still runs first: missing required environment
configuration can prevent Django startup before the command can produce a report.
Supply actual approved configuration privately; do not weaken startup guards.

Diagnostics contain fixed descriptions and identifiers, not configuration values:
ERROR means a blocking local configuration gap and exits with status 1; WARNING
requires review (including the deliberate HSTS rollout choices); EXTERNAL records
mandatory provider verification that cannot be performed offline. Exit 0 only
means local configuration checks passed. It never grants deployment approval.

The current development environment is expected to report blockers. Local upload
storage is flagged because persistence is unestablished; an approved persistent
filesystem implementation would need a reviewed storage/check integration rather
than an unchecked readiness flag. Selecting a different backend alone is not
proof of durability, permissions, backup or HTTPS behavior. Static checks confirm
representative files exist, not completeness or real HTTP serving. Supported
production transports are explicit encrypted SMTP and the optional Brevo HTTPS
backend added in Milestone 37D; other transports need explicit review. Brevo uses
EMAIL_BACKEND selection, private BREVO_API_KEY, authorized DEFAULT_FROM_EMAIL and
bounded EMAIL_TIMEOUT. Default development/test delivery remains non-network locmem.
No sender/domain authorization or live API delivery is proven by offline preflight.
See docs/render-free-readiness.md for configuration, limitations and approved-test gates.
OAuth registration is external: the command derives the callback route but does
not inspect Google Cloud or reveal the configured public origin.

Before deployment: resolve all ERROR findings; investigate WARNING findings;
record evidence for every EXTERNAL item (TLS/CA, proxy/client IP, media durability,
email delivery, OAuth registration and Linux/operational recovery); rerun checks
and staging smoke tests; obtain owner approval. No online verification mode or
provider resources are introduced by this command.

## Milestone 36G: optional authentication client-IP policy

`accounts.client_ip` centralizes attribution for the shared request_allowed service
(member/admin login and existing account rate-limited operations). It does not
rewrite REMOTE_ADDR, alter HTTPS detection, change limits or introduce middleware.
By default it ignores forwarding headers and canonicalizes the socket peer IP;
equivalent IPv6 spellings and IPv4-mapped IPv6 share a budget. Missing/invalid peer
addresses are denied rather than allocating attacker-controlled fallback buckets.

New configuration names: DJANGO_TRUST_PROXY_CLIENT_IP and
DJANGO_TRUSTED_PROXY_CIDRS. Client-IP trust defaults disabled and is separate from
DJANGO_TRUST_PROXY_SSL_HEADER. Only after owner/provider verification may an
operator enable it with explicit canonical IP/CIDR ranges. Invalid ranges, empty
failover entries, universal ranges and IPv4-mapped IPv6 ranges fail configuration.
Use ordinary IPv4 CIDRs for mapped peers; do not trust ranges containing end users
or unrelated tenants. Configuring a range is not evidence that it is trustworthy.

When enabled, only a trusted immediate socket peer can supply X-Forwarded-For.
The resolver validates the entire bounded chain (maximum 20 addresses/2048
characters), then walks right-to-left through trusted proxies and chooses the
nearest untrusted address. Spoofed prefixes to its left do not affect attribution.
An untrusted immediate peer's forwarding headers are ignored. Trusted peers with
missing/malformed/all-trusted chains are denied, without creating rate-limit rows.
Only bare IPv4/IPv6 addresses are supported: ports, bracketed addresses, scoped
IPv6, unknown tokens and empty chain elements are rejected. X-Real-IP, Forwarded
and alternate headers never act as fallback authorities.

Before activation, verify the exact proxy hops, exclusive source ranges, direct
backend access restrictions and the proxy's append/overwrite behavior. Each
trusted hop must append its observed peer or overwrite the chain using independently
verified attribution; preserving arbitrary client headers without recording the
real peer is unsafe. Test forged prefixes/headers from outside, two distinct clients,
member/admin login, recovery flows and provider range changes in staging. Missing
forwarding data must fail closed. All-trusted paths may deny legitimate clients
if ranges are too broad; fix the verified boundary rather than bypassing checks.
Upstream duplicate-header combining must also be verified. A provider using a
different authoritative header needs a separately reviewed integration.

Preflight now warns when client-IP trust is enabled and validates its CIDRs, but
continues to require external evidence. Earlier milestones' REMOTE_ADDR-only
descriptions reflect their implementation at the time; this opt-in policy supersedes
them. No ranges were enabled in the private environment, no real proxy was contacted
and no production network boundary has been verified.

No existing bucket rows are migrated. On rollout, previously noncanonical IPv6
strings can start a new canonical IP bucket until old buckets expire under the
existing hourly policy; account budgets remain unchanged. Review this transition
when scheduling rollout, without rewriting real throttle data automatically.

## Milestone 36H: media storage readiness

Actual inventory: UserProfile.profile_picture is the only application upload field.
SkillListing has no image field, upload form or image route. Skill-image upload
tests are therefore not applicable; adding that feature would need a new approved
milestone and schema review. No such feature or migration is introduced here.

Optional configuration names: DJANGO_MEDIA_STORAGE_BACKEND, DJANGO_MEDIA_ROOT,
DJANGO_MEDIA_URL. When unset, the existing FileSystemStorage, MEDIA_ROOT and
relative MEDIA_URL defaults remain. The backend is a dotted Django storage class
path, configured through STORAGES; no cloud SDK or backend-specific credentials/
OPTIONS integration is installed. Production overrides require an absolute root,
nonoverlapping static/upload roots and a separate HTTPS media hostname without
embedded credentials or URL query/fragment. A configured backend or mount path
does not establish durability. Existing preflight media blockers and EXTERNAL
checks still apply; default filesystem storage is not declared production-ready.

Profile forms retain actual Pillow image verification, JPEG/PNG/WebP support,
2 MB input/output limits, dimension limits, metadata removal and PNG re-encoding.
UUID storage names prevent uploaded filenames from selecting paths. Ownership
comes from the authenticated session, with existing CSRF protections. Model/admin
or out-of-band writes do not automatically apply the member form's re-encoding;
review those operational upload paths separately before launch.

Profile avatar rendering now uses Storage.exists/url rather than assuming a stored
reference means a file exists. Missing files and expected filesystem access errors
use the existing avatar placeholder, without changing database references. No UI
design changes are made. Storage save OSErrors now produce a sanitized field error;
the atomic profile/name update rolls back and the previous reference is retained.
Other backend-specific exception types require review with the chosen adapter.

Replacement stores a new UUID file. Clearing or replacing a reference does not
automatically delete old/shared files. Failed database commits or partially failed
storage writes can leave orphan files because database and object storage are not
one transaction. Define retention and an explicitly approved reconciliation process
later; no cleanup or automatic deletion is introduced. A pathless, in-memory test
adapter exercises Django storage APIs without claiming persistent cloud behavior.

Privacy decision required: profile pages are authenticated, but development media
URLs are directly served when DEBUG is enabled. UUID names are not authorization.
Before production, decide whether photos require private objects and signed URLs
or explicitly approved public delivery. Test access control, URL expiration and
content types on the selected separate media origin. Do not publish current uploads
or copy development references without separate owner authorization.

Acceptance before launch: approve storage/region/privacy and scoped credentials;
configure its reviewed adapter; test upload/read/replace/clear without local path
support, denied access, quota/outage handling and restart/redeploy persistence;
verify image URLs and missing-file fallback; back up both metadata and media with
retention and off-provider copies; restore into isolated destinations and compare
file/reference integrity. Existing backups, files and permissions are untouched.

## Milestone 36I: privacy and non-destructive file lifecycle

Confirmed visibility: profile view/edit pages require authentication and edits use
the session owner. The public reviews page shows initials, not the stored photo.
Development media URLs are still directly retrievable if known; this milestone
preserves that behavior. There is no approved production public-photo policy.
Authenticated pages and UUID names do not make file URLs private. Private/signed
delivery or explicit public-image consent remains an owner/provider launch decision.

The standard edit-form file widget could propagate a storage URL exception despite
the 36H avatar fallback. The profile-specific clearable widget now uses the same
safe storage helper, avoids broken initial links and labels valid links neutrally
instead of displaying internal storage keys. Valid links and clear controls remain.
Each widget render resolves storage once, keeping the URL and initial-state decision
consistent if storage availability changes between calls.
The helper also treats Django's unsafe-path rejection as an unavailable image,
without accessing unrelated files or rewriting existing references. Supported
filesystem errors are sanitized; selected adapters' other exceptions still need review.

Upload naming/validation, session ownership, CSRF and atomic save-failure handling
remain unchanged. Replacement writes only the new UUID image; clearing removes
only the reference. Existing, historical and unrelated files are never automatically
deleted or copied. Database/storage transactions are not atomic together, so partial
failures can leave orphan files. Retention, reconciliation, deletion schedules and
backup/restore policy require separate approval; no cleanup command is introduced.

Before production, approve visibility/access rules, choose a durable backend,
verify scoped read/write permissions, URL authorization/expiration, content types,
restart persistence and private error handling. Test isolated recovery of both
files and database references. No SDK, cloud account, signing service, database
migration or production-media integration is added or claimed by this milestone.

## Milestone 36J: storage adapter and recovery contract

Reuse the 36H/36I storage API and lifecycle safeguards. Profile display now validates
stored keys before contacting a backend, including backends that do not enforce
filesystem path safety themselves. Traversal, absolute/drive-qualified names,
backslashes and null bytes yield the existing fallback, without rewriting records.
Safe legacy relative keys remain supported; no UUID migration or file copying occurs.

Adapter contract: implement Django Storage save/open/exists/url with relative keys;
return the actual stored key from save; preserve byte integrity; provide correct
missing-object behavior; and do not require path(). URL may be signed/private or
approved public HTTPS delivery: the application does not assume public accessibility.
No server-side image-download endpoint is introduced; stored-object reads are an
adapter/recovery responsibility, not a new authentication bypass.

Future adapters should translate only expected provider I/O/availability failures
into accounts.media.MediaStorageError (an OSError subtype), with a neutral message
and suppressed provider exception chaining. Existing helper/view OSError handling
then supplies fallback or a sanitized field error. Do not broadly swallow programming,
database or authorization-policy errors. No SDK exception mapping is implemented
until a provider/adapter is selected. Tests use an in-memory, pathless adapter with
controlled metadata, URL, write, partial-write and read failures.

Database atomicity preserves the previous profile/name/reference on a failed save,
but cannot roll back remote bytes. A partial write can leave an orphan; tests assert
that it is not silently deleted and that original/unrelated objects remain intact.
Never automatically retry a partially failed write, rename old keys, copy files or
delete historical objects. Retention/reconciliation needs separate owner approval.

Recovery acceptance remains external: approve private versus public photo access,
provider/region and storage adapter, least-privilege runtime/backup credentials,
versioning and retention, RPO/RTO and deletion policy. Capture consistent database
references plus media objects/checksums in encrypted, independently retained backups.

## Render liveness and HTTPS proxy boundary

On first creation of a production Render web service, leave `DJANGO_PUBLIC_URL`,
`DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` unset to derive them from
Render's matching `RENDER_EXTERNAL_URL` and `RENDER_EXTERNAL_HOSTNAME`. The
fallback validates the HTTPS origin and exact `onrender.com` hostname during
both build and startup. Explicit values take precedence. For a custom domain,
set all three variables to the matching public origin and hostname. Once Render
shows the assigned URL, register that HTTPS origin plus `/auth/google/callback/`
with the Google OAuth client.

Render's health-check path is `/healthz` (no trailing slash). Anonymous GET returns
only plain `ok` and HTTP 200, without templates, database queries or provider calls.
It also avoids resolving an incoming login-session cookie. This is process liveness,
not proof of database connectivity, migrations, email delivery or storage readiness.
Other methods are rejected; CSRF protection remains enabled.

Only the exact health path is exempt from Django's HTTPS redirect so an internal
HTTP health probe receives a direct 200. Normal pages retain HTTPS redirects,
secure cookies, existing login/verification permissions and proxy trust defaults.

For the public **Render Free** web service, set `DJANGO_RENDER_FREE_EDGE_HTTPS=true`
in the Render dashboard if configuring the service manually. The Free Blueprint
already sets it. Render redirects public HTTP to HTTPS before forwarding requests
to the application. The backend port is not publicly reachable and Free web
services cannot receive private-network traffic. The WSGI entry point uses these
properties to mark regular requests HTTPS for Django. `/healthz` retains its
incoming scheme for internal probes. Django still enforces HTTPS CSRF checks and
sets secure cookies and HSTS for browser traffic.

Keep `DJANGO_TRUST_PROXY_SSL_HEADER=false`. This mode uses the deployment boundary
to determine the scheme without inspecting `X-Forwarded-Proto`. The application
validates Render's web-service markers. The operator must verify the Free plan and
sole public edge ingress because those markers do not identify the compute plan.
Reassess the setting before a plan change or adding a path that bypasses the edge.
Forwarded client IP remains a separate setting with its own trust requirements.

References: [Render health checks](https://render.com/docs/health-checks),
[Render public web ingress](https://render.com/docs/web-services#connecting-from-the-public-internet),
[Render private-network access](https://render.com/docs/private-network),
[Django proxy SSL header requirements](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header).

## Private Cloudinary profile storage (owner-approved privacy policy)

Profile photos remain private account data. `/profile/` and `/profile/edit/` display
only the signed-in member's own photo. The public `/profiles/<id>/` reviews profile
continues to show initials, never the uploaded image. Existing Django admin oversight
is preserved: active staff with UserProfile view **or change** permission (including
superusers) can view the corresponding photo. Staff status alone, or a model
permission on a nonstaff account, does not grant access to another member's image.
Management pages still show only the upload status. No public-photo feature or
consent model is introduced.

Optional backend: `accounts.cloudinary_storage.AuthenticatedProfileStorage`, selected
through the existing DJANGO_MEDIA_STORAGE_BACKEND input. Credentials are read only
from CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET; supply them
privately in the runtime environment. CLOUDINARY_URL is not used. Missing/malformed
credentials fail settings validation when selected and offline preflight reports a
media-credentials error. The default local filesystem backend is unchanged. No SDK,
dependency, model change, migration or copying of current files is required.

The adapter uses fixed verified HTTPS API endpoints, bounded reads, ten-second I/O
timeouts and no redirects or automatic retries. New validated PNG uploads use unique
existing UUID keys, `type=authenticated`, `overwrite=false`, and server-side SHA-256
request authentication. Both original and derived authenticated assets require
authorization; default public `upload` and the weaker `private` delivery type are
not used. References: [authenticated assets](https://cloudinary.com/documentation/control_access_to_media),
[Upload API](https://cloudinary.com/documentation/image_upload_api_reference),
[request signatures](https://cloudinary.com/documentation/authentication_signatures).

Storage.url returns `/profile/photo/profile_pictures/<key>`, never a Cloudinary CDN
or signed download URL. Every GET requires an active authenticated session and checks
the current database reference against ownership or the existing admin permission.
Unauthorized/nonexistent/replaced/cleared keys return 404; anonymous callers are
redirected to login. The route is unavailable for the local filesystem backend.
Only after authorization does the server fetch the authenticated original using a
60-second signed API download URL. That URL and its signature remain server-side;
there is no browser redirect, token API or public CDN fallback. Successful image
responses are private/no-store, vary by Cookie, and use same-origin resource policy.
Storage errors produce a neutral 503; missing objects return 404. Page metadata/URL
failures retain the existing initials fallback and never rewrite database references.

Continue supplying DJANGO_MEDIA_URL as the actual separate HTTPS provider media
origin, e.g. the selected cloud's authenticated delivery base. It is a configuration
inventory input for the existing deployment checks, **not** the browser delivery URL
for this adapter. Keep the production filesystem unexposed. DEBUG-only local media
serving remains unchanged: known development file URLs can still be retrieved without
login. This legacy development behavior does not establish production photo privacy.
Do not use DEBUG=True or serve MEDIA_ROOT publicly in staging/production.

Replacement and clearing remove only the current database reference. No destroy,
delete, rename, remote overwrite or file migration occurs. Previous/partial uploads
can remain orphaned, but their old Django photo routes stop authorizing access. A
failed remote upload leaves existing profile/name/reference updates rolled back;
remote bytes cannot participate in the database transaction. Retention, erasure and
orphan reconciliation need separate approval. Existing local files remain local;
switching the backend cannot make uncopied historical files appear in Cloudinary.
Do not switch a populated environment without a separately reviewed file/reference
transition and recovery plan. This implementation does not alter real settings.

Before activation, separately approve/create the product environment, provision scoped
API credentials, confirm authenticated upload and API-download availability on the
intended plan, disable unsigned/public upload presets for this application, and test
that unsigned original/derived URLs are rejected. Do not generate public variants.
Review provider-console administrator access, region, retention, independent media
backup/restore, rate limits and costs. Admin resource lookups occur during page
rendering; private image reads consume provider bandwidth and a Django worker. Measure
these limits on Render Free before launch. No live provider operation or privacy
configuration is claimed verified by mocked tests. Existing database TLS, mail,
proxy/HTTPS, static and owner launch gates still apply.

Local manual QA after separately configuring a disposable provider environment:
open `/profile/edit/`, upload a synthetic image, and confirm `/profile/` and the
current-image link serve bytes through the Django route without provider URLs in
HTML or Location headers. Copy that route to another account and an anonymous
browser: expect 404 and login redirect respectively. Test staff with/without the
existing profile permission. Replace, then clear; previous routes must return 404,
while provider objects remain untouched. Check public reviews retain initials.
Simulate provider denial/outage and confirm neutral errors/fallback and unchanged
profile state. With the adapter unset, repeat existing local image QA normally.
Do not use real user images or production credentials for these checks.

Verification: 19 mocked adapter/access tests and 154 existing profile/media/admin/
deployment regressions passed. Full isolated PostgreSQL suite: 868 passed, zero
failures/skips. Django, migration drift/pending, dependency and whitespace checks
passed; existing HSTS subdomain/preload warnings remain. All 26 development-table
and protected .env/.venv/media/static/backup fingerprints matched before/after QA.
The disposable test database was removed by the runner. No dependency installation,
live provider upload/download, browser delivery, Linux/Render launch or production
privacy setting was tested. Local QA used the existing Windows/Python 3.11.9 runtime.
Restore into new isolated destinations, verify every restored reference/object and
representative bytes, permissions and URL authorization, then separately approve
any connection switch. Database-only recovery cannot recover missing media, and
object-only recovery cannot reconstruct profile references. Test restart/redeploy
durability, outages, quotas and restores on the actual provider before launch.
No durable/private cloud delivery, backup job or live recovery has been implemented.
