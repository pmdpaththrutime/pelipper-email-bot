# Pelipper Email Bot

A friendly bot that makes sure the PTT cast get important email alerts.

It checks a Gmail inbox every 5 minutes for Spotify's copyright-check emails (3-day warning, 24-hour reminder, removal notice) and posts each new one to a Discord channel as readable Markdown, with the action links kept. It replaces a multi-step Zapier zap.

## How it works

Each run is one short pass, started by a Disco cron job, then the process exits:

1. For every route in [routes.toml](routes.toml), search Gmail for matching mail received since the route's **baseline** (the moment the bot first ran, so old mail is never forwarded).
2. Skip messages already recorded in the SQLite state file (kept on a Disco volume).
3. Clean the HTML into Markdown ([bot/parse.py](bot/parse.py)): drop headers, footers, hidden text and images; keep links.
4. Post to the route's Discord webhook, **then** record the message as forwarded. A crash in between causes a duplicate alert, never a missed one.

If Gmail can't be read (e.g. the refresh token was revoked), the bot posts a warning to Discord, at most once every 6 hours, so silence never means "all quiet" by accident.

## Configuration

**Routes** ([routes.toml](routes.toml)) map a Gmail search to a Discord webhook. Add a show, channel or inbox by adding a `[[routes]]` block, with no code change.

**Secrets** are environment variables only (never in `disco.json`; it's committed). See [.env.example](.env.example).

| Variable | Purpose |
| --- | --- |
| `DISCORD_WEBHOOK_<ROUTE>` | Webhook URL (name set by `webhook_env` in the route) |
| `GMAIL_<ACCOUNT>_CLIENT_ID` / `_CLIENT_SECRET` / `_REFRESH_TOKEN` | Gmail OAuth for the route's `account` |
| `BOT_DATA_DIR` | Where state is kept. `/data` in the Docker image, `./data` locally |

## One-time setup

### Discord webhook

Channel settings → Integrations → Webhooks → New Webhook → Copy Webhook URL.

### Gmail access

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable the **Gmail API**.
2. Configure the OAuth consent screen (User type: External) and **publish it to production**. While an External app is in *Testing*, Google expires its refresh tokens after 7 days, which would silently break the bot. An unverified app in production is fine for a single inbox you own; you'll just click through a warning once.
3. Create an **OAuth client ID** of type *Desktop app*.
4. On your own computer, authorize read-only access and get a refresh token. Sign in as the inbox's Google account.

   ```bash
   uv run --group auth python scripts/get_refresh_token.py <client_id> <client_secret>
   ```

### Deploy on Disco

1. Create a project from this repo's GitHub repository (via the org's GitHub App) in the Disco dashboard.
2. Set the variables above with `disco env:set KEY=VALUE`.
3. Deploy. [disco.json](disco.json) defines a cron service (`*/5 * * * *`) with a volume at `/data`.

## Running locally

```bash
uv sync
uv run pytest
```

Copy `.env.example` to `.env` and fill it in. Then see what *would* be posted for mail received since a date, without posting or recording anything:

```bash
uv run --env-file .env python -m bot.main --dry-run --since 2026-10-20
```

Test a route end to end (like Zapier's "send a sample"):

```bash
# a local file -> Discord
uv run --env-file .env python -m bot.main --replay-eml tests/fixtures/spotify_removed.eml

# a real Gmail message -> Discord
uv run --env-file .env python -m bot.main --replay-id <gmail-message-id>
```

Add `--dry-run` to either to print instead of post, and `--route <name>` to pick a route.

### Adding test emails

Real emails contain tracking links and account identifiers. Redact before committing:

```bash
uv run python scripts/redact_eml.py "path/to/real.eml" tests/fixtures/new_case.eml --address you@gmail.com
```

## Unverified Disco details

The Disco docs don't say whether a cron-only project (no `web` service) is allowed, whether cron services can mount volumes, or what happens if a run overlaps the next. The bot guards against overlap itself (a lock file on the volume), but check the first deploy's logs. If cron can't mount the volume, the alternative is to track forwarded mail with a Gmail label instead of SQLite.
