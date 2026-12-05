const state = { products: [], orders: [], history: [], draftItems: [], pendingRequest: null, isLoading: false, error: null,
  orderFilter: "all", historyOrderId: null };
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
const svg = (w, h, body, label) => `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(label)}">${body}</svg>`;

// Простые иконки товаров (для неизвестного SKU — коробка)
const ICONS = {
  N1: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 3v18M12 8h4M12 12h4"/>',
  P1: '<path d="M7 20l2-12 2 12M13 20l2-12 2 12M8 8l1-4 1 4M14 8l1-4 1 4"/>',
  F1: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  box: '<path d="M3 8l9-5 9 5v8l-9 5-9-5zM3 8l9 5 9-5M12 13v8"/>'
};
const icon = sku => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true">${ICONS[sku] || ICONS.box}</svg>`;

// «Полка»: каждая единица товара — клетка. Пустая — свободна, закрашенная — в резерве у заказа.
// «Полка»: полоса + понятная подпись. Кнопка раскрывает, какие заказы держат товар.
const expanded = new Set();
const holdersOf = sku => state.orders.flatMap(o => o.items.filter(i => i.sku === sku && i.remaining)
  .map(i => ({ id: o.orderId, qty: i.remaining })));
function shelf(p) {
  if (!p.onHand) return '<span class="muted">Нет на складе</span>';
  const pct = 100 * p.reserved / p.onHand, holders = holdersOf(p.sku);
  const open = expanded.has(p.sku);
  // До 10 штук — квадратик на каждую штуку (закрашен = в резерве, внутри номер заказа). Больше — полоса.
  const picture = p.onHand <= 10
    ? `<div class="shelf">${[...holders].sort((x, y) => x.id - y.id).flatMap(h => Array(h.qty).fill(h.id)).map(id =>
        `<span class="cell held" title="В резерве у заказа №${id}">${id}</span>`).join("")}${
        '<span class="cell free" title="Свободно"></span>'.repeat(Math.max(p.available, 0))}</div>`
    : `<div class="meter" title="${p.reserved} из ${p.onHand} в резерве"><i style="width:${pct}%"></i></div>`;
  return `<div class="shelf2">
      ${picture}
      <span>${p.reserved ? `<b>${p.reserved}</b> из ${p.onHand} в резерве` : "Нет резерва"}</span>
      ${holders.length ? `<button class="ghost small-btn" data-expand="${esc(p.sku)}" aria-expanded="${open}">
        ${open ? "Скрыть" : `Заказы (${holders.length})`} ${open ? "▴" : "▾"}</button>` : ""}
    </div>`;
}
function shelfDetail(p) {
  const holders = holdersOf(p.sku).sort((a, b) => b.qty - a.qty);
  const shown = holders.slice(0, 10), more = holders.length - shown.length;
  return `<tr class="detail"><td colspan="7"><div class="holders">
      <p>Из <b>${p.onHand}</b> шт. «${esc(p.name)}» в резерве <b>${p.reserved}</b> у ${holders.length} ${holders.length === 1 ? "заказа" : "заказов"}, свободно <b>${p.available}</b>.</p>
      ${shown.map(h => `<div class="holder"><span>Заказ №${h.id}</span>
        <div class="meter"><i style="width:${100 * h.qty / p.onHand}%"></i></div><span><b>${h.qty}</b> шт.</span>
        <button class="link" data-goto="${h.id}">Открыть заказ →</button></div>`).join("")}
      ${more ? `<p class="muted small">…и ещё ${more} ${more === 1 ? "заказ" : "заказов"}</p>` : ""}
      <div class="holder free-row"><span>Свободно</span><div class="meter free"><i style="width:${100 * p.available / p.onHand}%"></i></div><span><b>${p.available}</b> шт.</span><span></span></div>
    </div></td></tr>`;
}


