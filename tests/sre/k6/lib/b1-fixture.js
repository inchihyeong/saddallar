import http from 'k6/http';
import { requiredEnv } from './sre-safety.js';

const seedPrefix = '[SRE-B1-SEED]';

// One-time setup-only reads. Their HTTP samples carry phase=setup so workload
// thresholds and offline recovery windows can select phase=load exclusively.
export function verifyB1Fixture({ baseUrl, accessToken, runId, pageSize, timeout }) {
  const expectedEmail = requiredEnv('SRE_TEST_USER_EMAIL');
  const common = {
    headers: {
      Authorization: `Bearer ${accessToken}`,
      Accept: 'application/json',
      'X-SRE-Run-Id': runId,
    },
    timeout,
    tags: { phase: 'setup' },
  };
  const userResponse = http.get(`${baseUrl}/api/v1/users/me`, common);
  let userMatches = false;
  try {
    const payload = userResponse.json();
    userMatches = Boolean(
      userResponse.status === 200 &&
      payload && payload.success === true &&
      payload.data && typeof payload.data.email === 'string' &&
      payload.data.email.toLowerCase() === expectedEmail.toLowerCase()
    );
  } catch (_) {
    userMatches = false;
  }
  if (!userMatches) {
    throw new Error('B1 fixture preflight failed: authenticated user did not match the configured B1 identity');
  }

  const chatResponse = http.get(`${baseUrl}/api/v1/chats?size=${pageSize}`, common);
  let pageMatches = false;
  try {
    const payload = chatResponse.json();
    const data = payload && payload.data;
    const chats = data && data.chats;
    pageMatches = Boolean(
      chatResponse.status === 200 &&
      payload && payload.success === true &&
      Array.isArray(chats) && chats.length === pageSize &&
      data.hasNext === true &&
      chats.every((chat) => chat && typeof chat.chatTitle === 'string' && chat.chatTitle.startsWith(seedPrefix))
    );
  } catch (_) {
    pageMatches = false;
  }
  if (!pageMatches) {
    throw new Error('B1 fixture preflight failed: first page is not the fixed SRE seed Chat dataset');
  }
  return { fixture: 'B1', pageSize };
}
