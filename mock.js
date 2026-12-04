// ДЕМО-РЕЖИМ: временная замена сервера, пока бэкенд не готов. Данные лежат в браузере.
const SEED = () => ({
  products: [["N1", "Блокнот", 1200, 5], ["P1", "Набор ручек", 800, 3], ["F1", "Папка", 600, 2]]
    .map(([sku, name, price, onHand]) => ({ sku, name, price, onHand, reserved: 0 })),
  orders: [], history: [], operations: {}
});
let memory = null;
function loadDb() {
  try { return JSON.parse(localStorage.getItem("sklad")) || memory || SEED(); }
  catch { return memory || SEED(); }
}
function saveDb(db) { memory = db; try { localStorage.setItem("sklad", JSON.stringify(db)); } catch {} }
const fail = (code, message, details = []) => { throw { code, message, details }; };

async function mockRequest(url, body) {
  const db = loadDb();
  const [path, query] = url.split("?");
  const products = () => db.products.map(p => ({ ...p, available: p.onHand - p.reserved }));
  if (body === undefined) {
    if (path === "/api/products") return { products: products() };
    if (path === "/api/orders") return { orders: db.orders };
    const f = new URLSearchParams(query);
    return { history: db.history.filter(h => (!f.get("sku") || h.sku === f.get("sku")) &&
      (!f.get("orderId") || String(h.orderId) === f.get("orderId"))) };
  }
  if (path === "/api/reset") { saveDb(SEED()); return { ok: true }; }

  const [, , , id, action] = path.split("/");
  const type = !id ? "CONFIRM" : action === "issue" ? "ISSUE" : "CANCEL";
  let items = null;
  if (body.items) {
    const sum = {};
    for (const i of body.items) {
      if (!Number.isInteger(i.qty) || i.qty <= 0) fail("VALIDATION_ERROR", `${i.sku}: количество должно быть целым числом больше 0`);
      sum[i.sku] = (sum[i.sku] || 0) + i.qty;
    }
    items = Object.keys(sum).sort().map(sku => ({ sku, qty: sum[sku] }));
  }
  if (type !== "CANCEL" && !items?.length) fail("VALIDATION_ERROR", "Добавьте хотя бы одну позицию");
  const payload = JSON.stringify([type, id || null, items]);
  const old = db.operations[body.requestId];
  if (old) return old.payload === payload ? old.response : fail("IDEMPOTENCY_CONFLICT", "Этот ключ уже использован для других данных");

  const find = sku => db.products.find(p => p.sku === sku) || fail("VALIDATION_ERROR", "Неизвестный товар " + sku);
  const now = new Date().toISOString();
  const move = (orderId, sku, deltaOnHand, deltaReserved) => {
    const p = find(sku); p.onHand += deltaOnHand; p.reserved += deltaReserved;
    db.history.unshift({ id: db.history.length + 1, orderId, type, sku, deltaOnHand, deltaReserved, createdAt: now });
  };
  let order;
  if (type === "CONFIRM") {
    const short = items.map(i => { const p = find(i.sku), a = p.onHand - p.reserved; return { sku: i.sku, requested: i.qty, available: a, deficit: i.qty - a }; })
      .filter(d => d.deficit > 0);
    if (short.length) fail("INSUFFICIENT_STOCK", "Не хватает товара", short);
    order = { orderId: db.orders.length + 1, status: "RESERVED", createdAt: now,
      items: items.map(i => ({ sku: i.sku, ordered: i.qty, issued: 0, remaining: i.qty, price: find(i.sku).price })) };
    order.total = order.items.reduce((s, i) => s + i.ordered * i.price, 0);
    db.orders.unshift(order);
    order.items.forEach(i => move(order.orderId, i.sku, 0, i.ordered));
  } else {
    order = db.orders.find(o => String(o.orderId) === id) || fail("ORDER_NOT_FOUND", "Заказ не найден");
    if (["ISSUED", "CANCELLED"].includes(order.status)) fail("INVALID_STATUS", "Заказ уже закрыт");
    if (type === "CANCEL") {
      order.items.filter(i => i.remaining).forEach(i => { move(order.orderId, i.sku, 0, -i.remaining); i.remaining = 0; });
      order.status = "CANCELLED";
    } else {
      const line = sku => order.items.find(i => i.sku === sku);
      const over = items.filter(i => i.qty > (line(i.sku)?.remaining || 0))
        .map(i => ({ sku: i.sku, requested: i.qty, remaining: line(i.sku)?.remaining || 0 }));
      if (over.length) fail("ISSUE_EXCEEDS_REMAINING", "Выдаётся больше, чем осталось по заказу", over);
      items.forEach(i => { line(i.sku).issued += i.qty; line(i.sku).remaining -= i.qty; move(order.orderId, i.sku, -i.qty, -i.qty); });
      order.status = order.items.some(i => i.remaining) ? "PARTIALLY_ISSUED" : "ISSUED";
    }
  }
  const response = JSON.parse(JSON.stringify({ order }));
  db.operations[body.requestId] = { payload, response };
  saveDb(db);
  return response;
}