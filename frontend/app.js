const state = { products: [], orders: [], history: [], draftItems: [], pendingRequest: null, isLoading: false, error: null };
let previousStock = {};
const $ = id => document.getElementById(id);
const esc = v => String(v).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const STATUS = { RESERVED: "В резерве", PARTIALLY_ISSUED: "Выдан частично", ISSUED: "Выдан", CANCELLED: "Отменён" };
const TYPE = { CONFIRM: "Резерв", ISSUE: "Выдача", CANCEL: "Отмена" };
const money = n => n.toLocaleString("ru-RU") + " тг";
const signed = n => (n > 0 ? "+" : "") + n;
const product = sku => state.products.find(p => p.sku === sku);
const name = sku => esc(product(sku)?.name || sku);
const newestFirst = (list, key) => [...list].sort((a, b) => b[key] - a[key]);

// ---------- загрузка ----------
async function loadAll() {
  try {
    const sku = $("history-sku").value;
    const [p, o, h] = await Promise.all([getProducts(), getOrders(), getHistory(sku ? { sku } : {})]);
    state.products = p.products;
    state.orders = newestFirst(o.orders, "orderId");
    state.history = newestFirst(h.history, "id");
    renderProducts(); renderDraft(); renderOrders(); renderHistory();
  } catch (e) { showError({ message: "Не удалось загрузить данные. Проверьте, что сервер запущен.", details: [] }); }
}

// ---------- склад ----------
function renderProducts() {
  $("products-table").innerHTML = "<tr><th>SKU</th><th>Товар</th><th>Цена</th><th>На складе</th><th>В резерве</th><th>Доступно</th><th>Занято</th></tr>" +
    state.products.map(p => {
      const before = previousStock[p.sku];
      const changed = before && (before.onHand !== p.onHand || before.reserved !== p.reserved);
      const diff = changed ? `<span class="delta">${signed(p.available - before.available)}</span>` : "";
      return `<tr class="${changed ? "changed" : ""}"><td>${esc(p.sku)}</td><td>${esc(p.name)}</td><td>${money(p.price)}</td>
        <td>${p.onHand}</td><td>${p.reserved}</td><td><b>${p.available}</b>${diff}</td>
        <td><div class="bar" title="${p.reserved} из ${p.onHand} в резерве"><i style="width:${p.onHand ? 100 * p.reserved / p.onHand : 0}%"></i></div></td></tr>`;
    }).join("");
  previousStock = Object.fromEntries(state.products.map(p => [p.sku, p]));

  const chosen = $("sku-select").value, filter = $("history-sku").value;
  const options = state.products.map(p => `<option value="${esc(p.sku)}">${esc(p.sku)} · ${esc(p.name)}</option>`).join("");
  $("sku-select").innerHTML = options; if (chosen) $("sku-select").value = chosen;
  $("history-sku").innerHTML = '<option value="">Все товары</option>' + options; $("history-sku").value = filter;
}

// ---------- черновик заказа ----------
function renderDraft() {
  $("draft-list").innerHTML = state.draftItems.map((i, n) =>
    `<li>${name(i.sku)} × ${i.qty} <button class="ghost" data-remove="${n}" aria-label="Убрать">×</button></li>`).join("");
  const sum = state.draftItems.reduce((s, i) => s + i.qty * (product(i.sku)?.price || 0), 0);
  $("draft-total").innerHTML = `<span>Итого</span><b>${money(sum)}</b>`;
}

// ---------- заказы ----------
function renderOrders() {
  const open = o => ["RESERVED", "PARTIALLY_ISSUED"].includes(o.status);
  const active = state.orders.filter(open).length;
  $("orders-count").textContent = active || "";
  $("orders-list").innerHTML = state.orders.map(o => `
    <div class="order" data-order="${o.orderId}">
      <div class="order-head"><b>Заказ №${o.orderId} · ${money(o.total)}</b><span class="badge ${esc(o.status)}">${STATUS[o.status]}</span></div>
      <div class="line title"><span>Товар</span><span>Заказано</span><span>Выдано</span><span>В резерве</span><span>${open(o) ? "Выдать сейчас" : ""}</span></div>
      ${o.items.map(i => `<div class="line"><span>${name(i.sku)}</span><span>${i.ordered}</span><span>${i.issued}</span><span>${i.remaining}</span>
        <span>${open(o) && i.remaining ? `<input type="number" min="1" max="${i.remaining}" placeholder="до ${i.remaining}" data-sku="${esc(i.sku)}" aria-label="Выдать ${name(i.sku)}">` : ""}</span></div>`).join("")}
      ${open(o) ? `<div class="actions"><button data-act="all">Выдать всё</button><button class="ghost" data-act="part">Выдать указанное</button><button class="ghost" data-act="cancel">Отменить остаток</button></div>` : ""}
    </div>`).join("") || '<p class="muted">Заказов пока нет. Оформите заказ справа.</p>';
}

