"""
service.py — бизнес-логика: подтверждение, выдача, отмена заказов.
Все операции выполняются внутри BEGIN IMMEDIATE транзакции.
"""

import json
import sqlite3
from datetime import datetime, timezone, timedelta

TZ = timezone(timedelta(hours=5))  # Астана


# ── Кастомные исключения ──────────────────────────────────────────


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.details = details or []


# ── Вспомогательные ───────────────────────────────────────────────


def _now() -> str:
    return datetime.now(TZ).isoformat()


def _to_camel(s: str) -> str:
    parts = s.split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def _row_to_camel(row: sqlite3.Row) -> dict:
    return {_to_camel(k): row[k] for k in row.keys()}


def _build_order(conn: sqlite3.Connection, order_id: int) -> dict:
    order_row = conn.execute(
        "SELECT order_id, status, created_at FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if order_row is None:
        raise AppError(404, "ORDER_NOT_FOUND", "Заказ не найден")

    item_rows = conn.execute(
        "SELECT sku, ordered, issued, remaining, price FROM order_items WHERE order_id = ?",
        (order_id,),
    ).fetchall()

    items = [_row_to_camel(r) for r in item_rows]
    total = sum(r["price"] * r["ordered"] for r in item_rows)

    return {
        "orderId": order_row["order_id"],
        "status": order_row["status"],
        "createdAt": order_row["created_at"],
        "items": items,
        "total": total,
    }


def _normalize_items(raw_items: list) -> list[dict]:
    """Объединить одинаковые SKU и отсортировать."""
    merged: dict[str, int] = {}
    for item in raw_items:
        sku = item.get("sku")
        qty = item.get("qty")
        if not sku or not isinstance(sku, str):
            raise AppError(400, "VALIDATION_ERROR", "Неверный SKU", [{"field": "sku", "reason": "required string"}])
        if not isinstance(qty, int) or qty <= 0:
            raise AppError(400, "VALIDATION_ERROR", "Количество должно быть > 0", [{"field": "qty", "reason": "positive integer required"}])
        merged[sku] = merged.get(sku, 0) + qty

    return [{"sku": s, "qty": q} for s, q in sorted(merged.items())]


def _make_payload(op_type: str, order_id: int | None, items: list | None) -> str:
    obj: dict = {"type": op_type}
    if order_id is not None:
        obj["orderId"] = order_id
    if items is not None:
        obj["items"] = items
    return json.dumps(obj, sort_keys=True)


def _check_idempotency(conn: sqlite3.Connection, request_id: str, payload: str) -> dict | None:
    """Вернуть сохранённый ответ, если request_id уже есть.
    Поднять IDEMPOTENCY_CONFLICT, если payload отличается."""
    row = conn.execute(
        "SELECT payload, response FROM operations WHERE request_id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    if row["payload"] == payload:
        return json.loads(row["response"])
    raise AppError(409, "IDEMPOTENCY_CONFLICT", "Тот же requestId, другие данные")


def _save_operation(conn: sqlite3.Connection, request_id: str, op_type: str, payload: str, response: dict) -> None:
    conn.execute(
        "INSERT INTO operations (request_id, type, payload, response, created_at) VALUES (?, ?, ?, ?, ?)",
        (request_id, op_type, payload, json.dumps(response), _now()),
    )


# ── Основные операции ─────────────────────────────────────────────


def confirm_order(conn: sqlite3.Connection, request_id: str, raw_items: list) -> dict:
    if not raw_items:
        raise AppError(400, "VALIDATION_ERROR", "Пустой заказ", [{"field": "items", "reason": "at least one item required"}])

    items = _normalize_items(raw_items)
    payload = _make_payload("CONFIRM", None, items)

    conn.execute("BEGIN IMMEDIATE")
    try:
        cached = _check_idempotency(conn, request_id, payload)
        if cached is not None:
            conn.rollback()
            return cached

        # Проверка SKU и остатков
        deficits = []
        for item in items:
            row = conn.execute(
                "SELECT on_hand, reserved FROM products WHERE sku = ?",
                (item["sku"],),
            ).fetchone()
            if row is None:
                raise AppError(400, "VALIDATION_ERROR", f"Неизвестный SKU: {item['sku']}", [{"field": "sku", "reason": f"unknown: {item['sku']}"}])
            available = row["on_hand"] - row["reserved"]
            if available < item["qty"]:
                deficits.append({
                    "sku": item["sku"],
                    "requested": item["qty"],
                    "available": available,
                    "deficit": item["qty"] - available,
                })

        if deficits:
            raise AppError(409, "INSUFFICIENT_STOCK", "Не хватает товара", deficits)

        now = _now()

        # Создать заказ
        cur = conn.execute(
            "INSERT INTO orders (status, created_at) VALUES (?, ?)",
            ("RESERVED", now),
        )
        order_id = cur.lastrowid

        for item in items:
            product = conn.execute("SELECT price FROM products WHERE sku = ?", (item["sku"],)).fetchone()
            conn.execute(
                "INSERT INTO order_items (order_id, sku, ordered, issued, remaining, price) VALUES (?, ?, ?, 0, ?, ?)",
                (order_id, item["sku"], item["qty"], item["qty"], product["price"]),
            )
            conn.execute(
                "UPDATE products SET reserved = reserved + ? WHERE sku = ?",
                (item["qty"], item["sku"]),
            )
            conn.execute(
                "INSERT INTO history (order_id, type, sku, delta_on_hand, delta_reserved, created_at) VALUES (?, 'CONFIRM', ?, 0, ?, ?)",
                (order_id, item["sku"], item["qty"], now),
            )

        order = _build_order(conn, order_id)
        response = {"order": order}
        _save_operation(conn, request_id, "CONFIRM", payload, response)
        conn.commit()
        return response

    except Exception:
        conn.rollback()
        raise


def issue_order(conn: sqlite3.Connection, order_id: int, request_id: str, raw_items: list) -> dict:
    if not raw_items:
        raise AppError(400, "VALIDATION_ERROR", "Пустой список выдачи", [{"field": "items", "reason": "at least one item required"}])

    items = _normalize_items(raw_items)
    payload = _make_payload("ISSUE", order_id, items)

    conn.execute("BEGIN IMMEDIATE")
    try:
        cached = _check_idempotency(conn, request_id, payload)
        if cached is not None:
            conn.rollback()
            return cached

        order_row = conn.execute("SELECT status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if order_row is None:
            raise AppError(404, "ORDER_NOT_FOUND", "Заказ не найден")
        if order_row["status"] not in ("RESERVED", "PARTIALLY_ISSUED"):
            raise AppError(409, "INVALID_STATUS", "Заказ уже выдан или отменён")

        exceeds = []
        for item in items:
            oi = conn.execute(
                "SELECT remaining FROM order_items WHERE order_id = ? AND sku = ?",
                (order_id, item["sku"]),
            ).fetchone()
            if oi is None:
                raise AppError(400, "VALIDATION_ERROR", f"SKU {item['sku']} не в заказе", [{"field": "sku", "reason": f"not in order: {item['sku']}"}])
            if item["qty"] > oi["remaining"]:
                exceeds.append({
                    "sku": item["sku"],
                    "requested": item["qty"],
                    "remaining": oi["remaining"],
                })

        if exceeds:
            raise AppError(409, "ISSUE_EXCEEDS_REMAINING", "Выдают больше остатка по заказу", exceeds)

        now = _now()

        for item in items:
            conn.execute(
                "UPDATE products SET on_hand = on_hand - ?, reserved = reserved - ? WHERE sku = ?",
                (item["qty"], item["qty"], item["sku"]),
            )
            conn.execute(
                "UPDATE order_items SET issued = issued + ?, remaining = remaining - ? WHERE order_id = ? AND sku = ?",
                (item["qty"], item["qty"], order_id, item["sku"]),
            )
            conn.execute(
                "INSERT INTO history (order_id, type, sku, delta_on_hand, delta_reserved, created_at) VALUES (?, 'ISSUE', ?, ?, ?, ?)",
                (order_id, item["sku"], -item["qty"], -item["qty"], now),
            )

        # Определить новый статус
        remaining_total = conn.execute(
            "SELECT SUM(remaining) AS s FROM order_items WHERE order_id = ?",
            (order_id,),
        ).fetchone()["s"]

        new_status = "ISSUED" if remaining_total == 0 else "PARTIALLY_ISSUED"
        conn.execute("UPDATE orders SET status = ? WHERE order_id = ?", (new_status, order_id))

        order = _build_order(conn, order_id)
        response = {"order": order}
        _save_operation(conn, request_id, "ISSUE", payload, response)
        conn.commit()
        return response

    except Exception:
        conn.rollback()
        raise


def cancel_order(conn: sqlite3.Connection, order_id: int, request_id: str) -> dict:
    payload = _make_payload("CANCEL", order_id, None)

    conn.execute("BEGIN IMMEDIATE")
    try:
        cached = _check_idempotency(conn, request_id, payload)
        if cached is not None:
            conn.rollback()
            return cached

        order_row = conn.execute("SELECT status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if order_row is None:
            raise AppError(404, "ORDER_NOT_FOUND", "Заказ не найден")
        if order_row["status"] not in ("RESERVED", "PARTIALLY_ISSUED"):
            raise AppError(409, "INVALID_STATUS", "Заказ уже выдан или отменён")

        now = _now()

        item_rows = conn.execute(
            "SELECT sku, remaining FROM order_items WHERE order_id = ? AND remaining > 0",
            (order_id,),
        ).fetchall()

        for row in item_rows:
            conn.execute(
                "UPDATE products SET reserved = reserved - ? WHERE sku = ?",
                (row["remaining"], row["sku"]),
            )
            conn.execute(
                "INSERT INTO history (order_id, type, sku, delta_on_hand, delta_reserved, created_at) VALUES (?, 'CANCEL', ?, 0, ?, ?)",
                (order_id, row["sku"], -row["remaining"], now),
            )

        conn.execute("UPDATE order_items SET remaining = 0 WHERE order_id = ?", (order_id,))
        conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE order_id = ?", (order_id,))

        order = _build_order(conn, order_id)
        response = {"order": order}
        _save_operation(conn, request_id, "CANCEL", payload, response)
        conn.commit()
        return response

    except Exception:
        conn.rollback()
        raise


def get_products(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT sku, name, price, on_hand, reserved FROM products ORDER BY sku").fetchall()
    result = []
    for r in rows:
        d = _row_to_camel(r)
        d["available"] = r["on_hand"] - r["reserved"]
        result.append(d)
    return result


def get_orders(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT order_id FROM orders ORDER BY order_id").fetchall()
    return [_build_order(conn, r["order_id"]) for r in rows]


def get_history(conn: sqlite3.Connection, order_id: int | None = None, sku: str | None = None) -> list[dict]:
    query = "SELECT id, order_id, type, sku, delta_on_hand, delta_reserved, created_at FROM history WHERE 1=1"
    params: list = []
    if order_id is not None:
        query += " AND order_id = ?"
        params.append(order_id)
    if sku is not None:
        query += " AND sku = ?"
        params.append(sku)
    query += " ORDER BY id"
    rows = conn.execute(query, params).fetchall()
    return [_row_to_camel(r) for r in rows]


def reset_stock(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM history")
        conn.execute("DELETE FROM operations")
        conn.execute("DELETE FROM order_items")
        conn.execute("DELETE FROM orders")
        conn.execute("DELETE FROM products")
        conn.execute("DELETE FROM sqlite_sequence")

        import json as _json
        from pathlib import Path

        seed_path = Path(__file__).parent / "seed.json"
        with open(seed_path, encoding="utf-8") as f:
            items = _json.load(f)
        for item in items:
            conn.execute(
                "INSERT INTO products (sku, name, price, on_hand, reserved) VALUES (?, ?, ?, ?, 0)",
                (item["sku"], item["name"], item["price"], item["onHand"]),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise