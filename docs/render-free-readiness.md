# Milestone 37A: Render Free readiness audit

Audit date: 2026-11-02. Documentation only; no hosting, database, media or mail
service was created or contacted with application credentials.

## 1. Verified repository findings

Clean `main` at `98f2e4151aff9e8590268159dc628d8a73e94062` matched both
`origin/main` and a live read-only remote lookup. PR #45 is included.
The preceding post-merge run passed 807 isolated PostgreSQL tests; that suite
was not rerun for this documentation-only audit. Current Django system check
passed. The active Windows Python remains 3.11.9; the supported deployment
runtime is Python 3.12 and existing CI pins 3.12.16 on Ubuntu with PostgreSQL 17.11.

Inspected AGENTS.md, settings, requirements, CI, deploy.py, gunicorn.conf.py,
production preflight, routes, client-IP resolver, media helpers/forms/views/tests,
email services and existing production-foundation documentation. No new deployment
framework, Docker, Redis or Celery is needed for the current synchronous WSGI app.

| Area | Existing implementation | Remaining verification or change |
| --- | --- | --- |
| Runtime/dependencies | Django 5.2.18, psycopg 3.3.6, Pillow 13.0.0, allauth 65.20.1, tzdata 2026.5, WhiteNoise 6.12.0; Linux-only Gunicorn 26.2.0; separate pinned tooling requirements | Explicit Python 3.12.16 selection; real Linux build, startup, shutdown and resource measurement |
| Build/start | deploy.py installs existing requirement files, checks production settings, runs deployment checks and collectstatic; start validates PORT and execs Gunicorn | Actual provider integration; neither entry point migrates |
| Serving | config.wsgi application, two sync workers, 60-second timeout; start binds 0.0.0.0 on provider PORT | Measure memory, latency and worker suitability; no untested worker-count override exists |
| Static | WhiteNoise after SecurityMiddleware; compressed static storage in production | Fetch actual CSS/JS/fonts after build; no manifest-hashed immutable caching claim |
| Security | Explicit strong secret/hosts, production HTTPS public origin, secure cookies, HTTPS redirects, CSRF validation, configurable HSTS | Verify actual HTTPS proxy boundary; existing W005/W021 HSTS choices need review |
| PostgreSQL | Explicit component settings; verify-full required, GSS disabled in production; CA path/system trust supported | Actual certificate/hostname, least-privilege role, limits and backup recovery |
| Client IP | Shared member/admin/account throttles; forwarding disabled by default; bounded trusted-chain parser | Verify exclusive proxy CIDRs and header overwrite/append behavior before opt-in |
| Media | Storage abstraction and UUID keys; owner/CSRF validation, PNG re-encoding, size/dimension limits, unsafe-key rejection and sanitized expected failures | Approved durable backend/adapter and photo visibility policy, scoped access, outage and recovery tests |
| Mail/OAuth | Safe locmem default; explicit SMTP; server-side Google code/state/nonce/PKCE flow, no automatic email-based identity linking | Free-host mail transport gap; production sender and exact callback registration |

## 2. Render Free suitability

