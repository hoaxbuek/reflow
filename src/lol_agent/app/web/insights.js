/*
 * 复盘洞察面板：散金与回城（F1）、全队赛后数据（F3）、死亡地图（F4）。
 * 数据全部来自当前已载入对局，不需要额外请求；对局切换时由 reflow-match-change 重绘。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { state, demoMatch, championById, clock, number, signed, el } = R;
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
      // 知识库 source 多为中文来源说明而非 URL：只有 http(s) 才渲染链接，其余按纯文本展示，与引用面板一致。
      if (/^https?:\/\//i.test(entry.source || '')) {
        item.append(el('a', { class: 'insight-link', href: entry.source, target: '_blank', rel: 'noopener noreferrer', text: '原文' }));
      } else if (entry.source) {
        item.append(el('small', { class: 'insight-source', text: `来源：${entry.source}` }));
      }
      list.append(item);
    });
  }

  function nonLaneMatchInfo(match = {}) {
    const info = typeof R.modeInfo === 'function' ? R.modeInfo(match) : null;
    let laneBased;
    if (info) {
      laneBased = info.lane_based;
    } else {
      const queueId = match.queue_id ?? match.queueId ?? null;
      const mapId = match.map_id ?? match.mapId ?? null;
      const gameMode = match.game_mode ?? match.gameMode ?? null;
      const gameType = match.game_type ?? match.gameType ?? null;
      const nonLane = gameType === 'CUSTOM_GAME' || queueId === 0
        || [65, 100, 450, 720, 2400].includes(queueId) || [12, 14].includes(mapId)
        || (mapId == null && gameMode === 'ARAM') || gameMode === 'KIWI'
        || [700, 900, 1700].includes(queueId) || ['URF', 'BRAWL', 'NEXUSBLITZ'].includes(gameMode);
      laneBased = nonLane ? false : true;
    }
    if (laneBased !== false) return null;
    const queueId = match.queue_id ?? match.queueId ?? null;
    const gameMode = match.game_mode ?? match.gameMode ?? null;
    const mayhem = queueId === 2400 || gameMode === 'KIWI' || info?.name === '海克斯大乱斗';
    const name = info?.name || (mayhem ? '海克斯大乱斗' : queueId === 450 ? '极地大乱斗' : '大乱斗模式');
    return { mayhem, name };
  }

  function renderNonLaneMatchup(nl) {
    const panel = $('matchup-panel');
    panel.hidden = false;
    if ($('matchupKicker')) $('matchupKicker').textContent = nl.mayhem ? 'HEX AUGMENTS' : 'MODE NOTES';
    const titleEl = $('matchupTitle');
    if (titleEl) titleEl.textContent = '模式与阵容参考';
    $('matchupNoteSubtitle').textContent = `${nl.name} · 无固定单线对位`;
    $('matchupBadge').textContent = '非分路';
    $('matchupStatus').textContent = nl.mayhem
      ? '海克斯大乱斗不按单线对位复盘，可以直接问强化选择与出装。'
      : '非分路模式没有固定单线对位，建议围绕个人数据与团战节奏复盘。';
    const list = $('matchupList');
    list.replaceChildren();
    const item = el('li', { class: 'insight-item is-note' });
    item.append(el('strong', { class: 'insight-main', text: nl.mayhem ? '强化选择与出装优先' : '个人输出承伤与团战节奏优先' }));
    item.append(el('p', {
      class: 'insight-note-text',
      text: nl.mayhem
        ? '该模式没有固定分路对手，不按单线对位复盘。点击下方问题会查 101 海克斯专区的本英雄强化胜率、出装与搭档统计（版本聚合推荐，非本局已选强化）。'
        : '该模式没有固定分路对手，建议结合本局个人伤害、承伤和经济曲线复盘团战表现。点击下方按钮可直接问 AI。',
    }));
    item.append(el('button', {
      class: 'link-button', type: 'button', text: '结合本局问 AI',
      dataset: { question: nl.mayhem ? '这局我该选什么海克斯强化？' : '这局我的输出和承伤怎么复盘？' },
    }));
    list.append(item);
  }

  function hexStatsText(stats, champShort) {
    if (!stats || !Number.isFinite(stats.winrate)) return '暂无 101 统计';
    const label = stats.scope === 'hero' ? `${champShort || '本英雄'}持有胜率` : '全英雄胜率';
    const parts = [`${label} ${stats.winrate}%`];
    if (Number.isFinite(stats.sample)) parts.push(`${stats.sample} 场`);
    if (Number.isFinite(stats.lift)) parts.push(`lift ${stats.lift > 0 ? '+' : ''}${stats.lift}`);
    if (stats.tier) parts.push(`${stats.tier} 级`);
    return parts.join(' · ');
  }

  function hexShortChamp(championId, fallbackLabel) {
    const found = championById(championId);
    if (found && found.name) return found.name;
    return (fallbackLabel || '').split(' ').pop() || '本英雄';
  }

  const ICON_OBJECT_URL_LIMIT = 128;
  const iconObjectUrls = new Map();
  const iconInflight = new Map();

  function rememberIconObjectUrl(key, objectUrl) {
    iconObjectUrls.delete(key);
    iconObjectUrls.set(key, objectUrl);
    while (iconObjectUrls.size > ICON_OBJECT_URL_LIMIT) {
      const oldest = iconObjectUrls.keys().next().value;
      const stale = iconObjectUrls.get(oldest);
      iconObjectUrls.delete(oldest);
      if (stale !== objectUrl && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(stale);
    }
  }

  function fetchIconObjectUrl(iconUrl) {
    if (typeof iconUrl !== 'string' || !iconUrl.startsWith('/client/augments/icon?')) return Promise.resolve('');
    if (iconObjectUrls.has(iconUrl)) {
      const cached = iconObjectUrls.get(iconUrl);
      iconObjectUrls.delete(iconUrl);
      iconObjectUrls.set(iconUrl, cached);
      return Promise.resolve(cached);
    }
    if (iconInflight.has(iconUrl)) return iconInflight.get(iconUrl);
    const token = R.getToken();
    if (!token) return Promise.resolve('');
    // 图标接口需要 Bearer：不能直接用 <img src>，改为 fetch Blob 后转本地 objectURL。
    const request = fetch(iconUrl, { headers: { Authorization: 'Bearer ' + token } })
      .then(response => {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.blob();
      })
      .then(blob => {
        const objectUrl = URL.createObjectURL(blob);
        rememberIconObjectUrl(iconUrl, objectUrl);
        return objectUrl;
      })
      .catch(() => '')
      .finally(() => { iconInflight.delete(iconUrl); });
    iconInflight.set(iconUrl, request);
    return request;
  }

  function loadHexIconInto(img, iconUrl, signal) {
    fetchIconObjectUrl(iconUrl).then(objectUrl => {
      if (!objectUrl || (signal && signal.aborted)) return;
      img.src = objectUrl;
    });
  }

  if (typeof window.addEventListener === 'function') {
    window.addEventListener('pagehide', () => {
      iconObjectUrls.forEach(objectUrl => {
        if (typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(objectUrl);
      });
      iconObjectUrls.clear();
    });
  }

  function renderHexAugmentPanel(data, signal = null) {
    const panel = $('matchup-panel');
    panel.hidden = false;
    if ($('matchupTitle')) $('matchupTitle').textContent = '本局强化符文';
    if ($('matchupKicker')) $('matchupKicker').textContent = 'HEX AUGMENTS';
    const mine = Array.isArray(data.my_augments) ? data.my_augments : [];
    const playerShort = hexShortChamp(data.player_champion_id, data.player_champion_label);
    $('matchupNoteSubtitle').textContent = mine.length
      ? `${data.player_champion_label || playerShort} · 本局已选 ${mine.length} 个强化`
      : `${data.player_champion_label || '海克斯大乱斗'} · 本局选取记录`;
    $('matchupBadge').textContent = mine.length ? `${mine.length} 个已选` : '官方选取';
    $('matchupStatus').textContent = data.source_note || '';
    const list = $('matchupList');
    list.replaceChildren();

    const wrap = el('li', { class: 'hex-panel' });
    if (mine.length) {
      const grid = el('div', { class: 'hex-aug-grid' });
      mine.forEach(a => {
        const card = el('article', { class: 'hex-aug-card' });
        const top = el('div', { class: 'hex-aug-top' });
        const iconSrc = a.icon_large || a.icon;
        if (iconSrc) {
          const iconImg = el('img', { class: 'hex-aug-icon', alt: a.name });
          top.append(iconImg);
          loadHexIconInto(iconImg, iconSrc, signal);
        }
        const titles = el('div', { class: 'hex-aug-titles' });
        titles.append(el('strong', { class: 'hex-aug-name', text: a.name }));
        titles.append(el('small', {
          class: 'hex-aug-order',
          text: `第 ${a.order} 个选取${a.name_official === false ? ' · 官方名称未下发' : ''}`,
        }));
        top.append(titles);
        top.append(el('span', { class: `hex-aug-rarity is-${a.rarity_class || 'gold'}`, text: a.rarity_label }));
        card.append(top);
        card.append(el('p', { class: 'hex-aug-desc', text: a.tooltip || '暂无描述。' }));
        card.append(el('p', { class: 'hex-aug-stats', text: hexStatsText(a.stats, playerShort) }));
        const askQuestion = a.name_official !== false
          ? `我这局选了${a.name}（第${a.order}个强化），这个强化适合${playerShort}吗？配合我的其他强化和出装怎么打？`
          : '这局我该选什么海克斯强化？';
        card.append(el('button', {
          class: 'link-button hex-ask-btn', type: 'button', text: '问这个强化',
          dataset: { question: askQuestion },
        }));
        grid.append(card);
      });
      wrap.append(grid);
    } else {
      wrap.append(el('p', { class: 'insight-note-text', text: '本局战绩详情未返回当前玩家的已选强化记录。' }));
    }

    const teams = Array.isArray(data.teams) ? data.teams : [];
    const hasTeamAugs = teams.some(t => (t.players || []).some(p => (p.augments || []).length));
    if (hasTeamAugs) {
      const details = el('details', { class: 'hex-team-augments' });
      details.setAttribute('open', '');
      details.open = true;
      details.append(el('summary', { text: '双方阵容已选强化（悬停标签查看描述与胜率）' }));
      teams.forEach(team => {
        const block = el('div', { class: 'hex-team-block' });
        block.append(el('p', { class: 'hex-team-title', text: team.is_player_team ? '我方阵容' : '敌方阵容' }));
        (team.players || []).forEach(p => {
          const row = el('div', { class: 'hex-player-row' });
          const pShort = hexShortChamp(p.champion_id, p.champion_label);
          row.append(el('span', {
            class: `hex-player-name${p.is_player ? ' is-me' : ''}`,
            text: p.is_player ? `我 · ${pShort}` : pShort,
          }));
          const chips = el('div', { class: 'hex-chip-wrap' });
          (p.augments || []).forEach(a => {
            const chip = el('span', {
              class: `hex-chip is-${a.rarity_class || 'gold'}`,
              title: `${a.name}（${a.rarity_label}）\n${a.tooltip || '暂无描述'}\n${hexStatsText(a.stats, pShort)}`,
            });
            // 接口沿用 identity 的 30 次/分钟用户限流：标签只复用已缓存 Blob，避免 40+ 图标并发自触发 429。
            if (a.icon && iconObjectUrls.has(a.icon)) {
              chip.append(el('img', { class: 'hex-chip-icon', src: iconObjectUrls.get(a.icon), alt: '' }));
            }
            chip.append(el('span', { text: a.name }));
            chips.append(chip);
          });
          row.append(chips);
          block.append(row);
        });
        details.append(block);
      });
      wrap.append(details);
    }
    list.append(wrap);
  }

  async function loadHexAugmentPanel() {
    const panel = $('matchup-panel');
    panel.hidden = false;
    const token = R.getToken();
    if (!token) {
      renderNonLaneMatchup({ mayhem: true, name: '海克斯大乱斗' });
      $('matchupStatus').textContent = '连接 Agent 后可读取本局已选强化与 101 胜率统计。';
      return;
    }
    const controller = new AbortController();
    matchupRequest = controller;
    renderMatchupEmpty('正在读取本局已选强化…');
    if ($('matchupTitle')) $('matchupTitle').textContent = '本局强化符文';
    try {
      const response = await fetch('/client/matches/' + encodeURIComponent(String(demoMatch.match_id)) + '/augments', {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal
      });
      const data = await response.json().catch(() => ({}));
      if (controller.signal.aborted) return;
      if (!response.ok) throw new Error(data.detail || '已选强化读取失败');
      renderHexAugmentPanel(data, controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      renderNonLaneMatchup({ mayhem: true, name: '海克斯大乱斗' });
      $('matchupStatus').textContent = `已选强化暂不可用：${error.message}`;
    } finally {
      if (matchupRequest === controller) matchupRequest = null;
    }
  }

  async function loadMatchup() {
    matchupRequest?.abort();
    matchupRequest = null;
    const nl = nonLaneMatchInfo(demoMatch);
    if (nl && nl.mayhem) {
      await loadHexAugmentPanel();
      return;
    }
    if (nl) {
      renderNonLaneMatchup(nl);
      return;
    }
    const titleEl = $('matchupTitle');
    if (titleEl) titleEl.textContent = '对位知识';
    if ($('matchupKicker')) $('matchupKicker').textContent = 'MATCHUP NOTES';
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
