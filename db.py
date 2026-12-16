from __future__ import annotations

import os
import json
from datetime import date
from pathlib import Path

import psycopg
from dotenv import load_dotenv


MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def is_postgres_enabled() -> bool:
    backend = os.getenv("STORAGE_BACKEND", "postgres").strip().lower()
    if backend not in {"postgres", "json"}:
        raise RuntimeError("STORAGE_BACKEND must be either 'postgres' or 'json'")
    return backend == "postgres"


def get_database_url() -> str:
    load_dotenv(dotenv_path=Path(__file__).parent / ".env")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required to connect to PostgreSQL")
    return database_url


def connect() -> psycopg.Connection:
    return psycopg.connect(get_database_url(), connect_timeout=10)


def apply_migrations() -> list[str]:
    applied: list[str] = []
    migrations = sorted(MIGRATIONS_DIR.glob("*.sql"))

    with connect() as connection:
        connection.execute(
            """
            create table if not exists schema_migrations (
                version text primary key,
                applied_at timestamptz not null default now()
            )
            """
        )

        for migration in migrations:
            version = migration.name
            exists = connection.execute(
                "select 1 from schema_migrations where version = %s",
                (version,),
            ).fetchone()
            if exists:
                continue

            with connection.transaction():
                connection.execute(migration.read_text(encoding="utf-8"))
                connection.execute(
                    "insert into schema_migrations (version) values (%s)",
                    (version,),
                )
            applied.append(version)

    return applied


def require_initial_backfill() -> None:
    with connect() as connection:
        imported = connection.execute(
            "select 1 from json_import_runs where import_name = %s",
            ("initial-json-backfill",),
        ).fetchone()
    if not imported:
        raise RuntimeError(
            "The PostgreSQL database has not been backfilled. Run "
            "scripts/migrate_json_to_postgres.py --apply before starting the bot."
        )


def get_last_reset_date() -> str | None:
    with connect() as connection:
        row = connection.execute(
            "select last_reset_date from bot_state where id = 1"
        ).fetchone()
    return row[0].isoformat() if row and row[0] else None


def set_last_reset_date(date_value: str) -> None:
    reset_date = date.fromisoformat(date_value)
    with connect() as connection:
        connection.execute(
            """
            insert into bot_state (id, last_reset_date)
            values (1, %s)
            on conflict (id)
            do update set last_reset_date = excluded.last_reset_date
            """,
            (reset_date,),
        )


def upsert_backup_snapshot(
    snapshot_date: str, data: dict[str, list[dict]], source: str = "discord-bot"
) -> None:
    parsed_date = date.fromisoformat(snapshot_date)
    with connect() as connection:
        with connection.transaction():
            backup_run_id = connection.execute(
                """
                insert into backup_runs (snapshot_date, source)
                values (%s, %s)
                on conflict (snapshot_date)
                do update set source = excluded.source
                returning id
                """,
                (parsed_date, source),
            ).fetchone()[0]
            connection.execute(
                "delete from backup_village_snapshots where backup_run_id = %s",
                (backup_run_id,),
            )
            rows = [
                (backup_run_id, village, json.dumps(points), len(points))
                for village, points in data.items()
            ]
            if rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        """
                        insert into backup_village_snapshots (
                            backup_run_id, village, points_json, point_count
                        ) values (%s, %s, %s::jsonb, %s)
                        """,
                        rows,
                    )


if __name__ == "__main__":
    applied_migrations = apply_migrations()
    if applied_migrations:
        print(f"Applied migrations: {', '.join(applied_migrations)}")
    else:
        print("Database schema is up to date")