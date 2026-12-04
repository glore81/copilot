"""
main.py — маршруты FastAPI.
Запуск: uvicorn backend.main:app --reload
"""

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.db import get_db, init_db, seed_db
from backend.service import (
    AppError,
    _build_order,
    cancel_order,
    confirm_order,
    get_history,
    get_orders,
    get_products,
    issue_order,
    reset_stock,
)

# ── Логирование ─────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-7s │ %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("warehouse")


# ── Pydantic-модели запросов ──────────────────────────────────────


class ItemIn(BaseModel):
    sku: str
    qty: int = Field(gt=0)


class CreateOrderBody(BaseModel):
    requestId: str  # noqa: N815
    items: list[ItemIn]


class IssueOrderBody(BaseModel):
    requestId: str  # noqa: N815
    items: list[ItemIn]


class CancelOrderBody(BaseModel):
    requestId: str  # noqa: N815


# ── Приложение ────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Инициализация базы данных...")
    init_db()
    seed_db()
    logger.info("Сервер запущен и готов к работе")
    yield
    logger.info("Сервер остановлен")


app = FastAPI(lifespan=lifespan)


# ── Обработка ошибок ──────────────────────────────────────────────


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    logger.warning("  ✗ %s — %s", exc.code, exc.message)
    return JSONResponse(
        status_code=exc.status,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = []
    for err in exc.errors():
        field = ".".join(str(loc) for loc in err["loc"] if loc != "body")
        details.append({"field": field, "reason": err["msg"]})
    return JSONResponse(
        status_code=400,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Неверный ввод",
                "details": details,
            }
        },
    )


# ── Маршруты ──────────────────────────────────────────────────────


@app.get("/api/products")
def api_get_products() -> dict[str, Any]:
    logger.info("GET  /api/products")
    start = time.perf_counter()
    conn = get_db()
    try:
        result = {"products": get_products(conn)}
        ms = (time.perf_counter() - start) * 1000
        logger.info("  ✓ %d товаров (%.1f мс)", len(result["products"]), ms)
        return result
    finally:
        conn.close()


@app.get("/api/orders")
def api_get_orders() -> dict[str, Any]:
    logger.info("GET  /api/orders")
    start = time.perf_counter()
    conn = get_db()
    try:
        result = {"orders": get_orders(conn)}
        ms = (time.perf_counter() - start) * 1000
        logger.info("  ✓ %d заказов (%.1f мс)", len(result["orders"]), ms)
        return result
    finally:
        conn.close()


@app.get("/api/orders/{order_id}")
def api_get_order(order_id: int) -> dict[str, Any]:
    logger.info("GET  /api/orders/%d", order_id)
    start = time.perf_counter()
    conn = get_db()
    try:
        order = _build_order(conn, order_id)
        ms = (time.perf_counter() - start) * 1000
        logger.info("  ✓ orderId=%d  status=%s (%.1f мс)", order["orderId"], order["status"], ms)
        return {"order": order}
    finally:
        conn.close()


@app.get("/api/history")
def api_get_history(
    orderId: int | None = Query(None),  # noqa: N803
    sku: str | None = Query(None),
) -> dict[str, Any]:
    filters = []
    if orderId is not None:
        filters.append(f"orderId={orderId}")
    if sku is not None:
        filters.append(f"sku={sku}")
    logger.info("GET  /api/history %s", " ".join(filters) if filters else "(все)")
    start = time.perf_counter()
    conn = get_db()
    try:
        result = {"history": get_history(conn, order_id=orderId, sku=sku)}
        ms = (time.perf_counter() - start) * 1000
        logger.info("  ✓ %d записей (%.1f мс)", len(result["history"]), ms)
        return result
    finally:
        conn.close()


@app.post("/api/orders")
def api_create_order(body: CreateOrderBody) -> dict[str, Any]:
    items_str = ", ".join(f"{i.sku}×{i.qty}" for i in body.items)
    logger.info("POST /api/orders  requestId=%s  items=[%s]", body.requestId, items_str)
    start = time.perf_counter()
    conn = get_db()
    try:
        result = confirm_order(conn, body.requestId, [item.model_dump() for item in body.items])
        ms = (time.perf_counter() - start) * 1000
        order = result["order"]
        logger.info("  ✓ orderId=%d  status=%s  total=%d тг (%.1f мс)",
                     order["orderId"], order["status"], order["total"], ms)
        return result
    finally:
        conn.close()


@app.post("/api/orders/{order_id}/issue")
def api_issue_order(order_id: int, body: IssueOrderBody) -> dict[str, Any]:
    items_str = ", ".join(f"{i.sku}×{i.qty}" for i in body.items)
    logger.info("POST /api/orders/%d/issue  requestId=%s  items=[%s]", order_id, body.requestId, items_str)
    start = time.perf_counter()
    conn = get_db()
    try:
        result = issue_order(conn, order_id, body.requestId, [item.model_dump() for item in body.items])
        ms = (time.perf_counter() - start) * 1000
        order = result["order"]
        logger.info("  ✓ orderId=%d  status=%s (%.1f мс)", order["orderId"], order["status"], ms)
        return result
    finally:
        conn.close()


@app.post("/api/orders/{order_id}/cancel")
def api_cancel_order(order_id: int, body: CancelOrderBody) -> dict[str, Any]:
    logger.info("POST /api/orders/%d/cancel  requestId=%s", order_id, body.requestId)
    start = time.perf_counter()
    conn = get_db()
    try:
        result = cancel_order(conn, order_id, body.requestId)
        ms = (time.perf_counter() - start) * 1000
        logger.info("  ✓ orderId=%d  status=CANCELLED (%.1f мс)", order_id, ms)
        return result
    finally:
        conn.close()


@app.post("/api/reset")
def api_reset() -> dict[str, Any]:
    logger.info("POST /api/reset")
    start = time.perf_counter()
    conn = get_db()
    try:
        reset_stock(conn)
        ms = (time.perf_counter() - start) * 1000
        logger.info("  ✓ База сброшена, данные загружены из seed.json (%.1f мс)", ms)
        return {"ok": True}
    finally:
        conn.close()


# ── Статика (фронтенд) ───────────────────────────────────────────

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")