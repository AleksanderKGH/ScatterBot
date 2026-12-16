from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import db


IMPORT_NAME = "initial-json-backfill"
MAX_BIGINT = 2**63 - 1
STATE_TABLES = (
    "villages",
    "points",
    "user_xp",
    "user_stats",
    "pearl_debt_optouts",
    "pearl_debts",
    "daily_reset_runs",
    "backup_runs",
    "backup_village_snapshots",
)


def _read_json(path: Path, default: Any = None, required: bool = False) -> Any:
    if not path.exists():
        if required:
            raise ValueError(f"Required JSON file is missing: {path}")
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read valid JSON from {path}: {exc}") from exc


def _parse_integer(value: Any, context: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Expected an integer for {context}")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Expected an integer for {context}") from exc
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"Expected an integer for {context}")
    return result


def _parse_user_id(value: Any, context: str) -> int:
    user_id = _parse_integer(value, context)
    if not 0 < user_id <= MAX_BIGINT:
        raise ValueError(f"User ID is outside the PostgreSQL bigint range for {context}")
    return user_id


def _normalize_point(point: Any, context: str) -> tuple[float, float, str, int | None]:
    if isinstance(point, dict):
        if not {"x", "y", "color"}.issubset(point):
            raise ValueError(f"Point is missing x, y, or color in {context}")
        x_value, y_value, color = point["x"], point["y"], point["color"]
        user_value = point.get("user_id")
    elif isinstance(point, list) and len(point) >= 3:
        x_value, y_value, color = point[:3]
        user_value = None
    else:
        raise ValueError(f"Unsupported point format in {context}")

    if isinstance(x_value, bool) or not isinstance(x_value, (int, float)):
        raise ValueError(f"Point x must be numeric in {context}")
    if isinstance(y_value, bool) or not isinstance(y_value, (int, float)):
        raise ValueError(f"Point y must be numeric in {context}")
    x = float(x_value)
    y = float(y_value)
    if not math.isfinite(x) or not math.isfinite(y):
        raise ValueError(f"Point coordinates must be finite in {context}")
    if not isinstance(color, str) or not color.strip():
        raise ValueError(f"Point color must be a non-empty string in {context}")
    user_id = None if user_value is None else _parse_user_id(user_value, context)
    return x, y, color.strip().lower(), user_id


def _normalize_points(payload: Any, context: str) -> dict[str, list[tuple[float, float, str, int | None]]]:
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a village object in {context}")

    normalized = {}
    for village, points in payload.items():
        if not isinstance(village, str) or not village.strip():
            raise ValueError(f"Invalid village name in {context}")
        if not isinstance(points, list):
            raise ValueError(f"Expected a point list for a village in {context}")
        normalized[village] = [
            _normalize_point(point, f"{context}, village {village!r}, point {index}")
            for index, point in enumerate(points)
        ]
    return normalized


def _normalize_xp(payload: Any) -> dict[int, tuple[int, dict[str, int]]]:
    if not isinstance(payload, dict):
        raise ValueError("XP JSON must contain a user object")

    normalized = {}
    for raw_user_id, record in payload.items():
        user_id = _parse_user_id(raw_user_id, "XP record")
        if user_id in normalized:
            raise ValueError("XP JSON has duplicate user IDs after normalization")
        if record is None:
            xp_value, stats = 0, {}
        elif isinstance(record, bool):
            raise ValueError("XP records cannot be booleans")
        elif isinstance(record, int):
            xp_value, stats = record, {}
        elif isinstance(record, dict):
            xp_value = _parse_integer(record.get("xp", 0) or 0, "XP total")
            stats = record.get("stats", {})
            if not isinstance(stats, dict):
                stats = {}
        else:
            xp_value, stats = 0, {}

        if xp_value < 0:
            raise ValueError("XP totals cannot be negative")
        normalized_stats = {
            str(key): _parse_integer(value or 0, f"stat {key!r}")
            for key, value in stats.items()
        }
        normalized[user_id] = (xp_value, normalized_stats)
    return normalized


