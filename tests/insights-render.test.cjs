const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '..', 'src', 'lol_agent', 'app', 'web');
const insightsSrc = fs.readFileSync(path.join(web, 'insights.js'), 'utf8');

function makeNode(tag = 'div') {
  return {
    tag,
    children: [],
    textContent: '',
    hidden: false,
    dataset: {},
    attrs: {},
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    addEventListener() {},
    setAttribute(key, value) { this.attrs[key] = String(value); },
  };
}

function flattenText(node) {
  if (node === null || node === undefined) return '';
  if (typeof node !== 'object') return String(node);
  return `${node.textContent || ''}${node.children.map(flattenText).join('')}`;
}

function collectTags(node, tag, out = []) {
  if (!node || typeof node !== 'object') return out;
  if (node.tag === tag) out.push(node);
  for (const child of node.children || []) collectTags(child, tag, out);
  return out;
}

async function renderMatchupWith(entries) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, makeNode());
    return elements.get(id);
  };
  const listeners = {};
  const documentStub = {
    getElementById: $,
    createElement: tag => makeNode(tag),
    createElementNS: (_ns, tag) => makeNode(tag),
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
  };
  const sandbox = {
    window: {
      Reflow: {
        state: { isDemo: true },
        demoMatch: {
          match_id: 'RENDER-1', player_id: 1, comparison_id: 2, frames: [],
          participants: [], key_events: [], player_champion_id: 114, opponent_champion_id: 58, patch: '25.21',
        },
        championById: id => ({ id, name: `英雄${id}` }),
        clock: ms => `${Math.floor(ms / 60000)}分`,
        number: v => (Number.isFinite(v) ? v : 0),
        signed: v => `${v > 0 ? '+' : ''}${v}`,
        getToken: () => 'token',
        el: (tag, props, ...children) => {
          const node = makeNode(tag);
          node.props = props || {};
          if (node.props.text !== undefined) node.textContent = node.props.text;
          if (node.props.href) node.attrs.href = node.props.href;
          node.children.push(...children.flat().filter(c => c !== null && c !== undefined && c !== false));
          return node;
        },
      },
    },
    document: documentStub,
    AbortController: class {
      constructor() { this.signal = { aborted: false }; }
      abort() { this.signal.aborted = true; }
    },
    URLSearchParams: globalThis.URLSearchParams,
    fetch: async () => ({ ok: true, status: 200, json: async () => ({ entries }) }),
    console,
  };
  sandbox.window.document = documentStub;
  vm.createContext(sandbox);
  vm.runInContext(insightsSrc, sandbox);
  // loadMatchup 在 renderAll 内异步发起，等待微任务队列跑完
  await new Promise(resolve => setTimeout(resolve, 20));
  return elements.get('matchupList');
}

test('对位资料来源只有 http(s) 渲染为链接，中文来源说明与危险协议按纯文本处理', async () => {
  const list = await renderMatchupWith([
    { id: 'n1', title: '链接条目', text: '正文1', patch: 'general', source: 'https://example.com/a' },
    { id: 'n2', title: '中文来源条目', text: '正文2', patch: 'general', source: 'Data Dragon 英雄数据（官方）' },
    { id: 'n3', title: '脚本协议条目', text: '正文3', patch: 'general', source: 'javascript:alert(1)' },
  ]);

  const items = list.children.filter(node => node && node.tag === 'li');
  assert.equal(items.length, 3);

  const [httpItem, textItem, jsItem] = items.map(item => ({
    links: collectTags(item, 'a'),
    text: flattenText(item),
  }));

  assert.equal(httpItem.links.length, 1);
  assert.equal(httpItem.links[0].attrs.href, 'https://example.com/a');
  assert.equal(textItem.links.length, 0);
  assert.ok(textItem.text.includes('来源：Data Dragon 英雄数据（官方）'));
  assert.equal(jsItem.links.length, 0);
  assert.ok(!jsItem.text.includes('原文'));
});
