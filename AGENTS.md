# SkillSwap coding rules
- Use Python 3.12, Django 5.2 LTS, PostgreSQL and the Django ORM. Never substitute SQLite.
- Keep dependencies minimal. Use reusable Django templates, Bootstrap 5 and shared static assets.
- Implement only the authorized milestone; avoid speculative apps and models.
- Never commit secrets, .env files or credentials. Require environment configuration.
- Check permissions server-side when user features are introduced.
- Add focused tests for changed behavior; run checks and PostgreSQL-backed tests honestly.
- Preserve existing history. Do not commit, push, merge, deploy or change visibility without authorization.
