// S02 trigger: ask the api for thousands of different, made-up product SKUs.
// Every answer (a 404) is still cached, so with CACHE_MAX_ITEMS=0 the cache
// grows forever. Long SKUs make each entry ~8 KB so the 256 MiB limit is
// reached in minutes, not hours. Runs until `make fault-reset S=S02`.
import http from 'k6/http';

export const options = {
  scenarios: {
    scan: {
      executor: 'constant-arrival-rate',
      rate: 50,            // requests per second
      timeUnit: '1s',
      duration: '60m',
      preAllocatedVUs: 20,
      maxVUs: 100,
    },
  },
};

// 404 is the expected answer for a made-up SKU, not a failure. (Connection
// errors while the api restarts after an OOM kill are expected too.)

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
http.setResponseCallback(http.expectedStatuses(200, 404));

// Random hex string of the given length.
function randomString(len) {
  let s = '';
  while (s.length < len) s += Math.random().toString(16).slice(2);
  return s.slice(0, len);
}

export default function () {
  http.get(`${BASE_URL}/products/SCAN-${randomString(8000)}`, {
    tags: { name: 'product_scan' }, // one metric series, not one per SKU
    timeout: '5s',
  });
}