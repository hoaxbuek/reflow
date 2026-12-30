const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '..', 'src', 'lol_agent', 'app', 'web');
const appSrc = fs.readFileSync(path.join(web, 'app.js'), 'utf8');
const insightsSrc = fs.readFileSync(path.join(web, 'insights.js'), 'utf8');
const htmlSrc = fs.readFileSync(path.join(web, 'index.html'), 'utf8');

function extractFunction(src, signature) {
  const start = src.indexOf(signature);
  assert.ok(start >= 0, `function not found: ${signature}`);
  const open = src.indexOf('{', src.indexOf(') {', start));
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    if (src[i] === '{') depth += 1;
    else if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`unclosed function: ${signature}`);
}

const modeBlock = [
  extractFunction(appSrc, 'function queueName(queueId) {'),
  extractFunction(appSrc, 'function modeInfo(value = {}) {'),
  extractFunction(appSrc, 'function isMayhemMatch(value = {}, info = modeInfo(value)) {'),
  extractFunction(appSrc, 'function coachPromptPreset(value = {}, info = modeInfo(value)) {'),
].join('\n');
const renderCoachBlock = extractFunction(appSrc, 'function renderCoachPrompts() {');

function setupCoachPrompts(initialMatch) {
  const buttons = ['15 分钟为什么落后？', '这局有哪些经济反超？', '10 分钟双方经济是多少？'].map(text => ({ textContent: text }));
  const chatInput = { placeholder: '例如：15 分钟为什么落后？这波应该怎么处理？接下来练什么？' };
  const sandbox = {
    document: {
      querySelectorAll: sel => (sel === '#suggestions button' ? buttons : []),
      getElementById: id => (id === 'chatInput' ? chatInput : null),
    },
    $: id => (id === 'chatInput' ? chatInput : null),
  };
  vm.createContext(sandbox);
  vm.runInContext(`${modeBlock}\nthis.api = { modeInfo, isMayhemMatch, coachPromptPreset };`, sandbox);
  sandbox.demoMatch = initialMatch;
  vm.runInContext(`${renderCoachBlock}\nrenderCoachPrompts();`, sandbox);
  return { buttons, chatInput, ...sandbox.api };
}

test('快捷胶囊与输入框提示随海克斯/普通大乱斗/峡谷切换且切回峡谷恢复默认', () => {
  const mayhem = setupCoachPrompts({ queue_id: 2400, map_id: 12, game_mode: 'KIWI', player_champion_id: 114 });
  assert.deepEqual(Array.from(mayhem.buttons, b => b.textContent), [
    '这局我该选什么海克斯强化？',
    '这局我的强化和出装怎么配？',
    '这局我的输出和走位该怎么复盘？',
  ]);
  assert.ok(mayhem.chatInput.placeholder.includes('海克斯'));

  const aram = setupCoachPrompts({ queue_id: 450, map_id: 12, game_mode: 'ARAM', player_champion_id: 31 });
  assert.deepEqual(Array.from(aram.buttons, b => b.textContent), [
    '这局我的输出和承伤怎么复盘？',
    '10 分钟我的经济是多少？',
    '这局团战进场时机怎么改进？',
  ]);
  assert.ok(!aram.chatInput.placeholder.includes('海克斯'));
  assert.ok(!aram.buttons.some(b => b.textContent.includes('海克斯')));

  const switchBack = setupCoachPrompts({ queue_id: 2400, map_id: 12, game_mode: 'KIWI' });
  // 用同一组 DOM 节点模拟海克斯 -> 峡谷的原地切换（随后 renderRolePerformance 再覆盖峡谷第 1 个按钮为位置问题）
  const sharedButtons = switchBack.buttons;
  const sharedInput = switchBack.chatInput;
  const sandbox2 = {
    document: {
      querySelectorAll: sel => (sel === '#suggestions button' ? sharedButtons : []),
      getElementById: id => (id === 'chatInput' ? sharedInput : null),
    },
    $: id => (id === 'chatInput' ? sharedInput : null),
  };
  vm.createContext(sandbox2);
  vm.runInContext(`${modeBlock}\nconst demoMatch = { queue_id: 2400, map_id: 12, game_mode: 'KIWI' };\n${renderCoachBlock}\nthis.switchTo = m => { Object.assign(demoMatch, m); renderCoachPrompts(); };`, sandbox2);
  sandbox2.switchTo({ queue_id: 420, map_id: 11, game_mode: 'CLASSIC', player_position: 'TOP' });
  assert.deepEqual(Array.from(sharedButtons, b => b.textContent), [
    '15 分钟为什么落后？', '这局有哪些经济反超？', '10 分钟双方经济是多少？',
  ]);
  assert.equal(sharedInput.placeholder, '例如：15 分钟为什么落后？这波应该怎么处理？接下来练什么？');
});