// ---------- загрузка ----------
async function loadAll() {
  try {
    const filters = {};
    if ($("history-sku").value) filters.sku = $("history-sku").value;
    if (state.historyOrderId) filters.orderId = state.historyOrderId;
    const [p, o, h] = await Promise.all([getProducts(), getOrders(), getHistory(filters)]);
    state.products = p.products;
    state.orders = newestFirst(o.orders, "orderId");
    state.history = newestFirst(h.history, "id");
    renderProducts(); renderDraft(); renderOrders(); renderHistory(); renderRaceNote();
  } catch (e) { showError({ message: "Не удалось загрузить данные. Проверьте, что сервер запущен.", details: [] }); }
}

// ---------- склад ----------
// Поиск, фильтр и сортировка склада — чтобы и при 20+ товарах всё находилось быстро
const stockView = { sort: "sku", dir: 1 };
function visibleProducts() {
  const q = $("stock-search").value.trim().toLowerCase(), f = $("stock-filter").value;
  const list = state.products.filter(p =>
    (!q || p.sku.toLowerCase().includes(q) || p.name.toLowerCase().includes(q)) &&
    (f === "all" || (f === "held" && p.reserved) || (f === "low" && p.available <= 1) || (f === "out" && !p.available)));
  const k = stockView.sort;
  list.sort((a, b) => (typeof a[k] === "string" ? a[k].localeCompare(b[k], "ru") : a[k] - b[k]) * stockView.dir);
  $("stock-count").textContent = `Показано ${list.length} из ${state.products.length}`;
  return list;
}

function renderProducts() {
  $("products-table").innerHTML = "<tr>" + [["name", "Товар"], ["sku", "SKU"], ["price", "Цена"], ["onHand", "На складе"], ["reserved", "В резерве"], ["available", "Доступно"]]
      .map(([k, t]) => `<th data-sort="${k}" title="Сортировать">${t}${stockView.sort === k ? (stockView.dir > 0 ? " ↑" : " ↓") : ""}</th>`).join("") +
    "<th>Резерв по заказам</th></tr>" +
    visibleProducts().map(p => {
      const before = previousStock[p.sku];
      const changed = before && (before.onHand !== p.onHand || before.reserved !== p.reserved);
      const diff = changed && p.available !== before.available ? `<span class="delta">${signed(p.available - before.available)}</span>` : "";
      return `<tr class="${changed ? "changed" : ""}"><td><span class="item">${icon(p.sku)}${esc(p.name)}</span></td><td>${esc(p.sku)}</td><td>${money(p.price)}</td>
        <td>${p.onHand}</td><td>${p.reserved}</td><td><b>${p.available}</b>${diff}</td><td>${shelf(p)}</td></tr>` +
        (expanded.has(p.sku) && holdersOf(p.sku).length ? shelfDetail(p) : "");
    }).join("") || '<tr><td colspan="7" class="muted">Ничего не найдено</td></tr>';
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
  const query = $("order-search").value.replace(/\D/g, "");
  const shown = state.orders.filter(o =>
    (state.orderFilter === "all" || (state.orderFilter === "active" ? open(o) : o.status === state.orderFilter)) &&
    (!query || String(o.orderId).includes(query)));
  $("orders-list").innerHTML = shown.map(o => `
    <div class="order" data-order="${o.orderId}">
      <div class="order-head"><b>Заказ №${o.orderId} · ${money(o.total)}</b>
        <span class="head-right"><button class="ghost small-btn" data-act="history">История заказа</button><span class="badge ${esc(o.status)}">${STATUS[o.status]}</span></span></div>
      <div class="line title"><span>Товар</span><span>Заказано</span><span>Выдано</span><span>В резерве</span><span>${open(o) ? "Выдать сейчас" : ""}</span></div>
      ${o.items.map(i => `<div class="line"><span>${name(i.sku)}</span><span>${i.ordered}</span><span>${i.issued}</span><span>${i.remaining}</span>
        <span>${open(o) && i.remaining ? `<input type="number" min="1" max="${i.remaining}" placeholder="до ${i.remaining}" data-sku="${esc(i.sku)}" aria-label="Выдать ${name(i.sku)}">` : ""}</span></div>`).join("")}
      ${open(o) ? `<div class="actions"><button data-act="all">Выдать всё</button><button class="ghost" data-act="part">Выдать указанное</button><button class="ghost" data-act="cancel">Отменить остаток</button></div>` : ""}
    </div>`).join("") || `<p class="muted">${state.orders.length ? "Нет заказов по этому фильтру." : "Заказов пока нет. Оформите заказ справа."}</p>`;
}

// ---------- журнал и сводка по товару ----------
function renderHistory() {
  $("history-order").innerHTML = state.historyOrderId
    ? `<button class="ghost" id="clear-order" title="Показать все заказы">Заказ №${state.historyOrderId} ×</button>` : "";
  $("history-table").innerHTML = "<tr><th>Время</th><th>Заказ</th><th>Операция</th><th>Товар</th><th>Склад</th><th>Резерв</th></tr>" +
    state.history.map(h => `<tr><td>${new Date(h.createdAt).toLocaleTimeString("ru-RU")}</td><td>№${h.orderId}</td><td>${TYPE[h.type]}</td>
      <td>${name(h.sku)}</td><td>${signed(h.deltaOnHand)}</td><td>${signed(h.deltaReserved)}</td></tr>`).join("") ||
    '<tr><td colspan="6" class="muted">Операций пока нет</td></tr>';

  const sku = $("history-sku").value, p = product(sku);
  $("sku-summary").hidden = $("sku-chart").hidden = !p || !!state.historyOrderId;
  if (!p || state.historyOrderId) return;
  const sum = (type, field) => state.history.filter(h => !type || h.type === type).reduce((s, h) => s + h[field], 0);
  const start = p.onHand - sum(null, "deltaOnHand");
  renderSkuChart(p, start);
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

// ---------- подпись к проверке гонки: число берётся со склада, а не из текста ----------
function renderRaceNote() {
  const el = $("race-stock-note"), n1 = product("N1");
  if (!el || !n1) return;
  const need = 4 + 3;
  el.textContent = n1.onHand >= need
    ? `Блокнотов на складе ${n1.onHand}, на оба заказа нужно ${need}, поэтому пройти могут оба.`
    : `Блокнотов на складе ${n1.onHand}, на оба заказа нужно ${need}, поэтому принят может быть только один.`;
}

// ---------- настоящая проверка гонки ----------
async function runRace() {
  setLoading(true); $("error-box").hidden = true;
  $("race-result").innerHTML = '<p class="muted">Отправляю два заказа одновременно…</p>'; $("race-timeline").innerHTML = "";
  const X = [{ sku: "N1", qty: 4 }, { sku: "P1", qty: 1 }], Y = [{ sku: "N1", qty: 3 }, { sku: "F1", qty: 1 }];
  try {
    await resetStock(); previousStock = {};
    const t0 = performance.now();
    const tryOrder = items => { const start = performance.now() - t0;
      return createOrder(crypto.randomUUID(), items).then(r => ({ ok: true, r }), e => ({ ok: false, e }))
        .then(res => ({ ...res, start, end: performance.now() - t0 })); };
    const [x, y] = await Promise.all([tryOrder(X), tryOrder(Y)]);   // оба запроса уходят в один момент
    await loadAll();
    const card = (label, items, res) => `<div class="${res.ok ? "won" : "lost"}"><h3>Менеджер ${label}</h3>
      <p>${items.map(i => `${i.qty} × ${name(i.sku)}`).join(", ")}</p>
      <b>${res.ok ? `Принят: заказ №${res.r.order.orderId}` : esc(res.e.message || "Ошибка")}</b>
      ${!res.ok && res.e.details ? res.e.details.map(d => d.deficit ? `<p>${name(d.sku)}: не хватает ${d.deficit}</p>` : "").join("") : ""}</div>`;
    const n1 = product("N1"), accepted = [x, y].filter(r => r.ok).length;
    // Успех — это не «ровно один заказ», а целый склад: резерв не превысил остаток.
    // Сколько заказов пройдёт, зависит от данных в seed.json, и оба принятых — тоже верный исход.
    const fine = n1.available >= 0 && n1.reserved <= n1.onHand;
    const summary = accepted === 2 ? "Приняты оба заказа: блокнотов хватило на оба"
      : accepted === 1 ? "Принят ровно один заказ"
      : "Оба заказа отклонены: блокнотов не хватает";
    $("race-result").innerHTML = `<div class="race">${card("X", X, x)}${card("Y", Y, y)}</div>
      <p class="verdict ${fine ? "ok" : "bad"}">${fine ? summary : "Ошибка: склад ушёл в минус, принято заказов — " + accepted}.
      Блокнотов на складе ${n1.onHand}, в резерве ${n1.reserved}, доступно ${n1.available}.</p>
      ${DEMO ? '<p class="muted small">Демо-режим обрабатывает запросы по очереди. Для настоящей проверки запустите сервер.</p>' : ""}`;
    renderTimeline([["X", x], ["Y", y]]);
  } catch (e) { $("race-result").innerHTML = '<p class="verdict bad">Не удалось выполнить проверку. Сервер запущен?</p>'; }
  setLoading(false);
}

// ---------- график остатка по товару ----------
function renderSkuChart(p, start) {
  const ops = [...state.history].reverse();             // от старых к новым
  let onHand = start, reserved = 0;
  const points = [{ label: "Начало", onHand, available: onHand }];
  for (const h of ops) {
    onHand += h.deltaOnHand; reserved += h.deltaReserved;
    points.push({ label: `${TYPE[h.type]} · заказ №${h.orderId}`, onHand, available: onHand - reserved });
  }
  const W = 640, H = 200, L = 34, R = 90, T = 12, B = 28, n = points.length;
  const max = Math.max(1, ...points.map(d => d.onHand));
  const x = i => L + (n === 1 ? 0 : i * (W - L - R) / (n - 1));
  const y = v => T + (H - T - B) * (1 - v / max);
  const step = key => points.map((d, i) => (i ? `H${x(i)}V${y(d[key])}` : `M${x(0)},${y(d[key])}`)).join("");
  const ticks = [...new Set([0, Math.round(max / 2), max])];
  const last = points[n - 1];
  const body =
    ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="#eceef2"/>
      <text x="${L - 8}" y="${y(t) + 4}" text-anchor="end" font-size="11" fill="#71717a">${t}</text>`).join("") +
    `<text x="${L}" y="${H - 8}" font-size="11" fill="#71717a">операции →</text>
     <path d="${step("onHand")}" fill="none" stroke="var(--s1)" stroke-width="2"/>
     <path d="${step("available")}" fill="none" stroke="var(--s2)" stroke-width="2" stroke-dasharray="5 3"/>
     <text x="${x(n - 1) + 8}" y="${y(last.onHand) - 4}" font-size="11" fill="#18181b">На складе ${last.onHand}</text>
     <text x="${x(n - 1) + 8}" y="${y(last.available) + 12}" font-size="11" fill="#18181b">Доступно ${last.available}</text>
     <line id="cross" y1="${T}" y2="${H - B}" stroke="#a1a1aa" stroke-dasharray="2 2" visibility="hidden"/>
     <rect id="hit" x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent"/>`;
  $("sku-chart").innerHTML = `<div class="chart-legend"><span><i style="border-color:var(--s1)"></i>На складе</span>
    <span><i style="border-color:var(--s2);border-top-style:dashed"></i>Доступно</span></div>
    ${svg(W, H, body, `Остаток ${p.name} по операциям`)}<div class="tip" hidden></div>`;
  const box = $("sku-chart"), tip = box.querySelector(".tip"), cross = box.querySelector("#cross"), area = box.querySelector("svg");
  box.querySelector("#hit").onmousemove = e => {
    const r = area.getBoundingClientRect(), px = (e.clientX - r.left) * W / r.width;
    const i = Math.max(0, Math.min(n - 1, Math.round((px - L) / ((W - L - R) / Math.max(n - 1, 1)))));
    const d = points[i];
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    tip.hidden = false; tip.innerHTML = `<b>${esc(d.label)}</b><br>На складе ${d.onHand} · Доступно ${d.available}`;
    tip.style.left = Math.min(x(i) * r.width / W + 12, r.width - 190) + "px"; tip.style.top = "24px";
  };
  box.querySelector("#hit").onmouseleave = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); };
}

