import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { test } from 'node:test';
import { buildServer } from './http.mjs';
import { appOrigin } from './origin.mjs';

test('issued short links use the stable app hostname, not a revision or a request header', () => {
  assert.equal(appOrigin({
    CONTAINER_APP_NAME: 'url-poc',
    CONTAINER_APP_ENV_DNS_SUFFIX: 'demo.japaneast.azurecontainerapps.io',
    CONTAINER_APP_HOSTNAME: 'url-poc--revision.demo.japaneast.azurecontainerapps.io',
  }), 'https://url-poc.demo.japaneast.azurecontainerapps.io');
  assert.throws(() => appOrigin({ CONTAINER_APP_NAME: 'url-poc' }), /DNS suffix/);
});

test('PoC HTTP contract protects writes, replays the same result and checks redirect expiry', async t => {
  const token = randomBytes(32).toString('hex');
  const digest = createHash('sha256').update(token).digest();
  const requests = new Map();
  const links = new Map();
  let baseUrl;
  const server = buildServer({
    digest,
    get baseUrl() { return baseUrl; },
    repository: {
      create(key, hash, input) {
        if (requests.has(key)) {
          const original = requests.get(key);
          return hash.equals(original.hash) ? { ...original.result, replayed: true } : { conflict: true };
        }
        const shortCode = `abc${String(links.size + 1).padStart(8, '0')}`;
        const result = { shortCode, expiresAt: input.expiresAt, replayed: false };
        links.set(shortCode, { destination: input.url, expired: false });
        requests.set(key, { hash, result });
        return result;
      },
      lookup(code) { return links.get(code); },
    },
  }).listen(0, '127.0.0.1');
  t.after(() => server.close());
  await once(server, 'listening');
  baseUrl = `http://127.0.0.1:${server.address().port}`;

  const create = (url, authorization = `Bearer ${token}`, key = 'same-request') =>
    fetch(`${baseUrl}/v1/urls`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'idempotency-key': key, authorization },
      body: JSON.stringify({ url }),
    });
  assert.equal((await create('https://example.com/test', '')).status, 401);
  assert.equal((await create('https://other.example/test')).status, 400);
  assert.equal((await create('https://example.com/test', `Bearer ${token}`, 'bad/key')).status, 400);
  const concurrent = await Promise.all(Array.from({ length: 4 }, () => create('https://example.com/test')));
  const flags = concurrent.map(response => response.headers.get('idempotent-replayed'));
  assert.deepEqual(flags.sort(), ['false', 'true', 'true', 'true']);
  const [result, ...duplicates] = await Promise.all(concurrent.map(async response => {
    assert.equal(response.status, 201);
    const body = await response.json();
    assert.equal(response.headers.get('location'), body.shortUrl);
    return body;
  }));
  for (const duplicate of duplicates) assert.deepEqual(duplicate, result);
  const replay = await create('https://example.com/test');
  assert.equal(replay.status, 201);
  assert.equal(replay.headers.get('idempotent-replayed'), 'true');
  assert.deepEqual(await replay.json(), result);
  assert.equal((await create('https://example.com/different')).status, 409);
  assert.equal(links.size, 1);

  const link = `${baseUrl}/${result.shortCode}`;
  const redirect = await fetch(link, { redirect: 'manual' });
  assert.equal(redirect.status, 302);
  assert.equal(redirect.headers.get('location'), 'https://example.com/test');
  assert.equal(redirect.headers.get('cache-control'), 'no-store');
  links.get(result.shortCode).expired = true;
  assert.equal((await fetch(link, { redirect: 'manual' })).status, 410);
  assert.equal((await fetch(`${baseUrl}/zzzzzzzzzzz`, { redirect: 'manual' })).status, 404);
});