// ---------- журнал и сводка по товару ----------
function renderHistory() {
  $("history-table").innerHTML = "<tr><th>Время</th><th>Заказ</th><th>Операция</th><th>Товар</th><th>Склад</th><th>Резерв</th></tr>" +
    state.history.map(h => `<tr><td>${new Date(h.createdAt).toLocaleTimeString("ru-RU")}</td><td>№${h.orderId}</td><td>${TYPE[h.type]}</td>
      <td>${name(h.sku)}</td><td>${signed(h.deltaOnHand)}</td><td>${signed(h.deltaReserved)}</td></tr>`).join("") ||
    '<tr><td colspan="6" class="muted">Операций пока нет</td></tr>';

  const sku = $("history-sku").value, p = product(sku);
  $("sku-summary").hidden = !p;
  if (!p) return;
  const sum = (type, field) => state.history.filter(h => !type || h.type === type).reduce((s, h) => s + h[field], 0);
  const start = p.onHand - sum(null, "deltaOnHand");
  $("sku-summary").innerHTML = [
    ["Было на складе", start], ["Выдано", -sum("ISSUE", "deltaOnHand")], ["Стало на складе", p.onHand],
    ["В резерве сейчас", p.reserved], ["Доступно", p.available]].map(([t, v]) => `<div><b>${v}</b><span>${t}</span></div>`).join("");
}

// ---------- сообщения ----------
function showMessage(html, info) {
  const box = $("error-box"); box.innerHTML = html; box.hidden = false; box.className = info ? "info" : "";
}
function showError(error) {
  state.error = error;
  let html = `<h3>${esc(error.message)}</h3>`;
  for (const d of error.details || []) {
    if (error.code === "INSUFFICIENT_STOCK") {
      const holders = state.orders.flatMap(o => o.items.filter(i => i.sku === d.sku && i.remaining)
        .map(i => `заказ №${o.orderId} (${i.remaining} шт.)`));
      html += `<p><b>${name(d.sku)}</b>: нужно ${d.requested}, доступно ${d.available}, не хватает ${d.deficit}.
        ${holders.length ? "В резерве у: " + holders.join(", ") + "." : ""}
        ${d.available > 0 ? `Можно уменьшить количество до ${d.available}.` : "Свободных единиц нет."}</p>`;
    } else if (d.sku) html += `<p>${name(d.sku)}: запрошено ${d.requested}, осталось по заказу ${d.remaining}</p>`;
    else if (d.reason) html += `<p>${esc(d.field)}: ${esc(d.reason)}</p>`;
  }
  showMessage(html);
}

// ---------- отправка с защитой от повторов ----------
function setLoading(on) {
  state.isLoading = on;
  document.querySelectorAll("aside button, .order button, #race-btn, #reset-btn").forEach(b => b.disabled = on);
}
async function send(pending, lose) {
  if (state.isLoading) return;
  setLoading(true); $("error-box").hidden = true;
  let failure = null, result = null;
  try {
    const { url, body } = pending;
    const id = url.split("/")[3];
    if (!id) result = await createOrder(body.requestId, body.items);
    else if (url.endsWith("issue")) result = await issueOrder(id, body.requestId, body.items);
    else result = await cancelOrder(id, body.requestId);
    if (lose) { state.pendingRequest = pending; result = null; }
    else { state.pendingRequest = null; if (!id) state.draftItems = []; }
  } catch (e) {
    if (e.code) { state.pendingRequest = null; failure = e; }
    else { state.pendingRequest = pending; failure = { message: "Ответ не получен. Повторите запрос.", details: [] }; }
  }
  await loadAll();
  setLoading(false);
  $("retry-btn").hidden = !state.pendingRequest;
  if (failure) showError(failure);
  else if (result) showMessage(`Заказ №${result.order.orderId}: ${STATUS[result.order.status].toLowerCase()}`, true);
  else showMessage("Ответ сервера потерян. Нажмите «Повторить запрос»: тот же ключ не изменит склад второй раз.");
}
function act(url, body) {
  const lose = $("lost-response-toggle").checked; $("lost-response-toggle").checked = false;
  send({ url, body: { requestId: crypto.randomUUID(), ...body } }, lose);
}

