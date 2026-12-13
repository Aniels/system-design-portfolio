import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const [html, functionalJson, loadJson] = await Promise.all(
  ['../presentation.html', 'e2e-result.json', 'load-result.json']
    .map(path => readFile(new URL(path, import.meta.url), 'utf8')),
);
const functional = JSON.parse(functionalJson);
const load = JSON.parse(loadJson);

test('the offline presentation reports every recorded E2E response', () => {
  const rows = [...html.matchAll(/<tr data-check="([^"]+)">([\s\S]*?)<\/tr>/g)];
  assert.deepEqual(rows.map(([, id, row]) => ({
    id,
    statuses: [...row.matchAll(/\b[1-5]\d{2}\b/g)].map(([status]) => Number(status)),
  })), functional.checks.map(({ id, observed }) => ({
    id,
    statuses: [observed].flat(),
  })));
  assert.ok(html.includes(`<time datetime="${functional.finishedAt}">`));
});

test('the offline presentation reports measured latency, sample counts, and verdicts', () => {
  const rows = [...html.matchAll(/<tr data-rate="(\d+)">([\s\S]*?)<\/tr>/g)];
  const count = value => value.toLocaleString('en-US');
  const ms = value => `${value.toFixed(1)} ms`;
  assert.deepEqual(rows.map(([, rate, row]) => [
    Number(rate),
    ...[...row.matchAll(/<td(?: [^>]*)?>([^<]*)<\/td>/g)].map(([, cell]) => cell),
  ]), load.stages.map(stage => [
    stage.targetRps,
    stage.completedRps.toFixed(1),
    `${count(stage.successful)} / ${count(stage.sent)}`,
    `${count(stage.failed)} / ${count(stage.skipped)}`,
    ms(stage.p50Ms),
    ms(stage.p95Ms),
    ms(stage.p99Ms),
    count(stage.successful - Math.ceil(stage.successful * 0.99)),
    stage.passes ? '達標' : '未達標',
  ]));
  assert.ok(html.includes(`<time datetime="${load.finishedAt}">`));
});
