"""
Автотесты для Warehouse Management System.
Запуск: pytest tests/test_api.py -v
"""

import threading
from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)


def reset():
    """Сброс данных перед каждым тестом."""
    client.post("/api/reset")


# ── Основной сценарий ────────────────────────────────────────────


def test_create_order():
    reset()
    r = client.post("/api/orders", json={"requestId": "c1", "items": [{"sku": "N1", "qty": 2}]})
    assert r.status_code == 200
    data = r.json()
    assert data["order"]["status"] == "RESERVED"
    assert data["order"]["orderId"] == 1


def test_issue_partial():
    reset()
    client.post("/api/orders", json={"requestId": "ip1", "items": [{"sku": "N1", "qty": 3}]})
    r = client.post("/api/orders/1/issue", json={"requestId": "ip2", "items": [{"sku": "N1", "qty": 1}]})
    assert r.status_code == 200
    assert r.json()["order"]["status"] == "PARTIALLY_ISSUED"


def test_issue_full():
    reset()
    client.post("/api/orders", json={"requestId": "if1", "items": [{"sku": "N1", "qty": 2}]})
    r = client.post("/api/orders/1/issue", json={"requestId": "if2", "items": [{"sku": "N1", "qty": 2}]})
    assert r.status_code == 200
    assert r.json()["order"]["status"] == "ISSUED"


def test_cancel_order():
    reset()
    client.post("/api/orders", json={"requestId": "cn1", "items": [{"sku": "N1", "qty": 2}]})
    r = client.post("/api/orders/1/cancel", json={"requestId": "cn2"})
    assert r.status_code == 200
    assert r.json()["order"]["status"] == "CANCELLED"


def test_cancel_releases_reserved():
    reset()
    client.post("/api/orders", json={"requestId": "cr1", "items": [{"sku": "N1", "qty": 3}]})
    client.post("/api/orders/1/cancel", json={"requestId": "cr2"})
    r = client.get("/api/products")
    products = {p["sku"]: p for p in r.json()["products"]}
    assert products["N1"]["reserved"] == 0
    assert products["N1"]["available"] == 5


# ── Идемпотентность ──────────────────────────────────────────────


def test_idempotency_same_payload():
    reset()
    r1 = client.post("/api/orders", json={"requestId": "idem1", "items": [{"sku": "N1", "qty": 1}]})
    r2 = client.post("/api/orders", json={"requestId": "idem1", "items": [{"sku": "N1", "qty": 1}]})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == r2.json()