// ---------- шкала времени гонки (настоящие замеры) ----------
function renderTimeline(rows) {
  const W = 640, L = 90, R = 170, rowH = 34, H = rows.length * rowH + 34;
  const max = Math.max(...rows.map(([, r]) => r.end)) * 1.1 || 1;
  const x = t => L + (W - L - R) * t / max;
  const body = rows.map(([label, r], k) => {
    const yy = 8 + k * rowH;
    return `<text x="${L - 10}" y="${yy + 15}" text-anchor="end" font-size="12" fill="#18181b">Менеджер ${label}</text>
      <rect x="${x(r.start)}" y="${yy}" width="${Math.max(x(r.end) - x(r.start), 3)}" height="20" rx="4"
        fill="${r.ok ? "var(--s1)" : "#e4e4e7"}" stroke="${r.ok ? "none" : "#a1a1aa"}"><title>${r.ok ? "Принят" : "Отклонён"}: ${(r.end - r.start).toFixed(1)} мс</title></rect>
      <text x="${x(r.end) + 6}" y="${yy + 15}" font-size="12" fill="#18181b">${(r.end - r.start).toFixed(1)} мс · ${r.ok ? "принят" : "отклонён"}</text>`;
  }).join("") + `<line x1="${L}" x2="${W - R}" y1="${H - 22}" y2="${H - 22}" stroke="#e4e4e7"/>
    <text x="${L}" y="${H - 6}" font-size="11" fill="#71717a">0 мс</text>
    <text x="${W - R}" y="${H - 6}" font-size="11" fill="#71717a" text-anchor="end">${max.toFixed(0)} мс</text>`;
  $("race-timeline").innerHTML = `<h3>Время ответа сервера</h3>${svg(W, H, body, "Время обработки двух заказов")}
    <p class="muted small">Оба запроса отправлены в один момент. Сервер обрабатывает их по очереди, поэтому второй ждёт первого.</p>`;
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
  if (kind === "history") { state.historyOrderId = id; $("history-sku").value = ""; openTab("history"); return loadAll(); }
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
$("history-order").onclick = e => { if (e.target.id === "clear-order") { state.historyOrderId = null; loadAll(); } };
$("order-filter").onclick = e => {
  const chip = e.target.closest(".chip"); if (!chip) return;
  state.orderFilter = chip.dataset.filter;
  document.querySelectorAll(".chip").forEach(c => c.classList.toggle("active", c === chip));
  renderOrders();
};
$("order-search").oninput = renderOrders;
$("stock-search").oninput = $("stock-filter").onchange = renderProducts;
$("products-table").onclick = e => {
  const ex = e.target.closest("[data-expand]");
  if (ex) { const k = ex.dataset.expand; expanded.has(k) ? expanded.delete(k) : expanded.add(k); return renderProducts(); }
  const go = e.target.closest("[data-goto]");
  if (go) { $("order-search").value = go.dataset.goto; openTab("orders"); return renderOrders(); }
  const th = e.target.closest("th[data-sort]"); if (!th) return;
  stockView.dir = stockView.sort === th.dataset.sort ? -stockView.dir : 1; stockView.sort = th.dataset.sort;
  renderProducts();
};

// Автообновление: другая вкладка могла изменить склад.
// Не обновляем, пока человек что-то вводит, чтобы не стереть введённое.
setInterval(() => {
  const typing = ["INPUT", "SELECT"].includes(document.activeElement?.tagName) ||
    [...document.querySelectorAll("#orders-list input")].some(i => i.value);
  if (!state.isLoading && !typing && !document.hidden) loadAll();
}, 3000);
$("race-btn").onclick = runRace;

$("mode").textContent = DEMO ? "Демо-режим без сервера" : "Подключено к серверу";
window.addEventListener("storage", loadAll);
loadAll();