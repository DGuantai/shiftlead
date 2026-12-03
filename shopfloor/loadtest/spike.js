// Spike: 20 rps baseline, ramp to 200 rps, hold, back down. `make spike`
// Expect the queue to back up during the hold (worker capacity is below the
// order rate) and drain afterwards. Thresholds are deliberately loose.
import { loadCatalogue, mixedRequest } from './lib.js';

export const options = {
  scenarios: {
    spike: {
      executor: 'ramping-arrival-rate',
      startRate: 20,
      timeUnit: '1s',
      preAllocatedVUs: 50,
      maxVUs: 400,
      stages: [
        { target: 20, duration: '30s' },
        { target: 200, duration: '10s' },
        { target: 200, duration: '30s' },
        { target: 20, duration: '10s' },
        { target: 20, duration: '30s' },
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.05'],
    'http_req_duration{name:create_order}': ['p(95)<1000'],
  },
};

export function setup() {
  return { skus: loadCatalogue() };
}

export default function (data) {
  mixedRequest(data.skus);
}
