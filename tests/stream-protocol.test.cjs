const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const appSrc = fs.readFileSync(
  path.join(__dirname, '..', 'src', 'lol_agent', 'app', 'web', 'app.js'), 'utf8'
);

function extractFunction(src, signature) {
  const start = src.indexOf(signature);
  assert.ok(start >= 0, `function not found: ${signature}`);
  const open = src.indexOf('{', start);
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

test('SSE draft reducer appends verified tokens and clears draft on reset_draft', () => {
  const fn = extractFunction(appSrc, 'function reduceDraftText(');
  const sandbox = {};
  vm.createContext(sandbox);
  vm.runInContext(`${fn}\nthis.reduceDraftText = reduceDraftText;`, sandbox);
  const reduce = sandbox.reduceDraftText;

  let draft = '';
  draft = reduce(draft, { type: 'progress', stage: 'drafting' });
  assert.equal(draft, '');
  draft = reduce(draft, { type: 'token', text: '第一句已核验。[a]' });
  draft = reduce(draft, { type: 'token', text: '\n第二句片段' });
  assert.equal(draft, '第一句已核验。[a]\n第二句片段');

  draft = reduce(draft, { type: 'reset_draft', reason: 'unsupported_quantity' });
  assert.equal(draft, '');
  draft = reduce(draft, { type: 'token', text: '重写后完整句。[a]' });
  assert.equal(draft, '重写后完整句。[a]');
});

test('sendMessage handles progress and reset_draft without innerHTML', () => {
  const sendBody = extractFunction(appSrc, 'async function sendMessage(');
  assert.ok(sendBody.includes("event.type === 'progress'"));
  assert.ok(sendBody.includes("event.type === 'reset_draft'"));
  assert.ok(sendBody.includes('reduceDraftText(draftText, event)'));
  assert.ok(!appSrc.includes('innerHTML'), 'app.js 必须保持零 innerHTML');
});
