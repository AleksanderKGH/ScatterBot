from __future__ import annotations

import json
import os
from datetime import date
from typing import Any

from config import DATA_FILE
import db


class DuplicatePointError(ValueError):
    pass


def load_data() -> dict[str, list[dict[str, Any]]]:
    if not db.is_postgres_enabled():
        if not os.path.exists(DATA_FILE):
            return {}
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            raw_data = json.load(file)
        return {
            village: [
                {**_normalize_point(point), "_point_id": f"{village}:{index}"}
                for index, point in enumerate(points)
            ]
            for village, points in raw_data.items()
        }

    with db.connect() as connection:
        villages = connection.execute(
            "select name from villages order by name"
        ).fetchall()
        data = {village: [] for (village,) in villages}
        rows = connection.execute(
            """
            select id, village, x, y, color, user_id
            from points
            order by village, position
            """
        ).fetchall()

    for point_id, village, x, y, color, user_id in rows:
        point = {
            "x": x,
            "y": y,
            "color": color,
            "_point_id": point_id,
        }
        if user_id is not None:
            point["user_id"] = user_id
        data.setdefault(village, []).append(point)
    return data


def save_data(data: dict[str, list[Any]]) -> None:
    if not db.is_postgres_enabled():
        serialized = {}
        for village, points in data.items():
            serialized[village] = []
            for raw_point in points:
                point = _normalize_point(raw_point)
                stored_point = {
                    "x": point["x"],
                    "y": point["y"],
                    "color": point["color"],
                }
                if point.get("user_id") is not None:
                    stored_point["user_id"] = point["user_id"]
                serialized[village].append(stored_point)
        with open(DATA_FILE, "w", encoding="utf-8") as file:
            json.dump(serialized, file, indent=2)
        return

    with db.connect() as connection:
        with connection.transaction():
            if data:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "insert into villages (name) values (%s) on conflict do nothing",
                        [(village,) for village in data],
                    )
            connection.execute("delete from points")
            rows = []
            for village, points in data.items():
                for position, raw_point in enumerate(points):
                    point = _normalize_point(raw_point)
                    rows.append(
                        (
                            village,
                            position,
                            point["x"],
                            point["y"],
                            point["color"],
                            point.get("user_id"),
                        )
                    )
            if rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        """
                        insert into points (village, position, x, y, color, user_id)
                        values (%s, %s, %s, %s, %s, %s)
                        """,
                        rows,
                    )


def _normalize_point(point: Any) -> dict[str, Any]:
    if isinstance(point, dict):
        normalized = dict(point)
    elif isinstance(point, (list, tuple)) and len(point) >= 3:
        normalized = {"x": point[0], "y": point[1], "color": point[2]}
    else:
        raise ValueError(f"Invalid point format: {point!r}")

    if not {"x", "y", "color"}.issubset(normalized):
        raise ValueError(f"Point is missing x, y, or color: {point!r}")
    return {
        "x": float(normalized["x"]),
        "y": float(normalized["y"]),
        "color": str(normalized["color"]).lower(),
        "user_id": normalized.get("user_id"),
    }


def _increment_stat(connection: Any, user_id: int, stat_key: str, amount: int) -> int:
    connection.execute(
        "insert into user_xp (user_id) values (%s) on conflict do nothing",
        (user_id,),
    )
    row = connection.execute(
        """
        select stat_value from user_stats
        where user_id = %s and stat_key = %s
        for update
        """,
        (user_id, stat_key),
    ).fetchone()
    current = row[0] if row else 0
    updated = max(0, current + amount)
    connection.execute(
        """
        insert into user_stats (user_id, stat_key, stat_value)
        values (%s, %s, %s)
        on conflict (user_id, stat_key)
        do update set stat_value = excluded.stat_value
        """,
        (user_id, stat_key, updated),
    )
    return updated


