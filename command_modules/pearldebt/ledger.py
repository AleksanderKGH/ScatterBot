#ledger.py
import json
import os

import db
from xp import get_user_stat

FILE = "pearldebt.json"
# ─────────────────────────────────────────
# IO
# ─────────────────────────────────────────
def load_debt_data():
    if not db.is_postgres_enabled():
        if not os.path.exists(FILE):
            return {"optout": [], "optin": {}}
        with open(FILE, "r", encoding="utf-8") as file:
            return json.load(file)

    with db.connect() as connection:
        optout = connection.execute(
            "select user_id from pearl_debt_optouts order by user_id"
        ).fetchall()
        optin = connection.execute(
            "select user_id, amount from pearl_debts order by user_id"
        ).fetchall()
    return {
        "optout": [str(user_id) for (user_id,) in optout],
        "optin": {str(user_id): amount for user_id, amount in optin},
    }


def save_debt_data(data):
    if not db.is_postgres_enabled():
        with open(FILE, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2)
        return

    with db.connect() as connection:
        with connection.transaction():
            connection.execute("delete from pearl_debt_optouts")
            connection.execute("delete from pearl_debts")
            optout_rows = [(int(user_id),) for user_id in data.get("optout", [])]
            optin_rows = [
                (int(user_id), max(0, int(amount)))
                for user_id, amount in data.get("optin", {}).items()
            ]
            if optout_rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "insert into pearl_debt_optouts (user_id) values (%s)",
                        optout_rows,
                    )
            if optin_rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "insert into pearl_debts (user_id, amount) values (%s, %s)",
                        optin_rows,
                    )
# ─────────────────────────────────────────
# OPT RULES
# ─────────────────────────────────────────
def is_user_opted_out(user_id: int, data: dict) -> bool:
    return (
        str(user_id) in data.get("optout", [])
        or get_user_stat(user_id, "incognito") == 1
    )
# ─────────────────────────────────────────
# CORE LEDGER
# ─────────────────────────────────────────
def add_pearls_owed(user_id: int, amount: int = 1):
    if amount <= 0:
        return
    if not db.is_postgres_enabled():
        data = load_debt_data()
        uid = str(user_id)
        if is_user_opted_out(user_id, data):
            return
        data.setdefault("optin", {})[uid] = data.get("optin", {}).get(uid, 0) + amount
        save_debt_data(data)
        return

    with db.connect() as connection:
        with connection.transaction():
            opted_out = connection.execute(
                """
                select exists (
                    select 1 from pearl_debt_optouts where user_id = %s
                ) or exists (
                    select 1 from user_stats
                    where user_id = %s and stat_key = 'incognito' and stat_value = 1
                )
                """,
                (user_id, user_id),
            ).fetchone()[0]
            if opted_out:
                return
            connection.execute(
                """
                insert into pearl_debts (user_id, amount) values (%s, %s)
                on conflict (user_id)
                do update set amount = pearl_debts.amount + excluded.amount
                """,
                (user_id, amount),
            )


def reduce_pearls_owed(user_id: int, amount: int):
    if amount <= 0:
        return
    if not db.is_postgres_enabled():
        data = load_debt_data()
        uid = str(user_id)
        if uid not in data.get("optin", {}):
            return
        data["optin"][uid] = max(0, data["optin"][uid] - amount)
        save_debt_data(data)
        return

    with db.connect() as connection:
        connection.execute(
            """
            update pearl_debts
            set amount = greatest(0, amount - %s)
            where user_id = %s
            """,
            (amount, user_id),
        )
def get_all_pearls_owed():
    return load_debt_data()
# ─────────────────────────────────────────
# OPTIONAL HELPERS
# ─────────────────────────────────────────
def get_user_owed(user_id: int) -> int:
    data = load_debt_data()
    return data.get("optin", {}).get(str(user_id), 0)
def snapshot_pearldebt_before_reset():
    data = load_debt_data()
    save_debt_data(data)