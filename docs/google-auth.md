# Google sign-in (Milestone 26)

## Configuration and approval boundary

Uses `django-allauth[socialaccount]==65.20.1` with SkillSwap's existing Django
User, password backend, verification middleware and onboarding signals. Only
Google code-flow routes are exposed; allauth's alternate signup, email-management,
One Tap and account-linking routes are not installed.

Private `.env` additions (never commit actual values):

```dotenv
GOOGLE_OAUTH_CLIENT_ID=<web-application-client-id>
GOOGLE_OAUTH_CLIENT_SECRET=<web-application-client-secret>
```

Blank/missing/placeholder values disable the action on login and registration.
Manual authentication continues working. These OAuth credentials are separate
from the Gmail SMTP App Password. No credential values are passed to templates.
Do not create a database SocialApp: the application is configured from settings.

## Google Cloud setup, after review

1. Select/create the intended project in Google Cloud Console. Open **Google Auth
   Platform → Branding**; configure the app name and the owner's contact details.
2. In **Audience**, choose the appropriate audience. For an External testing app,
   add only the intended testers. Use real approved contact/site information;
   do not invent a production domain or privacy-policy URL.
3. In **Data Access**, request only `openid`, `email` and `profile`.
4. In **Clients → Create client**, choose **Web application**. Local origin:
   `http://localhost:8001`. No browser Google SDK is used, so a JavaScript origin
   is not needed by this server flow; if configured, use that same origin.
5. Add the exact authorized redirect URI:
   **`http://localhost:8001/auth/google/callback/`**.
   It is derived from the implemented `google_callback` URL, including the final
   slash. This is not the default allauth example callback. A different hostname,
   scheme or port requires its own exact redirect URI.
6. Privately save the client ID/secret in `.env`; restart Django. Visit
   **`http://localhost:8001/login/`** or **`http://localhost:8001/register/`**.
   Use `localhost` consistently for the entire flow, rather than starting on
   `127.0.0.1`. Existing allowed hosts include both; callback origin follows the
   validated request host. Production requires a trusted HTTPS origin.

Official references:
[Google web-server OAuth](https://developers.google.com/identity/protocols/oauth2/web-server),
[Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect),
[Google client setup](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid),
[allauth Google provider](https://docs.allauth.org/en/latest/socialaccount/providers/google.html).

## Migrations: separate explicit approval required

No SkillSwap model/schema migration is added. Allauth supplies **15 migrations**:
`account.0001_initial` through `account.0009_emailaddress_unique_primary_email`,
and `socialaccount.0001_initial` through `socialaccount.0006_alter_socialaccount_extra_data`.
They add EmailAddress/EmailConfirmation and SocialAccount/SocialApp/SocialToken
tables, indexes and constraints, linked to the existing User. They do not create
another user table or backfill SkillSwap verification/wallet records. No Sites
app is installed. SocialToken tables are required by the library but token storage
is explicitly disabled. SocialApp is empty; secrets remain environment-only.

These migrations are applied only to disposable test databases during this task.
Google sign-in is not ready for development use until the owner approves a backup
and migration operation. Review the plan first:

```powershell
Set-Location D:\skillswap
.\.venv\Scripts\python.exe manage.py migrate --plan
```

Do **not** apply migrations until separately authorized. Migration drift checks
should show no changes; pending allauth migrations on development are expected.

## Account and security policy

- Initiation `/auth/google/` is CSRF-protected POST only. Callback
  `/auth/google/callback/` is GET with library-managed, provider-bound, ten-minute,
  consumed session state, PKCE S256 and a matching nonce.
- Only signed RS256 ID tokens are accepted, with Google issuer, this client
  audience, expiry, required subject/issued-at claims and strict boolean verified
  email. No userinfo-only fallback. No client-supplied scope/process override.
- Scope is exactly openid/email/profile, access type online. No bearer/ID/refresh
  tokens are stored. SocialAccount extra data retains only the stable subject.
- Stable `(provider, subject)` identifies repeat logins. A changed Google email
  does not silently rewrite the local bound email, username or verification record.
- Any existing local account with a case-insensitive matching email, including
  inactive, pending and legacy accounts, causes the same generic refusal. There is
  no automatic email authentication/linking and no duplicate user created. Owners
  should use the existing username/password or recovery flow. Linking is deferred.
- Authenticated users cannot connect or switch identities through these endpoints.
  Inactive users and users failing existing verification checks are refused.
- A new Google user has an unusable password, one profile, one wallet and exactly
  five welcome credits via existing signals. The existing PostgreSQL signup lock
  serializes callbacks with manual registration. Verification records are bound
  to the Google-verified address with `legacy_access=False`, never applied to
  unrelated legacy accounts. No OTP is necessary for this proven identity.
- The existing welcome email is sent once on successful signup. Transport failure
  rolls back the user/social/profile/wallet/verification rows and shows a generic
  error. As with M25 synchronous SMTP, an external mail acceptance cannot be
  atomically rolled back with a later database failure.
- Password reset intentionally excludes unusable-password accounts. Google users
  continue with Google; adding passwords/linking is not introduced here.
- Failures, cancellation and invalid/replayed state show a generic login-page
  message. Exception text/tokens are not rendered or logged by this integration.
  Keep DEBUG off and redact OAuth query strings in production access/proxy logs.
  Google's single-use code exchange is also essential for concurrent replay
  protection; independent successful callbacks share the existing signup lock.

## Manual checks after migration/configuration approval

1. Check both login/register pages in both themes at 390/768/1280/1440px. Tab to
   Continue with Google; submit with Enter. Missing credentials should show a
   disabled action and explanatory text, with working manual forms.
2. Using an approved tester with no existing SkillSwap email, authorize the three
   basic scopes. Expect `/dashboard/`, one profile, balance five and one welcome.
   Log out using existing POST logout and repeat: same user/balance, no new welcome.
3. Try an existing local-account email: expect generic refusal and manual login /
   recovery options, no linking or duplicate account.
4. Cancel at Google; retry; try a previously used callback URL and an invalid state.
   Expect safe failure. Never paste tokens, authorization codes or secrets in chat.
5. Recheck manual OTP signup, resend cooldown, password reset and existing login.

Automated tests generate fixture RSA keys/tokens, mock Google HTTP/key retrieval,
and force locmem email. The full suite must run against a separate PostgreSQL
test database; never point tests at development or send live provider/email traffic.
