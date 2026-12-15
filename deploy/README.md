# VPS pilot deployment (work in progress)

This is an unverified deployment candidate, not a production release. Do not use real student data until TLS, storage, backups, security and real GigaChat integration are validated. Compose rendering was checked locally; image builds and PostgreSQL runtime still require a Docker host.

## Services

PostgreSQL is private to the Compose network. The API and an opt-in bot use separate images: the bot requires its own FastAPI dependency because the five-agent text pipeline imports the material catalog. Caddy listens on 80 and 443 for HTTPS. Redis/OCR/push are not yet implemented by this configuration. Images are built on the deployment host, which requires temporary disk space and RAM; 2 GB is a constraint.

## Configuration

Copy `compose.env.example`, `api.env.example`, `bot.env.example` to names without `.example`, protect them with `chmod 600`, and fill them locally. `POSTGRES_PASSWORD` must match the password in both database URLs. Generate random alphanumeric values so no URL escaping is needed. Set a stable, unique `USITY_AUTH_SECRET`; changing it invalidates active authentication and invitations. No secrets belong in Git, terminal output, issues or chat. The PostgreSQL volume retains its original password on subsequent startups; changing the env file does not rotate database credentials.

For email, the current implementation uses implicit TLS SMTP, usually port 465; SMTP STARTTLS on port 587 is not implemented. Postbox requires domain verification and SMTP credentials. For files, configure private Yandex S3 and separate access credentials; without S3 the PostgreSQL deployment returns 503 for file uploads. Never expose Postgres on a public port. Caddy obtains certificates only when DNS and inbound ports 80/443 work.

The bot is disabled by default (`--profile bot` activates it) to prevent two pollers consuming updates with the same token. Stop the existing local bot before starting the VPS bot. GigaChat TLS must remain verified; if the provider requires its CA, configure a mounted certificate file after validating its origin. The default container configuration does not provision it.

## Validation before real use

1. Set the environment files, then run `docker compose --env-file deploy/compose.env -f deploy/compose.yaml config --quiet` from the repository root. Do not print rendered config because it contains passwords.
2. Build API and bot images on a non-production Docker host and check dependencies, migrations, startup and synthetic end-to-end flow against disposable PostgreSQL.
3. Test Caddy certificates, configure private S3 and SMTP, and test encrypted off-host backups plus restore. No backup job is created by this candidate.
4. Verify bot token handover, GigaChat requests, isolation, physical phone access, runtime memory and monitoring before inviting students.

Do not start or migrate the existing local test database with these instructions. Deploying does not merge PR #40 into main; this branch is based on that integration commit.

## VPS GigaChat CA — 11 декабря 2026

На текущем VPS корневой сертификат размещён в `/etc/usity/gigachat-root.pem`, а параметры монтирования — в `/etc/usity/compose-gigachat.yaml`. Для любых Compose-команд, пересоздающих бот, обязательно добавляйте `-f /etc/usity/compose-gigachat.yaml` после `-f deploy/compose.yaml`: без этого бот потеряет доверенный сертификат GigaChat. Доверие добавляется только к SSL-контексту GigaChat, проверка TLS включена.
