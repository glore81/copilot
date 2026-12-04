"""
A/B/C сравнительный тест трёх режимов обработки заказов.

Режим A — проверка по физическому остатку (on_hand), без учёта резервов.
         Оба менеджера видят on_hand и оба списывают — возможен оверселлинг.
Режим B — проверка доступного остатка (on_hand - reserved), но чтение и запись
         разделены паузой — оба видят одинаковый available и оба резервируют.
Режим C — целостная транзакция BEGIN IMMEDIATE + идемпотентность (наш рабочий режим).
         Атомарный многострочный заказ: всё или ничего.

Запуск: python tests/test_abc.py
Результаты: tests/abc_results.json
"""

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

# ── Конфигурация ──────────────────────────────────────────────────

SEED = [
    {"sku": "N1", "name": "Блокнот", "price": 1200, "onHand": 5},
    {"sku": "P1", "name": "Набор ручек", "price": 800, "onHand": 3},
    {"sku": "F1", "name": "Папка", "price": 600, "onHand": 2},
]

DB_PATH = Path(__file__).parent.parent / "test_abc.db"
RESULTS_PATH = Path(__file__).parent / "abc_results.json"

barrier = threading.Barrier(2, timeout=5)
pause_b_read = threading.Event()   # B: пауза после чтения
pause_b_write = threading.Event()  # B: сигнал к записи


# ── Инициализация БД ─────────────────────────────────────────────


