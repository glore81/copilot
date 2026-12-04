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


def seed_db() -> None:
    conn = get_db()
    try:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM products").fetchone()
        if row["cnt"] > 0:
            return

        with open(SEED_PATH, encoding="utf-8") as f:
            items = json.load(f)

        for item in items:
            conn.execute(
                "INSERT INTO products (sku, name, price, on_hand, reserved) VALUES (?, ?, ?, ?, 0)",
                (item["sku"], item["name"], item["price"], item["onHand"]),
            )
        conn.commit()
    finally:
        conn.close()