def _normalize_debt(payload: Any) -> tuple[set[int], dict[int, int]]:
    if not isinstance(payload, dict):
        raise ValueError("Pearl debt JSON must contain an object")

    optout = payload.get("optout", [])
    optin = payload.get("optin", {})
    if not isinstance(optout, list) or not isinstance(optin, dict):
        raise ValueError("Pearl debt optout/optin values have invalid formats")

    normalized_optout = {_parse_user_id(value, "pearl debt optout") for value in optout}
    normalized_optin = {}
    for raw_user_id, amount in optin.items():
        user_id = _parse_user_id(raw_user_id, "pearl debt")
        if user_id in normalized_optin:
            raise ValueError("Pearl debt JSON has duplicate user IDs after normalization")
        normalized_amount = _parse_integer(amount, "pearl debt amount")
        if normalized_amount < 0:
            raise ValueError("Pearl debt amounts cannot be negative")
        normalized_optin[user_id] = normalized_amount
    return normalized_optout, normalized_optin


def _source_files(root: Path) -> list[Path]:
    paths = [
        root / "points.json",
        root / "xp.json",
        root / "pearldebt.json",
        root / "reset_state.json",
    ]
    paths.extend(sorted((root / "backups").glob("*.json")))
    return paths


def _source_fingerprint(root: Path, paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        if path.exists():
            digest.update(path.read_bytes())
        else:
            digest.update(b"<missing>")
        digest.update(b"\0")
    return digest.hexdigest()


def load_source_data(root: Path) -> dict[str, Any]:
    point_payload = _read_json(root / "points.json", required=True)
    points = _normalize_points(point_payload, "points.json")
    xp_data = _normalize_xp(_read_json(root / "xp.json", default={}))
    debt_optout, debts = _normalize_debt(
        _read_json(root / "pearldebt.json", default={"optout": [], "optin": {}})
    )

    reset_payload = _read_json(root / "reset_state.json", default={})
    if not isinstance(reset_payload, dict):
        raise ValueError("reset_state.json must contain an object")
    reset_value = reset_payload.get("last_reset_date")
    try:
        reset_date = None if reset_value is None else date.fromisoformat(reset_value)
    except (TypeError, ValueError) as exc:
        raise ValueError("reset_state.json has an invalid last_reset_date") from exc

    backups = []
    for path in sorted((root / "backups").glob("*.json")):
        try:
            snapshot_date = date.fromisoformat(path.stem)
        except ValueError as exc:
            raise ValueError(f"Backup file must be named YYYY-MM-DD.json: {path.name}") from exc
        normalized_backup = _normalize_points(_read_json(path), path.name)
        anonymous_points = {
            village: [
                {"x": x, "y": y, "color": color}
                for x, y, color, _ in village_points
            ]
            for village, village_points in normalized_backup.items()
        }
        backups.append((snapshot_date, anonymous_points))

    paths = _source_files(root)
    fingerprint = _source_fingerprint(root, paths)
    report = {
        "live_points": sum(len(village_points) for village_points in points.values()),
        "villages": len(set(points) | {
            village for _, backup in backups for village in backup
        }),
        "xp_users": len(xp_data),
        "xp_stats": sum(len(stats) for _, stats in xp_data.values()),
        "pearl_debt_optouts": len(debt_optout),
        "pearl_debts": len(debts),
        "town_layouts_excluded": len(list((root / "towns").glob("*.json"))),
        "backups": len(backups),
        "backup_points": sum(
            len(village_points)
            for _, backup in backups
            for village_points in backup.values()
        ),
        "last_reset_date": None if reset_date is None else reset_date.isoformat(),
    }
    return {
        "points": points,
        "xp": xp_data,
        "debt_optout": debt_optout,
        "debts": debts,
        "reset_date": reset_date,
        "backups": backups,
        "fingerprint": fingerprint,
        "report": report,
    }


def _ensure_empty_target(connection: Any) -> None:
    for table in STATE_TABLES:
        count = connection.execute(f"select count(*) from {table}").fetchone()[0]
        if count:
            raise RuntimeError(
                f"Target database table {table} is not empty; refusing to merge JSON state"
            )
    reset_date = connection.execute(
        "select last_reset_date from bot_state where id = 1"
    ).fetchone()
    if reset_date and reset_date[0] is not None:
        raise RuntimeError("Target database already has reset state; refusing to overwrite it")


def _execute_many(connection: Any, query: str, rows: list[tuple[Any, ...]]) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(query, rows)


def import_source_data(source: dict[str, Any]) -> bool:
    db.apply_migrations()
    with db.connect() as connection:
        previous = connection.execute(
            "select source_sha256 from json_import_runs where import_name = %s",
            (IMPORT_NAME,),
        ).fetchone()
        if previous:
            if previous[0].strip() != source["fingerprint"]:
                raise RuntimeError(
                    "JSON sources differ from the completed backfill; refusing to re-import"
                )
            print("This exact JSON source was already imported; no rows changed.")
            return False

        _ensure_empty_target(connection)
        with connection.transaction():
            villages = set(source["points"])
            villages.update(
                village for _, backup in source["backups"] for village in backup
            )
            if villages:
                _execute_many(
                    connection,
                    "insert into villages (name) values (%s)",
                    [(village,) for village in sorted(villages)],
                )

            point_rows = [
                (village, position, x, y, color, user_id)
                for village, village_points in source["points"].items()
                for position, (x, y, color, user_id) in enumerate(village_points)
            ]
            if point_rows:
                _execute_many(
                    connection,
                    """
                    insert into points (village, position, x, y, color, user_id)
                    values (%s, %s, %s, %s, %s, %s)
                    """,
                    point_rows,
                )

            xp_rows = [
                (user_id, xp_total)
                for user_id, (xp_total, _) in source["xp"].items()
            ]
            if xp_rows:
                _execute_many(
                    connection,
                    "insert into user_xp (user_id, xp) values (%s, %s)", xp_rows
                )
            stat_rows = [
                (user_id, stat_key, stat_value)
                for user_id, (_, stats) in source["xp"].items()
                for stat_key, stat_value in stats.items()
            ]
            if stat_rows:
                _execute_many(
                    connection,
                    """
                    insert into user_stats (user_id, stat_key, stat_value)
                    values (%s, %s, %s)
                    """,
                    stat_rows,
                )

            if source["debt_optout"]:
                _execute_many(
                    connection,
                    "insert into pearl_debt_optouts (user_id) values (%s)",
                    [(user_id,) for user_id in sorted(source["debt_optout"])],
                )
            if source["debts"]:
                _execute_many(
                    connection,
                    "insert into pearl_debts (user_id, amount) values (%s, %s)",
                    sorted(source["debts"].items()),
                )

            connection.execute(
                "update bot_state set last_reset_date = %s where id = 1",
                (source["reset_date"],),
            )

            for snapshot_date, backup in source["backups"]:
                backup_run_id = connection.execute(
                    """
                    insert into backup_runs (snapshot_date, source)
                    values (%s, %s)
                    returning id
                    """,
                    (snapshot_date, "json-backfill"),
                ).fetchone()[0]
                backup_rows = [
                    (backup_run_id, village, json.dumps(points), len(points))
                    for village, points in backup.items()
                ]
                if backup_rows:
                    _execute_many(
                        connection,
                        """
                        insert into backup_village_snapshots (
                            backup_run_id, village, points_json, point_count
                        ) values (%s, %s, %s::jsonb, %s)
                        """,
                        backup_rows,
                    )

            connection.execute(
                """
                insert into json_import_runs (import_name, source_sha256, report)
                values (%s, %s, %s::jsonb)
                """,
                (IMPORT_NAME, source["fingerprint"], json.dumps(source["report"])),
            )
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill ScatterBot's local JSON state into PostgreSQL."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT_DIR,
        help="Directory containing points.json, xp.json, towns/, and backups/.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the validated source data to DATABASE_URL. Default is report-only.",
    )
    args = parser.parse_args()

    try:
        source = load_source_data(args.root.resolve())
        print(json.dumps(source["report"], indent=2, sort_keys=True))
        print(f"Source SHA-256: {source['fingerprint']}")
        if not args.apply:
            print("Report only; pass --apply to import these files.")
            return
        if import_source_data(source):
            print("JSON backfill imported successfully.")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Backfill failed: {exc}\n")


if __name__ == "__main__":
    main()