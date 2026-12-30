const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const web = path.join(__dirname, '..', 'src', 'lol_agent', 'app', 'web');
const read = name => fs.readFileSync(path.join(web, name), 'utf8');

test('voice ask sends through the existing review flow with bilingual fallbacks', () => {
  const voice = read('voice.js');
  const app = read('app.js');
  const html = read('index.html');
  assert.match(voice, /SpeechRecognition/);
  assert.match(voice, /webkitSpeechRecognition/);
  assert.match(voice, /speechSynthesis/);
  assert.match(voice, /SpeechSynthesisUtterance/);
  assert.match(voice, /R\.sendMessage/);
  assert.match(voice, /speakAnswer/);
  assert.match(voice, /speechSupported/);
  assert.match(voice, /ttsSupported/);
  assert.match(voice, /aria-pressed/);
  assert.match(voice, /zh-CN/);
  assert.match(voice, /Speech recognition unavailable/);
  assert.match(voice, /Read aloud/);
  assert.match(voice, /not-allowed/);
  assert.doesNotMatch(voice, /\bfetch\s*\(/);
  assert.match(app, /R\.speakAnswer/);
  assert.match(app, /\/sessions\/\$\{encodeURIComponent\(sessionId\)\}\/review\/stream/);
  assert.match(app, /sendMessage, stopReview/);
  assert.match(app, /reflow-chat-state/);
  for (const id of ['voiceBar', 'voiceAskButton', 'voiceAskLabel', 'ttsToggle', 'ttsToggleLabel', 'voiceStatus']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /aria-pressed="false" aria-label="语音提问 \/ Voice question"/);
  assert.match(html, /aria-pressed="false" aria-label="朗读回答 \/ Read aloud"/);
  assert.match(html, /symbol id="i-mic"/);
  assert.match(html, /symbol id="i-speaker"/);
  assert.match(html, /src="\/voice\.js"/);
});

test('single-match insights derive local panels and only fetch matchup knowledge', () => {
  const source = read('insights.js');
  const html = read('index.html');
  assert.match(source, /const \{ state, demoMatch, championById/);
  assert.match(source, /unspentPoints/);
  assert.match(source, /rosterGrid/);
  assert.match(source, /deathMap/);
  assert.match(source, /reflow-match-change/);
  // 知识库 source 多为中文来源说明：只有 http(s) 才作为链接 href，其余按纯文本展示。
  assert.match(source, /\^https\?:\\\/\\\//i);
  const fetches = source.match(/fetch\(`([^`]+)`/g) || [];
  assert.deepEqual(fetches, ['fetch(`/knowledge/matchup?${params}`']);
  for (const id of ['unspent-panel', 'unspentThreshold', 'unspentList', 'roster-panel', 'rosterGrid',
    'deathmap-panel', 'deathMap', 'deathList', 'matchup-panel', 'matchupList']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /src="\/insights\.js"/);
});

test('replay panel supports ROFL analysis, offline source reporting and chat binding', () => {
  const replay = read('replay.js');
  const html = read('index.html');
  assert.match(replay, /\/replay\/file-analysis/);
  assert.match(replay, /\/replay\/analyze/);
  assert.match(replay, /R\.bindReplayToChat/);
  assert.match(replay, /timelineSource: result\.timeline_source/);
  assert.match(html, /accept="\.rofl,video\/webm,video\/mp4,\.webm,\.mp4"/);
  assert.match(html, /ROFL 直接分析对局时间线/);
  for (const id of ['replayForm', 'replayFile', 'replayDrop', 'replayStatus', 'replayResults',
    'replayClientFields', 'replayClipFields']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /src="\/replay\.js"/);
});

test('remaining single-match UI keeps the light theme and responsive voice controls', () => {
  const css = read('styles.css');
  assert.match(css, /color-scheme:\s*light/);
  assert.match(css, /\.voice-button\s*\{/);
  assert.match(css, /\.voice-button:disabled/);
  assert.match(css, /\.voice-button\.is-listening/);
  assert.match(css, /@media \(max-width: 560px\) \{[\s\S]*\.voice-button/);
  assert.doesNotMatch(css, /\.live-companion|\.highlights-panel/);
});
