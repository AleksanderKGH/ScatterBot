# ScatterBot

![CI](https://github.com/AleksanderKGH/ScatterBot/actions/workflows/ci.yml/badge.svg)
![Dependency Review](https://github.com/AleksanderKGH/ScatterBot/actions/workflows/dependency-review.yml/badge.svg)

A Discord bot for collecting, managing, and visualizing village map data with scatter plots and town-layout tools.

## Status

- CI workflow: [ci.yml](https://github.com/AleksanderKGH/ScatterBot/actions/workflows/ci.yml)
- Dependency review workflow: [dependency-review.yml](https://github.com/AleksanderKGH/ScatterBot/actions/workflows/dependency-review.yml)
- Pull requests list: [Open PRs](https://github.com/AleksanderKGH/ScatterBot/pulls)

## Features

- Slash commands for point submission, plotting, and village summaries.
- Daily reset cycle with optional reset announcements and GOAT stat callouts.
- PostgreSQL-backed points, XP/stats, pearl debt, reset state, and anonymous historical snapshots.
- File-based town layouts and local JSON backup copies.
- Optional Supabase Postgres mirror for read-only backup dashboards.
- Town rendering and chunk-based town editing workflows.
- Role/channel guards for sensitive/admin operations.
- Autocomplete for villages, colors, and town names.

## Requirements

- Python 3.10+
- A Discord application and bot token

## Getting Started

### 1. Clone the repository

```bash
git clone https://github.com/AleksanderKGH/ScatterBot.git
cd ScatterBot
```

### 2. Create your environment file

Create a `.env` file in the project root:

```env
ENV=DEV
DISCORD_TOKEN=your_token_here
LOG_CHANNEL_ID=123456789012345678
POINT_CHANNEL_ID=123456789012345678
PLOT_CHANNEL_ID=123456789012345678
GUILD_ID=123456789012345678
RESIDENT_ROLE_ID=123456789012345678
PEARL_ROLE_ID=123456789012345678
VILLAGES=Dogville,An Bread Capital,Wheat Street,Kitsune Ville,Yeastopia,Rosemary Road,Samurai Village,Little Lamb Loaves,Croissant Creek,Honey Wheat Hollow
STORAGE_BACKEND=postgres
DATABASE_URL=postgresql://scatterbot:your-password@127.0.0.1:55435/scatterbot
DATABASE_STARTUP_DELAY_SECONDS=0
SUPABASE_DB_POOLER_URL=postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
```

Notes:
- `VILLAGES` is optional. If omitted, built-in defaults are used.
- `DATABASE_URL` is required for bot state and migrations. For DigitalOcean, use the PostgreSQL connection string from its control panel, including its TLS query options.
- `STORAGE_BACKEND` accepts `postgres` or `json` and defaults to `postgres`. Set it to `json` for a local file-backed run that does not connect to a database; set it to `postgres` on PebbleHost.
- `DATABASE_STARTUP_DELAY_SECONDS` is optional and defaults to `0`; set it to `5` in PebbleHost's environment variables if its support requires a startup wait before database connections.
- For local Compose, the `DATABASE_URL` port must match `POSTGRES_PORT` in `db.env` (default `5432`). `POSTGRES_PASSWORD` and `POSTGRES_PORT` belong in `db.env`, not the bot's `.env`.
- `SUPABASE_DB_POOLER_URL` is optional for the read-only dashboard mirror; `SUPABASE_DB_URL` is an alternative.
- Never commit `.env` or `db.env`.

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Run the bot

```bash
python main.py
```

## Local PostgreSQL Foundation

Use this Compose database for local development. The bot now reads and writes durable state through PostgreSQL; town layouts remain file-based.

1. Run `Copy-Item db.env.example db.env` and replace the example password. If host port 5432 is unavailable, set `POSTGRES_PORT=55435` (or another free port) in `db.env`.
2. Start PostgreSQL with `docker compose --env-file db.env up -d db`.
3. Add a matching `DATABASE_URL` to the bot's `.env`, for example `postgresql://scatterbot:YOUR_PASSWORD@127.0.0.1:55435/scatterbot` when using port 55435. Using the IPv4 loopback address avoids slow IPv6 fallback on some Windows Docker setups.
4. Apply the schema with `python db.py` after installing the project's requirements.

Use the explicit `--env-file db.env` option for Compose commands. It keeps Compose from parsing the bot's `.env`, which may contain settings intended only for the Python process.

To run locally without PostgreSQL, set `STORAGE_BACKEND=json` in `.env` and restart the bot. Points, XP, pearl debt, and reset metadata then use their JSON files, and startup skips the outbound-IP check, delay, migrations, and database connection. Set `STORAGE_BACKEND=postgres` to use the local Compose database instead.

### Backfill JSON State

The backfill command validates and summarizes the local JSON files by default. It does not write to PostgreSQL unless `--apply` is passed. Town layouts remain JSON files and are excluded from PostgreSQL.

```bash
python scripts/migrate_json_to_postgres.py
python scripts/migrate_json_to_postgres.py --apply
```

Set `DATABASE_URL` in the bot's `.env` before applying. The apply command runs pending schema migrations and imports current points, XP/stats, pearl debt, reset state, and dated backups in one transaction. It excludes town layouts. It refuses to write if the target already contains bot state. Re-running against the exact same source reports that the import is already complete; changed source files require review rather than an automatic overwrite. The original JSON files are never modified.

## PebbleHost and DigitalOcean Production

Run the one-time backfill from a trusted computer that has the production JSON files. It does not need to run on PebbleHost. Pause the bot, download `points.json`, `xp.json`, `pearldebt.json`, `reset_state.json`, and `backups/` from the PebbleHost server, then place them together in a protected directory. Do not include town layouts; they remain on PebbleHost as files.

In the DigitalOcean database control panel, copy the PostgreSQL connection string with TLS enabled. Add the migration computer's public IP as a temporary trusted source. Store the connection string in the local, ignored `.env` as `DATABASE_URL`; never commit it or share it in chat. Then run from the repository using the production data directory:

```powershell
python scripts\migrate_json_to_postgres.py --root "C:\path\to\production-data"
python scripts\migrate_json_to_postgres.py --root "C:\path\to\production-data" --apply
```

Review the report before `--apply`. The importer runs schema migrations and imports the current state and anonymous historical snapshots. Keep the bot paused until it completes and the counts have been checked.

For runtime, set `STORAGE_BACKEND=postgres` and `DATABASE_URL` in PebbleHost's server environment/startup variables to the DigitalOcean connection string, and set `DATABASE_STARTUP_DELAY_SECONDS=5`, then deploy this version of the bot. Startup applies pending migrations and refuses to continue unless the initial backfill marker exists. Add PebbleHost's stable outbound IPv4 address to the DigitalOcean database's trusted sources, and confirm PebbleHost permits outbound TCP to the database port. If PebbleHost cannot provide a stable egress IP, contact its support before opening database access broadly. DigitalOcean's default `sslmode=require` encrypts traffic; use `verify-full` with the appropriate CA configuration when available.

DigitalOcean guidance: [connection details and TLS](https://docs.digitalocean.com/products/databases/postgresql/how-to/connect/) and [trusted sources/firewalls](https://docs.digitalocean.com/products/databases/postgresql/how-to/secure/).

## Supabase Backup Setup (Read-Only Dashboard)

Use this if your website only reads backups from Postgres and never modifies bot state.

### 1. Apply backup schema migration

```bash
python -c "import os; from pathlib import Path; from dotenv import load_dotenv; import psycopg; load_dotenv(); dsn=os.getenv('SUPABASE_DB_POOLER_URL') or os.getenv('SUPABASE_DB_URL') or os.getenv('DATABASE_URL'); sql=Path('supabase/migrations/20260719_backup_snapshots.sql').read_text(encoding='utf-8');
with psycopg.connect(dsn) as conn:
	with conn.cursor() as cur:
		cur.execute(sql)
	conn.commit(); print('Migration applied.')"
```

### 2. (Recommended) Clean village keys in historical backups

This keeps only canonical villages and removes junk keys from malformed historical data.

```bash
python scripts/clean_backup_villages.py --backups-dir backups --dry-run
python scripts/clean_backup_villages.py --backups-dir backups
```

### 3. Import backups into Supabase

```bash
python scripts/import_backups_to_supabase.py --backups-dir backups --source discord-bot
```

### 4. Validate imported backups

```bash
python -c "import os; from pathlib import Path; from dotenv import load_dotenv; import psycopg; load_dotenv(); dsn=os.getenv('SUPABASE_DB_POOLER_URL') or os.getenv('SUPABASE_DB_URL') or os.getenv('DATABASE_URL'); sql=Path('supabase/queries/validate_backups.sql').read_text(encoding='utf-8');
with psycopg.connect(dsn) as conn:
	with conn.cursor() as cur:
		cur.execute(sql)
		while True:
			rows = cur.fetchall() if cur.description else []
			if cur.description:
				cols = [d.name for d in cur.description]
				print('--- result set ---')
				print(', '.join(cols))
				for r in rows:
					print(r)
			if not cur.nextset():
				break"
```

### 5. Ongoing backup behavior

- PostgreSQL is the source-of-truth for daily snapshots; `backups/YYYY-MM-DD.json` files are retained as local secondary copies.
- Database snapshots contain only `x`, `y`, and `color` for each point; contributor IDs are not written to historical database backups.
- If `SUPABASE_DB_POOLER_URL` or `SUPABASE_DB_URL` is set, `backup_points()` mirrors each anonymous daily snapshot to Supabase for dashboard reads.
- Non-canonical village keys are rejected during backup creation.

## Bot Commands

| Command | Description |
| --- | --- |
| `/point` | Add a point to a village map. |
| `/undo` | Remove your most recent point from a village. |
| `/plot` | Plot village points (with fake decoy point). |
| `/plotdetailed` | Plot village points without fake decoy point. |
| `/villages` | Show point totals by village. |
| `/townplot` | Render a town layout from `towns/<village>.json`. |
| `/townedit` | Open chunk-based town editing tools. |
| `/xp` | Show XP for yourself or another user. |
| `/leaderboard` | Show XP leaderboard. |
| `/incognito` | Opt in/out of appearing in the XP leaderboard. |
| `/residentjson` | Export users with configured roles as JSON. |
| `/residentcsv` | Export users with configured roles as CSV. |
| `/sync` | Sync slash commands to guild (admin only). |
| `/clearmaps` | Clear all village point data (admin only). |
| `/noob` | Show command help embed. |

## GitHub Actions

This repository now includes two workflows:

- `CI` ([.github/workflows/ci.yml](.github/workflows/ci.yml))
	- Runs on pushes to `main`/`master`, pull requests, and manual dispatch.
	- Tests Python 3.10, 3.11, and 3.12.
	- Installs dependencies.
	- Runs `ruff check .` with the starter config in `pyproject.toml`.
	- Validates syntax/importability with `python -m compileall .`.

- `Dependency Review` ([.github/workflows/dependency-review.yml](.github/workflows/dependency-review.yml))
	- Runs on pull requests.
	- Flags risky dependency changes using GitHub's dependency review action.

## Recommended Branch Protection

For your default branch (`main`), enable these GitHub settings:

1. Require a pull request before merging.
2. Require approvals (at least 1).
3. Require status checks to pass before merging:
	- `Python 3.10`
	- `Python 3.11`
	- `Python 3.12`
	- `dependency-review`
4. Require branches to be up to date before merging.
5. Dismiss stale approvals when new commits are pushed.
6. Restrict force pushes and deletions.

## Project Structure

```text
ScatterBot/
|-- main.py
|-- commands.py
|-- config.py
|-- data.py
|-- utils.py
|-- views.py
|-- xp.py
|-- command_modules/
|-- .github/workflows/
|-- requirements.txt
`-- readme.md
```

## Contributing

Issues and pull requests are welcome.

- Coding standards: [CODING_STANDARDS.md](CODING_STANDARDS.md)
- Pull request template: [.github/pull_request_template.md](.github/pull_request_template.md)
- Bug report template: [.github/ISSUE_TEMPLATE/bug_report.yml](.github/ISSUE_TEMPLATE/bug_report.yml)
- Feature request template: [.github/ISSUE_TEMPLATE/feature_request.yml](.github/ISSUE_TEMPLATE/feature_request.yml)
