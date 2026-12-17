/*
 * 多局对比：读取缓存近期对局，选择 2–3 局请求 /compare，
 * 展示关键分钟指标、相对差值与确定性重复差异列表。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { el, signed, championById, getToken } = R;
  const $ = id => document.getElementById(id);
  const POSITIONS = { TOP: '上单', JUNGLE: '打野', MIDDLE: '中单', BOTTOM: '下路', UTILITY: '辅助' };

  const form = $('compareForm');
  const selectA = $('compareGameA');
  const selectB = $('compareGameB');
  const selectC = $('compareGameC');
  const submit = $('compareSubmit');
  const result = $('compareResult');

  let games = [];
  let listRequest = null;
  let compareRequest = null;

  const championName = id => (id ? championById(id).name : '未确认');
  const resultText = win => (win === true ? '胜利' : win === false ? '失败' : '结果未知');
  const positionText = position => POSITIONS[position] || position || '位置未知';

  function setStatus(text) {
    $('compareStatus').textContent = text;
  }

  function option(value, label) {
    return el('option', { value, text: label });
  }

  function fillSelectors() {
    const previous = [selectA.value, selectB.value, selectC.value];
    const configs = [
      [selectA, '选择对局', previous[0]],
      [selectB, '选择对局', previous[1]],
      [selectC, '不选第三局', previous[2]],
    ];
    configs.forEach(([select, placeholder, kept], index) => {
      select.replaceChildren(option('', placeholder));
      games.forEach((game, gameIndex) => {
        const label = [
          game.game_id,
          championName(game.champion_id),
          resultText(game.win),
          Number.isFinite(game.gold_delta) ? `10 分钟经济差 ${signed(game.gold_delta)}` : null,
        ].filter(Boolean).join(' · ');
        select.append(option(String(game.game_id), label));
        if (index < 2 && !kept && gameIndex === index) select.value = String(game.game_id);
      });
      if (kept && games.some(game => String(game.game_id) === kept)) select.value = kept;
      select.disabled = !games.length;
    });
    if (games.length >= 2) {
      if (!selectA.value) selectA.value = String(games[0].game_id);
      if (!selectB.value) selectB.value = String(games[1].game_id);
    }
    submit.disabled = games.length < 2;
  }

  function valueClass(value) {
    if (!Number.isFinite(value)) return '';
    return value > 0 ? ' positive' : value < 0 ? ' negative' : '';
  }

  function row(label, cells) {
    const tr = el('tr');
    tr.append(el('th', { scope: 'row', text: label }));
    cells.forEach(({ text, className, title }) => {
      tr.append(el('td', { class: className || '', text, title: title || null }));
    });
    return tr;
  }

  function render(data) {
    result.replaceChildren();
    result.hidden = false;

    const cards = el('div', { class: 'compare-cards' });
    data.matches.forEach((match, index) => {
      const card = el('article', { class: 'compare-card' });
      const head = el('div', { class: 'compare-card-head' });
      head.append(el('span', { class: 'compare-card-index', text: String.fromCharCode(65 + index) }));
      head.append(el('strong', { class: 'compare-card-game', text: match.game_id }));
      head.append(el('span', {
        class: `trends-result${match.win === true ? ' is-win' : match.win === false ? ' is-loss' : ''}`,
        text: match.result || resultText(match.win),
      }));
      card.append(head);
      card.append(el('p', {
        class: 'compare-card-champion',
        text: `${championName(match.champion_id)} vs ${championName(match.opponent_champion_id)}`,
      }));
      card.append(el('p', {
        class: 'compare-card-meta',
        text: `${positionText(match.position)} · 整局死亡 ${Number.isFinite(match.deaths) ? `${match.deaths} 次` : '未知'}`,
      }));
      if (match.lane) {
        const lane = match.lane;
        card.append(el('p', {
          class: 'compare-card-meta',
          text: `${lane.minute} 分钟：补刀 ${Number.isFinite(lane.cs) ? lane.cs : '—'} 对 `
            + `${Number.isFinite(lane.opponent_cs) ? lane.opponent_cs : '—'}（${signed(lane.cs_delta)}），`
            + `经济差 ${signed(lane.gold_delta)}`,
        }));
      }
      cards.append(card);
    });
    result.append(cards);

    const findingsSection = el('section', { class: 'panel compare-section' });
    const findingsHead = el('div', { class: 'panel-head panel-head-compact' });
    const findingsTitle = el('div', { class: 'panel-head-main' });
    findingsTitle.append(el('p', { class: 'kicker', text: 'RECURRING DIFFERENCES' }));
    findingsTitle.append(el('h2', { text: '重复出现的差异' }));
    findingsHead.append(findingsTitle);
    findingsHead.append(el('span', { class: 'chip', text: `${data.findings.length} 条` }));
    findingsSection.append(findingsHead);
    if (data.findings.length) {
      const list = el('ul', { class: 'compare-findings' });
      data.findings.forEach(finding => {
        const item = el('li', { class: 'compare-finding' });
        item.append(el('p', { class: 'compare-finding-text', text: finding.text }));
        if (finding.sources && finding.sources.length) {
          const chips = el('div', { class: 'compare-sources' });
          finding.sources.forEach(source => chips.append(el('span', { class: 'compare-source', text: source })));
          item.append(chips);
        }
        list.append(item);
      });
      findingsSection.append(list);
    } else {
      findingsSection.append(el('p', { class: 'insight-empty', text: data.text || '未发现一致的重复差异。' }));
    }
    result.append(findingsSection);

    const tableSection = el('section', { class: 'panel compare-section' });
    const tableHead = el('div', { class: 'panel-head panel-head-compact' });
    const tableTitle = el('div', { class: 'panel-head-main' });
    tableTitle.append(el('p', { class: 'kicker', text: 'KEY MINUTES' }));
    tableTitle.append(el('h2', { text: '逐分钟对比' }));
    tableHead.append(tableTitle);
    tableSection.append(tableHead);
    const wrap = el('div', { class: 'compare-table-wrap' });
    const table = el('table', { class: 'compare-table' });
    const thead = el('thead');
    const headRow = el('tr');
    headRow.append(el('th', { scope: 'col', text: '指标' }));
    data.matches.forEach(match => {
      headRow.append(el('th', {
        scope: 'col',
        text: `${match.game_id} · ${championName(match.champion_id)}`,
      }));
    });
    thead.append(headRow);
    table.append(thead);
    const tbody = el('tbody');
    tbody.append(row('结果', data.matches.map(match => ({
      text: match.result || resultText(match.win),
      className: match.win === true ? 'positive' : match.win === false ? 'negative' : '',
    }))));
    tbody.append(row('整局死亡', data.matches.map(match => ({
      text: Number.isFinite(match.deaths) ? `${match.deaths} 次` : '—',
      title: match.deaths_source || null,
    }))));
    data.key_minutes.forEach(minute => {
      const samples = data.matches.map(match => match.minutes?.[String(minute)] || null);
      tbody.append(row(`${minute} 分钟经济差`, samples.map(sample => ({
        text: sample && Number.isFinite(sample.gold_delta) ? signed(sample.gold_delta) : '—',
        className: valueClass(sample?.gold_delta),
        title: sample?.source || null,
      }))));
      tbody.append(row(`${minute} 分钟补刀差`, samples.map(sample => ({
        text: sample && Number.isFinite(sample.cs_delta) ? signed(sample.cs_delta) : '—',
        className: valueClass(sample?.cs_delta),
        title: sample?.source || null,
      }))));
      tbody.append(row(`${minute} 分钟等级差`, samples.map(sample => ({
        text: sample && Number.isFinite(sample.level_delta) ? signed(sample.level_delta) : '—',
        className: valueClass(sample?.level_delta),
        title: sample?.source || null,
      }))));
    });
    table.append(tbody);
    wrap.append(table);
    tableSection.append(wrap);
    result.append(tableSection);

    if (data.deltas && data.deltas.length) {
      const deltaSection = el('section', { class: 'panel compare-section' });
      const deltaHead = el('div', { class: 'panel-head panel-head-compact' });
      const deltaTitle = el('div', { class: 'panel-head-main' });
      deltaTitle.append(el('p', { class: 'kicker', text: 'DELTAS' }));
      deltaTitle.append(el('h2', { text: '相对 A 的差值' }));
      deltaHead.append(deltaTitle);
      deltaSection.append(deltaHead);
      const deltaWrap = el('div', { class: 'compare-table-wrap' });
      const deltaTable = el('table', { class: 'compare-table' });
      const deltaThead = el('thead');
      const deltaHeadRow = el('tr');
      deltaHeadRow.append(el('th', { scope: 'col', text: '对比' }));
      data.key_minutes.forEach(minute => {
        deltaHeadRow.append(el('th', { scope: 'col', text: `${minute} 分钟` }));
      });
      deltaHeadRow.append(el('th', { scope: 'col', text: '死亡差' }));
      deltaThead.append(deltaHeadRow);
      deltaTable.append(deltaThead);
      const deltaBody = el('tbody');
      data.deltas.forEach(delta => {
        const tr = el('tr');
        tr.append(el('th', { scope: 'row', text: `${delta.game_id} vs ${delta.against}` }));
        data.key_minutes.forEach(minute => {
          const entry = delta.minutes?.[String(minute)];
          const parts = [];
          if (entry && Number.isFinite(entry.gold_delta)) parts.push(`经济 ${signed(entry.gold_delta)}`);
          if (entry && Number.isFinite(entry.cs_delta)) parts.push(`补刀 ${signed(entry.cs_delta)}`);
          tr.append(el('td', { text: parts.join(' · ') || '—' }));
        });
        tr.append(el('td', {
          class: valueClass(delta.deaths),
          text: Number.isFinite(delta.deaths) ? signed(delta.deaths) : '—',
        }));
        deltaBody.append(tr);
      });
      deltaTable.append(deltaBody);
      deltaWrap.append(deltaTable);
      deltaSection.append(deltaWrap);
      result.append(deltaSection);
    }

    const sourceEntries = Object.entries(data.sources || {});
    if (sourceEntries.length) {
      const details = el('details', { class: 'panel compare-evidence' });
      details.append(el('summary', { text: `证据来源 · ${sourceEntries.length} 条` }));
      const list = el('ul', { class: 'compare-evidence-list' });
      sourceEntries.forEach(([source, text]) => {
        const item = el('li');
        item.append(el('code', { text: source }));
        item.append(document.createTextNode(` ${text}`));
        list.append(item);
      });
      details.append(list);
      result.append(details);
    }
  }

  function clearResult() {
    result.replaceChildren();
    result.hidden = true;
  }

  function resetConnection() {
    listRequest?.abort();
    listRequest = null;
    compareRequest?.abort();
    compareRequest = null;
    games = [];
    fillSelectors();
    clearResult();
    setStatus(getToken()
      ? '正在读取缓存的近期对局…'
      : '连接 Agent 后可从缓存的近期对局里选择 2–3 局对比。');
  }

  async function loadGames() {
    const token = getToken();
    if (!token) {
      resetConnection();
      return;
    }
    listRequest?.abort();
    const controller = new AbortController();
    listRequest = controller;
    setStatus('正在读取缓存的近期对局…');
    try {
      const response = await fetch('/trends?limit=20', {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal,
        cache: 'no-store',
      });
      const data = await response.json().catch(() => ({}));
      if (controller.signal.aborted || token !== getToken()) return;
      if (!response.ok) throw new Error(data.detail || `读取缓存对局失败（HTTP ${response.status}）`);
      games = (data.matches || []).filter(match => match.available);
      fillSelectors();
      if (games.length < 2) {
        setStatus('缓存中至少需要 2 场已同步时间线的对局才能对比；请先同步近期战绩。');
        submit.disabled = true;
      } else {
        setStatus(`已读取 ${games.length} 场有缓存时间线的对局，请选择 2–3 局后开始对比。`);
      }
    } catch (error) {
      if (!controller.signal.aborted && token === getToken()) {
        setStatus(error.message);
      }
    } finally {
      if (listRequest === controller) listRequest = null;
    }
  }

  async function runCompare() {
    const token = getToken();
    if (!token) {
      R.openConnectionDialog();
      return;
    }
    const ids = [selectA.value, selectB.value, selectC.value].filter(Boolean);
    if (ids.length < 2 || ids.length > 3) {
      setStatus('请选择 2 到 3 场对局进行对比。');
      return;
    }
    if (new Set(ids).size !== ids.length) {
      setStatus('不能重复选择同一场对局。');
      return;
    }
    compareRequest?.abort();
    const controller = new AbortController();
    compareRequest = controller;
    submit.disabled = true;
    setStatus('正在对比缓存的分钟快照…');
    try {
      const response = await fetch(`/compare?game_ids=${encodeURIComponent(ids.join(','))}`, {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal,
        cache: 'no-store',
      });
      const data = await response.json().catch(() => ({}));
      if (controller.signal.aborted || token !== getToken()) return;
      if (!response.ok) throw new Error(data.detail || `对比失败（HTTP ${response.status}）`);
      render(data);
      setStatus(`已对比 ${data.count} 场对局，关键分钟：${data.key_minutes.join('、')} 分钟。`);
    } catch (error) {
      if (!controller.signal.aborted && token === getToken()) {
        setStatus(error.message);
      }
    } finally {
      if (compareRequest === controller) {
        compareRequest = null;
        submit.disabled = games.length < 2;
      }
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    void runCompare();
  });
  $('compareRefresh').addEventListener('click', () => void loadGames());
  document.addEventListener('reflow-view', event => {
    if (event.detail?.view === 'compare') {
      if (getToken()) void loadGames();
      else resetConnection();
    }
  });
  document.addEventListener('reflow-agent-token-change', () => {
    resetConnection();
    if (document.body.dataset.view === 'compare' && getToken()) void loadGames();
  });

  resetConnection();
  if (document.body.dataset.view === 'compare' && getToken()) void loadGames();
})();
