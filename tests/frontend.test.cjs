const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const web = path.join(__dirname, '..', 'src', 'lol_agent', 'app', 'web');
const read = name => fs.readFileSync(path.join(web, name), 'utf8');

test('training.js uses the primary training goal endpoint', () => {
  const source = read('training.js');
  assert.match(source, /['"]\/training\/goal['"]/);
  assert.doesNotMatch(source, /\/training\/cs-goal/);
});

test('trends page renders each average once and avoids redundant ternaries', () => {
  const source = read('trends.js');
  const html = read('index.html');
  assert.doesNotMatch(source, /trendsGoldAvg|trendsCsAvg|trendsDeathAvg/);
  assert.doesNotMatch(html, /trendsGoldAvg|trendsCsAvg|trendsDeathAvg/);
  assert.doesNotMatch(source, /\? peak : peak/);
  assert.doesNotMatch(source, /\? 0 : 0/);
  assert.match(source, /const yMax = peak;/);
  assert.match(source, /const baseline = 0;/);
});

test('harness.js keeps polling with bounded retry and backoff', () => {
  const source = read('harness.js');
  assert.match(source, /HARNESS_POLL_MAX_RETRIES/);
  assert.match(source, /HARNESS_POLL_MAX_DELAY/);
  assert.match(source, /scheduleHarnessPoll/);
  assert.match(source, /error\.retryable !== false && failures < HARNESS_POLL_MAX_RETRIES/);
  assert.match(source, /Math\.min\(HARNESS_POLL_MAX_DELAY/);
});
