import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { writeFile } from 'node:fs/promises';
import { setTimeout } from 'node:timers/promises';

const { POC_BASE_URL, POC_WRITE_TOKEN, POC_EVIDENCE_FILE } = process.env;
if (!POC_BASE_URL || !POC_WRITE_TOKEN) throw new Error('Set POC_BASE_URL and POC_WRITE_TOKEN');
const base = new URL(POC_BASE_URL).origin;
const destination = 'https://example.com/azure-url-poc?source=interview';
const key = randomUUID();
const checks = [];
const runStarted = new Date();
const create = (idempotencyKey, url, expiresAt, authenticated = true) => fetch(`${base}/v1/urls`, {
  method: 'POST',
  headers: {
    ...(authenticated ? { authorization: `Bearer ${POC_WRITE_TOKEN}` } : {}),
    'idempotency-key': idempotencyKey,
    'content-type': 'application/json',
  },
  body: JSON.stringify({ url, expiresAt }),
  signal: AbortSignal.timeout(25_000),
});
const read = url => fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(25_000) });

async function expectStatus(response, status) {
  assert.equal(response.status, status, `Expected ${status}; got ${response.status} ${response.statusText}`);
  return response;
}

const liveness = await expectStatus(await read(`${base}/healthz`), 200);
assert.deepEqual(await liveness.json(), { service: 'url-shortener-poc', status: 'ok' });
checks.push({ id: 'health', observed: liveness.status });
checks.push({ id: 'unauthenticated', observed: (await expectStatus(await create(key, destination, undefined, false), 401)).status });
checks.push({ id: 'destination-guard', observed: (await expectStatus(await create(key, 'https://other.example/unsafe'), 400)).status });

// Reuse one key if SQL is still waking up; do not create a new request after an uncertain result.
for (let attempt = 0; ; attempt++) {
  const warm = await create(`warm-${key}`, destination);
  if (warm.status !== 503 || attempt >= 5) {
    await expectStatus(warm, 201);
    break;
  }
  await setTimeout(4000);
}

const concurrent = await Promise.all(Array.from({ length: 4 }, () => create(key, destination)));
for (const response of concurrent) await expectStatus(response, 201);
const replayFlags = concurrent.map(response => response.headers.get('idempotent-replayed'));
assert.equal(replayFlags.filter(flag => flag === 'false').length, 1);
assert.equal(replayFlags.filter(flag => flag === 'true').length, 3);
const [result, ...duplicates] = await Promise.all(concurrent.map(response => response.json()));
for (const duplicate of duplicates) assert.deepEqual(duplicate, result);
assert.equal(new URL(result.shortUrl).origin, base);
assert.match(result.shortCode, /^[0-9A-Za-z]{11}$/);
assert.equal(new URL(result.shortUrl).pathname, `/${result.shortCode}`);
assert.ok(concurrent.every(response => response.headers.get('location') === result.shortUrl));
checks.push({ id: 'concurrent-create', observed: concurrent.map(response => response.status), newResponse: 1, sameShortCode: true });
const replay = await expectStatus(await create(key, destination), 201);
assert.equal(replay.headers.get('idempotent-replayed'), 'true');
assert.deepEqual(await replay.json(), result);
checks.push({ id: 'replay', observed: replay.status, sameShortCode: true });
console.log('PASS concurrent create and same-key replay: one short URL and one initial write');
checks.push({ id: 'conflict', observed: (await expectStatus(await create(key, 'https://example.com/changed'), 409)).status });
const redirect = await expectStatus(await read(result.shortUrl), 302);
assert.equal(redirect.headers.get('location'), destination);
assert.equal(redirect.headers.get('cache-control'), 'no-store');
checks.push({ id: 'redirect', observed: redirect.status, locationMatches: true, cacheControl: 'no-store' });
checks.push({ id: 'unknown', observed: (await expectStatus(await read(`${base}/zzzzzzzzzzz`), 404)).status });
console.log('PASS unauthorized/invalid requests, conflicting body, exact redirect location and unknown URL');

const expiresAt = new Date(Date.now() + 12_000).toISOString();
const expiring = await (await expectStatus(await create(randomUUID(), destination, expiresAt), 201)).json();
const active = await expectStatus(await read(expiring.shortUrl), 302);
await setTimeout(Math.max(0, Date.parse(expiresAt) - Date.now() + 1000));
const expired = await expectStatus(await read(expiring.shortUrl), 410);
checks.push({ id: 'expiry', observed: [active.status, expired.status] });
console.log('PASS active 302 becomes 410 after expiration');

if (POC_EVIDENCE_FILE) {
  const finishedAt = new Date();
  await writeFile(POC_EVIDENCE_FILE, `${JSON.stringify({
    startedAt: runStarted.toISOString(),
    finishedAt: finishedAt.toISOString(),
    durationMs: finishedAt - runStarted,
    checks,
  }, null, 2)}\n`, { flag: 'wx' });
}
