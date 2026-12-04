const state = { products: [], orders: [], history: [], draftItems: [], pendingRequest: null, isLoading: false, error: null };
const $ = id => document.getElementById(id);
const esc = v => String(v).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const STATUS = { RESERVED: "В резерве", PARTIALLY_ISSUED: "Выдан частично", ISSUED: "Выдан", CANCELLED: "Отменён" };
const TYPE = { CONFIRM: "Резерв", ISSUE: "Выдача", CANCEL: "Отмена" };
const money = n => n.toLocaleString("ru-RU") + " тг";
const product = sku => state.products.find(p => p.sku === sku);
const name = sku => esc(product(sku)?.name || sku);

async function loadAll() {
  try {
    const sku = $("history-sku").value;
    const [p, o, h] = await Promise.all([getProducts(), getOrders(), getHistory(sku ? { sku } : {})]);
    Object.assign(state, { products: p.products, orders: o.orders, history: h.history });
    renderProducts(); renderDraft(); renderOrders(); renderHistory();
  } catch (e) { showError({ message: "Не удалось загрузить данные. Проверьте сервер.", details: [] }); }
}

function renderProducts() {
  $("products-table").innerHTML = "<tr><th>SKU</th><th>Товар</th><th>Цена</th><th>На складе</th><th>В резерве</th><th>Доступно</th><th>Занято</th></tr>" +
    state.products.map(p => `<tr><td>${esc(p.sku)}</td><td>${esc(p.name)}</td><td>${money(p.price)}</td><td>${p.onHand}</td><td>${p.reserved}</td>
    <td><b>${p.available}</b></td><td><div class="bar"><i style="width:${p.onHand ? 100 * p.reserved / p.onHand : 0}%"></i></div></td></tr>`).join("");
  const chosen = $("sku-select").value, filter = $("history-sku").value;
  const options = state.products.map(p => `<option value="${esc(p.sku)}">${esc(p.sku)} · ${esc(p.name)}</option>`).join("");
  $("sku-select").innerHTML = options; if (chosen) $("sku-select").value = chosen;
  $("history-sku").innerHTML = '<option value="">Все товары</option>' + options; $("history-sku").value = filter;
}

function renderDraft() {
  $("draft-list").innerHTML = state.draftItems.map((i, n) => `<li>${name(i.sku)} × ${i.qty} <button class="ghost" data-remove="${n}">×</button></li>`).join("");
  $("draft-total").innerHTML = "<span>Итого</span><b>" + money(state.draftItems.reduce((s, i) => s + i.qty * (product(i.sku)?.price || 0), 0)) + "</b>";
}

function renderOrders() {
  $("orders-list").innerHTML = state.orders.map(o => {
    const open = ["RESERVED", "PARTIALLY_ISSUED"].includes(o.status);
    return `<div class="order" data-order="${o.orderId}"><span class="badge ${esc(o.status)}">${STATUS[o.status]}</span><b>Заказ №${o.orderId}</b> · ${money(o.total)}
      ${o.items.map(i => `<div>${name(i.sku)}: заказано ${i.ordered}, выдано ${i.issued}, в резерве ${i.remaining}
      ${open && i.remaining ? `<input type="number" min="1" placeholder="выдать" data-sku="${esc(i.sku)}">` : ""}</div>`).join("")}
      ${open ? '<button data-act="all">Выдать всё</button><button data-act="part">Выдать часть</button><button class="ghost" data-act="cancel">Отменить</button>' : ""}</div>`;
  }).join("") || "Заказов пока нет";
}

function renderHistory() {
  $("history-table").innerHTML = "<tr><th>Время</th><th>Заказ</th><th>Операция</th><th>Товар</th><th>Склад</th><th>Резерв</th></tr>" +
    state.history.map(h => `<tr><td>${new Date(h.createdAt).toLocaleTimeString("ru-RU")}</td><td>№${h.orderId}</td><td>${TYPE[h.type]}</td><td>${name(h.sku)}</td>
    <td>${h.deltaOnHand}</td><td>${h.deltaReserved > 0 ? "+" : ""}${h.deltaReserved}</td></tr>`).join("");
}

function showMessage(html, info) {
  const box = $("error-box"); box.innerHTML = html; box.hidden = false; box.className = info ? "info" : "";
}

