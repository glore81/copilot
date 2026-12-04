# Warehouse Management System

Система управления складом канцелярских товаров. Хакатон Co-Pilot Student League Final — кейс BusinessTech.

## Команда

- **Темкешев Алдияр Қанатұлы** — Backend
- **Кенжебулатова Аружан Нурбековна** — Frontend

## Стек

- **Backend:** Python 3.12, FastAPI, SQLite
- **Frontend:** HTML, CSS, JavaScript (без фреймворков)

## API

| Метод | Эндпоинт | Описание |
|-------|----------|----------|
| GET | /api/products | Список товаров на складе |
| GET | /api/orders | Список всех заказов |
| GET | /api/history | История операций (фильтр: ?orderId=, ?sku=) |
| POST | /api/orders | Создать заказ (резервирование) |
| POST | /api/orders/{id}/issue | Выдать товары по заказу |
| POST | /api/orders/{id}/cancel | Отменить заказ |
| POST | /api/reset | Сброс данных к seed.json |

Документация Swagger: http://127.0.0.1:8000/docs

## Ключевые решения

- **Идемпотентность** — каждый запрос содержит `requestId`. Повтор с тем же телом возвращает кэшированный ответ, с другим телом — ошибку `IDEMPOTENCY_CONFLICT`
- **Конкурентность** — все операции записи в `BEGIN IMMEDIATE` транзакции (SQLite)
- **Целостность** — CHECK-constraint на уровне БД: `reserved >= 0 AND on_hand >= reserved`
- **Статусы заказов** — RESERVED → PARTIALLY_ISSUED → ISSUED; или RESERVED/PARTIALLY_ISSUED → CANCELLED
- **Разделение данных и логики** — seed.json можно заменить без изменения кода

## Запуск

```bash
# 1. Установить зависимости
pip install fastapi uvicorn

# 2. Запустить сервер
uvicorn backend.main:app --reload

# 3. Открыть в браузере
http://127.0.0.1:8000
```

## Структура проекта
```
copilot/
├── backend/
│   ├── main.py        # FastAPI маршруты (7 эндпоинтов)
│   ├── service.py     # Бизнес-логика (заказы, выдача, отмена)
│   ├── db.py          # Подключение к SQLite, схема БД
│   └── seed.json      # Начальные данные склада
├── frontend/
│   ├── index.html     # Главная страница
│   ├── style.css      # Стили
│   ├── app.js         # Логика интерфейса
│   └── api.js         # API-клиент
└── README.md
```
