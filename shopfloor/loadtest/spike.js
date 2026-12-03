// Spike: 20 rps baseline, ramp to 200 rps, hold, back down. `make spike`
//
// Observational: it shows how Shopfloor degrades, so the only gate is "no
// errors". Measured on a laptop (Docker Desktop on WSL2, 2026-12-03): a single
// api process tops out around 65-70 rps, create_order p95 rises to ~6 s during
// the hold, k6 drops iterations, error rate stays 0%, and the queue drains
// within seconds of the ramp-down.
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
  },
};

export function setup() {
  return { skus: loadCatalogue() };
}

export default function (data) {
  mixedRequest(data.skus);
}
