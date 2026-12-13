import { Agent, get } from 'node:https';
import { performance } from 'node:perf_hooks';
import { setTimeout } from 'node:timers/promises';

const { POC_SHORT_URL, POC_RUN_ID, POC_RETEST_RPS } = process.env;
const baselineRates = [25, 75, 150];
const retestRate = baselineRates.find(rps => String(rps) === POC_RETEST_RPS);
if (POC_RETEST_RPS !== undefined && retestRate === undefined) {
  throw new Error('POC_RETEST_RPS must be 25, 75, or 150.');
}
const stages = retestRate === undefined ? baselineRates : [retestRate];
const stageSeconds = retestRate === undefined ? 30 : 300;
const target = new URL(POC_SHORT_URL ?? '');
if (target.protocol !== 'https:' ||
    !/^[a-z0-9-]+\.[a-z0-9-]+\.japaneast\.azurecontainerapps\.io$/.test(target.hostname) ||
    !/^\/[A-Za-z0-9]{11}$/.test(target.pathname) ||
    target.search || target.hash || target.port || target.username || target.password ||
    !/^[a-z0-9-]{1,40}$/.test(POC_RUN_ID ?? '')) {
  throw new Error('Set POC_SHORT_URL to a valid short link on the Japan East PoC and POC_RUN_ID to a run identifier.');
}

const destination = 'https://example.com/azure-url-poc?source=load';
const maxInFlight = 24;
const timeoutMs = 5000;
const targetP99Ms = 50;
const agent = new Agent({ keepAlive: true, maxSockets: maxInFlight });

function getRedirect() {
  return new Promise(resolve => {
    const request = get(target, { agent, signal: AbortSignal.timeout(timeoutMs) }, response => {
      const status = response.statusCode;
      const ok = status === 302 && response.headers.location === destination;
      response.on('error', () => resolve({ ok: false, key: 'body_error' }));
      response.on('end', () => resolve({ ok, key: ok || status !== 302 ? String(status) : 'wrong_location' }));
      response.resume();
    });
    request.on('error', error => resolve({ ok: false, key: error.code === 'ABORT_ERR' ? 'timeout' : 'network_error' }));
  });
}

function percentile(sorted, quantile) {
  return sorted.length ? sorted[Math.ceil(sorted.length * quantile) - 1] : null;
}

async function runStage(rps, seconds) {
  const interval = 1000 / rps;
  const start = performance.now();
  const inFlight = new Set();
  const hits = [];
  const responses = {};
  let sent = 0;
  let skipped = 0;
  let failed = 0;
  let stoppedEarly = false;

  for (let index = 0; index < rps * seconds; index++) {
    const completed = hits.length + failed;
    if (completed >= 25 && failed / completed > 0.1) {
      stoppedEarly = true;
      break;
    }
    const due = start + index * interval;
    const delay = due - performance.now();
    if (delay > 0) await setTimeout(delay);
    if (inFlight.size >= maxInFlight || performance.now() - due > 100) {
      skipped++;
      continue;
    }
    sent++;
    const pending = getRedirect().then(({ ok, key }) => {
      responses[key] = (responses[key] ?? 0) + 1;
      // Measure from scheduled arrival so client scheduling delay is not hidden.
      if (ok) hits.push(performance.now() - due);
      else failed++;
      inFlight.delete(pending);
    });
    inFlight.add(pending);
  }
  if (!stoppedEarly) await setTimeout(Math.max(0, start + seconds * 1000 - performance.now()));
  await Promise.all(inFlight);
  const elapsedSeconds = (performance.now() - start) / 1000;
  hits.sort((a, b) => a - b);
  const p99 = percentile(hits, 0.99);
  const eligible = !stoppedEarly && sent + skipped === rps * seconds && hits.length >= 500;
  return {
    targetRps: rps, seconds, elapsedSeconds, completedRps: sent / elapsedSeconds,
    sent, successful: hits.length, skipped, failed, responses, stoppedEarly,
    p50Ms: percentile(hits, 0.5), p95Ms: percentile(hits, 0.95), p99Ms: p99,
    passes: eligible && skipped === 0 && failed === 0 && p99 < targetP99Ms,
  };
}

try {
  const startTime = new Date();
  const first = await getRedirect();
  if (!first.ok) throw new Error(`Warm-up link did not return the expected 302 and Location: ${first.key}`);
  const warm = await runStage(10, 15);
  if (warm.failed || warm.skipped || warm.stoppedEarly) throw new Error(`Warm-up failed: ${JSON.stringify(warm.responses)}`);

  const results = [];
  for (const rps of stages) {
    const stage = await runStage(rps, stageSeconds);
    results.push(stage);
    if (stage.stoppedEarly) break;
    if (rps !== stages.at(-1)) await setTimeout(2000);
  }
  console.log(`URL_POC_LOAD ${JSON.stringify({
    runId: POC_RUN_ID,
    startedAt: startTime.toISOString(),
    finishedAt: new Date().toISOString(),
    targetP99Ms,
    maxInFlight,
    timeoutMs,
    warmup: { targetRps: 10, seconds: 15, successful: warm.successful },
    stages: results,
  })}`);
} finally {
  agent.destroy();
}