test('页签按钮名称随海克斯/普通大乱斗/峡谷切换且切回峡谷恢复位置与对位', () => {
  const fn = extractFunction(appSrc, 'function renderDataTabLabels() {');
  const roleTab = { textContent: '位置与对位' };
  const sandbox = {
    document: { querySelector: sel => (sel === '[data-data-tab="role"]' ? roleTab : null) },
  };
  vm.createContext(sandbox);
  vm.runInContext(`${modeBlock}\n${fn}\nconst demoMatch = { queue_id: 2400, map_id: 12, game_mode: 'KIWI' };\nthis.run = m => { Object.assign(demoMatch, m); renderDataTabLabels(); };`, sandbox);
  sandbox.run({ queue_id: 2400, map_id: 12, game_mode: 'KIWI' });
  assert.equal(roleTab.textContent, '强化与阵容');
  sandbox.run({ queue_id: 450, map_id: 12, game_mode: 'ARAM' });
  assert.equal(roleTab.textContent, '模式与阵容');
  sandbox.run({ queue_id: 420, map_id: 11, game_mode: 'CLASSIC' });
  assert.equal(roleTab.textContent, '位置与对位');

  const renderBody = extractFunction(appSrc, 'function renderCurrentMatch() {');
  assert.ok(renderBody.includes('renderDataTabLabels();'));
});

test('renderCurrentMatch 先渲染模式胶囊再由角色面板覆盖峡谷第 1 个按钮', () => {
  const fnBody = extractFunction(appSrc, 'function renderCurrentMatch() {');
  assert.ok(fnBody.indexOf('renderCoachPrompts();') > 0);
  assert.ok(fnBody.indexOf('renderCoachPrompts();') < fnBody.indexOf('renderRolePerformance();'));
});

function makeNode(tag = 'div') {
  return {
    tag, children: [], textContent: '', hidden: false, dataset: {}, attrs: {},
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    addEventListener() {},
    setAttribute(k, v) { this.attrs[k] = String(v); },
  };
}

function flattenText(node) {
  if (node === null || node === undefined) return '';
  if (typeof node !== 'object') return String(node);
  return `${node.textContent || ''}${node.children.map(flattenText).join('')}`;
}

function allNodes(node, out = []) {
  if (!node || typeof node !== 'object') return out;
  out.push(node);
  for (const child of node.children || []) allNodes(child, out);
  return out;
}

async function runInsights(match, { withModeInfo = true, entries = [], hexPanel = null, hexFail = false, iconFail = false } = {}) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, makeNode());
    return elements.get(id);
  };
  const listeners = {};
  const windowListeners = {};
  const fetchCalls = [];
  const iconFetchCalls = [];
  const revokedUrls = [];
  let objectUrlSeq = 0;
  const modeSandbox = { };
  vm.createContext(modeSandbox);
  vm.runInContext(`${modeBlock}\nthis.modeInfo = modeInfo;`, modeSandbox);

  const documentStub = {
    getElementById: $,
    createElement: tag => makeNode(tag),
    createElementNS: (_ns, tag) => makeNode(tag),
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    dispatchEvent() {},
  };
  const sandbox = {
    window: {
      addEventListener(type, fn) { (windowListeners[type] ||= []).push(fn); },
      Reflow: {
        state: { isDemo: false },
        demoMatch: match,
        championById: id => ({ id, name: Number.isFinite(id) ? (id === 114 ? '菲奥娜' : `英雄${id}`) : '未知英雄' }),
        clock: ms => `${Math.floor(ms / 60000)}分`,
        number: v => (Number.isFinite(v) ? v : 0),
        signed: v => `${v > 0 ? '+' : ''}${v}`,
        getToken: () => 'token',
        ...(withModeInfo ? { modeInfo: modeSandbox.modeInfo } : {}),
        el: (tag, props, ...children) => {
          const node = makeNode(tag);
          node.props = props || {};
          if (node.props.text !== undefined) node.textContent = node.props.text;
          if (node.props.href) node.attrs.href = node.props.href;
          if (node.props.dataset) Object.assign(node.dataset, node.props.dataset);
          node.children.push(...children.flat().filter(Boolean));
          return node;
        },
      },
    },
    document: documentStub,
    AbortController: class { constructor() { this.signal = { aborted: false }; } abort() { this.signal.aborted = true; } },
    URLSearchParams: globalThis.URLSearchParams,
    URL: {
      createObjectURL: () => {
        objectUrlSeq += 1;
        return `blob:mock-${objectUrlSeq}`;
      },
      revokeObjectURL: url => { revokedUrls.push(url); },
    },
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail; } },
    fetch: async (url, options = {}) => {
      const u = String(url);
      if (u.startsWith('/client/augments/icon?')) {
        iconFetchCalls.push({ url: u, headers: options.headers || {} });
        if (iconFail) return { ok: false, status: 429, blob: async () => ({}) };
        return { ok: true, status: 200, blob: async () => ({ type: 'image/png', size: 8 }) };
      }
      fetchCalls.push(u);
      if (u.includes('/augments')) {
        if (hexFail) return { ok: false, status: 503, json: async () => ({ detail: '客户端未连接' }) };
        return { ok: true, status: 200, json: async () => (hexPanel || {}) };
      }
      return { ok: true, status: 200, json: async () => ({ entries }) };
    },
    console,
  };
  vm.createContext(sandbox);
  vm.runInContext(insightsSrc, sandbox);
  await new Promise(resolve => setTimeout(resolve, 20));
  return { elements, fetchCalls, iconFetchCalls, revokedUrls, listeners, windowListeners, match };
}