// ФИШКА: при нехватке показываем, какие заказы держат товар
function showError(error) {
  state.error = error;
  let html = `<h3>${esc(error.message)}</h3>`;
  for (const d of error.details || []) {
    if (error.code === "INSUFFICIENT_STOCK") {
      const holders = state.orders.flatMap(o => o.items.filter(i => i.sku === d.sku && i.remaining)
        .map(i => `заказ №${o.orderId} (${i.remaining} шт.)`));
      html += `<p><b>${name(d.sku)}</b>: нужно ${d.requested}, свободно ${d.available}, не хватает ${d.deficit}.<br>
        ${holders.length ? "В резерве у: " + holders.join(", ") : "Такого количества нет на складе."}<br>
        Решение: ${d.available > 0 ? `Уменьшите количество до ${d.available}` : "Дождитесь освобождения резерва или уберите позицию"}.</p>`;
    } else if (d.sku) html += `<p>${name(d.sku)}: запрошено ${d.requested}, осталось ${d.remaining}</p>`;
    else if (d.reason) html += `<p>${esc(d.field)}: ${esc(d.reason)}</p>`;
  }
  showMessage(html);
}

function setLoading(on) {
  state.isLoading = on;
  document.querySelectorAll("button").forEach(b => b.disabled = on);
}

async function send(pending, lose) {
  if (state.isLoading) return;
  setLoading(true); $("error-box").hidden = true;
  let failure = null, done = false;
  try {
    const { url, body } = pending;
    const id = url.split("/")[3];
    if (!id) await createOrder(body.requestId, body.items);
    else if (url.endsWith("issue")) await issueOrder(id, body.requestId, body.items);
    else await cancelOrder(id, body.requestId);
    if (lose) state.pendingRequest = pending;
    else { state.pendingRequest = null; done = true; if (!id) state.draftItems = []; }
  } catch (e) {
    if (e.code) { state.pendingRequest = null; failure = e; }
    else { state.pendingRequest = pending; failure = { message: "Ответ не получен. Повторите запрос.", details: [] }; }
  }
  await loadAll();
  setLoading(false);
  $("retry-btn").hidden = !state.pendingRequest;
  if (failure) showError(failure);
  else if (done) showMessage("Операция выполнена", true);
  else showMessage("Ответ потерян. Нажмите «Повторить запрос»: склад не изменится дважды.");
}
function act(url, body) {
  const lose = $("lost-response-toggle").checked; $("lost-response-toggle").checked = false;
  send({ url, body: { requestId: crypto.randomUUID(), ...body } }, lose);
}
const retryPending = () => state.pendingRequest && send(state.pendingRequest);

$("order-form").onsubmit = e => {
  e.preventDefault();
  const qty = Number($("qty-input").value);
  if (!Number.isInteger(qty) || qty <= 0) return showError({ message: "Количество должно быть целым числом больше 0" });
  state.draftItems.push({ sku: $("sku-select").value, qty }); renderDraft();
};
$("draft-list").onclick = e => { if (e.target.dataset.remove !== undefined) { state.draftItems.splice(e.target.dataset.remove, 1); renderDraft(); } };
$("confirm-btn").onclick = () => state.draftItems.length ? act("/api/orders", { items: [...state.draftItems] }) : showError({ message: "Добавьте хотя бы одну позицию" });
$("orders-list").onclick = e => {
  const kind = e.target.dataset.act; if (!kind) return;
  const box = e.target.closest("[data-order]"), id = box.dataset.order;
  const order = state.orders.find(o => String(o.orderId) === id);
  if (kind === "cancel") return act(`/api/orders/${id}/cancel`, {});
  const items = kind === "all" ? order.items.filter(i => i.remaining).map(i => ({ sku: i.sku, qty: i.remaining }))
    : [...box.querySelectorAll("input")].filter(i => i.value).map(i => ({ sku: i.dataset.sku, qty: Number(i.value) }));
  if (!items.length) return showError({ message: "Укажите, сколько выдать" });
  act(`/api/orders/${id}/issue`, { items });
};
$("retry-btn").onclick = retryPending;
$("reset-btn").onclick = async () => { await resetStock(); state.draftItems = []; state.pendingRequest = null; $("retry-btn").hidden = true; $("error-box").hidden = true; loadAll(); };
$("history-sku").onchange = loadAll;

// ФИШКА: наглядная схема гонки
$("race-btn").onclick = () => {
  const steps = [
    ["X читает остаток: 5", "X открывает транзакцию, остаток: 5"], ["Y читает остаток: 5", "Y ожидает завершения X"],
    ["X подтверждает 4", "X резервирует 4, доступно 1"], ["Y подтверждает 3", "Y читает новый остаток: 1"],
    ["Обещано 7 из 5", "Y отклонён, обещано 4 из 5"]];
  $("lane-naive").innerHTML = $("lane-safe").innerHTML = ""; $("race-btn").disabled = true;
  steps.forEach(([bad, good], n) => setTimeout(() => {
    $("lane-naive").innerHTML += `<li>${bad}</li>`; $("lane-safe").innerHTML += `<li>${good}</li>`;
    if (n === steps.length - 1) $("race-btn").disabled = false;
  }, n * 900));
};

$("mode").textContent = DEMO ? "Демо-режим без сервера" : "Подключено к серверу";
window.addEventListener("storage", loadAll);
loadAll();