Suitable conditionally for an MCA demonstration, not an availability or durable
production promise. Render documents idle sleep after 15 minutes and roughly
one-minute wake-up, ephemeral local files, no persistent disk, 750 shared free
instance hours/month, usage-related suspension, possible restarts and limits on
service-initiated external traffic. Free PostgreSQL has 1 GB storage, expires
after 30 days, has a 14-day upgrade grace period, then is deleted, and has no
managed backups. Free web services lack shell/SSH and one-off jobs, and block
outbound SMTP ports 25, 465 and 587. These are operational launch constraints,
not application defects. [Render Free](https://render.com/docs/free)

The Free compute plan lists 512 MB RAM and 0.1 CPU. Two existing synchronous
workers must be measured under realistic login, Pillow upload, database and mail
load; do not infer capacity from test counts. Sleeping web and database services
can compound latency. Do not defeat sleep with artificial keep-alive traffic.
[Compute plans](https://render.com/docs/compute-plans)

Current member authentication, marketplace, barter/chat, timezone scheduling,
completion and exactly-once credits can be demonstrated after all launch gates
are met. They still depend on a healthy independent database. Static assets can
use the existing build output/WhiteNoise. Uploads require separate storage.
No SLA or uninterrupted multi-user operation is claimed.

## 3. PostgreSQL options and recovery

| Candidate | Suitability and caveats |
| --- | --- |
| Render Free PostgreSQL | Temporary demo only; expiration/backups limitations above require a dated export and exit plan. Internal endpoints do not support verify-full and are incompatible with current policy. External TLS is documented, but hostname/CA verification with the actual psycopg/libpq runtime remains unproven. Do not substitute require or bypass verification. Restrict external access to approved sources. |
| Neon Free | Preferred candidate to evaluate, not a selected provider. Official documentation supports verify-full. The current plan table lists 100 CU-hours/project, 1 GB/project storage, 5 GB public transfer/project and scale-to-zero after five minutes; limited history is not an independent backup. Confirm available region, PostgreSQL version, quotas, current terms and direct/pooled endpoint behavior before approval. |
| Supabase Free | Alternative if combined database/storage is attractive: current pricing lists 500 MB database, 1 GB file storage and inactivity pause after a week. Verify IPv4/IPv6 reachability, endpoint/pooler compatibility, CA verification and backup/export availability before choosing; do not adopt its Auth service or replace Django accounts. |

Sources: [Render connection/TLS policy](https://render.com/docs/postgresql-creating-connecting),
[Neon plans](https://neon.com/docs/introduction/plans),
[Neon secure connections](https://neon.com/docs/connect/connect-securely),
[Supabase pricing](https://supabase.com/pricing). Terms may change; recheck before provisioning.

Use a new, independent production/demo PostgreSQL database, preferably PostgreSQL
17 initially to match CI. Do not expose/tunnel the shared Windows PostgreSQL service,
use development credentials, or copy real users/business records into a demo.
Settings do not parse DATABASE_URL; configure their existing component variables.
Choose a full DNS hostname and trusted CA source; test verify-full from the exact
Linux runtime. A provider's example using require is not approval to weaken TLS.
For a pooler, separately verify transaction/locking behavior, session assumptions
and migration compatibility; prefer a direct endpoint for controlled migrations
and dumps. Bound connections to actual provider limits, including workers,
administration, migrations and backup clients; no new pooling layer is needed yet.

Before launch/release, and well before any expiration/quota deadline, take encrypted
off-provider PostgreSQL custom-format dumps using compatible pg_dump/pg_restore.
Record checksum, archive listing, migration state and source counts/fingerprints.
Restore-test into a NEW isolated database and validate schema, constraints, users,
wallet/ledger integrity and relationships. Define backup frequency, retention,
RPO/RTO, owner and expiry alerts. Capture media objects plus reference/checksum
manifest consistently; a database dump cannot recover missing files. Restore into
new destinations, validate first, then approve a connection switch. Never restore
over development/live data or assume a code rollback reverses migrations.

## 4. Persistent media choices

Only UserProfile.profile_picture is implemented; skill images, chat attachments
and voice recordings are not. Render local uploads cannot satisfy persistence.
WhiteNoise serves static assets only; DEBUG=false does not expose local MEDIA_ROOT.

| Candidate | Fit and work still required |
| --- | --- |
| Cloudflare R2 | S3-compatible object-storage candidate aligned with Django Storage. Standard free allowance currently includes 10 GB-month, 1 million Class A and 10 million Class B operations; usage beyond allowances can cost money. No egress charge does not mean unlimited free operations. Verify billing/payment prerequisites, region/privacy, private/signed delivery versus approved public hostname, supported S3 operations and scoped credentials. |
| Supabase Storage | Free file-storage allowance noted above; may consolidate providers. Requires a reviewed Django storage adapter, bucket/object policy and signed/public URL behavior; the service alone does not implement SkillSwap ownership. Database backups do not replace object backups. |

Sources: [R2 pricing](https://developers.cloudflare.com/r2/pricing/),
[R2 S3 compatibility](https://developers.cloudflare.com/r2/api/s3/api/),
[Supabase pricing](https://supabase.com/pricing).

Recommendation: evaluate an S3-compatible backend first for portability, subject
to owner privacy/billing approval; do not install or select one in this milestone.
Existing STORAGES configuration selects a backend class but has no provider-specific
OPTIONS integration or SDK. An approved next patch must map expected SDK errors to
the existing MediaStorageError/OSError boundary and preserve save/open/exists/url,
no-path operation, returned names and safe legacy references. Test signed URL
expiry, missing/denied objects and sanitized failures. Keep Pillow validation and
PNG metadata stripping. Model/admin writes need separate operational review because
they do not automatically apply the member form's re-encoding.

Authentication on profile pages and UUID object keys do not make images private.
Approve visibility first. Use a separate HTTPS media hostname, least privilege,
safe content types, appropriate cache/CORS and independently protected backups.
Replacement/clear must not delete historical or shared objects. Partial storage
writes/database failures may retain orphan files; no automatic deletion, migration
of existing uploads or reconciliation is authorized. Prove persistence after restart
and redeploy, object/reference integrity and isolated recovery before claiming readiness.

## 5. Exact proposed build, start and controlled release

After separate provider/resource/secret approval, use native Python from repository
root. Explicitly select Python 3.12.16 through the provider runtime setting rather
than relying on its changing default. [Render Python versions](https://render.com/docs/python-version)

Build command:

```sh
python deploy.py build
```

Start command:

```sh
python deploy.py start
```

Render requires binding to 0.0.0.0 on PORT; deploy.py already does so. Its explicit
bind supersedes GUNICORN_BIND. Build has no database migration; start has none.
Do not append migrate to either command. Build checks require complete production
configuration but are not proof that remote services work.
[Web-service port binding](https://render.com/docs/web-services)

Free services also lack the paid pre-deploy command. Consequently a separate,
owner-approved release executor (for example, a manually dispatched, tightly scoped
GitHub Actions workflow against ONLY the approved demo database) is needed. It does
not exist today. Keep auto-deploy off initially; serialize release operations, verify
backups, review the plan, authorize a single migration, then activate the compatible
application. Never expose a migration HTTP endpoint or run tests against that database.
[Deploy lifecycle and pre-deploy restrictions](https://render.com/docs/deploys)

Commands for that FUTURE approved release executor, not run by this audit:

```sh
python manage.py migrate --plan
# After separate plan and backup approval:
python manage.py migrate --noinput
python manage.py migrate --check
python manage.py check --deploy
python manage.py production_preflight
```

Preflight is offline, redacts values and distinguishes ERROR/WARNING/EXTERNAL;
exit zero does not establish TLS, persistent media, SMTP or proxy safety. Its current
email gate requires SMTP, so an approved HTTPS-mail transport needs corresponding
tests and preflight validation rather than a bypass flag.

## 6. Mail, proxy, health and operations blockers

- **Mail:** current Gmail STARTTLS transport cannot work on Free's blocked port.
  Locmem prevents delivery and cannot support usable OTP/signup/recovery. Evaluate
  an approved transactional HTTPS email backend on port 443, preserving recipients,
  subjects, tokens and triggers, or obtain approval for a hosting plan supporting the
  current SMTP transport. No email provider/price is selected here. Verify sender,
  quotas, SPF/DKIM/DMARC where applicable, delivery and outage behavior. Sending
  remains synchronous: slow external calls occupy workers; no durable retry queue
  exists. Automated success is not confirmed delivery.
- **HTTPS/client IP:** verify Render's scheme-header stripping and backend boundary
  before enabling HTTPS proxy trust; otherwise HTTPS redirects may loop. Independently
  establish actual socket peer, exclusive proxy ranges and complete X-Forwarded-For
  semantics for the existing right-to-left parser. Never trust all networks or
  treat Render outbound IP ranges as inbound proxy identity. If safe ranges/header
  semantics cannot be evidenced, client-IP attribution is a blocker, not a reason
  to bypass fail-closed controls. Test two clients and spoofed headers on member/admin
  login and account recovery.
- **OAuth:** register the final HTTPS public origin and its exact
  `/auth/google/callback/` URI in the approved Google Web client. Review consent-screen
  publication/test-user restrictions. Test new-account and repeat login, verified
  email checks, collisions, state/nonce/PKCE and secure cookies; do not auto-link
  existing password users. Never reuse localhost callbacks as production callbacks.
- **Health:** no dedicated health route exists. Render defaults to TCP checks;
  those prove a listening socket, not database/media/mail readiness. `/` is an
  existing public route, but is not a dedicated dependency probe and redirects can
  appear healthy. A narrowly scoped future readiness endpoint may be warranted;
  it must not expose configuration or send mail/write data.
- **Logging:** existing Gunicorn access format omits paths, queries and client IDs.
  Review Render/proxy logs and exception reporting separately for OAuth codes,
  reset paths, cookies and PII; test failure redaction without publishing real tokens.
- **Maintenance:** cleanup_throttle_buckets is explicitly invoked, bounded and
  lock-aware; no scheduler runs it. Agree an external authorized schedule, separate
  credentials and monitoring. Do not run it during this audit or rely on a sleeping
  web process for scheduled work. No reminder/background subsystem is required now.

Sources: [Render health checks](https://render.com/docs/health-checks) and the
Free/deploy references above. Actual header, TLS, mail and Linux behavior was not
tested against provisioned resources.

## 7. Configuration inventory: environment variable names only

No values, secrets, assembled connection strings or provider credentials are recorded.

- Runtime/provider: `PYTHON_VERSION`, `PORT`.
- Application: `DJANGO_DEBUG`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`,
  `DJANGO_PUBLIC_URL`, `DJANGO_CSRF_TRUSTED_ORIGINS`.
- TLS/proxy/HSTS: `DJANGO_TRUST_PROXY_SSL_HEADER`, `DJANGO_TRUST_PROXY_CLIENT_IP`,
  `DJANGO_TRUSTED_PROXY_CIDRS`, `DJANGO_HSTS_SECONDS`,
  `DJANGO_HSTS_INCLUDE_SUBDOMAINS`, `DJANGO_HSTS_PRELOAD`.
- PostgreSQL: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`,
  `POSTGRES_PORT`, `POSTGRES_SSLMODE`, `POSTGRES_SSLROOTCERT`.
- Media: `DJANGO_MEDIA_STORAGE_BACKEND`, `DJANGO_MEDIA_URL`, `DJANGO_MEDIA_ROOT`.
  Backend-specific credential names remain undecided pending adapter approval.
- Existing SMTP: `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`,
  `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`, `EMAIL_TIMEOUT`.
  HTTPS-provider credential names are not invented; they require a reviewed backend.
- Google: `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`.
- Existing standalone Gunicorn option: `GUNICORN_BIND`; unnecessary for deploy.py start.

## 8. Owner decisions and safest next milestone

Approve demo-only versus real-user operation, host/budget/payment exposure, domain,
region/data jurisdiction, independent database and expiry/backup owner, media
visibility/provider/retention, mail transport and controlled release executor.
Do not provision resources merely because this document exists.

Recommended next milestone: **37B, Render Free mail-transport and controlled-release
design/implementation**, after owner selection. Resolve the confirmed SMTP and
migration-executor gaps with isolated tests first; then separately approve database
TLS validation and media adapter integration. Likely future files include settings,
requirements, focused deployment/email tests, an explicitly dispatched release
workflow and production documentation; exact scope depends on the approved choices.
No current business workflow rewrite or new deployment framework is justified.

Preserve future extensibility without implementation: chat images, attachments and
recorded audio will need their own ownership/download policies, type/size validation,
malware review and retention rules; today's profile-image validation cannot be
reused blindly for arbitrary files. Video calling needs a separate signaling and
STUN/TURN/capacity/privacy review; the sync WSGI server and object storage alone do
not provide it. Keep those features outside this milestone.

## 9. Predeployment and postdeployment checklist

Before separately approving a deployment:

- Reconfirm clean reviewed commit, actually executed Linux/Python 3.12 CI and full
  isolated PostgreSQL tests; no secrets or real data in Git/artifacts.
- Approve providers, privacy/billing, quotas/expiry alerts and independent recovery;
  verify database certificate and hostname without lowering verify-full.
- Resolve mail transport and controlled migration executor; separate runtime/release
  permissions, review schema plan and verified backup before any migration.
- Configure explicit production secret/hosts/public origin, CSRF, secure cookies,
  reviewed HTTPS/IP proxy boundaries and deliberately chosen HSTS rollout.
- Validate static collection/compression and actual Linux Gunicorn startup/signals,
  memory and concurrency. Run deployment checks/preflight; resolve ERROR findings
  and record evidence for every EXTERNAL finding.
- Integrate approved media backend, privacy, credentials and recovery; no local-data
  copy or automatic upload migration without separate authorization.

After approved provisioning, use disposable staging users only:

- Verify HTTPS redirects without loops, secure cookies, CSRF denials, host rejection,
  static assets, health behavior, cold start and restart/redeploy recovery.
- Verify mail submission AND receipt separately, signup/OTP/cooldown/recovery and
  Google new/repeat login/collision rejection. Live mail needs separate permission.
- Test two-client/spoofed-header throttles, admin restrictions and owner-only editing.
- Exercise upload/read/missing/denied/write/URL failure, replace/clear preservation,
  signed expiry if applicable, and durable objects after redeployment.
- Exercise barter/chat, timezone scheduling, no early completion, both confirmations,
  exactly-once settlement and matching wallets/ledger/notifications with synthetic data.
- Export and restore database plus media into NEW isolated targets; compare integrity,
  measure RPO/RTO, review sanitized logs and expiry/quota alerts, then obtain launch approval.

## 10. Audit execution and conclusion

Executed read-only Git inspection/live remote lookup, repository inspection, official
documentation research and Django system check; verified final documentation-only
scope with Git/whitespace checks. No packages installed, tests rerun, migration applied,
database records changed, secrets displayed, protected files edited or external
resources provisioned. No database/media restoration was attempted in this audit.

**READY FOR OWNER REVIEW. Deployment remains blocked** by email transport, controlled
release execution, approved independent database/TLS, persistent media/privacy/recovery,
verified proxy attribution and actual Linux/provider smoke tests. Free hosting can be
a conditional demonstration option; it is not currently an approved production setup.

## Milestone 37B: prepared configuration (not deployed)

`render.yaml` is a JSON-syntax YAML Blueprint, deliberately parseable with Python's
standard library for dependency-free structural regression tests. It describes only
one Free Python web service, disables automatic deploys, and defines no database,
disk, worker, cron, release hook or paid resource. This file is inert locally;
**importing/applying a Blueprint would create a service and is NOT authorized**.
Auto-deploy off does not prevent the initial deployment when a Blueprint is applied.
Review the region before any later provisioning: no region is selected here, and
Render would otherwise choose its default. No official Render API/CLI validation
or provisioning was performed. Reference: [Blueprint specification](https://render.com/docs/blueprint-spec).

Prepared dashboard/Blueprint settings:

- Service type: Python web service; Free plan; Python 3.12.16; repository root.
- Build: `python deploy.py build` (existing pinned tooling/application installation,
  production checks and compressed static collection; no migrations).
- Start: `python deploy.py render-start` (new offline Render guard, existing offline
  production preflight, then existing Gunicorn binding on provider-assigned PORT).
- Auto deploys disabled; no health path invented (TCP remains the provider default).
- Secret/origin/database/media/mail/OAuth inputs are `sync: false`, without values.
  Explicit production DEBUG and certificate verification are fixed safe defaults;
  both proxy-trust switches stay disabled pending a verified boundary.

The Render startup path requires explicit environment inputs before loading settings,
so a copied development .env cannot satisfy missing Render configuration. It rejects
literal non-global IPs, localhost/local-domain names and numeric shorthand database
hosts, and requires verify-full. It cannot prove a DNS name resolves to an approved
independent database; inspect the actual endpoint/certificate/role before deployment.
No connection, role creation or fallback database is attempted. All existing local
development and standalone build/start behavior is unchanged.

The guard refuses Free-blocked SMTP ports. Existing preflight errors prevent startup
for local media storage, missing HTTPS media origin, uncollected assets, locmem mail
and insecure security settings. It is not a cloud-provider integration: an HTTPS-mail
backend and corresponding preflight update remain a separately approved task. An
alternative encrypted SMTP transport on a permitted port also requires approval and
real provider verification; no endpoint is proposed or contacted here.
An HTTPS-mail integration must also review the Render guard's currently SMTP-oriented
required inputs and Blueprint environment inventory; do not supply dummy SMTP credentials.

Offline preflight success still prints EXTERNAL requirements. It cannot certify
storage durability/privacy, DNS/TLS, mail delivery or proxy trust. **Do not launch
publicly until every external requirement has evidence and owner approval**; no
unchecked "provider verified" environment flag is introduced. Two-worker capacity,
Gunicorn Linux lifecycle and actual Render header handling remain untested locally.

Environment variable names are inventoried in section 7. Blueprint fields with
`sync: false` prompt only on initial creation; later secrets must be configured
privately through the service environment settings. Backend-specific inputs and
trusted proxy ranges remain undecided. Never copy local .env, production DATABASE_URL,
existing users or uploads into the service. No schema/model changes or dependencies
were introduced.

For a future separately approved release: obtain verified independent database and
media backups, inspect migrate --plan using controlled release credentials, authorize
and execute migrations exactly once outside build/start, confirm migration state,
then activate the compatible code. Free shell/one-off/pre-deploy limitations still
require an approved external executor; none is created by this milestone. Monitor
Render database expiry (30 days), external quotas and independently retained exports.
No development migration or copy is authorized.

After approval, execute the section 9 smoke tests for static assets, HTTPS/CSRF,
two-client/forged-header throttles, mail and OAuth, profile lifecycle, barter/sessions
and exactly-once ledger settlement. Test media persistence after restart/redeploy.
For rollback, check schema compatibility before choosing the previous code; restore
data/media into new isolated targets and validate before any approved switch. Code
rollback does not reverse data or recover lost ephemeral uploads.

Local 37B verification: 10 new Render regressions, 126 existing focused tests and
817 complete PostgreSQL tests passed, with zero failures/skips. Django, migration
drift/pending, dependency and whitespace checks passed. Production deployment checks
retained the existing HSTS subdomain/preload warnings. All 26 development-table and
protected-file fingerprints matched before/after verification. QA used disposable
storage, a uniquely named test database and a separate virtual environment; active
Windows Python 3.11.9 was preserved. Python 3.12/Linux Gunicorn startup and official
Render schema/API validation were not exercised locally. The specification's JSON
structure and safety constraints were tested offline; no deployment occurred.

## Milestone 37C: external PostgreSQL configuration contract

Production settings, Render startup and offline preflight now share external-host
validation. Production settings also validate a single numeric port, mandatory
components, PostgreSQL backend, verified TLS and CA location. No new provider,
URL parser, dependency or migration is introduced. render.yaml already supplies
the necessary variable names and verified-TLS default; it needs no resource change.

Production requires explicit process-environment POSTGRES_DB, POSTGRES_USER,
POSTGRES_PASSWORD and POSTGRES_HOST before dotenv loading. This prevents missing
production inputs from inheriting the private development .env. Local DEBUG=true
behavior, dotenv support, local hosts/ports and existing SSL options remain unchanged.
Production rejects DATABASE_URL rather than silently ignoring it or mixing it with
component inputs. Supply a plain database name, not a URL or libpq connection string.
Never print inputs, assembled URLs, password hashes or credentials during diagnosis.

POSTGRES_HOST accepts a fully qualified ASCII DNS name, global IPv4/IPv6 literal,
or a comma-separated failover list with no empty entries. Localhost aliases,
single-label/local/internal names, sockets, URLs, host:port syntax, scoped/mapped
IPv6, legacy hexadecimal/octal IPv4 spellings and multicast/non-global/reserved IP
literals are rejected. Enter a bare IPv6 literal
without brackets and use POSTGRES_PORT separately. One port applies to the entire
host list. An internationalized provider hostname must use its reviewed ASCII/IDNA
form. DNS is not resolved by configuration checks; an apparently valid name could
still resolve incorrectly. Actual routing and certificate identity require verification.

POSTGRES_PORT defaults to the standard PostgreSQL port only when absent; an explicit
empty, malformed or out-of-range value fails in production. POSTGRES_SSLMODE must
remain verify-full; production also sets gssencmode to disable so GSS cannot replace
TLS. POSTGRES_SSLROOTCERT can name an absolute trusted bundle or system trust when
the deployed libpq supports it. If omitted, libpq's normal CA lookup applies;
missing/untrusted roots must fail connection, never trigger a weaker retry.

After separately approving a provider and independent database, obtain its exact
hostname, database/role, port and trusted CA instructions through a trusted channel.
Use least-privilege runtime credentials and separate migration/backup credentials.
From the intended Linux runtime, first run offline deployment checks/preflight,
then separately approve a read-only connection to validate certificate/hostname,
encrypted transport, selected database/role and schema version without logging
values. Test incorrect hostname/CA rejection, connection timeout and no fallback.
Verify pooler versus direct endpoint semantics, failover consistency, connection
limits, backup retention/expiry and an isolated restore. No external connection,
certificate download, role/schema creation or migration was performed here.

Existing Render internal PostgreSQL endpoints remain incompatible with verify-full;
choose a compatible verified endpoint rather than lowering TLS policy. Independent
database ownership and DNS identity cannot be proven offline. Mail, media and proxy
requirements from prior sections remain unresolved and unchanged.

References: [PostgreSQL certificate validation](https://www.postgresql.org/docs/current/libpq-ssl.html)
and [libpq connection parameters](https://www.postgresql.org/docs/current/libpq-connect.html).

Final local verification: 10 new configuration regressions, 96 existing focused
deployment/security tests and 827 full PostgreSQL tests passed, with zero failures
or skips. Django, migration drift/pending, dependency and whitespace checks passed;
the existing HSTS subdomain/preload warnings remain. All 26 development-table and
protected-file fingerprints matched before/after tests. No external provider was
contacted, no migration was applied to development, and no dependency changed.
Local tests used the preserved Windows/Python 3.11.9 installation via a disposable
environment; Python 3.12/Linux and live certificate/endpoint behavior remain unverified.

## Milestone 37D: optional Brevo HTTPS transactional delivery

The existing Django email interface now has an optional `core.brevo.EmailBackend`.
Explicitly select it through EMAIL_BACKEND and supply BREVO_API_KEY privately,
an authorized DEFAULT_FROM_EMAIL and bounded EMAIL_TIMEOUT. These are configuration
names, not credentials. `.env.example` contains commented placeholders; the default
remains non-network locmem. Existing explicit SMTP support is preserved. No account,
verification/reset/OTP, recipient, subject, notification trigger or HTML template was
changed. All existing call sites continue using Django EmailMultiAlternatives.

The backend submits to Brevo's fixed HTTPS transactional endpoint with certificate
and hostname verification; redirects are rejected so credentials cannot follow a
redirect. Plain text, HTML alternatives/HTML-only bodies, display names, To/CC/BCC
and one Reply-To are supported. No primary recipient means failure (unless there
are no recipients at all, matching Django's zero-send behavior). Attachments, custom
headers, multiple Reply-To addresses and non-HTML alternatives are explicitly rejected
rather than silently discarded; no current SkillSwap workflow uses them.
Reference: [Brevo transactional email API](https://developers.brevo.com/reference/send-transac-email).

Only a successful acceptance response is counted as submission; it is not proof of
inbox delivery. Auth/rate-limit/server/network/timeout errors produce fixed sanitized
errors or zero counts according to Django fail_silently. Provider bodies, payloads,
recipients, codes, reset links and keys are never logged. Requests have bounded
per-operation timeouts and bounded response reads. There is no automatic retry,
SMTP fallback or queue: timeout can mean the provider accepted a message but the
acknowledgement was lost. Blind retry could duplicate delivery; existing workflow
failure/rollback behavior is preserved and needs an approved operational policy.

Production settings and offline preflight validate the selected HTTPS backend,
key format, sender and timeout without network calls. Render requires an explicit
Brevo key for that selection, not dummy SMTP credentials. render.yaml declares the
key as a private input and keeps backend selection explicit; it still creates no
database and is not applied. Alternative SMTP deployment needs its own permitted
port and private SMTP inputs configured manually; Free blocks standard SMTP ports.

Before any owner-approved live test, create/authorize the Brevo account separately,
verify the sender and authenticate its domain following current provider guidance,
review SPF/DKIM/DMARC, API-key permissions, quotas, account restrictions and privacy/
provider retention of message content. Configure secrets privately, run offline
checks, then approve one synthetic message to an owner-controlled address. Confirm
submission, provider status and actual Inbox/Spam receipt separately; never publish
provider event data containing OTP/reset content. Test registration, verification,
password recovery and committed notification delivery with disposable accounts only
after explicit permission. No live send, account/key creation or Brevo API call was
performed for this milestone; automated transport tests mock every HTTP request.

External TLS/database verification, media persistence/privacy, proxy boundaries,
controlled migrations, worker capacity, monitoring and recovery remain launch gates.
The HTTPS adapter resolves a transport implementation gap, not deployment approval.

37D local verification: 14 new mocked backend/workflow tests and 220 existing
focused email/authentication/deployment tests passed. The full isolated PostgreSQL
suite passed 841 tests, zero failures/skips. Django, migration drift/pending,
dependency and whitespace checks passed; existing HSTS subdomain/preload warnings
remain. All 26 development-table and protected-file fingerprints were unchanged.
No provider request or live delivery occurred. Local QA used a disposable Windows/
Python 3.11.9 environment; Linux/Python 3.12 and actual sender/API acceptance, rate
limits, Inbox/Spam delivery and provider retention remain externally unverified.

## Milestone 37E: combined free-tier staging contract

Reviewed against main `24d6fa2`. This is preparation, not deployment approval.
No runtime correction was necessary: existing component-based PostgreSQL settings,
Render startup guards, Django storage abstraction and optional Brevo backend already
compose without another framework or dependency. New tests use synthetic settings
and forbid provider I/O; a placeholder storage class is not an installed backend.

| Candidate | Existing support | Still unverified |
| --- | --- | --- |
| Render Free | Free web service only; Python 3.12.16, Gunicorn on PORT, WhiteNoise build, DEBUG disabled, startup preflight, no automatic migrations | Actual Linux startup, memory/cold starts, HTTPS and proxy boundary |
| Neon Free | Explicit external PostgreSQL components and verify-full TLS; direct and pooler-shaped DNS names pass offline validation | Selected endpoint, certificate chain, role privileges, connection limits and pooling semantics |
| Cloudinary Free | Existing ImageField uses Django Storage without requiring .path; validation, UUID keys, fallback and non-destructive replacement remain | No SDK/backend installed; account capabilities, private delivery, durable retention and recovery are not implemented |
| Brevo HTTPS | Explicit opt-in, bounded HTTPS requests, no redirects or SMTP fallback | Sender/domain approval, quotas, provider acceptance and actual delivery |

### Database decision

Use the existing POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST,
POSTGRES_PORT, POSTGRES_SSLMODE and POSTGRES_SSLROOTCERT inputs. DATABASE_URL remains
rejected; do not paste a provider URL into these fields. Keep `sslmode=verify-full`;
choose the system trust store or an approved CA file and verify it from the eventual
Linux runtime. Neon documents support for certificate-verified connections in
[Connect securely](https://neon.com/docs/connect/connect-securely). This is compatible
configuration, not evidence of a successful handshake. Never substitute `require`
or disable verification to resolve an error.

Choose direct versus pooled application access explicitly. Review transaction,
session and connection behavior before enabling pooling; plan a separately controlled
direct connection for migrations and backup/restore verification. Do not copy local
development data. Confirm current Free quotas, suspension/retention rules, region,
recovery limits and independent backup policy before approving provisioning.

### Media decision and adapter requirements

Cloudinary remains a candidate, not a configured persistent store. First approve who
may view profile photos, including original and derived images, and whether access
must expire. Owner-only profile editing and unguessable filenames do not make image
URLs private. Cloudinary distinguishes public, private and authenticated delivery;
review the selected account's support and pricing for the exact policy before choosing
Free. See [media access control](https://cloudinary.com/documentation/control_access_to_media)
and the [upload API](https://cloudinary.com/documentation/image_upload_api_reference).
Do not rely on default public upload delivery or treat a signed URL alone as proof
of viewer authorization or expiration.

A separately approved adapter must implement Django Storage save/open/exists/url,
without local .path assumptions. Keep the existing ImageField and validated form;
do not adopt CloudinaryField or bypass validation with unsigned browser uploads.
Review mapping of relative UUID image keys to provider public IDs, versions, formats
and delivery types. Preserve existing image references and legitimate links; never
rewrite old names, overwrite assets, migrate uploads or delete replaced/cleared files
automatically. Normalize expected provider errors to the existing MediaStorageError
boundary and retain safe fallback without leaking SDK responses or credentials.

DJANGO_MEDIA_STORAGE_BACKEND and DJANGO_MEDIA_URL already select the storage class
and separate HTTPS media origin. Provider credentials need a future reviewed adapter:
proposed names CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET
are **not currently consumed**. No credential URL, SDK or adapter is added here.
Approve URL expiry, transformations, cache/revocation behavior, retention, deletion,
data region and independent media backup/restore requirements before implementation.
Do not claim database backups also recover hosted image bytes.

### Release gates and verification

Render documents an ephemeral filesystem, idle spin-down and blocked standard SMTP
ports in [Free service limitations](https://render.com/docs/free). Use external
persistent media and Brevo HTTPS, not local upload storage or Gmail SMTP. Free is a
staging/demo candidate rather than a production availability guarantee. Existing
build/start commands remain unchanged and do not run migrations. An approved release
executor for migrations and bounded throttle cleanup remains required separately.

Owner decisions still required: provider accounts/plans and regions; domain and OAuth
redirect; private credentials; verified database TLS and backup recovery; reviewed
media adapter/privacy policy; Brevo sender and controlled delivery test; actual proxy
header sanitization/trusted ranges; resource limits, monitoring and migration execution.
Run offline preflight before release, then verify each EXTERNAL finding against the
selected providers with separately authorized disposable staging data. Preflight
success never approves deployment or proves privacy, persistence or provider access.

The combined regression tests cover direct/pooler-shaped external settings, preserved
TLS and HTTPS email selection, explicit EXTERNAL findings for an uninstalled candidate
adapter, and rejection of ephemeral FileSystemStorage before worker execution.
Existing media tests cover the actual storage interface and failure behavior using
isolated fixtures. The three new combined checks make no database or provider
connection; no test contacts a cloud API or sends a live message.

37E verification: 3 new combined checks and 103 existing deployment/media/email tests
passed. The complete isolated PostgreSQL suite passed 846 tests, zero failures/skips.
Django system, migration drift/pending, dependency and whitespace checks passed.
Representative deployment checks retain only the existing HSTS subdomain/preload
warnings. All 26 development-table fingerprints and protected .env, .venv, media,
staticfiles and backup fingerprints matched before/after QA; the uniquely named
test database was removed by the runner. Local QA used the existing Windows/Python
3.11.9 environment, not Linux/Python 3.12. No dependency or runtime settings changed.
Actual Linux startup, external TLS, storage privacy/persistence, mail delivery and
provider-specific proxy behavior remain unverified.

## Milestone 37F: staging launch checklist (not executed)

**Launch status: BLOCKED.** This checklist does not provision services or authorize
deployment. Existing tests enforce production intent, explicit secrets, external
PostgreSQL targets, verify-full TLS, blocked standard SMTP ports, static readiness
and migration-free build/start. The new CLI and startup tests exercise these checks
together with real offline preflight diagnostics; workers and transports are mocked.

1. **Approve resources and release access.** Owner must approve a demo-only Render
   Free service, separate Neon database, media privacy/retention policy, Brevo sender,
   region, quotas, domain, recovery owner and an independently controlled release
   executor. Free shell/one-off/pre-deploy limitations mean migration/admin execution
   access is still BLOCKED; no executor is implemented. Never expose the local server
   or reuse development credentials/data. Keep auto-deploy off until gates are met.
2. **Render configuration.** Review the existing render.yaml: one Free Python web
   service, Python 3.12.16, build `python deploy.py build`, start
   `python deploy.py render-start`. Gunicorn binds `0.0.0.0` on provider `PORT`;
   WhiteNoise serves collected static files only. Build/start never provision or
   migrate a database. Verify actual Linux startup, worker memory, HTTPS redirects,
   secure cookies, static responses and cold-start behavior before opening access.
3. **Neon configuration: external verification BLOCKED.** Independently approve
   provisioning, then configure component inputs below. Retain verify-full and an
   approved CA trust source. Verify certificate/hostname from the actual runtime,
   least-privilege access, connection limits, direct versus pooled behavior, quotas
   and independent restore-tested backups. Do not use DATABASE_URL or local targets.
4. **Cloudinary integration: NOT IMPLEMENTED.** No provider SDK or Django Storage
   adapter is installed. Approve original/derived image visibility, URL expiry,
   plan capabilities, retention and recovery first. A future reviewed adapter must
   preserve the current ImageField/form validation, UUID keys, safe URL fallback,
   owner permissions and non-destructive replacement/clear behavior. A dotted backend
   placeholder, unknown backend or in-memory storage is not proof of durability.
   Offline preflight explicitly blocks FileSystemStorage but does not import/test
   arbitrary adapters; its EXTERNAL media finding is a mandatory manual launch gate,
   not a durability approval. Reject unsupported/local-only storage during that review.
5. **Brevo configuration: live delivery BLOCKED.** Explicitly select
   `core.brevo.EmailBackend`, configure a private key and authorized sender, verify
   domain authentication and quotas, and separately approve one synthetic delivery
   test. Standard SMTP ports are blocked at Render startup; locmem/unsupported email
   backends fail preflight. Do not treat an alternative SMTP port as a verified free
   email solution. Existing Brevo transport is HTTPS-only; no fallback is introduced.

### Environment inventory (names from code, never secret values)

| Group | Inputs |
| --- | --- |
| Runtime | PYTHON_VERSION, PORT, DJANGO_DEBUG |
| Required application identity | DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, DJANGO_PUBLIC_URL, DJANGO_CSRF_TRUSTED_ORIGINS |
| Database components | POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST, POSTGRES_PORT, POSTGRES_SSLMODE, POSTGRES_SSLROOTCERT |
| Media | DJANGO_MEDIA_STORAGE_BACKEND, DJANGO_MEDIA_URL; DJANGO_MEDIA_ROOT is a local path option, not durable storage |
| HTTPS email | EMAIL_BACKEND, BREVO_API_KEY, DEFAULT_FROM_EMAIL, EMAIL_TIMEOUT |
| OAuth | GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET |
| Reviewed proxy/HSTS options | DJANGO_TRUST_PROXY_SSL_HEADER, DJANGO_TRUST_PROXY_CLIENT_IP, DJANGO_TRUSTED_PROXY_CIDRS, DJANGO_HSTS_SECONDS, DJANGO_HSTS_INCLUDE_SUBDOMAINS, DJANGO_HSTS_PRELOAD |

No Cloudinary credential names are consumed yet. Do not paste guessed provider
settings into Render and call the integration complete. Keep secrets in approved
private configuration. Proxy trust remains off by default; approve it only after
evidence of scheme-header sanitization, exclusive proxy boundaries and client-IP
chain behavior. Review HSTS subdomain/preload warnings without blindly enabling them.

### Controlled release and initial administrator (future approval required)

These commands are a procedure, **not executed in this milestone**. Use a separately
approved release environment targeting ONLY the identified staging database. Confirm
its identity privately without printing a connection string. Freeze concurrent release
operations; take a fresh custom-format dump with checksum/archive listing and restore
it into a new disposable database. Verify schema, counts, constraints and wallet/ledger
integrity. Review `python manage.py migrate --plan`, obtain approval for its exact
operations, then run `python manage.py migrate --noinput` once, outside build/workers.
Follow with `python manage.py migrate --check`, `python manage.py check --deploy`
and `python manage.py production_preflight`. Resolve ERROR findings and record evidence
for every EXTERNAL finding; exit zero is not launch approval.

After schema verification, separately authorize `python manage.py createsuperuser`
interactively in that same approved staging environment. Enter a new staging identity
and password privately; never put the password in command arguments, logs or source.
Check the administrator inventory first to avoid duplicate creation. Existing user
signals create the profile and legitimate welcome wallet/ledger entry; do not copy
the local superuser, edit balances or mark email verified manually. Use existing
verification behavior where applicable. Verify /admin/login/ access and throttling
with disposable accounts, then sign out; do not weaken social-account admin controls.

### Authorized live smoke tests and recovery

- Check public HTTPS pages, static CSS/JS, mobile layout, secure cookies, CSRF and
  sanitized errors. Verify actual proxy/client-IP attribution and forged-header
  rejection on both member and admin login.
- With approved disposable staging accounts, check manual signup/OTP, password
  recovery, new and repeat Google login using the exact HTTPS callback, and collision
  protection. Confirm authorized email submission and actual receipt separately.
- After an adapter is approved, upload/replace/clear a synthetic photo; verify owner
  permissions, fallback/outage handling, approved private/public delivery and durable
  retrieval after restart/redeploy. Preserve historical objects.
- Exercise skill/barter/chat/session permissions and notification delivery; verify
  early-completion prevention, both confirmations and exactly-once credit settlement
  using genuinely eligible disposable sessions. Never alter clocks or real sessions.
- Before opening access, assign backup frequency, encrypted off-provider retention,
  expiry/quota alerts and RPO/RTO. Back up media bytes plus reference manifests as
  well as PostgreSQL. Restore into NEW destinations and validate before an approved
  connection switch. Never restore over local/live data or assume code rollback
  reverses schema/data changes. No recovery service is implemented by this checklist.

37F verification: 3 new launch-gate tests and 106 existing focused tests passed;
the full isolated PostgreSQL suite passed 849 tests with zero failures/skips.
Django, migration drift/pending, dependency and whitespace checks passed. Existing
HSTS subdomain/preload warnings remain. All 26 development-table and protected-file
fingerprints matched before/after; the uniquely named test database was removed.
QA used the existing Windows/Python 3.11.9 environment; actual Linux startup and
external services were not exercised. No runtime settings, dependencies or schema
changed, and no deployment, live email or cloud provisioning occurred.
