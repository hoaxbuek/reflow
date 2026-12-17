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

test('compare view reads cached games and renders the compare endpoint response', () => {
  const source = read('compare.js');
  const html = read('index.html');
  assert.match(source, /'\/trends\?limit=20'/);
  assert.match(source, /\/compare\?game_ids=/);
  assert.match(source, /compare-table/);
  assert.match(source, /compare-findings/);
  for (const id of ['compareForm', 'compareGameA', 'compareGameB', 'compareGameC', 'compareResult', 'compareStatus']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /src="\/compare\.js"/);
  assert.match(html, /data-view-target="compare"/);
});

test('weekly view loads the cached weekly report and exports Markdown', () => {
  const source = read('weekly.js');
  const html = read('index.html');
  assert.match(source, /'\/reports\/weekly\?limit=10'/);
  assert.match(source, /reflow-weekly-report\.md/);
  assert.match(source, /markdown/);
  assert.match(source, /weeklyPrint/);
  for (const id of ['weeklyReport', 'weeklyStatus', 'weeklyExport', 'weeklyPrint', 'weeklyRefresh']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /src="\/weekly\.js"/);
  assert.match(html, /data-view-target="weekly"/);
});

test('new views stay mutually exclusive with existing light-theme views', () => {
  const css = read('styles.css');
  assert.match(css, /body\[data-view="compare"\] \.view-compare/);
  assert.match(css, /body\[data-view="weekly"\] \.view-weekly/);
  assert.match(css, /@media print/);
  assert.match(read('app.js'), /compare: 'compareTitle', weekly: 'weeklyTitle'/);
});
