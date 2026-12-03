// Shared helpers for the Shopfloor load tests.
import http from 'k6/http';
import { check } from 'k6';

export const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const JSON_HEADERS = { 'Content-Type': 'application/json' };

function hex(len) {
  let s = '';
  for (let i = 0; i < len; i++) s += Math.floor(Math.random() * 16).toString(16);
  return s;
}

export function loadCatalogue() {
  const res = http.get(`${BASE_URL}/products`);
  check(res, { 'catalogue loaded': (r) => r.status === 200 });
  return res.json().map((p) => p.sku);
}

const myOrders = []; // per VU

export function createOrder(skus) {
  const lines = 1 + Math.floor(Math.random() * 3);
  const items = [];
  const used = new Set();
  while (items.length < lines) {
    const sku = skus[Math.floor(Math.random() * skus.length)];
    if (used.has(sku)) continue;
    used.add(sku);
    items.push({ sku, quantity: 1 + Math.floor(Math.random() * 5) });
  }
  const headers = Object.assign({}, JSON_HEADERS);
  // About half the traffic arrives with a W3C traceparent, as from an instrumented caller.
  if (Math.random() < 0.5) headers.traceparent = `00-${hex(32)}-${hex(16)}-01`;
  const body = JSON.stringify({ customer_id: `cust-${1 + Math.floor(Math.random() * 500)}`, items });
  const res = http.post(`${BASE_URL}/orders`, body, { headers, tags: { name: 'create_order' } });
  check(res, { 'order accepted': (r) => r.status === 202 });
  if (res.status === 202) {
    myOrders.push(res.json().id);
    if (myOrders.length > 50) myOrders.shift();
  }
}

export function getProduct(skus) {
  const sku = skus[Math.floor(Math.random() * skus.length)];
  const res = http.get(`${BASE_URL}/products/${sku}`, { tags: { name: 'get_product' } });
  check(res, { 'product ok': (r) => r.status === 200 });
}

export function getOrder() {
  if (myOrders.length === 0) return;
  const id = myOrders[Math.floor(Math.random() * myOrders.length)];
  const res = http.get(`${BASE_URL}/orders/${id}`, { tags: { name: 'get_order' } });
  check(res, { 'order found': (r) => r.status === 200 });
}

// 50% create, 35% product reads, 15% order reads.
export function mixedRequest(skus) {
  const r = Math.random();
  if (r < 0.5) createOrder(skus);
  else if (r < 0.85) getProduct(skus);
  else getOrder();
}