def test_idempotency_different_payload():
    reset()
    client.post("/api/orders", json={"requestId": "idem2", "items": [{"sku": "N1", "qty": 1}]})
    r = client.post("/api/orders", json={"requestId": "idem2", "items": [{"sku": "P1", "qty": 1}]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_idempotency_issue():
    reset()
    client.post("/api/orders", json={"requestId": "ii1", "items": [{"sku": "N1", "qty": 2}]})
    r1 = client.post("/api/orders/1/issue", json={"requestId": "ii2", "items": [{"sku": "N1", "qty": 1}]})
    r2 = client.post("/api/orders/1/issue", json={"requestId": "ii2", "items": [{"sku": "N1", "qty": 1}]})
    assert r1.json() == r2.json()
    products = {p["sku"]: p for p in client.get("/api/products").json()["products"]}
    assert products["N1"]["onHand"] == 4  # списалось только 1 раз


# ── Валидация ────────────────────────────────────────────────────


def test_empty_items():
    reset()
    r = client.post("/api/orders", json={"requestId": "ve1", "items": []})
    assert r.status_code == 400


def test_qty_zero():
    reset()
    r = client.post("/api/orders", json={"requestId": "vq1", "items": [{"sku": "N1", "qty": 0}]})
    assert r.status_code == 400


def test_qty_negative():
    reset()
    r = client.post("/api/orders", json={"requestId": "vn1", "items": [{"sku": "N1", "qty": -5}]})
    assert r.status_code == 400


def test_unknown_sku():
    reset()
    r = client.post("/api/orders", json={"requestId": "vu1", "items": [{"sku": "ZZZ", "qty": 1}]})
    assert r.status_code == 400
    assert "ZZZ" in r.json()["error"]["message"]


def test_missing_request_id():
    reset()
    r = client.post("/api/orders", json={"items": [{"sku": "N1", "qty": 1}]})
    assert r.status_code == 400


# ── Статусы и переходы ───────────────────────────────────────────


def test_issue_from_issued():
    reset()
    client.post("/api/orders", json={"requestId": "si1", "items": [{"sku": "N1", "qty": 1}]})
    client.post("/api/orders/1/issue", json={"requestId": "si2", "items": [{"sku": "N1", "qty": 1}]})
    r = client.post("/api/orders/1/issue", json={"requestId": "si3", "items": [{"sku": "N1", "qty": 1}]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATUS"


def test_cancel_issued():
    reset()
    client.post("/api/orders", json={"requestId": "ci1", "items": [{"sku": "N1", "qty": 1}]})
    client.post("/api/orders/1/issue", json={"requestId": "ci2", "items": [{"sku": "N1", "qty": 1}]})
    r = client.post("/api/orders/1/cancel", json={"requestId": "ci3"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATUS"


def test_cancel_already_cancelled():
    reset()
    client.post("/api/orders", json={"requestId": "cc1", "items": [{"sku": "N1", "qty": 1}]})
    client.post("/api/orders/1/cancel", json={"requestId": "cc2"})
    r = client.post("/api/orders/1/cancel", json={"requestId": "cc3"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATUS"


def test_order_not_found():
    reset()
    r = client.post("/api/orders/999/issue", json={"requestId": "nf1", "items": [{"sku": "N1", "qty": 1}]})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ORDER_NOT_FOUND"


# ── Лимиты выдачи ───────────────────────────────────────────────


def test_issue_exceeds_remaining():
    reset()
    client.post("/api/orders", json={"requestId": "ie1", "items": [{"sku": "N1", "qty": 2}]})
    r = client.post("/api/orders/1/issue", json={"requestId": "ie2", "items": [{"sku": "N1", "qty": 5}]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "ISSUE_EXCEEDS_REMAINING"


def test_issue_sku_not_in_order():
    reset()
    client.post("/api/orders", json={"requestId": "in1", "items": [{"sku": "N1", "qty": 1}]})
    r = client.post("/api/orders/1/issue", json={"requestId": "in2", "items": [{"sku": "F1", "qty": 1}]})
    assert r.status_code == 400


# ── Остатки склада ───────────────────────────────────────────────


def test_insufficient_stock():
    reset()
    r = client.post("/api/orders", json={"requestId": "is1", "items": [{"sku": "N1", "qty": 100}]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INSUFFICIENT_STOCK"


def test_stock_after_issue():
    reset()
    client.post("/api/orders", json={"requestId": "sa1", "items": [{"sku": "N1", "qty": 2}]})
    client.post("/api/orders/1/issue", json={"requestId": "sa2", "items": [{"sku": "N1", "qty": 1}]})
    products = {p["sku"]: p for p in client.get("/api/products").json()["products"]}
    assert products["N1"]["onHand"] == 4
    assert products["N1"]["reserved"] == 1
    assert products["N1"]["available"] == 3


# ── История ──────────────────────────────────────────────────────


def test_history_created():
    reset()
    client.post("/api/orders", json={"requestId": "h1", "items": [{"sku": "N1", "qty": 1}]})
    r = client.get("/api/history")
    history = r.json()["history"]
    assert len(history) == 1
    assert history[0]["type"] == "CONFIRM"
    assert history[0]["deltaReserved"] == 1


def test_history_filter_by_sku():
    reset()
    client.post("/api/orders", json={"requestId": "hf1", "items": [{"sku": "N1", "qty": 1}, {"sku": "P1", "qty": 1}]})
    r = client.get("/api/history?sku=N1")
    history = r.json()["history"]
    assert all(h["sku"] == "N1" for h in history)


# ── Сброс ────────────────────────────────────────────────────────


def test_reset():
    reset()
    client.post("/api/orders", json={"requestId": "rs1", "items": [{"sku": "N1", "qty": 1}]})
    client.post("/api/reset")
    orders = client.get("/api/orders").json()["orders"]
    assert len(orders) == 0
    products = {p["sku"]: p for p in client.get("/api/products").json()["products"]}
    assert products["N1"]["onHand"] == 5
    assert products["N1"]["reserved"] == 0


def test_reset_clears_history():
    reset()
    client.post("/api/orders", json={"requestId": "rh1", "items": [{"sku": "N1", "qty": 1}]})
    client.post("/api/reset")
    history = client.get("/api/history").json()["history"]
    assert len(history) == 0


# ── Конкурентность (гонка) ───────────────────────────────────────


def test_concurrent_orders():
    """Два одновременных заказа на последний товар — ровно один должен пройти."""
    reset()
    results = []

    def make_order(rid):
        r = client.post("/api/orders", json={"requestId": rid, "items": [{"sku": "F1", "qty": 2}]})
        results.append(r.status_code)

    t1 = threading.Thread(target=make_order, args=("race1",))
    t2 = threading.Thread(target=make_order, args=("race2",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    success = results.count(200)
    fail = results.count(409)
    assert success == 1, f"Ровно один заказ должен пройти, прошло {success}"
    assert fail == 1, f"Ровно один должен получить ошибку, получили {fail}"

    # Проверить что склад не сломался
    products = {p["sku"]: p for p in client.get("/api/products").json()["products"]}
    assert products["F1"]["onHand"] == 2
    assert products["F1"]["reserved"] == 2
    assert products["F1"]["available"] == 0