/*
 * 复盘洞察面板：散金与回城（F1）、全队赛后数据（F3）、死亡地图（F4）。
 * 数据全部来自当前已载入对局，不需要额外请求；对局切换时由 reflow-match-change 重绘。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { demoMatch, championById, clock, number, signed, el } = R;
  const $ = id => document.getElementById(id);
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const MIN_SPEND = 300;
  const CONTINUOUS_MS = 65000;
  const RIFT_SIZE = 14820;

  const svgEl = (tag, attributes = {}, text) => {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attributes).forEach(([key, value]) => node.setAttribute(key, value));
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const stamp = frame => frame.timestamp_ms ?? frame.minute * 60000;
  const continuous = (before, after) => Number.isFinite(before) && Number.isFinite(after)
    && after > before && after - before <= CONTINUOUS_MS;

  /* ------------------------------------------------------------------ *
   * F1 散金与回城
   * ------------------------------------------------------------------ */

  function unspentPoints() {
    return (demoMatch.frames || []).map(frame => ({
      minute: frame.minute,
      timestamp_ms: stamp(frame),
      unspent: Number.isFinite(frame.current_gold) ? frame.current_gold : null,
      opponent: Number.isFinite(frame.opponent_current_gold) ? frame.opponent_current_gold : null
    }));
  }

  function purchases(points) {
    const found = [];
    for (let index = 1; index < points.length; index += 1) {
      const before = points[index - 1];
      const after = points[index];
      if (before.unspent === null || after.unspent === null) continue;
      if (!continuous(before.timestamp_ms, after.timestamp_ms)) continue;
      const spent = before.unspent - after.unspent;
      if (spent >= MIN_SPEND) found.push({ ...after, from: before.minute, spent, unspentBefore: before.unspent });
    }
    return found;
  }

  function hoarding(points, threshold) {
    const windows = [];
    let current = null;
    for (const point of points) {
      const previous = current ? current.timestamp_ms : null;
      if (point.unspent === null || point.unspent < threshold) {
        if (current && current.minutes >= 2) windows.push(current);
        current = null;
        continue;
      }
      if (!current || !continuous(current.timestamp_ms, point.timestamp_ms)) {
        if (current && current.minutes >= 2) windows.push(current);
        current = { start: point.minute, end: point.minute, minutes: 1, peak: point.unspent, timestamp_ms: point.timestamp_ms };
      } else {
        current.end = point.minute;
        current.minutes += 1;
        current.peak = Math.max(current.peak, point.unspent);
        current.timestamp_ms = point.timestamp_ms;
      }
    }
    if (current && current.minutes >= 2) windows.push(current);
    return windows;
  }

  function renderUnspent() {
    const panel = $('unspent-panel');
    const points = unspentPoints();
    const usable = points.filter(point => point.unspent !== null);
    panel.hidden = usable.length === 0;
    if (panel.hidden) return;

    const threshold = Number($('unspentThreshold').value) || 1300;
    const spentPoints = purchases(points);
    const windows = hoarding(points, threshold);
    const hasOpponent = usable.some(point => point.opponent !== null);
    const cheapest = usable.reduce((best, point) => (point.unspent < best.unspent ? point : best), usable[0]);

    $('unspentSubtitle').textContent = hasOpponent
      ? '你的可用金币与对位对比，红点表示金币明显下降（购买）'
      : '逐分钟可用金币，红点表示金币明显下降（购买）';

    const status = [];
    status.push(`记录到 ${usable.length} 个分钟快照，最低散金在 ${cheapest.minute} 分钟（${number(cheapest.unspent)}）`);
    status.push(spentPoints.length
      ? `${spentPoints.length} 次购买，累计至少花掉 ${number(spentPoints.reduce((sum, item) => sum + item.spent, 0))} 金币`
      : '没有观察到明显的金币支出');
    if (hasOpponent) {
      const deltas = usable.filter(point => point.opponent !== null);
      const average = deltas.reduce((sum, point) => sum + (point.unspent - point.opponent), 0) / Math.max(1, deltas.length);
      status.push(`平均比对位多持有 ${Math.round(average)} 金币`);
    }
    $('unspentStatus').textContent = `${status.join(' · ')}。`;

    const list = $('unspentList');
    list.replaceChildren();
    windows.forEach(window => {
      const item = el('li', { class: 'insight-item is-warn' });
      item.append(el('span', { class: 'insight-time', text: `${window.start}–${window.end} 分` }));
      item.append(el('span', { class: 'insight-main', text: `可用金币连续 ${window.minutes} 分钟不低于 ${threshold}，最高 ${number(window.peak)}` }));
      item.append(el('small', { class: 'insight-source', text: `${demoMatch.match_id}@${window.end}m-unspent` }));
      item.append(el('button', { class: 'link-button', type: 'button', text: '查看该分钟', dataset: { minute: String(window.end) } }));
      list.append(item);
    });
    spentPoints.forEach(point => {
      const item = el('li', { class: 'insight-item' });
      item.append(el('span', { class: 'insight-time', text: `${point.from}–${point.minute} 分` }));
      item.append(el('span', { class: 'insight-main', text: `金币从 ${number(point.unspentBefore)} 降到 ${number(point.unspent)}，至少支出 ${number(point.spent)}` }));
      item.append(el('small', { class: 'insight-source', text: `${demoMatch.match_id}@${point.minute}m-unspent` }));
      item.append(el('button', { class: 'link-button', type: 'button', text: '查看该分钟', dataset: { minute: String(point.minute) } }));
      list.append(item);
    });
    if (!list.childElementCount) {
      list.append(el('li', { class: 'insight-empty', text: '没有长期挂着的散金，也没有明显的购买间隔。' }));
    }
  }

  /* ------------------------------------------------------------------ *
   * F3 全队赛后数据
   * ------------------------------------------------------------------ */

  const POSITION_LABELS = { TOP: '上单', JUNGLE: '打野', MIDDLE: '中单', BOTTOM: '射手', UTILITY: '辅助' };

  function renderRoster() {
    const panel = $('roster-panel');
    const roster = (demoMatch.participants || []).filter(entry => entry.performance);
    panel.hidden = roster.length === 0;
    if (panel.hidden) return;

    const playerId = demoMatch.player_id;
    const teams = new Map();
    roster.forEach(entry => {
      const team = entry.team_id ?? 0;
      if (!teams.has(team)) teams.set(team, []);
      teams.get(team).push(entry);
    });
    $('rosterBadge').textContent = `${roster.length} 人`;
    $('rosterSubtitle').textContent = `双方 ${teams.size} 支队伍，按位置列出赛后统计`;

    const grid = $('rosterGrid');
    grid.replaceChildren();
    [...teams.entries()].sort((left, right) => left[0] - right[0]).forEach(([team, entries]) => {
      const column = el('div', { class: 'roster-team' });
      const label = team === 100 ? '蓝色方' : team === 200 ? '红色方' : `队伍 ${team}`;
      column.append(el('h3', { class: 'roster-team-title', text: label }));
      entries
        .sort((left, right) => (left.participant_id ?? 0) - (right.participant_id ?? 0))
        .forEach(entry => {
          const champion = championById(entry.champion_id);
          const isPlayer = entry.participant_id === playerId;
          const isOpponent = demoMatch.comparison_id !== null && demoMatch.comparison_id !== undefined
            && entry.participant_id === demoMatch.comparison_id;
          const row = el('article', {
            class: `roster-row${isPlayer ? ' is-player' : ''}${isOpponent ? ' is-opponent' : ''}`
          });
          const image = el('img', { class: 'roster-champion', width: '32', height: '32', alt: champion.name });
          if (typeof R.setChampionImage === 'function') R.setChampionImage(image, entry.champion_id);
          row.append(image);
          const head = el('div', { class: 'roster-head' });
          head.append(el('strong', { text: champion.name }));
          head.append(el('small', { text: [POSITION_LABELS[entry.position] || '位置未知',
            isPlayer ? '本人' : isOpponent ? '本局对位' : `#${entry.participant_id}`].join(' · ') }));
          row.append(head);
          const stats = el('dl', { class: 'roster-stats' });
          const performance = entry.performance;
          [['经济', performance.gold_earned], ['伤害', performance.damage_to_champions],
            ['承伤', performance.damage_taken], ['视野', performance.vision_score]].forEach(([name, value]) => {
            stats.append(el('dt', { text: name }));
            stats.append(el('dd', { text: Number.isFinite(value) ? number(value) : '—' }));
          });
          row.append(stats);
          column.append(row);
        });
      grid.append(column);
    });
  }

  /* ------------------------------------------------------------------ *
   * F4 死亡地图
   * ------------------------------------------------------------------ */

  function toScreen(position) {
    const x = Number(position?.x);
    const y = Number(position?.y);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    return { x: Math.max(0, Math.min(100, x / RIFT_SIZE * 100)), y: Math.max(0, Math.min(100, 100 - y / RIFT_SIZE * 100)) };
  }

  function drawMapBase() {
    const map = $('deathMap');
    map.replaceChildren();
    map.append(svgEl('rect', { x: 0, y: 0, width: 100, height: 100, rx: 4, class: 'deathmap-field' }));
    const lanes = {
      top: '3.4,96.6 5,52 5.5,12 14,5.5 50,5 96.6,3.4',
      mid: '3.4,96.6 96.6,3.4',
      bot: '3.4,96.6 48,95 94.5,94.5 95,52 96.6,3.4'
    };
    Object.values(lanes).forEach(points => {
      map.append(svgEl('polyline', { points, class: 'deathmap-lane' }));
    });
    map.append(svgEl('circle', { cx: 3.4, cy: 96.6, r: 2.6, class: 'deathmap-base is-blue' }));
    map.append(svgEl('circle', { cx: 96.6, cy: 3.4, r: 2.6, class: 'deathmap-base is-red' }));
  }

  function renderDeaths() {
    const panel = $('deathmap-panel');
    const playerId = demoMatch.player_id;
    const kills = (demoMatch.key_events || []).filter(event => event.kind === 'CHAMPION_KILL');
    const deaths = playerId ? kills.filter(event => event.victim_id === playerId) : [];
    panel.hidden = kills.length === 0;
    if (panel.hidden) return;

    drawMapBase();
    const map = $('deathMap');
    const placed = [];
    kills.forEach(event => {
      const point = toScreen(event.position);
      if (!point) return;
      const mine = playerId && event.victim_id === playerId;
      const group = svgEl('g', { class: `deathmap-mark${mine ? ' is-death' : ' is-other'}` });
      group.append(svgEl('circle', { cx: point.x, cy: point.y, r: mine ? 2.1 : 1.2, class: 'deathmap-dot' }));
      group.append(svgEl('title', {}, `${clock(event.timestamp_ms)}${mine ? ' 阵亡' : ' 击杀'}`));
      map.append(group);
      if (mine) placed.push({ event, point, index: placed.length + 1 });
    });

    if (!deaths.length) {
      $('deathmapBadge').textContent = '0 次';
      $('deathmapSubtitle').textContent = '本局没有记录到你被击杀的位置。';
    } else {
      $('deathmapBadge').textContent = `${deaths.length} 次`;
      $('deathmapSubtitle').textContent = `你阵亡 ${deaths.length} 次，灰点是双方其他击杀位置`;
    }

    const list = $('deathList');
    list.replaceChildren();
    placed.forEach(({ event, index }) => {
      const frame = (demoMatch.frames || []).reduce((nearest, candidate) => (
        !nearest || Math.abs(stamp(candidate) - event.timestamp_ms) < Math.abs(stamp(nearest) - event.timestamp_ms)
          ? candidate : nearest), null);
      const item = el('li', { class: 'insight-item is-death' });
      item.append(el('span', { class: 'insight-index', text: String(index) }));
      item.append(el('span', { class: 'insight-time', text: clock(event.timestamp_ms) }));
      const killer = event.killer_id ? championById(
        (demoMatch.participants || []).find(entry => entry.participant_id === event.killer_id)?.champion_id).name : '未知';
      const assists = (event.assisting_ids || []).length;
      item.append(el('span', { class: 'insight-main', text: `被 ${killer} 击杀${assists ? `，${assists} 人助攻` : ''}` }));
      if (frame) {
        item.append(el('small', {
          class: 'insight-source',
          text: `当时累计 ${number(frame.player_gold)} 金币${Number.isFinite(frame.opponent_gold) ? `，对位 ${number(frame.opponent_gold)}` : ''}`
        }));
      }
      item.append(el('button', { class: 'link-button', type: 'button', text: '查看该分钟', dataset: { minute: String(frame ? frame.minute : Math.round(event.timestamp_ms / 60000)) } }));
      list.append(item);
    });
    if (!list.childElementCount && deaths.length) {
      list.append(el('li', { class: 'insight-empty', text: '阵亡事件没有可用的位置坐标。' }));
    }
  }

  /* ------------------------------------------------------------------ *
   * F8 对位知识
   * ------------------------------------------------------------------ */

  let matchupRequest = null;

  function renderMatchupEmpty(message) {
    $('matchupBadge').textContent = '0 条';
    $('matchupStatus').textContent = message;
    $('matchupList').replaceChildren();
  }

  function renderMatchup(entries) {
    const list = $('matchupList');
    list.replaceChildren();
    $('matchupBadge').textContent = `${entries.length} 条`;
    $('matchupStatus').textContent = entries.length
      ? '这些资料带英雄标签，可以直接问 AI 结合本局数据一起看。'
      : '知识库暂时没有适用本局版本或英雄的对位资料。';
    entries.forEach(entry => {
      const item = el('li', { class: 'insight-item is-note' });
      item.append(el('strong', { class: 'insight-main', text: entry.title }));
      item.append(el('small', { class: 'insight-source', text: `${entry.patch} · ${entry.id}` }));
      item.append(el('p', { class: 'insight-note-text', text: entry.text }));
      const ask = el('button', {
        class: 'link-button', type: 'button', text: '结合本局问 AI',
        dataset: { question: `按 ${entry.title.split('：')[0]} 这份资料，结合我这局的数据看这个对线该怎么打？` }
      });
      item.append(ask);
      if (entry.source) {
        item.append(el('a', { class: 'insight-link', href: entry.source, target: '_blank', rel: 'noopener noreferrer', text: '原文' }));
      }
      list.append(item);
    });
  }

  async function loadMatchup() {
    matchupRequest?.abort();
    matchupRequest = null;
    const panel = $('matchup-panel');
    const playerChampion = demoMatch.player_champion_id;
    const opponentChampion = demoMatch.opponent_champion_id;
    panel.hidden = !Number.isFinite(playerChampion) && !Number.isFinite(opponentChampion);
    if (panel.hidden) return;

    const token = R.getToken();
    $('matchupNoteSubtitle').textContent = `本局 ${championById(playerChampion).name} vs ${championById(opponentChampion).name}`;
    if (state.isDemo && !token) {
      renderMatchupEmpty('演示数据不读取知识库接口，连接 Agent 后会显示对位资料。');
      return;
    }
    const controller = new AbortController();
    matchupRequest = controller;
    renderMatchupEmpty('正在查找本局对位资料…');
    const params = new URLSearchParams();
    if (Number.isFinite(playerChampion)) params.set('player_champion_id', String(playerChampion));
    if (Number.isFinite(opponentChampion)) params.set('opponent_champion_id', String(opponentChampion));
    if (demoMatch.patch) params.set('patch', String(demoMatch.patch));
    try {
      const response = await fetch(`/knowledge/matchup?${params}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        signal: controller.signal
      });
      const data = await response.json().catch(() => ({}));
      if (controller.signal.aborted) return;
      if (!response.ok) throw new Error(data.detail || '对位知识读取失败');
      renderMatchup(data.entries || []);
    } catch (error) {
      if (!controller.signal.aborted) renderMatchupEmpty(error.message);
    } finally {
      if (matchupRequest === controller) matchupRequest = null;
    }
  }

  $('matchupList').addEventListener('click', event => {
    const button = event.target.closest('button[data-question]');
    if (!button) return;
    document.dispatchEvent(new CustomEvent('reflow-ask', { detail: { question: button.dataset.question } }));
  });

  /* ------------------------------------------------------------------ *
   * 绑定
   * ------------------------------------------------------------------ */

  function renderAll() {
    renderUnspent();
    renderRoster();
    renderDeaths();
    loadMatchup();
  }

  $('unspentThreshold').addEventListener('change', renderUnspent);
  $('unspentList').addEventListener('click', event => {
    const button = event.target.closest('button[data-minute]');
    if (button) document.dispatchEvent(new CustomEvent('reflow-goto-minute', { detail: { minute: Number(button.dataset.minute) } }));
  });
  $('deathList').addEventListener('click', event => {
    const button = event.target.closest('button[data-minute]');
    if (button) document.dispatchEvent(new CustomEvent('reflow-goto-minute', { detail: { minute: Number(button.dataset.minute) } }));
  });

  document.addEventListener('reflow-match-change', renderAll);
  document.addEventListener('reflow-goto-minute', event => {
    const minute = event.detail?.minute;
    if (Number.isFinite(minute) && typeof R.selectMinute === 'function') {
      R.selectMinute(minute);
      $('gold-analysis').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  });

  renderAll();
})();
