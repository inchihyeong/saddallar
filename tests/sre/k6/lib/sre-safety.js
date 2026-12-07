import encoding from 'k6/encoding';

export const PROD_HOSTS = new Set(['api.saddallar.site']);

export function requireBaseUrl(rawUrl, env = __ENV) {
  if (typeof rawUrl !== 'string') {
    throw new Error('BASE_URL must be HTTPS and contain no credentials, query, or fragment');
  }

  // k6's JS runtime does not provide the browser URL global. Parse the small
  // HTTPS origin/base-path subset needed here without adding a remote module.
  const urlMatch = rawUrl.match(/^https:\/\/([^/?#]+)(\/[^?#]*)?$/i);
  if (!urlMatch || urlMatch[1].includes('@') || /\s|\\/.test(urlMatch[1])) {
    throw new Error('BASE_URL must be HTTPS and contain no credentials, query, or fragment');
  }
  const authority = urlMatch[1];
  let hostname;
  let portText = '';
  if (authority.startsWith('[')) {
    const ipv6 = authority.match(/^\[([0-9A-Fa-f:.]+)\](?::([0-9]+))?$/);
    if (!ipv6 || !ipv6[1].includes(':')) {
      throw new Error('BASE_URL must be a valid HTTPS URL');
    }
    hostname = ipv6[1].toLowerCase();
    portText = ipv6[2] || '';
  } else {
    const hostPort = authority.match(/^([A-Za-z0-9.-]+)(?::([0-9]+))?$/);
    if (!hostPort) throw new Error('BASE_URL must be a valid HTTPS URL');
    hostname = hostPort[1].toLowerCase().replace(/\.$/, '');
    portText = hostPort[2] || '';
    if (
      !hostname || hostname.includes('..') ||
      hostname.split('.').some((label) => !label || label.startsWith('-') || label.endsWith('-'))
    ) {
      throw new Error('BASE_URL must be a valid HTTPS URL');
    }
  }
  if (portText && (Number(portText) < 1 || Number(portText) > 65535)) {
    throw new Error('BASE_URL must be a valid HTTPS URL');
  }

  if (PROD_HOSTS.has(hostname) && env.SRE_ALLOW_PROD !== 'true') {
    throw new Error('Refusing production host; set SRE_ALLOW_PROD=true only for an approved run');
  }
  const expectedHost = (env.EXPECTED_HOST || '').trim().toLowerCase();
  if (expectedHost && hostname !== expectedHost) {
    throw new Error('BASE_URL host does not match EXPECTED_HOST');
  }
  return rawUrl.replace(/\/+$/, '');
}

export function parseDurationMs(value, name = 'duration') {
  if (typeof value !== 'string' || value.length === 0) {
    throw new Error(`${name} must use units such as 60s, 90s, or 3m`);
  }
  const factors = { ms: 1, s: 1000, m: 60000, h: 3600000 };
  const part = /(\d+(?:\.\d+)?)(ms|s|m|h)/g;
  let position = 0;
  let total = 0;
  let match;
  while ((match = part.exec(value)) !== null) {
    if (match.index !== position) {
      throw new Error(`${name} must use units such as 60s, 90s, or 3m`);
    }
    const amount = Number(match[1]);
    if (!Number.isFinite(amount) || amount <= 0) {
      throw new Error(`${name} must be positive`);
    }
    total += amount * factors[match[2]];
    position = part.lastIndex;
  }
  if (position !== value.length || position === 0 || !Number.isFinite(total) || total <= 0) {
    throw new Error(`${name} must use units such as 60s, 90s, or 3m`);
  }
  return total;
}

export function decodeJwtExp(token) {
  try {
    const parts = token.split('.');
    if (
      parts.length !== 3 ||
      parts.some((part) => !part || !/^[A-Za-z0-9_-]+={0,2}$/.test(part))
    ) throw new Error();
    const header = JSON.parse(encoding.b64decode(parts[0], 'rawurl', 's'));
    const payloadText = encoding.b64decode(parts[1], 'rawurl', 's');
    const payload = JSON.parse(payloadText);
    if (
      !header || typeof header !== 'object' || Array.isArray(header) ||
      !payload || typeof payload !== 'object' || Array.isArray(payload) ||
      typeof payload.exp !== 'number' || !Number.isFinite(payload.exp) || payload.exp <= 0
    ) {
      throw new Error();
    }
    return payload.exp;
  } catch (_) {
    throw new Error('ACCESS_TOKEN is not a decodable JWT with a numeric exp claim');
  }
}

export function requireJwtTtl(token, requiredMs, nowMs = Date.now()) {
  const expMs = decodeJwtExp(token) * 1000;
  if (expMs - nowMs <= requiredMs) {
    throw new Error('ACCESS_TOKEN expires before the expected run, graceful stop, and safety margin');
  }
  return expMs;
}

export function requiredEnv(name, env = __ENV) {
  const value = (env[name] || '').trim();
  if (!value) throw new Error(`Missing required environment variable: ${name}`);
  return value;
}

export function positiveIntegerEnv(name, fallback, env = __ENV) {
  const raw = (env[name] || '').trim();
  if (!raw) return fallback;
  if (!/^[1-9]\d*$/.test(raw)) throw new Error(`${name} must be a positive integer`);
  return Number(raw);
}

export function validateSystemProfile(value) {
  if (value !== 'low-cost' && value !== 'ha') {
    throw new Error('SRE_SYSTEM_PROFILE must be low-cost or ha');
  }
  return value;
}
