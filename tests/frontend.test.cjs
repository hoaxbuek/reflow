const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.join(__dirname, '..');
const web = path.join(root, 'src', 'lol_agent', 'app', 'web');
const read = name => fs.readFileSync(path.join(web, name), 'utf8');
const exists = name => fs.existsSync(path.join(web, name));

test('peripheral views, panels and scripts are physically removed', () => {
  const html = read('index.html');
  const app = read('app.js');
  const api = fs.readFileSync(path.join(root, 'src', 'lol_agent', 'app', 'api.py'), 'utf8');
  for (const script of ['compare.js', 'harness.js', 'highlights.js', 'live.js', 'training.js', 'trends.js', 'weekly.js']) {
    assert.equal(exists(script), false, `${script} should be deleted`);
    assert.ok(!html.includes(script), `${script} should not be referenced`);
  }
  for (const id of ['trends', 'compare', 'weekly', 'harness', 'highlights-panel', 'cs-training',
    'liveCompanion', 'playerProfileDialog', 'playerProfileButton', 'shareButton']) {
    assert.ok(!html.includes(`id="${id}"`), `removed element #${id} still present`);
  }
  assert.doesNotMatch(html, /data-view-target=/);
  for (const route of ['/trends', '/training/', '/compare?', '/reports/', '/memory/profile', '/harness/', '/shares']) {
    assert.ok(!app.includes(route), `app.js still calls ${route}`);
    assert.ok(!api.includes(`"${route}`), `api.py still registers ${route}`);
  }
  assert.doesNotMatch(app, /playerProfileDialog|loadSharedMatch|createShareLink|approve_goal/);
});

test('data stage and AI coach share one side-by-side workspace, prompt above answers', () => {
  const css = read('styles.css');
  const html = read('index.html');
  const app = read('app.js');
  const wsPos = html.indexOf('class="workspace"');
  const dataPos = html.indexOf('id="dataStage"');
  const coachPos = html.indexOf('class="panel coach-panel"');
  assert.ok(wsPos > html.indexOf('id="overview"'));
  assert.ok(dataPos > wsPos && coachPos > dataPos, 'data stage must precede coach inside workspace');
  assert.ok(html.indexOf('id="chatForm"') < html.indexOf('id="suggestions"'));
  assert.ok(html.indexOf('id="suggestions"') < html.indexOf('id="chatMessages"'));
  assert.ok(html.includes('class="send-label">提问'));
  assert.ok(css.includes('min-height: 78px; max-height: 160px'));
  assert.ok(css.includes('grid-template-areas: "data coach"'));
  assert.ok(css.includes('grid-template-columns: minmax(0, 1fr) minmax(0, 1fr)'));
  assert.ok(css.includes('body[data-view="overview"] { overflow: hidden; }'));
  assert.ok(css.includes('grid-template-columns: minmax(0, 1fr) auto; gap: 6px;'));
  assert.ok(css.includes('.data-tab-panels { flex: 1; min-height: 0; overflow-y: auto;'));
  assert.ok(css.includes('.coach-panel .chat-messages { flex: 1 1 auto;'));
  assert.ok(app.includes('function activateDataTab(name)'));
  assert.ok(app.includes(".send-label').textContent = sending ? '取消' : '提问'"));
  assert.ok(app.includes('/sessions/${encodeURIComponent(sessionId)}/review/stream'));
  assert.ok(app.includes('citationPanel(citations)'));
  assert.ok(app.includes('knowledge_base_label') && app.includes('知识库：'));
  assert.ok(css.includes('.kb-badge'));
  assert.ok(html.includes('/styles.css?v='));
  assert.ok(html.includes('/app.js?v='));
});

test('data tabs switch without removing any single-match insight or replay DOM ids', () => {
  const html = read('index.html');
  const app = read('app.js');
  for (const tab of ['overview', 'role', 'insights', 'replay']) {
    assert.ok(html.includes(`data-data-tab="${tab}"`));
    assert.ok(html.includes(`data-data-panel="${tab}"`));
  }
  for (const id of ['gold-analysis', 'goldChart', 'momentsList', 'inspectorMinute', 'selectedGold',
    'rolePanel', 'roleMetrics', 'matchup-panel', 'matchupList', 'unspent-panel', 'unspentThreshold',
    'roster-panel', 'rosterGrid', 'deathmap-panel', 'deathMap', 'replay-analysis', 'replayForm', 'replayFile']) {
    assert.ok(html.includes(`id="${id}"`), `missing data id ${id}`);
  }
  assert.ok(app.includes("activateDataTab('replay');"));
  assert.ok(app.includes("activateDataTab('overview'));"));
});

test('moment cards keep the two-row layout that avoids narrow vertical text', () => {
  const css = read('styles.css');
  assert.ok(css.includes('repeat(auto-fit, minmax(min(100%, 270px), 1fr))'));
  assert.ok(css.includes('"marker time delta arrow"'));
  assert.ok(css.includes('"copy copy copy copy"'));
  assert.ok(css.includes('.overview-bottom-grid > .moments-section, .overview-bottom-grid > .inspector { grid-area: auto; min-width: 0; }'));
});

test('game modes separate ARAM, normal match and ranked UI semantics', () => {
  const app = read('app.js');
  assert.ok(app.includes("2400: '海克斯大乱斗'"));
  assert.ok(app.includes("label: '大乱斗模式'"));
  assert.ok(app.includes("label: '排位模式'"));
  assert.ok(app.includes("label: '匹配模式'"));
  assert.ok(app.includes('modeInfo(demoMatch).lane_based !== false'));
  assert.ok(app.includes('不做固定分路对位'));
});

test('only single-match scripts load, in dependency order, and CSS only displays overview', () => {
  const css = read('styles.css');
  const html = read('index.html');
  const scriptOrder = ['timeline.js', 'app.js', 'insights.js', 'replay.js', 'voice.js']
    .map(name => html.indexOf(`src="/${name}`));
  assert.ok(scriptOrder.every(index => index >= 0), 'all retained scripts are loaded');
  assert.deepEqual([...scriptOrder].sort((a, b) => a - b), scriptOrder, 'scripts load in dependency order');
  assert.ok(css.includes('.view-overview { display: block; }'));
  for (const selector of ['.live-companion', '.highlights-panel', '.training-panel', '.view-trends',
    '.view-weekly', '.view-compare', '.view-harness', '.player-profile-dialog']) {
    assert.ok(!css.includes(selector), `dead CSS selector ${selector} still present`);
  }
  assert.ok(css.includes('.field-inline'), 'unspent-gold threshold input keeps its inline style');
  const workspace = html.slice(html.indexOf('class="workspace"'), html.indexOf('id="pageFooter"'));
  assert.equal((workspace.match(/data-stage/g) || []).length >= 1, true);
  assert.equal((workspace.match(/class="canvas canvas-secondary"/g) || []).length, 0);
  assert.equal((workspace.match(/class="inspector"/g) || []).length, 1);
  assert.doesNotMatch(html, /<aside[^>]*<\/div>/);
});