def add_point_and_award(
    village: str, point: dict[str, Any], user_id: int
) -> tuple[int, int, int, int, bool]:
    normalized = _normalize_point(point)
    color = normalized["color"]
    if not db.is_postgres_enabled():
        from xp import add_stat, add_xp, get_user_stat, get_user_xp

        current_data = load_data()
        village_points = current_data.setdefault(village, [])
        if any(
            (
                existing_point := _normalize_point(existing)
            )["x"] == normalized["x"]
            and existing_point["y"] == normalized["y"]
            and existing_point["color"] == color
            for existing in village_points
        ):
            raise DuplicatePointError("That point already exists in this village")

        old_xp = get_user_xp(user_id)
        old_color_count = get_user_stat(user_id, f"color_{color}")
        is_incognito = get_user_stat(user_id, "incognito") == 1
        village_points.append(
            {
                **normalized,
                "user_id": user_id,
                "_point_id": f"{village}:{len(village_points)}",
            }
        )
        save_data(current_data)
        new_xp = add_xp(user_id, 1)
        new_color_count = add_stat(user_id, f"color_{color}", 1)
        return old_xp, new_xp, old_color_count, new_color_count, is_incognito

    with db.connect() as connection:
        with connection.transaction():
            connection.execute(
                "insert into villages (name) values (%s) on conflict do nothing",
                (village,),
            )
            connection.execute(
                "select name from villages where name = %s for update",
                (village,),
            )
            duplicate = connection.execute(
                """
                select 1 from points
                where village = %s and x = %s and y = %s and color = %s
                limit 1
                """,
                (village, normalized["x"], normalized["y"], color),
            ).fetchone()
            if duplicate:
                raise DuplicatePointError("That point already exists in this village")

            connection.execute(
                "insert into user_xp (user_id) values (%s) on conflict do nothing",
                (user_id,),
            )
            old_xp = connection.execute(
                "select xp from user_xp where user_id = %s for update",
                (user_id,),
            ).fetchone()[0]
            new_xp = max(0, old_xp + 1)
            connection.execute(
                "update user_xp set xp = %s where user_id = %s",
                (new_xp, user_id),
            )
            color_key = f"color_{color}"
            old_color_count = connection.execute(
                "select stat_value from user_stats where user_id = %s and stat_key = %s",
                (user_id, color_key),
            ).fetchone()
            old_color_count = old_color_count[0] if old_color_count else 0
            new_color_count = _increment_stat(connection, user_id, color_key, 1)
            is_incognito = connection.execute(
                "select stat_value from user_stats where user_id = %s and stat_key = 'incognito'",
                (user_id,),
            ).fetchone()
            is_incognito = bool(is_incognito and is_incognito[0] == 1)
            position = connection.execute(
                "select coalesce(max(position), -1) + 1 from points where village = %s",
                (village,),
            ).fetchone()[0]
            connection.execute(
                """
                insert into points (village, position, x, y, color, user_id)
                values (%s, %s, %s, %s, %s, %s)
                """,
                (village, position, normalized["x"], normalized["y"], color, user_id),
            )
    return old_xp, new_xp, old_color_count, new_color_count, is_incognito


def remove_point_and_adjust_xp(point_id: int | str) -> tuple[dict[str, Any], int | None] | None:
    if not db.is_postgres_enabled():
        from xp import add_stat, subtract_xp

        try:
            village, raw_index = str(point_id).rsplit(":", 1)
            point_index = int(raw_index)
        except ValueError:
            return None
        current_data = load_data()
        village_points = current_data.get(village, [])
        if point_index < 0 or point_index >= len(village_points):
            return None
        removed_point = _normalize_point(village_points.pop(point_index))
        save_data(current_data)
        user_id = removed_point.get("user_id")
        new_xp = None
        if user_id is not None:
            new_xp = subtract_xp(user_id, 1)
            add_stat(user_id, "points_added", -1)
            add_stat(user_id, f"color_{removed_point['color']}", -1)
        return removed_point, new_xp

    with db.connect() as connection:
        with connection.transaction():
            point_reference = connection.execute(
                "select village from points where id = %s",
                (point_id,),
            ).fetchone()
            if not point_reference:
                return None
            village = point_reference[0]
            connection.execute(
                "select name from villages where name = %s for update",
                (village,),
            )
            row = connection.execute(
                """
                select id, x, y, color, user_id
                from points where id = %s for update
                """,
                (point_id,),
            ).fetchone()
            if not row:
                return None
            _, x, y, color, user_id = row
            removed_point = {
                "x": x,
                "y": y,
                "color": color,
                "_point_id": point_id,
            }
            new_xp = None
            if user_id is not None:
                connection.execute(
                    "insert into user_xp (user_id) values (%s) on conflict do nothing",
                    (user_id,),
                )
                xp_row = connection.execute(
                    "select xp from user_xp where user_id = %s for update",
                    (user_id,),
                ).fetchone()
                new_xp = max(0, xp_row[0] - 1)
                connection.execute(
                    "update user_xp set xp = %s where user_id = %s",
                    (new_xp, user_id),
                )
                _increment_stat(connection, user_id, "points_added", -1)
                _increment_stat(connection, user_id, f"color_{color.lower()}", -1)
                removed_point["user_id"] = user_id
            connection.execute("delete from points where id = %s", (point_id,))
    return removed_point, new_xp


def clear_points_and_award_goats(
    goat_user_ids: list[int], reset_date: str | None = None
) -> dict[str, list[dict[str, Any]]]:
    parsed_reset_date = date.fromisoformat(reset_date) if reset_date else None
    with db.connect() as connection:
        with connection.transaction():
            if parsed_reset_date:
                completed = connection.execute(
                    """
                    insert into daily_reset_runs (reset_date) values (%s)
                    on conflict do nothing
                    returning reset_date
                    """,
                    (parsed_reset_date,),
                ).fetchone()
                if not completed:
                    villages = connection.execute(
                        "select name from villages order by name"
                    ).fetchall()
                    return {village: [] for (village,) in villages}
                connection.execute(
                    "update bot_state set last_reset_date = %s where id = 1",
                    (parsed_reset_date,),
                )

            for user_id in goat_user_ids:
                _increment_stat(connection, user_id, "goat_points", 1)
            connection.execute("delete from points")
            villages = connection.execute(
                "select name from villages order by name"
            ).fetchall()
    return {village: [] for (village,) in villages}