// ---------- настоящая проверка гонки ----------
async function runRace() {
  setLoading(true); $("error-box").hidden = true;
  $("race-result").innerHTML = '<p class="muted">Отправляю два заказа одновременно…</p>';
  const X = [{ sku: "N1", qty: 4 }, { sku: "P1", qty: 1 }], Y = [{ sku: "N1", qty: 3 }, { sku: "F1", qty: 1 }];
  try {
    await resetStock(); previousStock = {};
    const tryOrder = items => createOrder(crypto.randomUUID(), items).then(r => ({ ok: true, r }), e => ({ ok: false, e }));
    const [x, y] = await Promise.all([tryOrder(X), tryOrder(Y)]);   // оба запроса уходят в один момент
    await loadAll();
    const card = (label, items, res) => `<div class="${res.ok ? "won" : "lost"}"><h3>Менеджер ${label}</h3>
      <p>${items.map(i => `${i.qty} × ${name(i.sku)}`).join(", ")}</p>
      <b>${res.ok ? `Принят: заказ №${res.r.order.orderId}` : esc(res.e.message || "Ошибка")}</b>
      ${!res.ok && res.e.details ? res.e.details.map(d => d.deficit ? `<p>${name(d.sku)}: не хватает ${d.deficit}</p>` : "").join("") : ""}</div>`;
    const n1 = product("N1"), accepted = [x, y].filter(r => r.ok).length;
    const fine = accepted === 1 && n1.reserved <= n1.onHand;
    $("race-result").innerHTML = `<div class="race">${card("X", X, x)}${card("Y", Y, y)}</div>
      <p class="verdict ${fine ? "ok" : "bad"}">${fine ? "Принят ровно один заказ" : "Ошибка: принято заказов — " + accepted}.
      Блокнотов на складе ${n1.onHand}, в резерве ${n1.reserved}, доступно ${n1.available}.</p>
      ${DEMO ? '<p class="muted small">Демо-режим обрабатывает запросы по очереди. Для настоящей проверки запустите сервер.</p>' : ""}`;
  } catch (e) { $("race-result").innerHTML = '<p class="verdict bad">Не удалось выполнить проверку. Сервер запущен?</p>'; }
  setLoading(false);
}

// ---------- вкладки ----------
function openTab(name) {
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".panel").forEach(p => p.hidden = p.dataset.panel !== name);
}

// ---------- события ----------
$("tabs").onclick = e => { const t = e.target.closest(".tab"); if (t) openTab(t.dataset.tab); };
$("order-form").onsubmit = e => {
  e.preventDefault();
  const qty = Number($("qty-input").value);
  if (!Number.isInteger(qty) || qty <= 0) return showError({ message: "Поле «Количество»: введите целое число больше 0" });
  state.draftItems.push({ sku: $("sku-select").value, qty }); renderDraft();
};
$("draft-list").onclick = e => { if (e.target.dataset.remove !== undefined) { state.draftItems.splice(e.target.dataset.remove, 1); renderDraft(); } };
$("confirm-btn").onclick = () => state.draftItems.length
  ? act("/api/orders", { items: [...state.draftItems] }) : showError({ message: "Добавьте хотя бы одну позицию" });
$("orders-list").onclick = e => {
  const kind = e.target.dataset.act; if (!kind) return;
  const box = e.target.closest("[data-order]"), id = box.dataset.order;
  const order = state.orders.find(o => String(o.orderId) === id);
  if (kind === "cancel") return act(`/api/orders/${id}/cancel`, {});
  const items = kind === "all" ? order.items.filter(i => i.remaining).map(i => ({ sku: i.sku, qty: i.remaining }))
    : [...box.querySelectorAll("input")].filter(i => i.value).map(i => ({ sku: i.dataset.sku, qty: Number(i.value) }));
  if (!items.length) return showError({ message: "Укажите в поле «Выдать сейчас», сколько выдать" });
  act(`/api/orders/${id}/issue`, { items });
};
$("retry-btn").onclick = () => state.pendingRequest && send(state.pendingRequest);
$("reset-btn").onclick = async () => {
  await resetStock(); previousStock = {}; state.draftItems = []; state.pendingRequest = null;
  $("retry-btn").hidden = true; $("error-box").hidden = true; $("race-result").innerHTML = ""; loadAll();
};
$("history-sku").onchange = loadAll;
$("race-btn").onclick = runRace;

$("mode").textContent = DEMO ? "Демо-режим без сервера" : "Подключено к серверу";
window.addEventListener("storage", loadAll);
loadAll();