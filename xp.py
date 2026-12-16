from __future__ import annotations

import json
import os
from typing import Optional, Tuple, Union

import db

XP_FILE = "xp.json"


def _normalize_record(value: Union[dict, int, None]) -> dict:
    if value is None:
        return {"xp": 0, "stats": {}}
    if isinstance(value, int):
        return {"xp": value, "stats": {}}
    if isinstance(value, dict):
        xp_value = value.get("xp", 0)
        stats_value = value.get("stats", {})
        if not isinstance(stats_value, dict):
            stats_value = {}
        return {"xp": int(xp_value or 0), "stats": stats_value}
    return {"xp": 0, "stats": {}}


def load_xp() -> dict[int, dict]:
    if not db.is_postgres_enabled():
        if not os.path.exists(XP_FILE):
            return {}
        try:
            with open(XP_FILE, "r", encoding="utf-8") as file:
                raw_data = json.load(file)
            return {
                int(user_id): _normalize_record(record)
                for user_id, record in raw_data.items()
            }
        except (json.JSONDecodeError, ValueError):
            print("Corrupt XP JSON; using empty data.")
            return {}

    xp_data: dict[int, dict] = {}
    with db.connect() as connection:
        rows = connection.execute(
            """
            select user_xp.user_id, user_xp.xp, user_stats.stat_key, user_stats.stat_value
            from user_xp
            left join user_stats on user_stats.user_id = user_xp.user_id
            order by user_xp.user_id, user_stats.stat_key
            """
        ).fetchall()

    for user_id, total_xp, stat_key, stat_value in rows:
        record = xp_data.setdefault(user_id, {"xp": total_xp, "stats": {}})
        if stat_key is not None:
            record["stats"][stat_key] = stat_value
    return xp_data


def save_xp(xp_data: dict) -> None:
    if not db.is_postgres_enabled():
        with open(XP_FILE, "w", encoding="utf-8") as file:
            json.dump(
                {str(user_id): _normalize_record(record) for user_id, record in xp_data.items()},
                file,
                indent=2,
            )
        return

    with db.connect() as connection:
        with connection.transaction():
            connection.execute("delete from user_xp")
            records = []
            stats = []
            for raw_user_id, raw_record in xp_data.items():
                user_id = int(raw_user_id)
                record = _normalize_record(raw_record)
                records.append((user_id, max(0, record["xp"])))
                stats.extend(
                    (user_id, str(stat_key), int(stat_value or 0))
                    for stat_key, stat_value in record["stats"].items()
                )
            if records:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "insert into user_xp (user_id, xp) values (%s, %s)",
                        records,
                    )
            if stats:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        """
                        insert into user_stats (user_id, stat_key, stat_value)
                        values (%s, %s, %s)
                        """,
                        stats,
                    )


def get_user_xp(user_id: int) -> int:
    if not db.is_postgres_enabled():
        return _normalize_record(load_xp().get(user_id))["xp"]

    with db.connect() as connection:
        row = connection.execute(
            "select xp from user_xp where user_id = %s",
            (user_id,),
        ).fetchone()
    return row[0] if row else 0


def add_xp(user_id: int, amount: int = 1) -> int:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        record = _normalize_record(xp_data.get(user_id))
        record["xp"] = max(0, record["xp"] + amount)
        xp_data[user_id] = record
        save_xp(xp_data)
        return record["xp"]

    with db.connect() as connection:
        with connection.transaction():
            connection.execute(
                "insert into user_xp (user_id) values (%s) on conflict do nothing",
                (user_id,),
            )
            current = connection.execute(
                "select xp from user_xp where user_id = %s for update",
                (user_id,),
            ).fetchone()[0]
            updated = max(0, current + amount)
            connection.execute(
                "update user_xp set xp = %s where user_id = %s",
                (updated, user_id),
            )
    return updated


def subtract_xp(user_id: int, amount: int = 1) -> int:
    return add_xp(user_id, -amount)


def get_leaderboard(limit: int = 10) -> list[tuple[int, int]]:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        return sorted(
            ((user_id, record["xp"]) for user_id, record in xp_data.items()),
            key=lambda item: (-item[1], item[0]),
        )[:limit]

    with db.connect() as connection:
        rows = connection.execute(
            """
            select user_id, xp from user_xp
            order by xp desc, user_id
            limit %s
            """,
            (limit,),
        ).fetchall()
    return rows


def get_public_leaderboard(limit: int = 10) -> list[tuple[int, int]]:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        visible_users = [
            (user_id, record["xp"])
            for user_id, record in xp_data.items()
            if record["stats"].get("incognito", 0) != 1
        ]
        return sorted(visible_users, key=lambda item: (-item[1], item[0]))[:limit]

    with db.connect() as connection:
        rows = connection.execute(
            """
            select user_xp.user_id, user_xp.xp
            from user_xp
            left join user_stats incognito
                on incognito.user_id = user_xp.user_id
                and incognito.stat_key = 'incognito'
            where coalesce(incognito.stat_value, 0) <> 1
            order by user_xp.xp desc, user_xp.user_id
            limit %s
            """,
            (limit,),
        ).fetchall()
    return rows


