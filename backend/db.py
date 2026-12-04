"""
db.py — подключение к SQLite и инициализация схемы.
"""

import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "warehouse.db"
SEED_PATH = Path(__file__).parent / "seed.json"


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    conn = get_db()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                sku       TEXT PRIMARY KEY,
                name      TEXT    NOT NULL,
                price     INTEGER NOT NULL,
                on_hand   INTEGER NOT NULL DEFAULT 0,
                reserved  INTEGER NOT NULL DEFAULT 0,
                CHECK (reserved >= 0 AND on_hand >= reserved)
            );

            CREATE TABLE IF NOT EXISTS orders (
                order_id   INTEGER PRIMARY KEY AUTOINCREMENT,
                status     TEXT    NOT NULL,
                created_at TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS order_items (
                order_id  INTEGER NOT NULL,
                sku       TEXT    NOT NULL,
                ordered   INTEGER NOT NULL,
                issued    INTEGER NOT NULL DEFAULT 0,
                remaining INTEGER NOT NULL,
                price     INTEGER NOT NULL,
                PRIMARY KEY (order_id, sku)
            );

            CREATE TABLE IF NOT EXISTS operations (
                request_id TEXT PRIMARY KEY,
                type       TEXT NOT NULL,
                payload    TEXT NOT NULL,
                response   TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS history (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id       INTEGER NOT NULL,
                type           TEXT    NOT NULL,
                sku            TEXT    NOT NULL,
                delta_on_hand  INTEGER NOT NULL,
                delta_reserved INTEGER NOT NULL,
                created_at     TEXT    NOT NULL
            );
            """
        )
    finally:
        conn.close()


def _validate_seed(items: list) -> None:
    """Валидация seed.json — при ошибке сервер не запустится."""
    if not isinstance(items, list) or len(items) == 0:
        raise ValueError("seed.json должен содержать непустой массив товаров")

    seen_skus: set[str] = set()
    errors: list[str] = []

    for i, item in enumerate(items):
        prefix = f"seed.json[{i}]"

        if not isinstance(item, dict):
            errors.append(f"{prefix}: элемент должен быть объектом")
            continue

        # Проверка обязательных полей
        for field in ("sku", "name", "price", "onHand"):
            if field not in item:
                errors.append(f"{prefix}: отсутствует поле '{field}'")

        # Проверка типов и значений
        sku = item.get("sku")
        if sku is not None:
            if not isinstance(sku, str) or sku.strip() == "":
                errors.append(f"{prefix}: sku должен быть непустой строкой")
            elif sku in seen_skus:
                errors.append(f"{prefix}: дубликат sku '{sku}'")
            else:
                seen_skus.add(sku)

        name = item.get("name")
        if name is not None and (not isinstance(name, str) or name.strip() == ""):
            errors.append(f"{prefix}: name должен быть непустой строкой")

        price = item.get("price")
        if price is not None and (not isinstance(price, int) or price <= 0):
            errors.append(f"{prefix}: price должен быть целым числом > 0")

        on_hand = item.get("onHand")
        if on_hand is not None and (not isinstance(on_hand, int) or on_hand < 0):
            errors.append(f"{prefix}: onHand должен быть целым числом >= 0")

    if errors:
        msg = "Ошибки валидации seed.json:\n  - " + "\n  - ".join(errors)
        raise ValueError(msg)


def seed_db() -> None:
    conn = get_db()
    try:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM products").fetchone()
        if row["cnt"] > 0:
            return

        with open(SEED_PATH, encoding="utf-8") as f:
            items = json.load(f)

        _validate_seed(items)

        for item in items:
            conn.execute(
                "INSERT INTO products (sku, name, price, on_hand, reserved) VALUES (?, ?, ?, ?, 0)",
                (item["sku"], item["name"], item["price"], item["onHand"]),
            )
        conn.commit()
    finally:
        conn.close()