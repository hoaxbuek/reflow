const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const web = path.join(__dirname, '..', 'src', 'lol_agent', 'app', 'web');
const read = name => fs.readFileSync(path.join(web, name), 'utf8');

test('highlight panel reads cached highlight windows and recap card endpoints', () => {
  const source = read('highlights.js');
  const html = read('index.html');
  assert.match(source, /\/highlights\?limit=/);
  assert.match(source, /shareEndpoint/);
  assert.match(source, /\/shares\/\$\{encodeURIComponent\(state\.shareToken\)\}/);
  assert.match(source, /\/recap-card\?format=/);
  assert.match(source, /reflow-recap-/);
  assert.match(source, /recapCardDownload/);
  assert.match(source, /recapCardJson/);
  assert.match(source, /localHighlights/);
  assert.match(source, /highlight-evidence/);
  assert.match(source, /evidence/);
  assert.match(source, /dataset: \{ minute: String\(minute\) \}/);
  for (const id of ['highlights-panel', 'highlightsTitle', 'highlightsBadge', 'highlightsStatus',
    'highlightsList', 'highlightsMediaNote', 'recapCardDownload', 'recapCardJson']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /src="\/highlights\.js"/);
});

test('highlight panel states metadata-only windows and never fabricates video', () => {
  const source = read('highlights.js');
  const html = read('index.html');
  assert.match(source, /video_available:\s*false/);
  assert.match(source, /replay_file_available:\s*false/);
  assert.match(source, /metadata_only/);
  assert.match(source, /未提供或生成回放视频/);
  assert.match(source, /media\.note/);
  assert.match(source, /不推断未记录的原因/);
  assert.doesNotMatch(source, /createElement\(['"]video/);
  assert.match(html, /仅时间窗元数据，不含视频片段/);
});

test('live companion polls /client/live only while live data is available and hides offline', () => {
  const source = read('live.js');
  const html = read('index.html');
  assert.match(source, /'\/client\/live'/);
  assert.match(source, /LIVE_POLL_MS/);
  assert.match(source, /schedulePolling/);
  assert.match(source, /setTimeout/);
  assert.match(source, /clearTimeout/);
  assert.doesNotMatch(source, /setInterval/);
  assert.match(source, /data\.available/);
  assert.match(source, /data\.in_game/);
  assert.match(source, /Authorization: `Bearer \$\{token\}`/);
  assert.match(source, /banner\.hidden = true/);
  assert.match(source, /banner\.hidden = false/);
  assert.doesNotMatch(source, /showToast/);
  for (const id of ['liveCompanion', 'livePhase', 'liveSource', 'liveChampion', 'liveMeta',
    'liveTime', 'liveKda', 'liveCs', 'liveGold', 'liveLevel', 'liveTeam', 'liveObjectives', 'liveNote']) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /src="\/live\.js"/);
  assert.match(html, /id="liveCompanion"[^>]*hidden/);
  assert.match(html, /实时对局 \/ Live game/);
});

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
  assert.match(voice, /navigator\.language/);
  assert.match(voice, /zh-CN/);
  assert.match(voice, /Listening/);
  assert.match(voice, /Speech recognition unavailable/);
  assert.match(voice, /Read aloud/);
  assert.match(voice, /Speech synthesis unavailable/);
  assert.match(voice, /not-allowed/);
  assert.doesNotMatch(voice, /\bfetch\s*\(/);
  assert.match(app, /R\.speakAnswer/);
  assert.match(app, /\/sessions\/\$\{sessionId\}\/review\/stream/);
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

test('wave 2 UI components keep the light theme and responsive layout', () => {
  const css = read('styles.css');
  assert.match(css, /color-scheme:\s*light/);
  assert.match(css, /\.live-companion\s*\{/);
  assert.match(css, /\.live-companion \{[\s\S]*var\(--bg-panel\)/);
  assert.match(css, /\.highlights-panel\s*\{/);
  assert.match(css, /\.voice-button\s*\{/);
  assert.match(css, /\.voice-button:disabled/);
  assert.match(css, /\.voice-button\.is-listening/);
  assert.match(css, /@media \(max-width: 980px\) \{[\s\S]*\.live-companion-body/);
  assert.match(css, /@media \(max-width: 560px\) \{[\s\S]*\.voice-button/);
  assert.match(css, /@media print \{[\s\S]*\.live-companion/);
  const html = read('index.html');
  const scriptOrder = ['timeline.js', 'app.js', 'insights.js', 'highlights.js', 'live.js', 'voice.js']
    .map(name => html.indexOf(`src="/${name}"`));
  assert.ok(scriptOrder.every(index => index >= 0), 'all wave 2 scripts are loaded');
  assert.deepEqual([...scriptOrder].sort((a, b) => a - b), scriptOrder, 'scripts load in dependency order');
});
