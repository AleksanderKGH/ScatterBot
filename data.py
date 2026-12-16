from __future__ import annotations

from datetime import date
from typing import Any

import db


class DuplicatePointError(ValueError):
    pass


def load_data() -> dict[str, list[dict[str, Any]]]:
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


def remove_point_and_adjust_xp(point_id: int) -> tuple[dict[str, Any], int | None] | None:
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