function sampleHexPanel() {
  const a = (id, name, rlabel, cls, tip, wr, sample, lift, tier) => ({
    id, name, name_official: true, rarity_label: rlabel, rarity_class: cls, tooltip: tip,
    icon: '/client/augments/icon?path=%2Fa.png', icon_large: '/client/augments/icon?path=%2Fb.png',
    stats: { scope: 'hero', winrate: wr, sample, lift, tier },
  });
  const mine = [
    { ...a(1007, '大力', '白银阶', 'silver', '获得 攻击力。', 60.06, 469548, 3.72, 'S'), order: 1 },
    { ...a(1004, '回归基本功', '棱彩阶', 'prismatic', '你的终极技能已被封印。', 59.29, 327220, 2.96, 'A'), order: 2 },
  ];
  return {
    game_id: 'MAYHEM-1', version: '16.24', player_champion_id: 114,
    player_champion_label: '无双剑姬 菲奥娜', player_champion_short: '菲奥娜',
    my_augments: mine,
    teams: [
      { team_id: 200, is_player_team: true, players: [{ participant_id: 7, champion_id: 114, is_player: true, augments: mine }] },
      { team_id: 100, is_player_team: false, players: [{ participant_id: 1, champion_id: 202, is_player: false, augments: mine }] },
    ],
    source_note: '已选强化来自客户端赛后战绩（本局官方事实）；胜率来自 101 版本聚合。',
  };
}

test('海克斯大乱斗展示本局已选强化、描述、胜率与双方一览，且不请求单线对位接口', async () => {
  const { elements, fetchCalls, iconFetchCalls, revokedUrls, listeners, windowListeners } = await runInsights({
    match_id: 'MAYHEM-1', queue_id: 2400, map_id: 12, game_mode: 'KIWI',
    player_champion_id: 114, opponent_champion_id: undefined, frames: [],
  }, { hexPanel: sampleHexPanel() });
  assert.equal(fetchCalls.length, 1);
  assert.ok(fetchCalls[0].includes('/client/matches/MAYHEM-1/augments'));
  assert.ok(!fetchCalls.some(u => u.includes('/knowledge/matchup')));
  assert.equal(elements.get('matchupTitle').textContent, '本局强化符文');
  assert.ok(elements.get('matchup-panel').hidden === false);
  const sub = elements.get('matchupNoteSubtitle').textContent;
  assert.ok(sub.includes('菲奥娜') && sub.includes('本局已选 2 个强化') && !sub.includes('未知英雄') && !sub.includes(' vs '));
  const listText = flattenText(elements.get('matchupList'));
  assert.ok(listText.includes('大力') && listText.includes('回归基本功'));
  assert.ok(listText.includes('获得 攻击力。'));
  assert.ok(listText.includes('菲奥娜持有胜率 60.06%') && listText.includes('469548 场') && listText.includes('lift +3.72') && listText.includes('S 级'));
  assert.ok(!listText.includes('镜像') && !listText.includes('未知英雄') && !listText.includes('mirror-'));

  const imgs = allNodes(elements.get('matchupList')).filter(n => n.tag === 'img');
  assert.ok(imgs.length >= 2, '主卡渲染图标节点');
  assert.ok(imgs.every(n => n.src && n.src.startsWith('blob:mock-')), 'img.src 只能是受鉴权拉取后的 Blob URL');
  assert.ok(iconFetchCalls.length >= 1 && iconFetchCalls.length <= 4, '图标请求去重且不超过主卡数量');
  assert.ok(iconFetchCalls.every(c => c.url.startsWith('/client/augments/icon?') && c.headers.Authorization === 'Bearer token'));
  assert.ok(!insightsSrc.includes('innerHTML'));

  const iconRequestsBefore = iconFetchCalls.length;
  await listeners['reflow-match-change'][0]();
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(iconFetchCalls.length, iconRequestsBefore, '同一图标第二次渲染复用缓存 Blob，不再发请求');

  const pagehide = (windowListeners.pagehide || [])[0];
  assert.ok(pagehide);
  pagehide();
  assert.ok(revokedUrls.length >= iconRequestsBefore, 'pagehide 释放全部 Blob URL 防内存泄漏');
  const buttons = allNodes(elements.get('matchupList')).filter(n => n.tag === 'button');
  assert.equal(buttons.length, 2);
  assert.ok(buttons[0].dataset.question.includes('大力') && buttons[0].dataset.question.includes('菲奥娜'));
  const chips = allNodes(elements.get('matchupList')).filter(n => (n.attrs.class || n.props?.class || '').includes('hex-chip '));
  assert.equal(chips.length, 4, '双方两位玩家各 2 个强化标签');
  assert.ok(chips[0].props.title.includes('获得 攻击力。') && chips[0].props.title.includes('60.06%'));
});

