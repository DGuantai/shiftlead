// Steady load: ~20 requests/s for 2 minutes. `make load`
// Override with RATE=40 DURATION=5m (passed as k6 env: -e RATE=40).
import { loadCatalogue, mixedRequest } from './lib.js';

export const options = {
  scenarios: {
    steady: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RATE || 20),
      timeUnit: '1s',
      duration: __ENV.DURATION || '2m',
      preAllocatedVUs: 20,
      maxVUs: 100,
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{name:create_order}': ['p(95)<200'],
    'http_req_duration{name:get_product}': ['p(95)<100'],
  },
};

export function setup() {
  return { skus: loadCatalogue() };
}

export default function (data) {
  mixedRequest(data.skus);
}
