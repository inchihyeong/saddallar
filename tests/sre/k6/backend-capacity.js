import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import { verifyB1Fixture } from './lib/b1-fixture.js';
import {
  parseDurationMs,
  positiveIntegerEnv,
  requireBaseUrl,
  requireJwtTtl,
  requiredEnv,
  validateSystemProfile,
} from './lib/sre-safety.js';

const successfulRequests = new Counter('sre_successful_requests');
const successfulRequestDuration = new Trend('sre_successful_request_duration', true);
const errorRequests = new Counter('sre_error_requests');
const http401 = new Counter('sre_http_401');
const http403 = new Counter('sre_http_403');
const http429 = new Counter('sre_http_429');
const other4xx = new Counter('sre_http_other_4xx');
const http5xx = new Counter('sre_http_5xx');
const timeoutErrors = new Counter('sre_timeout_errors');
const transportErrors = new Counter('sre_transport_errors');
const semanticFailures = new Counter('sre_semantic_failures');
const unexpectedStatuses = new Counter('sre_unexpected_http_status');

const baseUrl = requireBaseUrl(requiredEnv('BASE_URL'));
const accessToken = requiredEnv('ACCESS_TOKEN');
const runId = requiredEnv('RUN_ID');
if (!/^[A-Za-z0-9._-]{1,80}$/.test(runId)) {
  throw new Error('RUN_ID may contain only letters, numbers, dot, underscore, and hyphen');
}
const systemProfile = validateSystemProfile(requiredEnv('SRE_SYSTEM_PROFILE'));
if (/^Bearer\s/i.test(accessToken)) {
  throw new Error('ACCESS_TOKEN must be the raw access token without the Bearer prefix');
}

const rate = positiveIntegerEnv('RATE', 1);
const duration = (__ENV.DURATION || '60s').trim();
const durationMs = parseDurationMs(duration, 'DURATION');
const httpTimeout = (__ENV.HTTP_TIMEOUT || '10s').trim();
const httpTimeoutMs = parseDurationMs(httpTimeout, 'HTTP_TIMEOUT');
const gracefulStop = (__ENV.GRACEFUL_STOP || httpTimeout).trim();
const gracefulStopMs = parseDurationMs(gracefulStop, 'GRACEFUL_STOP');
const tokenSafetyMargin = (__ENV.TOKEN_SAFETY_MARGIN || '60s').trim();
const tokenSafetyMarginMs = parseDurationMs(tokenSafetyMargin, 'TOKEN_SAFETY_MARGIN');
const requiredTokenTtlMs = durationMs + gracefulStopMs + (2 * httpTimeoutMs) + tokenSafetyMarginMs;

const preAllocatedVUs = positiveIntegerEnv('PRE_ALLOCATED_VUS', Math.max(10, rate * 3));
const maxVUs = positiveIntegerEnv('MAX_VUS', preAllocatedVUs);
if (maxVUs < preAllocatedVUs) {
  throw new Error('MAX_VUS must be greater than or equal to PRE_ALLOCATED_VUS');
}

const chatPageSize = positiveIntegerEnv('CHAT_PAGE_SIZE', 20);
if (chatPageSize !== 20) {
  throw new Error('B1 measures GET /api/v1/chats?size=20; CHAT_PAGE_SIZE must be 20');
}
const endpoint = `${baseUrl}/api/v1/chats?size=${chatPageSize}`;

// This workload's verified API success status is HTTP 200. Do not print
// response bodies or k6's error text; classification is retained as metrics.
http.setResponseCallback(http.expectedStatuses(200));

export const options = {
  scenarios: {
    backend_capacity: {
      executor: 'constant-arrival-rate',
      rate,
      timeUnit: '1s',
      duration,
      preAllocatedVUs,
      maxVUs,
      gracefulStop,
    },
  },
  tags: {
    experiment: 'B1',
    run_id: runId,
    offered_rate: String(rate),
    system_profile: systemProfile,
  },
  thresholds: {
    'checks{phase:load}': ['rate>=0.999'],
    'http_req_failed{phase:load}': ['rate<0.001'],
    'sre_successful_request_duration{phase:load}': ['p(95)<300', 'p(99)<500'],
  },
  summaryTrendStats: ['p(50)', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  // Keep the clock-sensitive check in setup: k6 may re-evaluate init code while
  // building the end-of-test summary after a long workload has completed.
  requireJwtTtl(accessToken, requiredTokenTtlMs);
  return verifyB1Fixture({ baseUrl, accessToken, runId, pageSize: chatPageSize, timeout: httpTimeout });
}

function semanticSuccess(response) {
  if (response.status !== 200) return false;
  try {
    const payload = response.json();
    const data = payload && payload.data;
    const chats = data && data.chats;
    const sample = Array.isArray(chats) ? chats[0] : null;
    return Boolean(
      payload &&
      payload.success === true &&
      data &&
      Array.isArray(chats) &&
      chats.length === chatPageSize &&
      data.hasNext === true &&
      sample &&
      typeof sample.chatId === 'number' &&
      typeof sample.chatTitle === 'string'
    );
  } catch (_) {
    return false;
  }
}

function classifyFailure(response, semanticOk) {
  const status = response.status;
  const tags = { phase: 'load' };
  errorRequests.add(1, tags);
  if (status === 401) http401.add(1, tags);
  else if (status === 403) http403.add(1, tags);
  else if (status === 429) http429.add(1, tags);
  else if (status >= 400 && status < 500) other4xx.add(1, tags);
  else if (status >= 500 && status < 600) http5xx.add(1, tags);
  else if (status === 0 && response.error_code === 1050) timeoutErrors.add(1, tags);
  else if (status === 0) transportErrors.add(1, tags);
  else if (status === 200 && !semanticOk) semanticFailures.add(1, tags);
  else unexpectedStatuses.add(1, tags);
}

export default function () {
  const response = http.get(endpoint, {
    headers: {
      Authorization: `Bearer ${accessToken}`,
      Accept: 'application/json',
      'X-SRE-Run-Id': runId,
    },
    timeout: httpTimeout,
    tags: {
      name: 'GET /api/v1/chats?size=20',
      endpoint: 'authenticated_chat_list',
      phase: 'load',
    },
  });

  const semanticOk = semanticSuccess(response);
  const requestSucceeded = response.status === 200 && semanticOk;
  check(response, {
    'HTTP 200 with valid 20-chat page and hasNext': () => requestSucceeded,
  }, { phase: 'load' });

  if (requestSucceeded) {
    successfulRequests.add(1, { phase: 'load' });
    successfulRequestDuration.add(response.timings.duration, { phase: 'load' });
  } else {
    classifyFailure(response, semanticOk);
  }
}