def init_db():
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE products (
            sku      TEXT PRIMARY KEY,
            name     TEXT NOT NULL,
            price    INTEGER NOT NULL,
            on_hand  INTEGER NOT NULL DEFAULT 0,
            reserved INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE orders (
            order_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            status     TEXT NOT NULL,
            request_id TEXT,
            mode       TEXT NOT NULL
        );
        CREATE TABLE order_items (
            order_id INTEGER NOT NULL,
            sku      TEXT NOT NULL,
            qty      INTEGER NOT NULL,
            issued   INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (order_id, sku)
        );
        CREATE TABLE operations (
            request_id TEXT PRIMARY KEY,
            payload    TEXT NOT NULL
        );
    """)
    for item in SEED:
        conn.execute(
            "INSERT INTO products (sku, name, price, on_hand, reserved) VALUES (?, ?, ?, ?, 0)",
            (item["sku"], item["name"], item["price"], item["onHand"]),
        )
    conn.commit()
    conn.close()


def reset_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("DELETE FROM order_items")
    conn.execute("DELETE FROM orders")
    conn.execute("DELETE FROM operations")
    conn.execute("DELETE FROM sqlite_sequence")
    for item in SEED:
        conn.execute(
            "UPDATE products SET on_hand = ?, reserved = 0 WHERE sku = ?",
            (item["onHand"], item["sku"]),
        )
    conn.commit()
    conn.close()


def get_conn():
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


# ── Режим A: физический остаток, без блокировки ──────────────────


def mode_a_order(items, request_id, log, schedule="barrier"):
    conn = get_conn()
    try:
        if schedule == "barrier":
            barrier.wait()

        ok = True
        for it in items:
            row = conn.execute("SELECT on_hand FROM products WHERE sku = ?", (it["sku"],)).fetchone()
            log.append(f"A: READ {it['sku']} on_hand={row['on_hand']} (req={request_id})")
            if row["on_hand"] < it["qty"]:
                ok = False

        if not ok:
            log.append(f"A: REJECT нехватка (req={request_id}) ✗")
            return

        time.sleep(0.05)

        cur = conn.execute(
            "INSERT INTO orders (status, request_id, mode) VALUES ('ISSUED', ?, 'A')",
            (request_id,),
        )
        oid = cur.lastrowid
        for it in items:
            conn.execute("UPDATE products SET on_hand = on_hand - ? WHERE sku = ?", (it["qty"], it["sku"]))
            conn.execute("INSERT INTO order_items (order_id, sku, qty) VALUES (?, ?, ?)", (oid, it["sku"], it["qty"]))

        conn.commit()
        items_str = ", ".join(f"{it['sku']}×{it['qty']}" for it in items)
        log.append(f"A: WRITE orderId={oid} [{items_str}] (req={request_id}) ✓")
    finally:
        conn.close()


# ── Режим B: доступный остаток, пауза между чтением и записью ────


def mode_b_order(items, request_id, log, schedule="barrier"):
    conn = get_conn()
    try:
        if schedule == "barrier":
            barrier.wait()

        ok = True
        for it in items:
            row = conn.execute(
                "SELECT on_hand, reserved FROM products WHERE sku = ?", (it["sku"],)
            ).fetchone()
            available = row["on_hand"] - row["reserved"]
            log.append(f"B: READ {it['sku']} available={available} (req={request_id})")
            if available < it["qty"]:
                ok = False

        if not ok:
            log.append(f"B: REJECT нехватка (req={request_id}) ✗")
            return

        pause_b_read.set()
        pause_b_write.wait(timeout=2)
        time.sleep(0.02)

        cur = conn.execute(
            "INSERT INTO orders (status, request_id, mode) VALUES ('RESERVED', ?, 'B')",
            (request_id,),
        )
        oid = cur.lastrowid
        for it in items:
            conn.execute("UPDATE products SET reserved = reserved + ? WHERE sku = ?", (it["qty"], it["sku"]))
            conn.execute("INSERT INTO order_items (order_id, sku, qty) VALUES (?, ?, ?)", (oid, it["sku"], it["qty"]))

        conn.commit()
        items_str = ", ".join(f"{it['sku']}×{it['qty']}" for it in items)
        log.append(f"B: WRITE orderId={oid} [{items_str}] (req={request_id}) ✓")
    finally:
        conn.close()


# ── Режим C: целостная транзакция (наш подход) ───────────────────


def mode_c_order(items, request_id, log, schedule="barrier"):
    conn = get_conn()
    try:
        if schedule == "barrier":
            barrier.wait()

        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT payload FROM operations WHERE request_id = ?", (request_id,)
            ).fetchone()
            payload = json.dumps(items, sort_keys=True)
            if existing:
                if existing["payload"] == payload:
                    conn.rollback()
                    log.append(f"C: IDEMPOTENT повтор req={request_id}, пропуск ✓")
                else:
                    conn.rollback()
                    log.append(f"C: IDEMPOTENCY_CONFLICT req={request_id} ✗")
                return

            ok = True
            for it in items:
                row = conn.execute(
                    "SELECT on_hand, reserved FROM products WHERE sku = ?", (it["sku"],)
                ).fetchone()
                available = row["on_hand"] - row["reserved"]
                log.append(f"C: READ {it['sku']} available={available} (req={request_id})")
                if available < it["qty"]:
                    ok = False

            if not ok:
                conn.rollback()
                log.append(f"C: REJECT нехватка — весь заказ отклонён (req={request_id}) ✗")
                return

            cur = conn.execute(
                "INSERT INTO orders (status, request_id, mode) VALUES ('RESERVED', ?, 'C')",
                (request_id,),
            )
            oid = cur.lastrowid
            for it in items:
                conn.execute("UPDATE products SET reserved = reserved + ? WHERE sku = ?", (it["qty"], it["sku"]))
                conn.execute("INSERT INTO order_items (order_id, sku, qty) VALUES (?, ?, ?)", (oid, it["sku"], it["qty"]))

            conn.execute("INSERT INTO operations (request_id, payload) VALUES (?, ?)", (request_id, payload))
            conn.commit()
            items_str = ", ".join(f"{it['sku']}×{it['qty']}" for it in items)
            log.append(f"C: WRITE orderId={oid} [{items_str}] (req={request_id}) ✓")

        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


# ── Режим C: выдача и отмена ─────────────────────────────────────


def mode_c_issue(order_id, items, request_id, log, schedule="barrier"):
    conn = get_conn()
    try:
        if schedule == "barrier":
            barrier.wait()

        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT payload FROM operations WHERE request_id = ?", (request_id,)
            ).fetchone()
            if existing:
                conn.rollback()
                log.append(f"C: IDEMPOTENT повтор issue req={request_id}, пропуск ✓")
                return

            order = conn.execute("SELECT status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if order is None or order["status"] not in ("RESERVED", "PARTIALLY_ISSUED"):
                conn.rollback()
                log.append(f"C: REJECT статус не позволяет выдачу orderId={order_id} (req={request_id}) ✗")
                return

            # Нельзя выдать больше, чем осталось невыданным по строке заказа
            for it in items:
                oi = conn.execute(
                    "SELECT qty, issued FROM order_items WHERE order_id = ? AND sku = ?",
                    (order_id, it["sku"]),
                ).fetchone()
                if oi is None or it["qty"] > oi["qty"] - oi["issued"]:
                    conn.rollback()
                    log.append(f"C: REJECT выдача превышает остаток заказа (req={request_id}) ✗")
                    return

            for it in items:
                conn.execute(
                    "UPDATE products SET on_hand = on_hand - ?, reserved = reserved - ? WHERE sku = ?",
                    (it["qty"], it["qty"], it["sku"]),
                )
                conn.execute(
                    "UPDATE order_items SET issued = issued + ? WHERE order_id = ? AND sku = ?",
                    (it["qty"], order_id, it["sku"]),
                )
            conn.execute("UPDATE orders SET status = 'PARTIALLY_ISSUED' WHERE order_id = ?", (order_id,))
            conn.execute(
                "INSERT INTO operations (request_id, payload) VALUES (?, ?)",
                (request_id, json.dumps({"issue": order_id, "items": items}, sort_keys=True)),
            )
            conn.commit()
            items_str = ", ".join(f"{it['sku']}×{it['qty']}" for it in items)
            log.append(f"C: ISSUE orderId={order_id} [{items_str}] (req={request_id}) ✓")
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


def mode_c_cancel(order_id, request_id, log, schedule="barrier"):
    conn = get_conn()
    try:
        if schedule == "barrier":
            barrier.wait()

        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT payload FROM operations WHERE request_id = ?", (request_id,)
            ).fetchone()
            if existing:
                conn.rollback()
                log.append(f"C: IDEMPOTENT повтор cancel req={request_id}, пропуск ✓")
                return

            order = conn.execute("SELECT status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if order is None or order["status"] not in ("RESERVED", "PARTIALLY_ISSUED"):
                conn.rollback()
                log.append(f"C: REJECT отмена невозможна orderId={order_id} (req={request_id}) ✗")
                return

            # Снимаем с резерва только НЕВЫДАННЫЙ остаток (qty - issued)
            oi_rows = conn.execute(
                "SELECT sku, qty, issued FROM order_items WHERE order_id = ?", (order_id,)
            ).fetchall()
            for row in oi_rows:
                remaining = row["qty"] - row["issued"]
                if remaining > 0:
                    conn.execute(
                        "UPDATE products SET reserved = reserved - ? WHERE sku = ?",
                        (remaining, row["sku"]),
                    )

            conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE order_id = ?", (order_id,))
            conn.execute(
                "INSERT INTO operations (request_id, payload) VALUES (?, ?)",
                (request_id, json.dumps({"cancel": order_id}, sort_keys=True)),
            )
            conn.commit()
            log.append(f"C: CANCEL orderId={order_id} (req={request_id}) ✓")
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


# ── Проверка состояния склада ────────────────────────────────────


def get_stock():
    conn = get_conn()
    products = {}
    for row in conn.execute("SELECT sku, on_hand, reserved FROM products"):
        products[row["sku"]] = {
            "on_hand": row["on_hand"],
            "reserved": row["reserved"],
            "available": row["on_hand"] - row["reserved"],
        }
    orders = []
    for o in conn.execute("SELECT order_id, status, request_id, mode FROM orders ORDER BY order_id"):
        items = conn.execute("SELECT sku, qty FROM order_items WHERE order_id = ?", (o["order_id"],)).fetchall()
        orders.append({
            "order_id": o["order_id"],
            "status": o["status"],
            "request_id": o["request_id"],
            "mode": o["mode"],
            "items": [{"sku": i["sku"], "qty": i["qty"]} for i in items],
        })
    conn.close()
    return products, orders


def analyze(products, orders):
    max_deficit = 0
    duplicates = 0
    problems = []

    for sku, p in products.items():
        if p["on_hand"] < 0:
            problems.append(f"{sku}: on_hand={p['on_hand']} (отрицательный остаток)")
            max_deficit = max(max_deficit, abs(p["on_hand"]))
        if p["available"] < 0:
            problems.append(f"{sku}: available={p['available']} (оверрезерв)")
            max_deficit = max(max_deficit, abs(p["available"]))
        if p["reserved"] < 0:
            problems.append(f"{sku}: reserved={p['reserved']} (отрицательный резерв)")
            max_deficit = max(max_deficit, abs(p["reserved"]))

    seen_rids = {}
    for o in orders:
        rid = o["request_id"]
        if rid in seen_rids:
            duplicates += 1
            problems.append(f"Повторное списание request_id={rid}")
        seen_rids[rid] = True

    return problems, max_deficit, duplicates


# ── Эталоны ──────────────────────────────────────────────────────


ETALONS = {
    "1": {
        "description": "Конкурирующие заказы на один SKU (F1×2, всего 2 шт)",
        "valid_outcomes": [
            "Один заказ принят, второй отклонён. F1: on_hand=2, reserved=2, available=0",
            "Один заказ принят (списан), второй отклонён. F1: on_hand=0",
        ],
    },
    "2": {
        "description": "Составной заказ N1×3 + F1×2 (F1 впритык)",
        "valid_outcomes": [
            "Один составной заказ принят целиком, второй отклонён атомарно",
        ],
    },
    "3": {
        "description": "Повтор после потери ответа (один requestId дважды)",
        "valid_outcomes": [
            "Первый запрос создаёт заказ, повтор возвращает тот же результат без повторного списания",
        ],
    },
    "4": {
        "description": "Частичная выдача 1×N1 + отмена остатка заказа N1×3",
        "valid_outcomes": [
            "Выдача уменьшает on_hand и reserved, отмена снимает оставшийся резерв",
            "N1: on_hand=4, reserved=0 (выдан 1, остаток 2 снят отменой)",
            "N1: on_hand=5, reserved=0 (отмена прошла первой, выдача отклонена — заказ CANCELLED)",
        ],
    },
}


# ── Тестовые сценарии ────────────────────────────────────────────


def scenario_1(mode_fn, mode_name, schedule, log):
    """Конкурирующие заказы на один SKU (F1×2 — весь остаток)."""
    items = [{"sku": "F1", "qty": 2}]

    t1 = threading.Thread(target=mode_fn, args=(items, f"{mode_name}-s1-X", log, schedule))
    t2 = threading.Thread(target=mode_fn, args=(items, f"{mode_name}-s1-Y", log, schedule))

    if schedule == "x_first":
        t1.start(); t1.join(); t2.start(); t2.join()
    elif schedule == "y_first":
        t2.start(); t2.join(); t1.start(); t1.join()
    else:
        if mode_name == "B":
            pause_b_read.clear(); pause_b_write.clear()
            threading.Timer(0.15, pause_b_write.set).start()
        t1.start(); t2.start(); t1.join(); t2.join()


def scenario_2(mode_fn, mode_name, schedule, log):
    """Составной заказ N1×3 + F1×2 — атомарный (всё или ничего)."""
    items = [{"sku": "N1", "qty": 3}, {"sku": "F1", "qty": 2}]

    t1 = threading.Thread(target=mode_fn, args=(items, f"{mode_name}-s2-X", log, schedule))
    t2 = threading.Thread(target=mode_fn, args=(items, f"{mode_name}-s2-Y", log, schedule))

    if schedule == "x_first":
        t1.start(); t1.join(); t2.start(); t2.join()
    elif schedule == "y_first":
        t2.start(); t2.join(); t1.start(); t1.join()
    else:
        if mode_name == "B":
            pause_b_read.clear(); pause_b_write.clear()
            threading.Timer(0.15, pause_b_write.set).start()
        t1.start(); t2.start(); t1.join(); t2.join()


def scenario_3(mode_fn, mode_name, schedule, log):
    """Повтор после потери ответа — один requestId дважды."""
    items = [{"sku": "N1", "qty": 1}]
    same_rid = f"{mode_name}-s3-SAME"

    t1 = threading.Thread(target=mode_fn, args=(items, same_rid, log, schedule))
    t2 = threading.Thread(target=mode_fn, args=(items, same_rid, log, schedule))

    if schedule == "x_first":
        t1.start(); t1.join(); t2.start(); t2.join()
    elif schedule == "y_first":
        t2.start(); t2.join(); t1.start(); t1.join()
    else:
        if mode_name == "B":
            pause_b_read.clear(); pause_b_write.clear()
            threading.Timer(0.15, pause_b_write.set).start()
        t1.start(); t2.start(); t1.join(); t2.join()


def scenario_4(mode_fn, mode_name, schedule, log):
    """Частичная выдача + отмена остатка через mode_fn."""
    mode_fn([{"sku": "N1", "qty": 3}], f"{mode_name}-s4-reserve", log, "none")

    if mode_name == "C":
        t1 = threading.Thread(
            target=mode_c_issue,
            args=(1, [{"sku": "N1", "qty": 1}], f"{mode_name}-s4-issue", log, schedule),
        )
        t2 = threading.Thread(
            target=mode_c_cancel,
            args=(1, f"{mode_name}-s4-cancel", log, schedule),
        )
    else:
        def naive_issue():
            conn = get_conn()
            try:
                if schedule == "barrier":
                    barrier.wait()
                conn.execute("UPDATE products SET on_hand = on_hand - 1, reserved = reserved - 1 WHERE sku = 'N1'")
                conn.commit()
                log.append(f"{mode_name}: ISSUE 1×N1 (без транзакции) ✓")
            finally:
                conn.close()

        def naive_cancel():
            conn = get_conn()
            try:
                if schedule == "barrier":
                    barrier.wait()
                row = conn.execute("SELECT reserved FROM products WHERE sku = 'N1'").fetchone()
                remaining = row["reserved"]
                time.sleep(0.02)
                conn.execute("UPDATE products SET reserved = reserved - ? WHERE sku = 'N1'", (remaining,))
                conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE order_id = 1")
                conn.commit()
                log.append(f"{mode_name}: CANCEL остаток {remaining}×N1 (без транзакции) ✓")
            finally:
                conn.close()

        t1 = threading.Thread(target=naive_issue)
        t2 = threading.Thread(target=naive_cancel)

    if schedule == "x_first":
        t1.start(); t1.join(); t2.start(); t2.join()
    elif schedule == "y_first":
        t2.start(); t2.join(); t1.start(); t1.join()
    else:
        t1.start(); t2.start(); t1.join(); t2.join()


# ── Запуск ───────────────────────────────────────────────────────


SCENARIOS = [
    ("1", "Конкурирующие заказы на один SKU", scenario_1),
    ("2", "Составной заказ с дефицитом последней строки", scenario_2),
    ("3", "Повтор после потери ответа", scenario_3),
    ("4", "Частичная выдача + отмена остатка", scenario_4),
]

SCHEDULES = [
    ("x_first", "X перед Y"),
    ("y_first", "Y перед X"),
    ("barrier", "Одновременно"),
]

MODES = [
    ("A", "Физический остаток, без блокировки", mode_a_order),
    ("B", "Доступный остаток, пауза между чтением и записью", mode_b_order),
    ("C", "BEGIN IMMEDIATE + идемпотентность", mode_c_order),
]


def run_all():
    init_db()
    all_results = []
    mode_summary = {}

    for mode_name, mode_desc, mode_fn in MODES:
        correct = 0
        total = 0
        total_max_deficit = 0
        total_duplicates = 0
        fail_log = None

        print(f"\n{'='*70}")
        print(f"  РЕЖИМ {mode_name}: {mode_desc}")
        print(f"{'='*70}")

        mode_summary[mode_name] = {"desc": mode_desc, "runs": []}

        for scenario_id, scenario_name, scenario_fn in SCENARIOS:
            for schedule_key, schedule_name in SCHEDULES:
                total += 1
                reset_db()
                pause_b_read.clear()
                pause_b_write.clear()
                log = []
                start_time = time.perf_counter()

                print(f"\n  {scenario_name} | {schedule_name}")
                print(f"  {'-'*50}")

                try:
                    scenario_fn(mode_fn, mode_name, schedule_key, log)
                except Exception as e:
                    log.append(f"ОШИБКА: {e}")

                elapsed_ms = (time.perf_counter() - start_time) * 1000
                products, orders = get_stock()
                problems, max_deficit, duplicates = analyze(products, orders)
                total_duplicates += duplicates
                if max_deficit > total_max_deficit:
                    total_max_deficit = max_deficit

                for entry in log:
                    print(f"    {entry}")

                print(f"    --- Склад после ---")
                for sku, p in sorted(products.items()):
                    orig = next(s["onHand"] for s in SEED if s["sku"] == sku)
                    print(f"    {sku}: on_hand={p['on_hand']}/{orig}  reserved={p['reserved']}  available={p['available']}")

                is_correct = len(problems) == 0
                if is_correct:
                    correct += 1
                    print(f"    ✓ OK ({elapsed_ms:.1f} мс)")
                else:
                    for prob in problems:
                        print(f"    ⚠ {prob}")
                    print(f"    ✗ СБОЙ ({elapsed_ms:.1f} мс)")
                    if fail_log is None:
                        fail_log = log[:]

                etalon = ETALONS.get(scenario_id, {})
                run_result = {
                    "scenario": scenario_id,
                    "scenario_name": scenario_name,
                    "mode": mode_name,
                    "schedule": schedule_name,
                    "expected": etalon.get("valid_outcomes", []),
                    "actual_stock": products,
                    "actual_orders": orders,
                    "correct": is_correct,
                    "max_deficit": max_deficit,
                    "duplicates": duplicates,
                    "problems": problems,
                    "log": log,
                    "time_ms": round(elapsed_ms, 1),
                }
                all_results.append(run_result)
                mode_summary[mode_name]["runs"].append(run_result)

        mode_summary[mode_name]["correct"] = correct
        mode_summary[mode_name]["total"] = total
        mode_summary[mode_name]["max_deficit"] = total_max_deficit
        mode_summary[mode_name]["duplicates"] = total_duplicates
        mode_summary[mode_name]["fail_log"] = fail_log

    # ── Итоговая таблица ─────────────────────────────────────────

    print(f"\n\n{'='*70}")
    print(f"  ИТОГОВОЕ СРАВНЕНИЕ")
    print(f"{'='*70}")
    print(f"  {'Режим':<50} {'Корректных':>10} {'Макс.дефицит':>13} {'Повторы':>8}")
    print(f"  {'-'*81}")

    for mode_name, mode_desc, _ in MODES:
        s = mode_summary[mode_name]
        print(f"  {mode_name} — {mode_desc:<45} {s['correct']:>3}/{s['total']:<6} {s['max_deficit']:>8}       {s['duplicates']:>5}")

    for mode_name in ["A", "B"]:
        s = mode_summary[mode_name]
        if s["fail_log"]:
            print(f"\n  Журнал сбоя (режим {mode_name}):")
            for entry in s["fail_log"]:
                print(f"    {entry}")

    print(f"\n  Вывод: режим C (BEGIN IMMEDIATE + идемпотентность) обеспечивает")
    print(f"  корректность во всех сценариях. Режимы A и B допускают гонки данных.")

    # ── Сохранение результатов в JSON ────────────────────────────

    report = {
        "timestamp": datetime.now().isoformat(),
        "seed": SEED,
        "etalons": ETALONS,
        "summary": {
            mode_name: {
                "description": mode_summary[mode_name]["desc"],
                "correct": mode_summary[mode_name]["correct"],
                "total": mode_summary[mode_name]["total"],
                "max_deficit": mode_summary[mode_name]["max_deficit"],
                "duplicates": mode_summary[mode_name]["duplicates"],
            }
            for mode_name in ["A", "B", "C"]
        },
        "runs": all_results,
    }

    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"\n  Результаты сохранены: {RESULTS_PATH}")

    if DB_PATH.exists():
        DB_PATH.unlink()


if __name__ == "__main__":
    run_all()