import { createHash, timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';

const keyPattern = /^[A-Za-z0-9_-]{1,96}$/;
const codePattern = /^\/([A-Za-z0-9]{11})$/;
const maxBodyBytes = 4096;

function respond(res, status, body, headers = {}) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', ...headers });
  res.end(JSON.stringify(body));
}

function validate(body) {
  if (!body || typeof body.url !== 'string' || body.url.length > 2048 ||
      Object.keys(body).some(key => key !== 'url' && key !== 'expiresAt')) return null;
  let url;
  try { url = new URL(body.url); } catch { return null; }
  if (url.origin !== 'https://example.com' || url.username || url.password ||
      url.href.length > 2048) return null;

  let expiresAt = null;
  if (Object.hasOwn(body, 'expiresAt')) {
    const input = body.expiresAt;
    if (typeof input !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{3})?Z$/.test(input)) return null;
    expiresAt = new Date(input);
    if (!Number.isFinite(expiresAt.getTime()) ||
        expiresAt.toISOString() !== (input.length === 20 ? input.replace('Z', '.000Z') : input)) return null;
  }
  return { url: url.href, expiresAt };
}

export function buildServer({ repository, baseUrl, digest }) {
  return createServer({ requestTimeout: 15_000, headersTimeout: 10_000 }, async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    const path = req.url;
    try {
      if (req.method === 'GET' && (path === '/' || path === '/healthz')) {
        return respond(res, 200, { service: 'url-shortener-poc', status: 'ok' });
      }
      if (req.method === 'POST' && path === '/v1/urls') {
        const auth = /^Bearer ([a-f0-9]{64})$/.exec(req.headers.authorization ?? '');
        if (!auth || !timingSafeEqual(createHash('sha256').update(auth[1]).digest(), digest)) {
          return respond(res, 401, { error: 'UNAUTHORIZED' });
        }
        const key = req.headers['idempotency-key'];
        if (typeof key !== 'string' || !keyPattern.test(key)) {
          return respond(res, 400, { error: 'INVALID_IDEMPOTENCY_KEY' });
        }
        if (!/^application\/json(?:\s*;|$)/i.test(req.headers['content-type'] ?? '')) {
          return respond(res, 415, { error: 'EXPECTED_JSON' });
        }
        const chunks = [];
        let size = 0;
        for await (const chunk of req.iterator({ destroyOnReturn: false })) {
          size += chunk.length;
          if (size > maxBodyBytes) {
            req.resume();
            return respond(res, 413, { error: 'BODY_TOO_LARGE' }, { Connection: 'close' });
          }
          chunks.push(chunk);
        }
        let body;
        try { body = JSON.parse(Buffer.concat(chunks)); } catch {
          return respond(res, 400, { error: 'INVALID_JSON' });
        }
        const input = validate(body);
        if (!input) return respond(res, 400, { error: 'INVALID_URL_OR_EXPIRATION' });
        const hash = createHash('sha256').update(JSON.stringify(input)).digest();
        const result = await repository.create(key, hash, input);
        if (result.conflict) return respond(res, 409, { error: 'IDEMPOTENCY_KEY_REUSED' });
        if (result.invalidExpiration) return respond(res, 400, { error: 'INVALID_EXPIRATION' });
        const shortUrl = `${baseUrl}/${result.shortCode}`;
        return respond(res, 201, { shortCode: result.shortCode, shortUrl, expiresAt: result.expiresAt }, {
          Location: shortUrl,
          'Idempotent-Replayed': String(result.replayed),
        });
      }
      const code = codePattern.exec(path);
      if (req.method === 'GET' && code) {
        const result = await repository.lookup(code[1]);
        if (!result) return respond(res, 404, { error: 'SHORT_CODE_NOT_FOUND' });
        if (result.expired) return respond(res, 410, { error: 'SHORT_CODE_EXPIRED' });
        res.writeHead(302, { Location: result.destination });
        return res.end();
      }
      return respond(res, 404, { error: 'NOT_FOUND' });
    } catch (error) {
      console.error('PoC request failed', { code: error.code ?? error.name, number: error.number });
      if (!res.headersSent && !res.destroyed) respond(res, 503, { error: 'DEPENDENCY_UNAVAILABLE' });
    }
  });
}