test('强化图标接口 401/429 失败时不回退裸 img src 且不影响卡片正文与胜率', async () => {
  const { elements, iconFetchCalls } = await runInsights({
    match_id: 'MAYHEM-1', queue_id: 2400, map_id: 12, game_mode: 'KIWI',
    player_champion_id: 114, opponent_champion_id: undefined, frames: [],
  }, { hexPanel: sampleHexPanel(), iconFail: true });
  assert.ok(iconFetchCalls.length >= 1);
  const list = elements.get('matchupList');
  const imgs = allNodes(list).filter(n => n.tag === 'img');
  assert.ok(imgs.every(n => !n.src), '图标失败时 img 不设置任何 src');
  const text = flattenText(list);
  assert.ok(text.includes('大力') && text.includes('60.06%') && text.includes('获得 攻击力。'));
});

test('海克斯已选强化接口失败时降级显示原因而不请求单线对位接口', async () => {
  const { elements, fetchCalls } = await runInsights({
    match_id: 'MAYHEM-1', queue_id: 2400, map_id: 12, game_mode: 'KIWI',
    player_champion_id: 114, frames: [],
  }, { hexFail: true });
  assert.equal(fetchCalls.length, 1);
  assert.ok(!fetchCalls.some(u => u.includes('/knowledge/matchup')));
  assert.ok(elements.get('matchupStatus').textContent.includes('客户端未连接'));
});

test('普通大乱斗非分路同样隐藏假对位且不推荐海克斯专属词，无 R.modeInfo 时回退判断也生效', async () => {
  for (const withModeInfo of [true, false]) {
    const { elements, fetchCalls } = await runInsights({
      match_id: 'ARAM-1', queue_id: 450, map_id: 12, game_mode: 'ARAM',
      player_champion_id: 31, opponent_champion_id: undefined, frames: [],
    }, { withModeInfo });
    assert.equal(fetchCalls.length, 0);
    assert.equal(elements.get('matchupTitle').textContent, '模式与阵容参考');
    const sub = elements.get('matchupNoteSubtitle').textContent;
    assert.ok(sub.includes('极地大乱斗') && !sub.includes('未知英雄'));
    const buttons = allNodes(elements.get('matchupList')).filter(n => n.tag === 'button');
    assert.ok(buttons[0].dataset.question.includes('输出和承伤'));
  }
});

test('切回峡谷对位知识标题恢复并重新拉取真实对位资料', async () => {
  const { elements, fetchCalls, listeners, match } = await runInsights({
    match_id: 'M1', queue_id: 2400, map_id: 12, game_mode: 'KIWI',
    player_champion_id: 114, frames: [],
  }, { hexPanel: { ...sampleHexPanel(), game_id: 'M1' },
       entries: [{ id: 'real-1', title: '无双剑姬 对 荒漠屠夫', text: '真实对位', patch: '16.24', source: '' }] });
  assert.equal(fetchCalls.length, 1);

  Object.assign(match, { match_id: 'M2', queue_id: 420, map_id: 11, game_mode: 'CLASSIC', opponent_champion_id: 58 });
  for (const fn of listeners['reflow-match-change'] || []) fn();
  await new Promise(resolve => setTimeout(resolve, 20));

  assert.equal(elements.get('matchupTitle').textContent, '对位知识');
  assert.equal(fetchCalls.length, 2);
  assert.ok(fetchCalls[fetchCalls.length - 1].includes('opponent_champion_id=58'));
  assert.ok(flattenText(elements.get('matchupList')).includes('无双剑姬 对 荒漠屠夫'));
});

test('index.html 保持原脚本引用标签兼容既有结构契约', () => {
  assert.ok(htmlSrc.includes('src="/app.js'));
  assert.ok(htmlSrc.includes('src="/insights.js"'));
});
