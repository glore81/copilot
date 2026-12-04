"""
main.py — маршруты FastAPI.
Запуск: uvicorn backend.main:app --reload
"""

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
    cancel_order,
    confirm_order,
    get_history,
    get_orders,
    get_products,
    issue_order,
    reset_stock,
)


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
    init_db()
    seed_db()
    yield


app = FastAPI(lifespan=lifespan)


# ── Обработка ошибок ──────────────────────────────────────────────


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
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
    conn = get_db()
    try:
        return {"products": get_products(conn)}
    finally:
        conn.close()


@app.get("/api/orders")
def api_get_orders() -> dict[str, Any]:
    conn = get_db()
    try:
        return {"orders": get_orders(conn)}
    finally:
        conn.close()


@app.get("/api/history")
def api_get_history(
    orderId: int | None = Query(None),  # noqa: N803
    sku: str | None = Query(None),
) -> dict[str, Any]:
    conn = get_db()
    try:
        return {"history": get_history(conn, order_id=orderId, sku=sku)}
    finally:
        conn.close()


@app.post("/api/orders")
def api_create_order(body: CreateOrderBody) -> dict[str, Any]:
    conn = get_db()
    try:
        return confirm_order(conn, body.requestId, [item.model_dump() for item in body.items])
    finally:
        conn.close()


@app.post("/api/orders/{order_id}/issue")
def api_issue_order(order_id: int, body: IssueOrderBody) -> dict[str, Any]:
    conn = get_db()
    try:
        return issue_order(conn, order_id, body.requestId, [item.model_dump() for item in body.items])
    finally:
        conn.close()


@app.post("/api/orders/{order_id}/cancel")
def api_cancel_order(order_id: int, body: CancelOrderBody) -> dict[str, Any]:
    conn = get_db()
    try:
        return cancel_order(conn, order_id, body.requestId)
    finally:
        conn.close()


@app.post("/api/reset")
def api_reset() -> dict[str, Any]:
    conn = get_db()
    try:
        reset_stock(conn)
        return {"ok": True}
    finally:
        conn.close()


# ── Статика (фронтенд) ───────────────────────────────────────────

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")