// Все запросы к серверу. Если открыть index.html двойным кликом, работает демо-режим (mock.js).
const DEMO = location.protocol === "file:";

async function request(url, body) {
  const options = body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  if (DEMO) return mockRequest(url, body);
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw data.error || { message: "Ошибка сервера", details: [] };
  return data;
}

const getProducts = () => request("/api/products");
const getOrders = () => request("/api/orders");
const getHistory = (filters = {}) => request("/api/history?" + new URLSearchParams(filters));
const createOrder = (requestId, items) => request("/api/orders", { requestId, items });
const issueOrder = (orderId, requestId, items) => request(`/api/orders/${orderId}/issue`, { requestId, items });
const cancelOrder = (orderId, requestId) => request(`/api/orders/${orderId}/cancel`, { requestId });
const resetStock = () => request("/api/reset", null);