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
const runAnchor = new Counter('sre_run_anchor');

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

function requiredPositiveInteger(name) {
  const value = requiredEnv(name);
  if (!/^[1-9]\d*$/.test(value)) throw new Error(`${name} must be a positive integer`);
  return Number(value);
}

const lowRate = requiredPositiveInteger('LOW_RATE');
const highRate = requiredPositiveInteger('HIGH_RATE');
const lowDuration = (__ENV.LOW_DURATION || '60s').trim();
const highDuration = (__ENV.HIGH_DURATION || '60s').trim();
const recoveryDuration = (__ENV.RECOVERY_DURATION || '180s').trim();
const lowDurationMs = parseDurationMs(lowDuration, 'LOW_DURATION');
const highDurationMs = parseDurationMs(highDuration, 'HIGH_DURATION');
const recoveryDurationMs = parseDurationMs(recoveryDuration, 'RECOVERY_DURATION');
const httpTimeout = (__ENV.HTTP_TIMEOUT || '10s').trim();
const httpTimeoutMs = parseDurationMs(httpTimeout, 'HTTP_TIMEOUT');
const gracefulStop = (__ENV.GRACEFUL_STOP || `${httpTimeoutMs + 5000}ms`).trim();
const gracefulStopMs = parseDurationMs(gracefulStop, 'GRACEFUL_STOP');
const tokenSafetyMargin = (__ENV.TOKEN_SAFETY_MARGIN || '60s').trim();
const tokenSafetyMarginMs = parseDurationMs(tokenSafetyMargin, 'TOKEN_SAFETY_MARGIN');
requireJwtTtl(
  accessToken,
  lowDurationMs + highDurationMs + recoveryDurationMs + gracefulStopMs + (2 * httpTimeoutMs) + tokenSafetyMarginMs
);

const vuSafetyFactor = 1.2;
const lowPreAllocatedVUs = positiveIntegerEnv(
  'LOW_PREALLOCATED_VUS', Math.max(1, Math.ceil((lowRate * httpTimeoutMs / 1000) * vuSafetyFactor))
);
const highPreAllocatedVUs = positiveIntegerEnv(
  'HIGH_PREALLOCATED_VUS', Math.max(1, Math.ceil((highRate * httpTimeoutMs / 1000) * vuSafetyFactor))
);

const chatPageSize = positiveIntegerEnv('CHAT_PAGE_SIZE', 20);
if (chatPageSize !== 20) {
  throw new Error('B1 recovery uses GET /api/v1/chats?size=20; CHAT_PAGE_SIZE must be 20');
}
const endpoint = `${baseUrl}/api/v1/chats?size=${chatPageSize}`;
http.setResponseCallback(http.expectedStatuses(200));

function phase(name, startTime, rate, duration) {
  const preAllocatedVUs = name === 'overload' ? highPreAllocatedVUs : lowPreAllocatedVUs;
  return {
    executor: 'constant-arrival-rate',
    startTime,
    rate,
    timeUnit: '1s',
    duration,
    preAllocatedVUs,
    maxVUs: preAllocatedVUs,
    gracefulStop,
  };
}

export const options = {
  scenarios: {
    normal_before: phase('normal_before', '0s', lowRate, lowDuration),
    overload: phase('overload', `${lowDurationMs}ms`, highRate, highDuration),
    normal_after: phase('normal_after', `${lowDurationMs + highDurationMs}ms`, lowRate, recoveryDuration),
  },
  tags: {
    experiment: 'B1-RECOVERY',
    run_id: runId,
    system_profile: systemProfile,
  },
  // Intentionally no SLO threshold: the HIGH phase is expected to overload.
  summaryTrendStats: ['p(50)', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  const fixture = verifyB1Fixture({ baseUrl, accessToken, runId, pageSize: chatPageSize, timeout: httpTimeout });
  // This setup-only custom point anchors all scenario offsets to a precise UTC timestamp.
  runAnchor.add(1, { phase: 'anchor' });
  return fixture;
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
    tags: { name: 'GET /api/v1/chats?size=20', endpoint: 'authenticated_chat_list', phase: 'load' },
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