def get_user_rank(user_id: int) -> Tuple[Optional[int], int]:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        current_xp = _normalize_record(xp_data.get(user_id))["xp"]
        if current_xp == 0:
            return None, 0
        ranked_users = sorted(
            ((uid, record["xp"]) for uid, record in xp_data.items()),
            key=lambda item: (-item[1], item[0]),
        )
        rank = next(index for index, (uid, _) in enumerate(ranked_users, start=1) if uid == user_id)
        return rank, current_xp

    with db.connect() as connection:
        current = connection.execute(
            "select xp from user_xp where user_id = %s",
            (user_id,),
        ).fetchone()
        if not current or current[0] == 0:
            return None, 0
        rank = connection.execute(
            """
            select count(*) + 1 from user_xp
            where xp > %s or (xp = %s and user_id < %s)
            """,
            (current[0], current[0], user_id),
        ).fetchone()[0]
    return rank, current[0]


def get_user_summary(user_id: int) -> tuple[Optional[int], int, dict[str, int]]:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        record = _normalize_record(xp_data.get(user_id))
        rank, user_xp = get_user_rank(user_id)
        return rank, user_xp, record["stats"]

    with db.connect() as connection:
        rows = connection.execute(
            """
            with ranked_users as (
                select
                    user_id,
                    xp,
                    row_number() over (order by xp desc, user_id) as rank
                from user_xp
                where xp > 0
            )
            select ranked_users.xp, ranked_users.rank,
                   user_stats.stat_key, user_stats.stat_value
            from (select %s::bigint as user_id) requested
            left join ranked_users using (user_id)
            left join user_stats using (user_id)
            order by user_stats.stat_key
            """,
            (user_id,),
        ).fetchall()

    user_xp = rows[0][0] or 0
    rank = rows[0][1]
    stats = {
        stat_key: stat_value
        for _, _, stat_key, stat_value in rows
        if stat_key is not None
    }
    return rank, user_xp, stats


def get_user_stat(user_id: int, stat_key: str) -> int:
    if not db.is_postgres_enabled():
        record = _normalize_record(load_xp().get(user_id))
        return int(record["stats"].get(stat_key, 0) or 0)

    with db.connect() as connection:
        row = connection.execute(
            "select stat_value from user_stats where user_id = %s and stat_key = %s",
            (user_id, stat_key),
        ).fetchone()
    return row[0] if row else 0


def add_stat(user_id: int, stat_key: str, amount: int = 1) -> int:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        record = _normalize_record(xp_data.get(user_id))
        updated = max(0, int(record["stats"].get(stat_key, 0) or 0) + amount)
        record["stats"][stat_key] = updated
        xp_data[user_id] = record
        save_xp(xp_data)
        return updated

    with db.connect() as connection:
        with connection.transaction():
            connection.execute(
                "insert into user_xp (user_id) values (%s) on conflict do nothing",
                (user_id,),
            )
            updated = connection.execute(
                """
                insert into user_stats (user_id, stat_key, stat_value)
                values (%s, %s, greatest(0, %s))
                on conflict (user_id, stat_key)
                do update set stat_value = greatest(
                    0, user_stats.stat_value + %s
                )
                returning stat_value
                """,
                (user_id, stat_key, amount, amount),
            ).fetchone()[0]
    return updated


def set_stat(user_id: int, stat_key: str, value: int) -> int:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        record = _normalize_record(xp_data.get(user_id))
        record["stats"][stat_key] = int(value)
        xp_data[user_id] = record
        save_xp(xp_data)
        return int(value)

    with db.connect() as connection:
        with connection.transaction():
            connection.execute(
                "insert into user_xp (user_id) values (%s) on conflict do nothing",
                (user_id,),
            )
            connection.execute(
                """
                insert into user_stats (user_id, stat_key, stat_value)
                values (%s, %s, %s)
                on conflict (user_id, stat_key)
                do update set stat_value = excluded.stat_value
                """,
                (user_id, stat_key, int(value)),
            )
    return int(value)


def set_stats_bulk(stats_by_user: dict) -> None:
    if not db.is_postgres_enabled():
        xp_data = load_xp()
        for raw_user_id, stats in stats_by_user.items():
            user_id = int(raw_user_id)
            record = _normalize_record(xp_data.get(user_id))
            record["stats"].update(
                {str(stat_key): int(value) for stat_key, value in stats.items()}
            )
            xp_data[user_id] = record
        save_xp(xp_data)
        return

    with db.connect() as connection:
        with connection.transaction():
            for raw_user_id, stats in stats_by_user.items():
                user_id = int(raw_user_id)
                connection.execute(
                    "insert into user_xp (user_id) values (%s) on conflict do nothing",
                    (user_id,),
                )
                rows = [
                    (user_id, str(stat_key), int(value))
                    for stat_key, value in stats.items()
                ]
                if rows:
                    with connection.cursor() as cursor:
                        cursor.executemany(
                            """
                            insert into user_stats (user_id, stat_key, stat_value)
                            values (%s, %s, %s)
                            on conflict (user_id, stat_key)
                            do update set stat_value = excluded.stat_value
                            """,
                            rows,
                        )


__all__ = [
    "load_xp",
    "save_xp",
    "get_user_xp",
    "add_xp",
    "subtract_xp",
    "get_leaderboard",
    "get_public_leaderboard",
    "get_user_rank",
    "get_user_summary",
    "get_user_stat",
    "add_stat",
    "set_stat",
    "set_stats_bulk",
]