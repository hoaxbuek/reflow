/*
 * Reflow 前端核心：演示数据、对局模型、图表、关键时刻、AI 教练流式对话、
 * 客户端战绩读取、令牌与跨会话记忆对话框、视图切换。
 * 其他脚本通过 window.Reflow 读取这里的状态与工具函数。
 */
(() => {
  'use strict';

  const R = (window.Reflow = {});
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const $ = id => document.getElementById(id);

  /* ------------------------------------------------------------------ *
   * 演示数据（合成，不代表真实对局）
   * ------------------------------------------------------------------ */

  const goldRows = [
    [1, 500, 500], [2, 900, 910], [3, 1300, 1340], [4, 1700, 1760],
    [5, 2100, 2200], [6, 2450, 2510], [7, 2720, 2740], [8, 3020, 3000],
    [9, 3100, 3130], [10, 3200, 3150], [11, 3520, 3600], [12, 3880, 4020],
    [13, 4250, 4470], [14, 4520, 4810], [15, 4750, 5160], [16, 5120, 5350],
    [17, 5650, 5580], [18, 6280, 6010], [19, 7040, 6410], [20, 7760, 6900],
    [21, 8350, 7520], [22, 9020, 8150], [23, 9680, 8840], [24, 10450, 9320]
  ];
  const csBonus = [0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 7, 9, 12, 10, 8, 7, 6, 5, 5, 4, 4, 3];

  const demoMatch = {
    match_id: 'DEMO-CN-001',
    server: '艾欧尼亚',
    patch: '16.22',
    player_id: 3,
    comparison_id: 6,
    player_champion_id: 103,
    opponent_champion_id: 157,
    player_position: 'MIDDLE',
    opponent_position: 'MIDDLE',
    player_performance: {
      gold_earned: 10450, damage_to_champions: 21480, damage_taken: 15230,
      vision_score: 28, wards_placed: 11, wards_killed: 4, time_ccing_others: 12,
      total_heal: 0, minions_killed: 204, jungle_minions_killed: 0
    },
    opponent_performance: {
      gold_earned: 9320, damage_to_champions: 17640, damage_taken: 19110,
      vision_score: 22, wards_placed: 8, wards_killed: 3, time_ccing_others: 9,
      total_heal: 0, minions_killed: 207, jungle_minions_killed: 0
    },
    frames: goldRows.map(([minute, playerGold, opponentGold], index) => ({
      minute,
      player_gold: playerGold,
      opponent_gold: opponentGold,
      timestamp_ms: minute * 60000,
      // 散金取整局的余额曲线，回城后明显下降，用来演示购买与挂金。
      current_gold: [420, 760, 1180, 340, 980, 1440, 1520, 280, 610, 1560, 720, 410,
        1380, 1490, 330, 880, 1240, 290, 640, 1080, 360, 720, 1140, 480][index] ?? playerGold % 1000,
      level: Math.min(18, 1 + Math.floor(minute * 0.66)),
      xp: 660 + minute * 780,
      lane_cs: Math.round(minute * 8.5),
      jungle_cs: 0,
      opponent_current_gold: [380, 520, 640, 210, 430, 590, 980, 1180, 260, 540, 1120, 1420,
        350, 620, 1360, 1480, 300, 470, 1310, 1440, 360, 690, 1180, 320][index] ?? opponentGold % 1000,
      opponent_level: Math.min(18, 1 + Math.floor(minute * 0.68)),
      opponent_xp: 600 + minute * 800,
      opponent_lane_cs: Math.round(minute * 8.5) + (csBonus[index] ?? 0),
      opponent_jungle_cs: 0
    })),
    gold_points: goldRows.map(([minute, playerGold, opponentGold]) => ({
      timestamp_ms: minute * 60000,
      personal_delta: playerGold - opponentGold,
      team_delta: (playerGold - opponentGold) * 3 + Math.round(Math.sin(minute) * 900)
    })),
    participants: [
      { participant_id: 1, champion_id: 875, team_id: 100, is_player: false, position: 'TOP',
        performance: { gold_earned: 9120, damage_to_champions: 15800, damage_taken: 22400, vision_score: 21 } },
      { participant_id: 2, champion_id: 64, team_id: 100, is_player: false, position: 'JUNGLE',
        performance: { gold_earned: 8740, damage_to_champions: 12900, damage_taken: 18700, vision_score: 31 } },
      { participant_id: 3, champion_id: 103, team_id: 100, is_player: true, position: 'MIDDLE',
        performance: { gold_earned: 10450, damage_to_champions: 21480, damage_taken: 15230, vision_score: 28,
          wards_placed: 11, wards_killed: 4, time_ccing_others: 12, minions_killed: 204, jungle_minions_killed: 0 } },
      { participant_id: 4, champion_id: 222, team_id: 100, is_player: false, position: 'BOTTOM',
        performance: { gold_earned: 11820, damage_to_champions: 26300, damage_taken: 12100, vision_score: 19 } },
      { participant_id: 5, champion_id: 147, team_id: 100, is_player: false, position: 'UTILITY',
        performance: { gold_earned: 6820, damage_to_champions: 8100, damage_taken: 16400, vision_score: 62,
          wards_placed: 34, wards_killed: 11, time_ccing_others: 41 } },
      { participant_id: 6, champion_id: 157, team_id: 200, is_player: false, position: 'MIDDLE',
        performance: { gold_earned: 9320, damage_to_champions: 17640, damage_taken: 19110, vision_score: 22,
          wards_placed: 8, wards_killed: 3, time_ccing_others: 9, minions_killed: 207, jungle_minions_killed: 0 } },
      { participant_id: 7, champion_id: 58, team_id: 200, is_player: false, position: 'TOP',
        performance: { gold_earned: 8410, damage_to_champions: 13200, damage_taken: 24600, vision_score: 17 } },
      { participant_id: 8, champion_id: 121, team_id: 200, is_player: false, position: 'JUNGLE',
        performance: { gold_earned: 7960, damage_to_champions: 9800, damage_taken: 20800, vision_score: 26 } },
      { participant_id: 9, champion_id: 202, team_id: 200, is_player: false, position: 'BOTTOM',
        performance: { gold_earned: 9860, damage_to_champions: 20100, damage_taken: 13400, vision_score: 18 } },
      { participant_id: 10, champion_id: 518, team_id: 200, is_player: false, position: 'UTILITY',
        performance: { gold_earned: 6140, damage_to_champions: 6900, damage_taken: 17100, vision_score: 48,
          wards_placed: 26, wards_killed: 7, time_ccing_others: 33 } }
    ],
    key_events: [
      { timestamp_ms: 8 * 60000, kind: 'CHAMPION_KILL', killer_id: 6, victim_id: 3,
        assisting_ids: [8], position: { x: 6180, y: 7040 } },
      { timestamp_ms: 14 * 60000, kind: 'BUILDING_KILL', killer_id: 3, victim_id: null,
        assisting_ids: [2, 4], target: 'OUTER_TURRET', lane_type: 'MID_LANE', position: { x: 7885, y: 7773 } },
      { timestamp_ms: 17 * 60000, kind: 'CHAMPION_KILL', killer_id: 3, victim_id: 6,
        assisting_ids: [2], position: { x: 9240, y: 9160 } },
      { timestamp_ms: 18 * 60000 + 30000, kind: 'ELITE_MONSTER_KILL', killer_id: 2, victim_id: null,
        assisting_ids: [3, 5], target: 'FIRE_DRAGON', position: { x: 9866, y: 4418 } },
      { timestamp_ms: 21 * 60000, kind: 'CHAMPION_KILL', killer_id: 9, victim_id: 3,
        assisting_ids: [6, 10], position: { x: 11280, y: 4020 } }
    ]
  };
  const demoMatchSeed = structuredClone(demoMatch);
  const opponentCs = demoMatch.frames.map((frame, index) => frame.lane_cs + csBonus[index]);
  const demoSummary = { win: true, queue_id: 420, kills: 8, deaths: 2, assists: 11 };
  const demoHistorySummaries = [
    { game_id: 'DEMO-CN-001', champion_id: 103, queue_id: 420, position: 'MIDDLE', win: true,
      kills: 8, deaths: 2, assists: 11, cs: 204, time_label: '今天 21:42', current: true },
    { game_id: 'DEMO-CN-000', champion_id: 157, queue_id: 420, position: 'MIDDLE', win: false,
      kills: 4, deaths: 6, assists: 3, cs: 196, time_label: '今天 20:18' },
    { game_id: 'DEMO-CN-998', champion_id: 222, queue_id: 420, position: 'BOTTOM', win: true,
      kills: 11, deaths: 3, assists: 8, cs: 231, time_label: '今天 19:06' }
  ];

  const localChampions = {
    103: { key: 'Ahri', name: '阿狸', title: '九尾妖狐', image: '/assets/ahri.jpg', position: '62% 30%' },
    157: { key: 'Yasuo', name: '亚索', title: '疾风剑豪', image: '/assets/yasuo.jpg', position: '72% 25%' },
    222: { key: 'Jinx', name: '金克丝', title: '暴走萝莉', image: '/assets/jinx.jpg', position: '50% 25%' }
  };
  const championCatalog = new Map(Object.entries(localChampions).map(([id, champion]) => [Number(id), champion]));
  const championPlaceholder = '/assets/champion-placeholder.svg';
  const positionLabels = { TOP: '上单', JUNGLE: '打野', MIDDLE: '中单', BOTTOM: '射手', UTILITY: '辅助' };

  const state = {
    minute: 15,
    chartMode: 'gold',
    chartScope: 'personal',
    sending: false,
    chatRequest: null,
    replaySources: new Map(),
    connected: false,
    isDemo: true,
    readOnly: false,
    shareToken: '',
    historyRequest: null,
    clientTokenRejected: false,
    lastClientAttempt: 0,
    clientSelection: 0,
    clientMatches: [],
    selectedSummary: null,
    pendingQuestion: '',
    sessionId: newSessionId()
  };

  /* ------------------------------------------------------------------ *
   * DOM / SVG 工具
   * ------------------------------------------------------------------ */

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key === 'dataset') Object.assign(node.dataset, value);
      else if (key === 'hidden') node.hidden = Boolean(value);
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function svgEl(tag, attributes = {}, text) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function icon(name, className = 'icon') {
    const svg = svgEl('svg', { class: className, 'aria-hidden': 'true', focusable: 'false' });
    svg.append(svgEl('use', { href: `#${name}` }));
    return svg;
  }

  function setText(id, value) {
    const node = $(id);
    if (node) node.textContent = value;
  }

  function setClass(id, className, on) {
    const node = $(id);
    if (node) node.classList.toggle(className, Boolean(on));
  }

  function reducedMotion() {
    return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true;
  }

  function newSessionId() {
    const random = globalThis.crypto?.randomUUID?.().replaceAll('-', '');
    return `web-${random || Date.now()}`;
  }

  /* ------------------------------------------------------------------ *
   * 格式化
   * ------------------------------------------------------------------ */

  function signed(value) {
    if (!Number.isFinite(value)) return '—';
    if (value > 0) return `+${value.toLocaleString('zh-CN')}`;
    if (value < 0) return `−${Math.abs(value).toLocaleString('zh-CN')}`;
    return '0';
  }

  function number(value) {
    return Number.isFinite(value) ? value.toLocaleString('zh-CN') : '—';
  }

  function clock(milliseconds) {
    const seconds = Math.floor((milliseconds || 0) / 1000);
    return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
  }

  function queueName(queueId) {
    const names = { 420: '单双排', 440: '灵活组排', 450: '极地大乱斗', 700: '冠军杯赛', 900: '无限乱斗', 1700: '斗魂竞技场' };
    return names[queueId] || `队列 ${queueId ?? '未知'}`;
  }

  function formatMatchDate(value) {
    if (value === undefined || value === null || value === '') return '时间未知';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '时间未知';
    return date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
  }

  function matchResultText(summary) {
    if (summary?.win === true) return '胜利';
    if (summary?.win === false) return '失败';
    return '结果未知';
  }

  function matchKda(summary) {
    const values = [summary?.kills, summary?.deaths, summary?.assists];
    const complete = values.every(Number.isFinite);
    return {
      text: values.map(value => (Number.isFinite(value) ? value : '—')).join(' / '),
      note: complete ? `KDA ${((values[0] + values[2]) / Math.max(1, values[1])).toFixed(2)}` : '赛后战绩未提供',
    };
  }

  /* ------------------------------------------------------------------ *
   * 英雄目录：本地资源 → DDragon 原画 → 占位图
   * ------------------------------------------------------------------ */

  function championById(id) {
    return championCatalog.get(Number(id)) || { key: '', name: '未知英雄', title: '等待英雄目录', image: '', position: '62% 30%' };
  }

  function championImageSources(champion) {
    const remote = champion.key
      ? `https://ddragon.leagueoflegends.com/cdn/img/champion/splash/${encodeURIComponent(champion.key)}_0.jpg`
      : '';
    return [...new Set([champion.image, remote, championPlaceholder].filter(Boolean))];
  }

  function setChampionImage(image, id) {
    const champion = championById(id);
    const sources = championImageSources(champion);
    let index = 0;
    image.alt = champion.name;
    image.onerror = () => {
      if (index < sources.length) image.src = sources[index++];
    };
    image.src = sources[index++];
  }

  function setChampionSplash(id) {
    const visual = $('championVisual');
    const champion = championById(id);
    const sources = championImageSources(champion);
    const requestId = `${id}-${Date.now()}`;
    visual.dataset.championImageFor = requestId;
    let index = 0;

    const tryNext = () => {
      if (visual.dataset.championImageFor !== requestId || index >= sources.length) return;
      const source = sources[index++];
      const image = new Image();
      image.onload = () => {
        if (visual.dataset.championImageFor !== requestId) return;
        visual.style.setProperty('--champion-splash', `url("${source}")`);
        visual.style.backgroundPosition = champion.position;
      };
      image.onerror = tryNext;
      image.src = source;
    };
    tryNext();
  }

  async function loadChampionCatalog() {
    try {
      const versionsResponse = await fetch('https://ddragon.leagueoflegends.com/api/versions.json', { signal: AbortSignal.timeout(8000) });
      if (!versionsResponse.ok) return;
      const versions = await versionsResponse.json();
      if (!Array.isArray(versions) || !versions[0]) return;
      const catalogResponse = await fetch(
        `https://ddragon.leagueoflegends.com/cdn/${versions[0]}/data/zh_CN/champion.json`,
        { signal: AbortSignal.timeout(8000) });
      if (!catalogResponse.ok) return;
      const payload = await catalogResponse.json();
      Object.values(payload.data || {}).forEach(champion => {
        const id = Number(champion.key);
        if (!Number.isInteger(id) || !champion.id) return;
        const local = championCatalog.get(id);
        // DDragon 的 zh_CN 数据把称号放在 name、把英雄名放在 title，这里交换回来。
        championCatalog.set(id, {
          key: champion.id,
          name: champion.title || local?.name || champion.id,
          title: champion.name || local?.title || '',
          image: local?.image || '',
          position: local?.position || '62% 30%'
        });
      });
      renderChampions();
    } catch {
      /* 离线时保留本地英雄与占位图 */
    }
  }

  /* ------------------------------------------------------------------ *
   * 对局模型
   * ------------------------------------------------------------------ */

  function hasOpponent() {
    return demoMatch.frames.some(frame => Number.isFinite(frame.opponent_gold));
  }

  function hasTeamSeries() {
    return (demoMatch.gold_points || []).some(point => Number.isFinite(point.team_delta));
  }

  // 数据范围：individual 只看对位，team 比较两队全队经济差。
  function chartScope() {
    if (state.chartScope === 'team') return hasTeamSeries() ? 'team' : 'personal';
    if (state.chartScope === 'personal') return 'personal';
    return hasOpponent() || !hasTeamSeries() ? 'personal' : 'team';
  }

  function currentFrame() {
    return demoMatch.frames.find(frame => frame.minute === state.minute) || demoMatch.frames[0];
  }

  function nearestMinute(minute) {
    if (!demoMatch.frames.length) return state.minute;
    return demoMatch.frames.reduce((nearest, frame) => (
      Math.abs(frame.minute - minute) < Math.abs(nearest - minute) ? frame.minute : nearest
    ), demoMatch.frames[0].minute);
  }

  function goldPointForFrame(frame) {
    const timestamp = frame.timestamp_ms ?? frame.minute * 60000;
    const nearest = (demoMatch.gold_points || []).reduce((best, point) => (
      !best || Math.abs(point.timestamp_ms - timestamp) < Math.abs(best.timestamp_ms - timestamp) ? point : best
    ), null);
    return nearest && Math.abs(nearest.timestamp_ms - timestamp) <= 1000 ? nearest : null;
  }

  function deltaForFrame(frame) {
    if (!frame) return null;
    if (chartScope() === 'team') return goldPointForFrame(frame)?.team_delta ?? null;
    if (hasOpponent()) return Number.isFinite(frame.opponent_gold) ? frame.player_gold - frame.opponent_gold : null;
    return goldPointForFrame(frame)?.team_delta ?? null;
  }

  function deltaSeries() {
    return demoMatch.frames.map(deltaForFrame);
  }

  /* 等级差 / 补刀差 / 散金：同一套逐帧差值，供图表与读数条共用。 */
  const METRIC_MODES = {
    level: {
      label: '等级差',
      value: frame => (Number.isFinite(frame.level) && Number.isFinite(frame.opponent_level)
        ? frame.level - frame.opponent_level : null),
      readout: (frame) => (Number.isFinite(frame.level) && Number.isFinite(frame.opponent_level)
        ? `我 ${frame.level} 级 · 对位 ${frame.opponent_level} 级` : '缺少一方的等级数据'),
      unit: '级'
    },
    cs: {
      label: '补刀差',
      value: frame => {
        const own = (frame.lane_cs ?? 0) + (frame.jungle_cs ?? 0);
        const other = Number.isFinite(frame.opponent_lane_cs) || Number.isFinite(frame.opponent_jungle_cs)
          ? (frame.opponent_lane_cs ?? 0) + (frame.opponent_jungle_cs ?? 0) : null;
        if (other === null || (frame.lane_cs === undefined && frame.jungle_cs === undefined)) return null;
        return own - other;
      },
      readout: frame => {
        const own = (frame.lane_cs ?? 0) + (frame.jungle_cs ?? 0);
        const other = Number.isFinite(frame.opponent_lane_cs) || Number.isFinite(frame.opponent_jungle_cs)
          ? (frame.opponent_lane_cs ?? 0) + (frame.opponent_jungle_cs ?? 0) : null;
        return other === null ? '缺少对位补刀数据' : `我 ${own} · 对位 ${other}`;
      },
      unit: '刀'
    },
    unspent: {
      label: '散金',
      value: frame => (Number.isFinite(frame.current_gold) && Number.isFinite(frame.opponent_current_gold)
        ? frame.current_gold - frame.opponent_current_gold : null),
      readout: frame => (Number.isFinite(frame.current_gold)
        ? `我 ${number(frame.current_gold)} · 对位 ${Number.isFinite(frame.opponent_current_gold) ? number(frame.opponent_current_gold) : '—'}`
        : '缺少可用金币数据'),
      unit: '金币'
    }
  };

  function metricSeries(mode) {
    const metric = METRIC_MODES[mode];
    return metric ? demoMatch.frames.map(frame => metric.value(frame)) : [];
  }

  function metricValue(frame) {
    const metric = METRIC_MODES[state.chartMode];
    return metric && frame ? metric.value(frame) : null;
  }

  function replaceMatch(match) {
    Object.keys(demoMatch).forEach(key => delete demoMatch[key]);
    Object.assign(demoMatch, structuredClone(match));
  }

  function replayMatchKey(match) {
    return `${match.server}:${match.match_id}`;
  }

  /* ------------------------------------------------------------------ *
   * 图表
   * ------------------------------------------------------------------ */

  const chart = $('goldChart');
  const EVENT_LABELS = { CHAMPION_KILL: '击杀', BUILDING_KILL: '防御塔', ELITE_MONSTER_KILL: '资源' };
  const EVENT_CLASSES = { CHAMPION_KILL: 'kind-kill', BUILDING_KILL: 'kind-tower', ELITE_MONSTER_KILL: 'kind-elite' };
  // 最近一次绘制的几何信息，供指针命中换算使用（紧凑布局的左边距不同）。
  const chartGeometry = { width: 0, margin: { top: 36, right: 12, bottom: 26, left: 54 } };

  function drawChart() {
    const wrap = $('chartWrap');
    const frames = demoMatch.frames;
    // 用 SVG 自身宽度（内容盒）作为坐标系宽度，避免把外框内边距算进去。
    const width = Math.round(chart.getBoundingClientRect().width || wrap.clientWidth || 0);
    if (!width) return;
    chart.replaceChildren();
    $('chartEmpty').hidden = frames.length > 0;
    if (!frames.length) return;

    const compact = width < 560;
    const height = compact ? 236 : 296;
    const margin = { top: 36, right: 12, bottom: 26, left: compact ? 42 : 54 };
    chartGeometry.width = width;
    chartGeometry.margin = margin;
    chart.setAttribute('viewBox', `0 0 ${width} ${height}`);
    chart.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    const plotWidth = width - margin.left - margin.right;
    const plotHeight = height - margin.top - margin.bottom;
    const x = index => margin.left + index * plotWidth / Math.max(1, frames.length - 1);
    const mode = state.chartMode;
    const metricMode = METRIC_MODES[mode] ? mode : null;
    const modeSeries = metricMode ? metricSeries(metricMode) : null;
    // 累计金币与散金都画两条线，经济差画柱，等级差与补刀差画单条差值折线。
    const doubleLine = mode === 'gold' || mode === 'unspent';
    const lineFields = mode === 'gold'
      ? [['player_gold', 'player'], ['opponent_gold', 'opponent']]
      : mode === 'unspent' ? [['current_gold', 'player'], ['opponent_current_gold', 'opponent']] : [];
    const deltas = deltaSeries();
    const barValues = mode === 'delta' ? deltas : [];
    const usableValues = (modeSeries || barValues).filter(Number.isFinite);
    const lineMax = doubleLine
      ? Math.max(2000, Math.ceil(Math.max(...frames.flatMap(frame => lineFields.map(([field]) => frame[field] ?? 0))) / 2000) * 2000)
      : 0;
    const deltaStep = mode === 'level' ? 1 : mode === 'cs' ? 50 : 500;
    const maxDelta = Math.max(deltaStep, Math.ceil(Math.max(0, ...usableValues.map(Math.abs)) / deltaStep) * deltaStep);
    const yMin = doubleLine ? 0 : -maxDelta;
    const yMax = doubleLine ? lineMax : maxDelta;
    const y = value => margin.top + (yMax - value) * plotHeight / (yMax - yMin);
    const selectedIndex = Math.max(0, frames.findIndex(frame => frame.minute === state.minute));

    const defs = svgEl('defs');
    const gradient = svgEl('linearGradient', { id: 'playerArea', x1: '0', y1: '0', x2: '0', y2: '1' });
    gradient.append(
      svgEl('stop', { offset: '0%', 'stop-color': 'var(--teal)', 'stop-opacity': '0.20' }),
      svgEl('stop', { offset: '100%', 'stop-color': 'var(--teal)', 'stop-opacity': '0' })
    );
    defs.append(gradient);
    chart.append(defs);

    for (let tick = 0; tick <= 4; tick += 1) {
      const value = yMin + (yMax - yMin) * tick / 4;
      const lineY = y(value);
      chart.append(svgEl('line', {
        x1: margin.left, x2: width - margin.right, y1: lineY, y2: lineY,
        class: !doubleLine && value === 0 ? 'chart-zero' : 'chart-grid'
      }));
      const label = doubleLine
        ? (value === 0 ? '0' : `${Math.round(value / 1000)}k`)
        : signed(Math.round(value));
      chart.append(svgEl('text', { x: margin.left - 8, y: lineY + 4, 'text-anchor': 'end', class: 'chart-axis-label' }, label));
    }

    const tickRatios = compact ? [0, 0.5, 1] : [0, 0.2, 0.4, 0.6, 0.8, 1];
    [...new Set(tickRatios.map(ratio => Math.round(ratio * (frames.length - 1))))].forEach(index => {
      chart.append(svgEl('text', {
        x: x(index), y: height - 8, 'text-anchor': 'middle', class: 'chart-axis-label'
      }, `${frames[index].minute}m`));
    });

    // 事件标记：按最近帧定位，标签分两行避免重叠。
    const labelRows = [[], []];
    (demoMatch.key_events || []).forEach(event => {
      const index = nearestFrameIndex(frames, event.timestamp_ms);
      if (index < 0) return;
      const eventX = x(index);
      const label = EVENT_LABELS[event.kind] || '事件';
      const halfWidth = label.length * 7 + 6;
      const fits = row => row.every(item => Math.abs(item.x - eventX) > halfWidth + item.width);
      const row = fits(labelRows[0]) ? 0 : fits(labelRows[1]) ? 1 : -1;
      if (row >= 0) labelRows[row].push({ x: eventX, width: halfWidth });
      const group = svgEl('g', { class: `chart-event ${EVENT_CLASSES[event.kind] || 'kind-other'}` });
      group.append(svgEl('line', { x1: eventX, x2: eventX, y1: margin.top - 2, y2: height - margin.bottom, class: 'chart-event-line' }));
      group.append(svgEl('circle', { cx: eventX, cy: margin.top - 2, r: 3.5, class: 'chart-event-dot' }));
      if (row >= 0) {
        group.append(svgEl('text', {
          x: eventX, y: margin.top - 12 - row * 14, 'text-anchor': 'middle', class: 'chart-event-label'
        }, label));
      }
      group.append(svgEl('title', {}, `${clock(event.timestamp_ms)} · ${label}`));
      chart.append(group);
    });

    if (doubleLine) {
      for (const [field, side] of lineFields) {
        for (const indices of goldSegments(frames, field)) {
          const first = indices[0];
          if (indices.length === 1) {
            chart.append(svgEl('circle', { cx: x(first), cy: y(frames[first][field]), r: 3, class: `chart-point-${side}` }));
            continue;
          }
          const path = indices.map((i, n) => `${n ? 'L' : 'M'}${x(i)},${y(frames[i][field])}`).join(' ');
          if (side === 'player') {
            chart.append(svgEl('path', {
              d: `${path} L${x(indices.at(-1))},${y(0)} L${x(first)},${y(0)} Z`,
              fill: 'url(#playerArea)', stroke: 'none'
            }));
          }
          chart.append(svgEl('path', { d: path, class: `chart-line-${side}` }));
        }
      }
    } else if (mode === 'delta') {
      const barWidth = Math.max(4, plotWidth / frames.length * 0.56);
      deltas.forEach((delta, index) => {
        if (!Number.isFinite(delta)) return;
        const zeroY = y(0);
        const valueY = y(delta);
        chart.append(svgEl('rect', {
          x: x(index) - barWidth / 2,
          y: Math.min(zeroY, valueY),
          width: barWidth,
          height: Math.max(1.5, Math.abs(zeroY - valueY)),
          rx: 2,
          class: delta >= 0 ? 'chart-delta-bar-positive' : 'chart-delta-bar-negative'
        }));
      });
    } else if (modeSeries) {
      // 等级差与补刀差：单条差值折线，遇到缺失快照就断开。
      let segment = [];
      const flush = () => {
        if (segment.length === 1) {
          chart.append(svgEl('circle', { cx: x(segment[0]), cy: y(modeSeries[segment[0]]), r: 2.6, class: 'chart-point-player' }));
        } else if (segment.length > 1) {
          const path = segment.map((i, n) => `${n ? 'L' : 'M'}${x(i)},${y(modeSeries[i])}`).join(' ');
          chart.append(svgEl('path', { d: path, class: 'chart-line-player' }));
        }
        segment = [];
      };
      frames.forEach((frame, index) => {
        const value = modeSeries[index];
        const continued = segment.length > 0 && areContinuousFrames(frames[segment.at(-1)], frame);
        if (segment.length && !continued) flush();
        if (Number.isFinite(value)) segment.push(index);
      });
      flush();
    }

    chart.append(svgEl('line', {
      x1: x(selectedIndex), x2: x(selectedIndex), y1: margin.top - 2, y2: height - margin.bottom,
      class: 'chart-selected-line'
    }));

    const frame = currentFrame();
    const selectedDelta = deltaForFrame(frame);
    const selectedMetric = metricMode ? metricValue(frame) : null;
    const selectedY = doubleLine
      ? y(frame[lineFields[0][0]] ?? 0)
      : y(Number.isFinite(selectedMetric) ? selectedMetric
        : Number.isFinite(selectedDelta) ? selectedDelta : 0);
    chart.append(svgEl('circle', { cx: x(selectedIndex), cy: selectedY, r: 5, class: 'chart-point-player chart-point-selected' }));
    if (doubleLine && Number.isFinite(frame[lineFields[1][0]])) {
      chart.append(svgEl('circle', { cx: x(selectedIndex), cy: y(frame[lineFields[1][0]]), r: 4, class: 'chart-point-opponent chart-point-selected' }));
    }

    chart.setAttribute('aria-valuemin', String(frames[0].minute));
    chart.setAttribute('aria-valuemax', String(frames.at(-1).minute));
    chart.setAttribute('aria-valuenow', String(state.minute));
    const spoken = metricMode
      ? `${METRIC_MODES[metricMode].label} ${Number.isFinite(selectedMetric) ? signed(selectedMetric) : '缺少数据'}`
      : Number.isFinite(selectedDelta) ? `差值 ${signed(selectedDelta)}` : '缺少经济差';
    chart.setAttribute('aria-valuetext', `${clock(frame.timestamp_ms ?? state.minute * 60000)}，${spoken}`);
    chart.setAttribute('aria-label', mode === 'level' ? '逐分钟等级差曲线'
      : mode === 'cs' ? '逐分钟补刀差曲线'
        : mode === 'unspent' ? '逐分钟可用金币曲线'
          : chartScope() === 'team' ? '逐分钟全队经济差曲线'
            : hasOpponent() ? `${championById(demoMatch.player_champion_id).name}与${championById(demoMatch.opponent_champion_id).name}的逐分钟经济曲线`
              : `${championById(demoMatch.player_champion_id).name}的个人金币与全队经济差`);
  }

  function chartMinuteFromPointer(event) {
    const frames = demoMatch.frames;
    if (!frames.length) return state.minute;
    const rect = chart.getBoundingClientRect();
    const { width: viewWidth, margin } = chartGeometry;
    const width = viewWidth || chart.viewBox.baseVal.width || rect.width || 1;
    const svgX = (event.clientX - rect.left) / (rect.width || 1) * width;
    const plotWidth = Math.max(1, width - margin.left - margin.right);
    const ratio = (svgX - margin.left) / plotWidth;
    const index = Math.max(0, Math.min(frames.length - 1, Math.round(ratio * (frames.length - 1))));
    return frames[index].minute;
  }

  chart.addEventListener('pointerdown', event => {
    if (event.button !== 0 && event.pointerType === 'mouse') return;
    chart.setPointerCapture?.(event.pointerId);
    selectMinute(chartMinuteFromPointer(event));
  });
  chart.addEventListener('pointermove', event => {
    if (event.buttons !== 1) return;
    const minute = chartMinuteFromPointer(event);
    if (minute !== state.minute) selectMinute(minute);
  });
  chart.addEventListener('keydown', event => {
    const frames = demoMatch.frames;
    if (!frames.length) return;
    const index = frames.findIndex(frame => frame.minute === state.minute);
    const steps = { ArrowLeft: -1, ArrowRight: 1, PageDown: -5, PageUp: 5 };
    let next = null;
    if (event.key in steps) next = frames[Math.max(0, Math.min(frames.length - 1, index + steps[event.key]))];
    else if (event.key === 'Home') next = frames[0];
    else if (event.key === 'End') next = frames.at(-1);
    if (!next) return;
    event.preventDefault();
    selectMinute(next.minute);
  });

  /* ------------------------------------------------------------------ *
   * 分钟检视
   * ------------------------------------------------------------------ */

  function selectMinute(minute) {
    if (!demoMatch.frames.length || !Number.isFinite(Number(minute))) return;
    state.minute = nearestMinute(Number(minute));
    const frame = currentFrame();
    const opponentPresent = hasOpponent();
    const delta = deltaForFrame(frame);
    const clockText = clock(frame.timestamp_ms ?? state.minute * 60000);
    const hasCsComparison = state.isDemo && opponentPresent;
    const opponentLaneCs = hasCsComparison ? opponentCs[state.minute - 1] : null;
    const csDelta = hasCsComparison ? frame.lane_cs - opponentLaneCs : null;

    setText('inspectorMinute', String(state.minute));
    setText('inspectorClock', clockText);
    setText('contextMinute', clockText);

    setText('deltaMinuteLabel', `${state.minute} 分钟${opponentPresent ? '对位差' : '全队经济差'}`);
    const deltaNode = $('selectedDelta');
    deltaNode.textContent = signed(delta);
    deltaNode.className = !Number.isFinite(delta) ? 'neutral' : delta >= 0 ? 'positive' : 'negative';
    setText('selectedDeltaCompare', !Number.isFinite(delta)
      ? '当前分钟缺少经济数据'
      : delta === 0 ? '双方经济持平'
        : opponentPresent ? `${delta > 0 ? '我领先' : '对手领先'} ${number(Math.abs(delta))} 金币`
          : `${delta > 0 ? '我方全队领先' : '敌方全队领先'} ${number(Math.abs(delta))} 金币`);
    const deltaTrend = $('deltaTrend');
    deltaTrend.textContent = !Number.isFinite(delta) ? '缺数据' : delta === 0 ? '持平' : delta > 0 ? '领先' : '落后';
    deltaTrend.className = `trend ${!Number.isFinite(delta) ? 'neutral' : delta >= 0 ? 'positive' : 'negative'}`;

    if (opponentPresent) {
      setText('opponentRole', state.isDemo ? '中路' : '同位置');
      setText('opponentDeltaLabel', `${state.minute} 分钟对位差`);
      const opponentDelta = $('opponentDeltaValue');
      opponentDelta.textContent = signed(delta);
      opponentDelta.className = !Number.isFinite(delta) ? 'neutral' : delta >= 0 ? 'positive' : 'negative';
    }

    setText('selectedGold', number(frame.player_gold));
    setText('selectedOpponentGold', opponentPresent
      ? `对手 ${number(frame.opponent_gold)} 金币`
      : `等级 ${frame.level ?? '—'} · 经验 ${number(frame.xp)}`);

    setText('csMetricLabel', hasCsComparison ? '对位补刀差' : '当前补刀');
    const csNode = $('selectedCsDelta');
    csNode.textContent = hasCsComparison ? signed(csDelta) : number(frame.lane_cs);
    csNode.className = hasCsComparison ? (csDelta >= 0 ? 'positive' : 'negative') : 'neutral';
    setText('selectedCsCompare', hasCsComparison
      ? `我 ${frame.lane_cs} · 对手 ${opponentLaneCs}`
      : `线上 ${frame.lane_cs ?? '—'} · 野区 ${frame.jungle_cs ?? '—'}`);

    const deltas = deltaSeries();
    let swingIndex = -1;
    let swingValue = 0;
    for (const { index, change } of goldIntervals(demoMatch.frames, deltas)) {
      if (swingIndex < 0 || Math.abs(change) > Math.abs(swingValue)) {
        swingIndex = index;
        swingValue = change;
      }
    }
    const swingNode = $('maxSwingValue');
    swingNode.textContent = swingIndex < 0 ? '—' : signed(swingValue);
    swingNode.className = swingIndex < 0 ? 'neutral' : swingValue >= 0 ? 'positive' : 'negative';
    setText('maxSwingTime', swingIndex < 0
      ? '缺少连续快照'
      : `${demoMatch.frames[swingIndex - 1].minute}–${demoMatch.frames[swingIndex].minute} 分钟`);

    setText('frameLevel', Number.isFinite(frame.level) ? `${frame.level} 级` : '—');
    setText('frameDetail', `经验 ${number(frame.xp)} · 现有 ${number(frame.current_gold)}`);

    document.querySelectorAll('.minute-shortcuts [data-minute]').forEach(button => {
      button.classList.toggle('is-active', Number(button.dataset.minute) === state.minute);
      button.setAttribute('aria-pressed', String(Number(button.dataset.minute) === state.minute));
    });
    document.querySelectorAll('.moment-card').forEach(button => {
      button.classList.toggle('is-selected', Number(button.dataset.minute) === state.minute);
    });

    // 图表读数条：按当前模式显示对应的两侧数值与差值。
    const mode = state.chartMode;
    const metricMode = METRIC_MODES[mode] ? mode : null;
    const tooltip = chartTooltip(frame, mode);
    document.querySelector('#chartTooltip .tooltip-minute').textContent = clockText;
    setText('tooltipPlayer', tooltip.player);
    setText('tooltipOpponent', tooltip.opponent);
    setText('tooltipDeltaLabel', tooltip.label);
    const tooltipDelta = $('tooltipDelta');
    tooltipDelta.textContent = tooltip.delta;
    tooltipDelta.className = tooltip.className;

    $('minutePrev').disabled = state.minute <= demoMatch.frames[0].minute;
    $('minuteNext').disabled = state.minute >= demoMatch.frames.at(-1).minute;

    updateSourceLabels();
    drawChart();
  }

  // 读数条内容：按模式给出两侧数值、差值和配色。
  function chartTooltip(frame, mode) {
    const tone = value => (!Number.isFinite(value) ? 'neutral' : value >= 0 ? 'positive' : 'negative');
    const pair = (playerValue, opponentValue, deltaValue, label) => ({
      player: Number.isFinite(playerValue) ? number(playerValue) : '—',
      opponent: Number.isFinite(opponentValue) ? number(opponentValue) : '—',
      delta: signed(deltaValue),
      label,
      className: tone(deltaValue)
    });
    if (mode === 'level') {
      return pair(frame.level, frame.opponent_level,
        Number.isFinite(frame.level) && Number.isFinite(frame.opponent_level) ? frame.level - frame.opponent_level : null, '等级差');
    }
    if (mode === 'cs') {
      const own = (frame.lane_cs ?? 0) + (frame.jungle_cs ?? 0);
      const other = Number.isFinite(frame.opponent_lane_cs) || Number.isFinite(frame.opponent_jungle_cs)
        ? (frame.opponent_lane_cs ?? 0) + (frame.opponent_jungle_cs ?? 0) : null;
      return pair(own, other, other === null ? null : own - other, '补刀差');
    }
    if (mode === 'unspent') {
      const diff = Number.isFinite(frame.current_gold) && Number.isFinite(frame.opponent_current_gold)
        ? frame.current_gold - frame.opponent_current_gold : null;
      return pair(frame.current_gold, frame.opponent_current_gold, diff, '散金差');
    }
    if (mode === 'delta') {
      const value = deltaForFrame(frame);
      const scopeLabel = chartScope() === 'team' ? '全队经济差' : '对位差';
      return pair(frame.player_gold, frame.opponent_gold, value, scopeLabel);
    }
    return pair(frame.player_gold, frame.opponent_gold, deltaForFrame(frame),
      chartScope() === 'team' ? '全队经济差' : hasOpponent() ? '对位差' : '全队经济差');
  }

  function stepMinute(direction) {
    const frames = demoMatch.frames;
    const index = frames.findIndex(frame => frame.minute === state.minute);
    const next = frames[Math.max(0, Math.min(frames.length - 1, index + direction))];
    if (next) selectMinute(next.minute);
  }

  /* ------------------------------------------------------------------ *
   * 渲染：概览 / 英雄 / 位置 / 关键时刻
   * ------------------------------------------------------------------ */

  function updateSourceLabels() {
    setText('dataSourceText', state.readOnly ? '只读分享' : state.isDemo ? '演示数据' : '国服客户端');
    setClass('dataSourceBadge', 'is-live', !state.isDemo);
    setText('sourceNote', state.readOnly
      ? '这是只读分享对局，不会读取你的客户端。'
      : state.isDemo
        ? '当前展示合成演示数据，不会读取你的客户端。'
        : '战绩来自本机 League Client 当前登录账号。');
    setText('pageFooter', state.isDemo
      ? '英雄原画 © Riot Games · 非官方粉丝项目 · 当前展示合成演示数据'
      : '英雄原画 © Riot Games · 非官方粉丝项目 · 当前展示本机客户端真实战绩');
  }

  function renderMatchOverview() {
    const summary = state.isDemo ? demoSummary : state.selectedSummary;
    const frames = demoMatch.frames;
    const lastFrame = frames.at(-1);
    const finalTimestamp = Math.max(lastFrame?.timestamp_ms || 0, demoMatch.gold_points?.at(-1)?.timestamp_ms || 0);
    const performance = demoMatch.player_performance;
    const totalCs = [performance?.minions_killed, performance?.jungle_minions_killed];
    const snapshotCs = [lastFrame?.lane_cs, lastFrame?.jungle_cs];
    const hasFinalCs = totalCs.every(Number.isFinite);
    const cs = hasFinalCs ? totalCs : snapshotCs;
    const kda = matchKda(summary);
    const result = $('matchResult');
    setText('matchResultText', matchResultText(summary));
    result.classList.toggle('is-defeat', summary?.win === false);
    result.classList.toggle('is-unknown', typeof summary?.win !== 'boolean');
    const server = ({ HN1: '艾欧尼亚' })[demoMatch.server] || demoMatch.server;
    setText('matchQueue', queueName(summary?.queue_id));
    setText('matchServer', server);
    setText('playerContext', state.isDemo ? '中路 · Midnight' : '当前账号 · 客户端对局');
    setText('matchId', demoMatch.match_id);
    setText('matchPatch', `版本 ${String(demoMatch.patch).split('.').slice(0, 2).join('.')}`);
    setText('matchTime', state.isDemo ? '合成对局' : formatMatchDate(summary?.started_at));
    setText('matchKda', kda.text);
    setText('matchKdaNote', kda.note);
    setText('matchDurationLabel', '时间线时长');
    setText('matchDuration', finalTimestamp ? clock(finalTimestamp) : '—');
    setText('matchDurationNote', state.isDemo ? '演示时间线' : '最新可用时间戳');
    setText('matchCsLabel', hasFinalCs ? '赛后补刀' : '末帧补刀');
    setText('matchCs', cs.every(Number.isFinite) ? number(cs[0] + cs[1]) : '—');
    setText('matchCsNote', `线上 ${cs[0] ?? '—'} · 野区 ${cs[1] ?? '—'}`);
    setText('chartSource', `来源：${demoMatch.match_id}@gold-timeline`);
    setText('coachMatchId', demoMatch.match_id);
    updateSourceLabels();
  }

  function renderChampions() {
    const player = championById(demoMatch.player_champion_id);
    const opponentPresent = hasOpponent();
    const opponent = opponentPresent ? championById(demoMatch.opponent_champion_id) : { name: '未确认对位', title: '' };
    setText('playerChampionName', player.name);
    setText('playerChampionTitle', player.title);
    setText('opponentChampionName', opponent.name);
    setText('chartTitle', opponentPresent ? '对位经济走势' : '个人经济走势');
    setText('matchupSubtitle', opponentPresent
      ? `${player.name} vs ${opponent.name} · 每分钟累计金币快照`
      : `${player.name} · 个人金币与全队经济差`);
    setText('legendPlayerName', player.name);
    setText('legendOpponentName', opponent.name);
    setText('tooltipPlayerName', player.name);
    setText('tooltipOpponentName', opponent.name);
    $('legendOpponent').hidden = !opponentPresent;
    $('tooltipOpponentRow').hidden = !opponentPresent;
    $('opponentRow').hidden = !opponentPresent;
    setChampionSplash(demoMatch.player_champion_id);
    if (opponentPresent) setChampionImage($('opponentChampionImage'), demoMatch.opponent_champion_id);

    document.querySelectorAll('.history-row[data-champion-id]').forEach(row => {
      const id = Number(row.dataset.championId);
      const champion = championById(id);
      const nameNode = row.querySelector('.history-champion-name');
      if (nameNode) nameNode.textContent = champion.name;
      const image = row.querySelector('.history-champion-image');
      if (image) setChampionImage(image, id);
    });
  }

  function renderRolePerformance() {
    const panel = $('rolePanel');
    const position = demoMatch.player_position;
    const performance = demoMatch.player_performance;
    const opponent = demoMatch.opponent_performance;
    if (!position || !performance) {
      panel.hidden = true;
      return;
    }

    const finalTimestamp = Math.max(0, ...demoMatch.frames.map(frame => frame.timestamp_ms ?? 0),
      ...(demoMatch.gold_points || []).map(point => point.timestamp_ms));
    const durationMinutes = finalTimestamp / 60000;
    const cs = Number.isFinite(performance.minions_killed) || Number.isFinite(performance.jungle_minions_killed)
      ? (performance.minions_killed || 0) + (performance.jungle_minions_killed || 0)
      : null;
    const opponentCsTotal = opponent && (Number.isFinite(opponent.minions_killed) || Number.isFinite(opponent.jungle_minions_killed))
      ? (opponent.minions_killed || 0) + (opponent.jungle_minions_killed || 0)
      : null;
    const metric = (label, value, opponentValue, suffix = '', higherBetter = true) => ({ label, value, opponentValue, suffix, higherBetter });
    const economy = metric('本局经济', performance.gold_earned, opponent?.gold_earned);
    const damage = metric('英雄伤害', performance.damage_to_champions, opponent?.damage_to_champions);
    const damagePerMinute = metric('分均伤害',
      durationMinutes > 0 && Number.isFinite(performance.damage_to_champions) ? Math.round(performance.damage_to_champions / durationMinutes) : null,
      durationMinutes > 0 && Number.isFinite(opponent?.damage_to_champions) ? Math.round(opponent.damage_to_champions / durationMinutes) : null);
    const farm = metric('补刀', cs, opponentCsTotal);
    const damageTaken = metric('承受伤害', performance.damage_taken, opponent?.damage_taken, '', false);
    const vision = metric('视野得分', performance.vision_score, opponent?.vision_score);
    const roles = {
      UTILITY: { label: '辅助', title: '辅助 · 视野与控制', question: '这局辅助视野和控制该怎么提升？', metrics: [
        vision,
        metric('控制时长', performance.time_ccing_others, opponent?.time_ccing_others, ' 秒'),
        metric('插眼', performance.wards_placed, opponent?.wards_placed),
        metric('排眼', performance.wards_killed, opponent?.wards_killed)
      ] },
      BOTTOM: { label: '射手', title: '射手 · 经济与输出', question: '这局射手经济和伤害该怎么提升？', metrics: [economy, damage, damagePerMinute, farm] },
      MIDDLE: { label: '中单', title: '中单 · 经济与输出', question: '这局中单经济和伤害该怎么提升？', metrics: [economy, damage, damagePerMinute, farm] },
      TOP: { label: '上单', title: '上单 · 输出与承伤', question: '这局上单输出和承伤该怎么复盘？', metrics: [damage, damageTaken, economy, farm] },
      JUNGLE: { label: '打野', title: '打野 · 输出与地图贡献', question: '这局打野输出和地图贡献该怎么复盘？', metrics: [damage, damageTaken, vision, farm] }
    };
    const role = roles[position];
    if (!role) {
      panel.hidden = true;
      return;
    }

    setText('roleTitle', role.title);
    setText('roleBadge', role.label);
    const firstSuggestion = document.querySelector('#suggestions button');
    if (firstSuggestion) firstSuggestion.textContent = role.question;
    const opponentName = championById(demoMatch.opponent_champion_id).name;
    setText('roleSubtitle', opponent
      ? `与${opponentName}对比 · 赛后统计`
      : '客户端赛后统计 · 对位数据未提供');
    setText('playerContext', state.isDemo ? `${role.label} · Midnight` : `${role.label} · 当前账号`);

    const container = $('roleMetrics');
    container.replaceChildren();
    role.metrics.forEach(item => {
      const card = el('article', { class: 'role-stat' });
      card.append(el('span', { class: 'role-stat-label', text: item.label }));
      card.append(el('strong', { text: Number.isFinite(item.value) ? `${number(item.value)}${item.suffix}` : '—' }));
      const compare = el('small', { text: Number.isFinite(item.opponentValue)
        ? `对位 ${number(item.opponentValue)}${item.suffix}`
        : '对位数据未提供' });
      if (Number.isFinite(item.value) && Number.isFinite(item.opponentValue)) {
        const difference = item.value - item.opponentValue;
        compare.append(el('em', {
          class: item.higherBetter ? (difference >= 0 ? 'positive' : 'negative') : (difference <= 0 ? 'positive' : 'negative'),
          text: `${signed(difference)}${item.suffix}`
        }));
      }
      card.append(compare);
      container.append(card);
    });
    panel.hidden = false;
  }

  function renderKeyMoments(deltas = deltaSeries()) {
    const intervals = goldMoments(demoMatch.frames, deltas);
    const byChange = intervals.sort((a, b) => Math.abs(b.change) - Math.abs(a.change));
    const selected = [...new Set([...byChange.filter(item => item.reversal).slice(0, 2), ...byChange])]
      .slice(0, 3).sort((a, b) => a.index - b.index);
    const list = $('momentsList');
    setText('momentsCount', selected.length ? `${selected.length} 个可回看时段` : '');
    list.replaceChildren();
    if (!selected.length) {
      list.append(el('p', { class: 'moments-empty', text: '当前快照没有可展示的经济差变化。' }));
      return;
    }
    const comparison = hasOpponent() ? '对位' : '全队';
    for (const { index, startIndex, before, after, change, reversal } of selected) {
      const frame = demoMatch.frames[index];
      const start = frameTimestamp(demoMatch.frames[startIndex]);
      const end = frameTimestamp(frame);
      const button = el('button', { type: 'button', class: 'moment-card', dataset: { minute: String(frame.minute) } });
      button.append(el('span', { class: 'moment-time', text: clock(end) }));
      const marker = el('span', { class: `moment-marker ${change > 0 ? 'is-positive' : 'is-negative'}` });
      marker.append(icon('i-pulse'));
      button.append(marker);
      const copy = el('span', { class: 'moment-copy' });
      copy.append(el('strong', { text: reversal
        ? `${comparison} · ${after > 0 ? '我方反超' : '对方反超'}`
        : `${comparison}经济差${change > 0 ? '向我方变化' : '向对方变化'}` }));
      copy.append(el('span', { text: `${clock(start)}–${clock(end)} · ${signed(before)} → ${signed(after)} 金币` }));
      button.append(copy);
      button.append(el('span', { class: `moment-delta ${change > 0 ? 'positive' : 'negative'}`, text: signed(change) }));
      button.append(icon('i-arrow-right', 'icon moment-arrow'));
      list.append(button);
    }
    document.querySelectorAll('.moment-card').forEach(button => {
      button.classList.toggle('is-selected', Number(button.dataset.minute) === state.minute);
    });
  }

  function modeAvailable(mode) {
    const frames = demoMatch.frames;
    if (mode === 'delta') return true;
    if (mode === 'level') return frames.some(frame => Number.isFinite(frame.level) && Number.isFinite(frame.opponent_level));
    if (mode === 'cs') return frames.some(frame => Number.isFinite(frame.opponent_lane_cs) || Number.isFinite(frame.opponent_jungle_cs));
    if (mode === 'unspent') return frames.some(frame => Number.isFinite(frame.current_gold));
    return true;
  }

  // 同步图表控制条：不可用的模式隐藏，缺少全队数据时禁用「全队」。
  function syncChartControls() {
    document.querySelectorAll('[data-chart-mode]').forEach(button => {
      const available = modeAvailable(button.dataset.chartMode);
      if (!available && state.chartMode === button.dataset.chartMode) state.chartMode = 'delta';
      button.hidden = !available;
      const active = button.dataset.chartMode === state.chartMode;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
    document.querySelectorAll('[data-chart-scope]').forEach(button => {
      const available = button.dataset.chartScope !== 'team' || hasTeamSeries();
      button.disabled = !available;
      button.title = available ? '' : '本局缺少完整的两队金币快照';
      const active = available && button.dataset.chartScope === chartScope();
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
    const legend = document.querySelector('.chart-legend');
    legend.classList.toggle('is-delta', state.chartMode === 'delta');
    legend.classList.toggle('is-single', Boolean(METRIC_MODES[state.chartMode]));

    // 标题与副标题跟随当前模式，避免用「对位经济走势」描述等级差或全队曲线。
    const metric = METRIC_MODES[state.chartMode];
    const scope = chartScope();
    setText('chartTitle', metric ? `${metric.label}走势` : scope === 'team' ? '全队经济走势' : '对位经济走势');
    setText('matchupSubtitle', metric
      ? `${metric.label}：个人与对位逐分钟对比`
      : scope === 'team'
        ? '两队全队经济差 · 每分钟快照'
        : hasOpponent()
          ? `${championById(demoMatch.player_champion_id).name} vs ${championById(demoMatch.opponent_champion_id).name} · 每分钟累计金币快照`
          : '个人金币与全队经济差');
    setText('chartSource', `${demoMatch.match_id}@${scope}-gold-timeline`);
  }

  function renderCurrentMatch() {
    state.chartScope = hasOpponent() ? 'personal' : 'team';
    state.chartMode = hasOpponent() ? 'gold' : 'delta';
    syncChartControls();
    renderMatchOverview();
    renderChampions();
    renderRolePerformance();
    updateCoachReplaySource();
    renderKeyMoments();
    selectMinute(nearestMinute(15));
    document.dispatchEvent(new Event('reflow-match-change'));
  }

  /* ------------------------------------------------------------------ *
   * 近期对局
   * ------------------------------------------------------------------ */

  function historyRow(summary, { selected = false, interactive = false } = {}) {
    const champion = championById(summary.champion_id);
    const row = el(interactive ? 'button' : 'div', {
      class: `history-row${selected ? ' is-current' : ''}`,
      dataset: { championId: String(summary.champion_id ?? ''), gameId: String(summary.game_id ?? '') }
    });
    if (interactive) row.type = 'button';
    const image = el('img', { class: 'history-champion-image', width: '40', height: '40', alt: '' });
    setChampionImage(image, summary.champion_id);
    row.append(image);

    const head = el('div', { class: 'history-head' });
    head.append(el('strong', { class: 'history-champion-name', text: champion.name }));
    const result = el('span', { class: `history-result${summary.win === true ? ' is-win' : summary.win === false ? ' is-loss' : ''}`, text: matchResultText(summary) });
    head.append(result);
    row.append(head);

    row.append(el('span', { class: 'history-queue', text: `${queueName(summary.queue_id)}${summary.position ? ` · ${positionLabels[summary.position] || ''}` : ' · 客户端战绩'}` }));

    const kda = matchKda(summary);
    const stats = el('div', { class: 'history-stats' });
    stats.append(el('strong', { text: kda.text }));
    stats.append(el('span', { text: Number.isFinite(summary.cs) ? `${summary.cs} 补刀` : kda.note }));
    row.append(stats);

    const foot = el('div', { class: 'history-foot' });
    foot.append(el('time', { text: summary.time_label || formatMatchDate(summary.started_at) }));
    if (selected) foot.append(el('span', { class: 'current-tag', text: '当前' }));
    row.append(foot);
    return row;
  }

  function renderDemoHistory(statusText = '连接 Agent 后读取真实战绩') {
    const list = $('historyList');
    list.replaceChildren(...demoHistorySummaries.map(summary => historyRow(summary, { selected: summary.current })));
    setText('historyCount', statusText);
  }

  function renderHistorySkeleton() {
    const list = $('historyList');
    list.replaceChildren(...Array.from({ length: 3 }, () => el('div', { class: 'history-row is-skeleton', 'aria-hidden': 'true' })));
  }

  function renderClientHistory() {
    const list = $('historyList');
    list.replaceChildren();
    if (!state.clientMatches.length) {
      list.append(el('p', { class: 'history-empty', text: '客户端没有返回近期已结束的对局。' }));
      return;
    }
    state.clientMatches.forEach(summary => {
      const selected = !state.isDemo && String(demoMatch.match_id) === String(summary.game_id);
      const row = historyRow(summary, { selected, interactive: true });
      row.addEventListener('click', () => selectClientMatch(summary.game_id));
      list.append(row);
    });
  }

  /* ------------------------------------------------------------------ *
   * AI 教练
   * ------------------------------------------------------------------ */

  const chatMessages = $('chatMessages');
  const chatInput = $('chatInput');
  const sendButton = $('sendButton');

  function scrollChat() {
    chatMessages.scrollTo({ top: chatMessages.scrollHeight, behavior: reducedMotion() ? 'auto' : 'smooth' });
  }

  function messageShell(author, { error = false, streaming = false } = {}) {
    const message = el('div', { class: `message assistant-message${error ? ' is-error' : ''}${streaming ? ' is-streaming' : ''}` });
    const avatar = el('div', { class: 'message-avatar' });
    avatar.append(icon('i-spark'));
    const content = el('div', { class: 'message-content' });
    content.append(el('span', { class: 'message-author', text: author }));
    const bubble = el('div', { class: 'message-bubble' });
    content.append(bubble);
    message.append(avatar, content);
    chatMessages.append(message);
    return { message, bubble, content };
  }

  function appendUserMessage(text) {
    const message = el('div', { class: 'message user-message' });
    const content = el('div', { class: 'message-content' });
    content.append(el('div', { class: 'message-bubble', text }));
    message.append(content);
    chatMessages.append(message);
    scrollChat();
  }

  function renderDemoChat() {
    chatMessages.replaceChildren();
    const { bubble } = messageShell('REFLOW AI');
    bubble.append(el('p', {}, '这局在 ', el('strong', { text: '15 分钟落后 410 金币' }), '，但你在 17 分钟完成了对位反超。'));
    bubble.append(el('p', {}, '真正的分水岭是 ', el('strong', { text: '18–19 分钟' }), '：你的对位经济差单分钟扩大了 360 金币，之后一直保持领先。'));
    const insight = el('div', { class: 'message-insight' });
    insight.append(icon('i-spark'), el('span', { text: '下一局优先复盘 13–15 分钟的回城与兵线选择。' }));
    bubble.append(insight);
    const evidence = el('div', { class: 'evidence-row' });
    evidence.append(el('span', { text: 'DEMO-CN-001@15m' }), el('span', { text: '时间线已验证' }));
    bubble.append(evidence);
  }

  function evidencePanel(label) {
    const details = el('details', { class: 'rag-evidence' });
    const summary = el('summary');
    summary.append(icon('i-chevron-right', 'icon rag-chevron'), label);
    const body = el('div', { class: 'rag-evidence-body' });
    details.append(summary, body);
    return { details, body };
  }

  function citationPanel(citations) {
    const { details, body } = evidencePanel(`引用依据 · ${citations.length} 条`);
    const targets = new Map();
    citations.forEach((citation, index) => {
      const number = index + 1;
      const card = el('article', { class: 'rag-card', tabindex: '-1' });
      card.append(el('strong', { text: `[${number}] ${citation.title || citation.id}` }));
      const meta = el('div', { class: 'rag-card-meta' });
      const location = [citation.id];
      if (citation.patch && citation.patch !== 'general') location.push(`${citation.patch} 版本`);
      if (citation.match_id && citation.server) location.push(`${citation.server} · 对局 ${citation.match_id}`);
      if (Number.isFinite(citation.timestamp_ms)) location.push(`原始时间 ${citation.timestamp_ms} ms`);
      else if (Number.isFinite(citation.minute)) location.push(`第 ${citation.minute} 分钟`);
      const window = citation.window || citation.largest;
      if (Number.isFinite(window?.start_ms) && Number.isFinite(window?.end_ms)) location.push(`${window.start_ms}–${window.end_ms} ms`);
      meta.append(location.join(' · '));
      if (/^https?:\/\//i.test(citation.source || '')) {
        meta.append(' · ', el('a', { href: citation.source, target: '_blank', rel: 'noopener noreferrer', text: '查看原文' }));
      } else if (citation.source) {
        meta.append(' · ', citation.source);
      }
      card.append(meta, el('p', { text: citation.text }));
      body.append(card);
      const target = { card, number, title: citation.title || citation.id };
      targets.set(citation.id, target);
      if (citation.source) targets.set(`${citation.id} · ${citation.source}`, target);
    });
    return { details, targets };
  }

  function renderCitedLine(paragraph, line, panel) {
    let offset = 0;
    for (const match of line.matchAll(/\[([^[\]\n]+)\]/g)) {
      const target = panel.targets.get(match[1]);
      if (!target) continue;
      paragraph.append(line.slice(offset, match.index));
      const button = el('button', {
        type: 'button', class: 'inline-citation', text: `[${target.number}]`,
        'aria-label': `查看引用 ${target.number}：${target.title}`
      });
      button.addEventListener('click', () => {
        panel.details.open = true;
        target.card.focus({ preventScroll: true });
        target.card.scrollIntoView({ block: 'nearest' });
      });
      paragraph.append(button);
      offset = match.index + match[0].length;
    }
    paragraph.append(line.slice(offset));
  }

  function appendTracePanel(bubble, sessionId, traceId) {
    if (!sessionId || !traceId) return;
    const { details, body } = evidencePanel('查看本次回溯');
    body.setAttribute('aria-live', 'polite');
    let loaded = false;
    let loading = false;
    details.addEventListener('toggle', async () => {
      if (!details.open || loaded || loading) return;
      loading = true;
      body.textContent = '正在读取回溯记录…';
      try {
        const response = await fetch(`/sessions/${encodeURIComponent(sessionId)}/trace?trace_id=${encodeURIComponent(traceId)}`, {
          headers: { Authorization: `Bearer ${getToken()}` },
          cache: 'no-store',
        });
        if (!response.ok) throw new Error('trace_unavailable');
        const { entries } = await response.json();
        const item = entries.find(entry => entry.result?.answer != null);
        body.replaceChildren();
        const add = value => body.append(el('p', { text: value }));
        if (!item) {
          add('没有找到这次回答的回溯记录。');
        } else {
          const question = entries.find(entry => entry.request?.question)?.request?.question;
          if (question) add(`原始问题 · ${question}`);
          const labels = { ok: '成功', no_data: '缺少资料', failed: '失败' };
          for (const tool of item.result.tools || []) {
            add(`${tool.name} · ${labels[tool.status] || tool.status}`);
            if (tool.retrieval?.query) add(`检索问题 · ${tool.retrieval.query}`);
            if (tool.sources?.length) add(`工具返回 · ${tool.sources.join('、')}`);
          }
          const nodes = {
            plan: '制定计划', choose: '选择工具', execute: '执行工具', report: '生成回答',
            reconsider: '补充计划', approve_plan: '确认计划', approve_goal: '确认训练目标'
          };
          const sequence = (item.result.nodes || []).map(span => nodes[span.node] || span.node);
          if (sequence.length) add(sequence.join(' → '));
          if (Number.isFinite(item.result.elapsed_ms)) add(`耗时 · ${Math.round(item.result.elapsed_ms)} ms`);
          const usage = item.result.model_usage;
          if (usage?.calls) {
            add(`模型调用 · ${usage.calls} 次 · ${usage.failed_calls} 次失败`);
            if (usage.calls_with_usage) {
              add(`输入 ${usage.input_tokens} / 输出 ${usage.output_tokens} Token · ${usage.calls_with_usage}/${usage.calls} 次有用量`);
            } else {
              add('模型未返回 Token 用量');
            }
            if (usage.priced_calls) {
              add(`估算费用 · ${usage.estimated_cost.toPrecision(3)} · ${usage.priced_calls}/${usage.calls} 次有价格`);
            }
          }
        }
        add(`回溯编号 · ${traceId}`);
        loaded = true;
      } catch {
        body.textContent = '暂时无法读取回溯记录，重新展开可重试。';
      } finally {
        loading = false;
      }
    });
    bubble.append(details);
  }

  function appendAssistantMessage(answer, evidence = [], steps = 0, { citations = [], sessionId, traceId } = {}) {
    const { bubble } = messageShell('REFLOW AI');
    const panel = citationPanel(citations);
    String(answer || '本次分析没有生成回答。').split(/\n+/).filter(Boolean).forEach(line => {
      const paragraph = el('p');
      renderCitedLine(paragraph, line, panel);
      bubble.append(paragraph);
    });
    const sources = evidence.flatMap(item => [item.source, item.visual_source, ...Object.keys(item.sources || {})]).filter(Boolean);
    if (sources.length || steps) {
      const row = el('div', { class: 'evidence-row' });
      [...new Set(sources)].forEach(source => row.append(el('span', { text: source })));
      if (steps) row.append(el('span', { text: `${steps} 步分析已完成` }));
      bubble.append(row);
    }
    if (citations.length) bubble.append(panel.details);
    appendTracePanel(bubble, sessionId, traceId);
    scrollChat();
    if (typeof R.speakAnswer === 'function') R.speakAnswer(String(answer || ''));
  }

  function appendError(messageText) {
    const { bubble } = messageShell('CONNECTION NOTICE', { error: true });
    bubble.textContent = messageText;
    scrollChat();
  }

  function setSending(sending) {
    state.sending = sending;
    const label = sending ? '取消分析' : '发送问题';
    sendButton.setAttribute('aria-label', label);
    sendButton.title = label;
    sendButton.querySelector('use').setAttribute('href', sending ? '#i-stop' : '#i-send');
    chatInput.readOnly = sending;
    $('chatMode').textContent = sending
      ? '正在分析时间线…'
      : state.connected ? 'Agent 已连接' : getToken() ? '等待首次验证' : '连接 Agent 后开始';
    $('typingMessage')?.remove();
    if (sending) {
      const { message, content } = messageShell('READING TIMELINE');
      message.id = 'typingMessage';
      content.append(el('div', { class: 'typing-dots', 'aria-hidden': 'true' }, el('span'), el('span'), el('span')));
      scrollChat();
    }
  }

  function createStreamingMessage() {
    const { message, bubble } = messageShell('STREAMING RESPONSE', { streaming: true });
    return { element: message, bubble };
  }

  async function readEventStream(response, onEvent) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    const consume = block => {
      const data = block.split(/\r?\n/)
        .filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).trim())
        .join('\n');
      if (data) onEvent(JSON.parse(data));
    };

    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        const blocks = buffer.split(/\r?\n\r?\n/);
        buffer = blocks.pop() || '';
        blocks.forEach(consume);
        if (done) break;
      }
      if (buffer.trim()) consume(buffer);
    } finally {
      reader.releaseLock();
    }
  }

  async function sendMessage(question) {
    const cleanQuestion = String(question || '').trim();
    if (!cleanQuestion || state.sending) return;
    if (!getToken()) {
      openConnectionDialog(cleanQuestion);
      return;
    }

    const mentionedMinutes = [...cleanQuestion.matchAll(/(\d+)\s*分钟/g)].map(match => Number(match[1]));
    const timestampMinute = Number(cleanQuestion.match(/(?:^|[^\d])(\d{1,3}):[0-5]\d(?!\d)/)?.[1]);
    const requestMinute = mentionedMinutes.length === 1 && mentionedMinutes[0] >= 1 && mentionedMinutes[0] <= 120
      ? mentionedMinutes[0]
      : timestampMinute >= 1 && timestampMinute <= 120 ? timestampMinute : state.minute;
    if (demoMatch.frames.some(frame => frame.minute === requestMinute) && requestMinute !== state.minute) selectMinute(requestMinute);

    appendUserMessage(cleanQuestion);
    chatInput.value = '';
    chatInput.style.height = '';
    setSending(true);
    const controller = new AbortController();
    state.chatRequest = controller;
    const sessionId = state.sessionId;
    const isCurrent = () => state.chatRequest === controller && state.sessionId === sessionId;
    const timeout = setTimeout(() => controller.abort(), 300000);
    let streamingMessage = null;

    try {
      const response = await fetch(`/sessions/${sessionId}/review/stream`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${getToken()}`,
          Accept: 'text/event-stream'
        },
        body: JSON.stringify({
          question: cleanQuestion,
          minute: requestMinute,
          match: demoMatch,
          replay_refs: Object.values(state.replaySources.get(replayMatchKey(demoMatch)) || {})
        }),
        signal: controller.signal
      });
      if (!isCurrent()) return;
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        if (!isCurrent()) return;
        $('typingMessage')?.remove();
        if (response.status === 401) {
          state.connected = false;
          setText('connectionLabel', 'Agent 已配置');
          appendError('访问令牌无效或已过期。请点击右上角「Agent 已配置」重新填写。');
          $('chatMode').textContent = '令牌验证失败';
        } else {
          appendError(result.detail || `分析请求未完成（HTTP ${response.status}），请稍后重试。`);
        }
        return;
      }

      let finalResult = null;
      let busyMessage = null;
      await readEventStream(response, event => {
        if (!isCurrent()) return;
        if (event.type === 'start') {
          $('chatMode').textContent = '正在查找对局证据并校验回答…';
        } else if (event.type === 'token') {
          $('typingMessage')?.remove();
          if (!streamingMessage) streamingMessage = createStreamingMessage();
          streamingMessage.bubble.textContent += event.text;
          $('chatMode').textContent = '引用已校验，正在整理结果…';
          scrollChat();
        } else if (event.type === 'done') {
          finalResult = event.result;
        } else if (event.type === 'error') {
          if (event.status === 409) {
            busyMessage = event.message;
            return;
          }
          throw new Error(event.message || '流式分析未完成');
        }
      });
      streamingMessage?.element.remove();
      if (!isCurrent()) return;
      if (busyMessage) {
        appendError(busyMessage);
        return;
      }
      if (!finalResult) throw new Error('流式连接中断，请重试');
      state.connected = true;
      appendAssistantMessage(finalResult.answer, finalResult.evidence, finalResult.steps, {
        citations: finalResult.citations, sessionId, traceId: finalResult.trace_id,
      });
      if (finalResult.evidence.some(item => item.tool === 'replay_timeline')) {
        setText('coachEvidenceSource', finalResult.evidence.some(item => item.visual_source)
          ? '已使用回放画面与时间线' : '已使用这场的回放时间线');
        updateSourceLabels();
      }
      $('chatMode').textContent = 'Agent 已连接';
      setText('connectionLabel', 'Agent 已连接');
      setClass('connectionButton', 'is-connected', true);
    } catch (error) {
      streamingMessage?.element.remove();
      if (!isCurrent()) return;
      state.connected = false;
      setText('connectionLabel', 'Agent 已配置');
      setClass('connectionButton', 'is-connected', false);
      $('typingMessage')?.remove();
      appendError(error.name === 'AbortError'
        ? '分析超过 5 分钟仍未返回，请检查模型与服务状态后重试。'
        : error.message && !error.message.includes('fetch')
          ? error.message
          : '无法连接 FastAPI 服务。请确认服务已启动，并且页面通过同一服务地址打开。');
    } finally {
      clearTimeout(timeout);
      if (state.chatRequest === controller) {
        state.chatRequest = null;
        setSending(false);
      }
    }
  }

  function stopReview({ notify = false } = {}) {
    state.chatRequest?.abort();
    state.chatRequest = null;
    setSending(false);
    if (notify) showToast('已取消本次分析');
  }

  function updateCoachReplaySource() {
    const source = state.replaySources.get(replayMatchKey(demoMatch));
    setText('coachEvidenceSource', source?.clip
      ? '回放画面与时间线可用'
      : source?.file ? '已绑定这场的回放时间线'
        : state.isDemo ? '演示时间线' : '客户端时间线');
    updateSourceLabels();
  }

  function bindReplayToChat(match, kind, reference) {
    const key = replayMatchKey(match);
    state.replaySources.set(key, { ...state.replaySources.get(key), [kind]: reference });
    if (state.isDemo || replayMatchKey(demoMatch) !== key) {
      ++state.clientSelection;
      setText('clientSyncLabel', '刷新战绩');
      const summary = state.clientMatches.find(item => String(item.game_id) === String(match.match_id));
      applyClientMatch(match, summary);
    } else {
      updateCoachReplaySource();
    }
  }

  /* ------------------------------------------------------------------ *
   * 客户端战绩
   * ------------------------------------------------------------------ */

  function setSyncState(label, busy) {
    $('clientSyncButton').disabled = busy;
    $('clientSyncButton').classList.toggle('is-busy', busy);
    setText('clientSyncLabel', label);
  }

  function applyClientMatch(match, summary) {
    stopReview();
    replaceMatch(match);
    state.isDemo = false;
    state.selectedSummary = summary;
    state.sessionId = `web-${match.match_id}`;
    renderCurrentMatch();
    renderClientHistory();
    chatMessages.replaceChildren();
    appendAssistantMessage(
      `已载入客户端对局 ${match.match_id}，共 ${match.frames.length} 个分钟快照。${hasOpponent() ? '可以询问对位经济、关键转折和分钟数据。' : '本局未确认对位，将使用个人金币和全队经济差进行分析。'}`,
      [{ source: `${match.match_id}@gold-timeline` }]);
    state.connected = true;
    setText('connectionLabel', '客户端已连接');
    setClass('connectionButton', 'is-connected', true);
  }

  async function selectClientMatch(gameId) {
    const token = getToken();
    if (!token) {
      openConnectionDialog();
      return false;
    }
    const selection = ++state.clientSelection;
    try {
      setSyncState('载入对局…', true);
      const response = await fetch(`/client/matches/${gameId}`, { headers: { Authorization: `Bearer ${token}` } });
      const result = await response.json().catch(() => ({}));
      if (selection !== state.clientSelection || token !== getToken()) return false;
      if (!response.ok) throw new Error(result.detail || `对局读取失败（HTTP ${response.status}）`);
      const summary = state.clientMatches.find(item => String(item.game_id) === String(gameId));
      applyClientMatch(result, summary);
      showToast(`已载入对局 ${gameId}`);
      return true;
    } catch (error) {
      if (selection === state.clientSelection && token === getToken()) showToast(error.message);
      return false;
    } finally {
      if (selection === state.clientSelection) setSyncState('刷新战绩', false);
    }
  }

  async function loadClientMatches({ background = false } = {}) {
    if (state.historyRequest) return;
    const token = getToken();
    const historyStatus = $('historyCount');
    if (!token) {
      historyStatus.textContent = '连接 Agent 后读取真实战绩';
      if (!background) openConnectionDialog();
      return;
    }
    const controller = new AbortController();
    state.historyRequest = controller;
    state.lastClientAttempt = Date.now();
    setSyncState('读取中…', true);
    historyStatus.textContent = '正在读取客户端战绩…';
    if (!state.clientMatches.length) renderHistorySkeleton();
    try {
      const response = await fetch('/client/matches?limit=20', {
        headers: { Authorization: `Bearer ${token}` }, signal: controller.signal
      });
      const result = await response.json().catch(() => ({}));
      if (state.historyRequest !== controller || token !== getToken()) return;
      if (!response.ok) {
        if (response.status === 401) {
          state.clientTokenRejected = true;
          if (!background) openConnectionDialog();
          if (!state.clientMatches.length) renderDemoHistory('访问令牌无效，请重新连接 Agent');
          else historyStatus.textContent = '访问令牌无效，请重新连接 Agent';
        } else {
          const message = '暂未取得客户端战绩，请确认已进入国服大厅';
          if (!state.clientMatches.length) renderDemoHistory(message);
          else historyStatus.textContent = message;
        }
        throw new Error(result.detail || `客户端战绩读取失败（HTTP ${response.status}）`);
      }
      state.clientTokenRejected = false;
      state.clientMatches = result.matches || [];
      historyStatus.textContent = `客户端返回 ${state.clientMatches.length} 场 · 最多读取 20 场`;
      renderClientHistory();
      const preferred = state.clientMatches.find(item => (item.kills || 0) + (item.deaths || 0) + (item.assists || 0) > 0) || state.clientMatches[0];
      if (preferred && state.isDemo) await selectClientMatch(preferred.game_id);
      if (state.historyRequest !== controller || token !== getToken()) return;
      document.dispatchEvent(new Event('reflow-history-refresh'));
      if (!background) showToast(`客户端返回 ${state.clientMatches.length} 场近期对局`);
    } catch (error) {
      if (state.historyRequest === controller && token === getToken()) {
        if (historyStatus.textContent === '正在读取客户端战绩…') historyStatus.textContent = '战绩请求失败，可以刷新战绩重试';
        if (!background) showToast(error.message);
      }
    } finally {
      if (state.historyRequest === controller) {
        state.historyRequest = null;
        setSyncState('刷新战绩', false);
      }
    }
  }

  function retryClientMatches() {
    if (state.readOnly) return;
    if (document.hidden || !state.isDemo || state.clientTokenRejected || state.sending ||
        !getToken() || chatMessages.querySelector('.user-message') || Date.now() - state.lastClientAttempt < 15000) return;
    loadClientMatches({ background: true });
  }

  function resetClientView() {
    ++state.clientSelection;
    state.historyRequest?.abort();
    state.historyRequest = null;
    setSyncState('读取战绩', false);
    state.lastClientAttempt = 0;
    state.clientMatches = [];
    state.replaySources.clear();
    state.sessionId = newSessionId();
    stopReview();
    state.isDemo = true;
    state.selectedSummary = null;
    replaceMatch(demoMatchSeed);
    renderDemoChat();
    renderDemoHistory();
    renderCurrentMatch();
    document.dispatchEvent(new Event('reflow-chat-state'));
  }

  /* ------------------------------------------------------------------ *
   * 令牌、对话框与提示
   * ------------------------------------------------------------------ */

  let toastTimer;

  function showToast(message) {
    const toast = $('toast');
    clearTimeout(toastTimer);
    toast.textContent = message;
    toast.classList.add('is-visible');
    toastTimer = setTimeout(() => toast.classList.remove('is-visible'), 3600);
  }

  function getToken() {
    return sessionStorage.getItem('lol_agent_token') || '';
  }

  function updateConnectionUI() {
    const configured = Boolean(getToken());
    $('connectionButton').classList.toggle('is-configured', configured);
    $('connectionButton').classList.toggle('is-connected', configured && state.connected);
    setText('connectionLabel', configured ? 'Agent 已配置' : '连接 Agent');
    $('chatMode').textContent = configured ? '等待首次验证' : '连接 Agent 后开始';
    $('clearToken').hidden = !configured;
  }

  const connectionDialog = $('connectionDialog');
  const tokenInput = $('tokenInput');

  function openConnectionDialog(question = '') {
    state.pendingQuestion = question || state.pendingQuestion;
    tokenInput.value = getToken();
    updateConnectionUI();
    if (!connectionDialog.open) connectionDialog.showModal();
    requestAnimationFrame(() => tokenInput.focus());
  }

  $('connectionButton').addEventListener('click', () => openConnectionDialog());
  $('closeDialog').addEventListener('click', () => {
    state.pendingQuestion = '';
    connectionDialog.close();
  });
  connectionDialog.addEventListener('click', event => {
    if (event.target === connectionDialog) {
      state.pendingQuestion = '';
      connectionDialog.close();
    }
  });
  $('connectionForm').addEventListener('submit', event => {
    event.preventDefault();
    const token = tokenInput.value.trim();
    if (!token) {
      showToast('请先输入 API 访问令牌');
      tokenInput.focus();
      return;
    }
    if (token !== getToken()) resetClientView();
    sessionStorage.setItem('lol_agent_token', token);
    state.connected = false;
    state.clientTokenRejected = false;
    updateConnectionUI();
    connectionDialog.close();
    document.dispatchEvent(new Event('reflow-agent-token-change'));
    if (state.pendingQuestion) {
      const question = state.pendingQuestion;
      state.pendingQuestion = '';
      sendMessage(question);
    } else {
      loadClientMatches();
    }
  });
  $('clearToken').addEventListener('click', () => {
    sessionStorage.removeItem('lol_agent_token');
    resetClientView();
    state.connected = false;
    state.pendingQuestion = '';
    state.clientTokenRejected = false;
    tokenInput.value = '';
    updateConnectionUI();
    connectionDialog.close();
    document.dispatchEvent(new Event('reflow-agent-token-change'));
    showToast('已清除当前标签页的连接配置');
  });

  /* 跨会话记忆 */
  const profileDialog = $('playerProfileDialog');
  const profileForm = $('playerProfileForm');
  const profilePosition = $('preferredPosition');
  const profileStyle = $('answerStyle');
  const profileIssues = $('profileIssues');
  const profileStatus = $('playerProfileStatus');
  const addProfileIssue = $('addProfileIssue');
  const savePlayerProfile = $('savePlayerProfile');
  const clearPlayerProfile = $('clearPlayerProfile');
  let profileRequest = 0;

  function addIssueRow(issue = {}) {
    const row = $('profileIssueTemplate').content.firstElementChild.cloneNode(true);
    row.querySelector('.profile-issue-summary').value = issue.summary || '';
    row.querySelector('.profile-issue-matches').value = (issue.match_ids || []).join(', ');
    row.querySelector('.profile-issue-remove').addEventListener('click', () => {
      row.remove();
      addProfileIssue.disabled = false;
    });
    profileIssues.append(row);
    addProfileIssue.disabled = profileIssues.children.length >= 3;
  }

  function showProfile(profile = {}) {
    profilePosition.value = profile.preferred_position || '';
    profileStyle.value = profile.answer_style || '';
    profileIssues.replaceChildren();
    addProfileIssue.disabled = false;
    (profile.recurring_issues || []).forEach(addIssueRow);
  }

  async function requestProfile(token, method, profile) {
    const response = await fetch('/memory/profile', {
      method,
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      cache: 'no-store',
      ...(profile ? { body: JSON.stringify(profile) } : {}),
    });
    if (response.status === 401) throw new Error('访问令牌无效，请重新连接 Agent。');
    if (response.status === 422) throw new Error('请填写问题和 2–5 个互不重复的对局编号。');
    if (!response.ok) throw new Error('跨会话记忆暂时无法访问。');
    return response.status === 204 ? {} : response.json();
  }

  $('playerProfileButton').addEventListener('click', async () => {
    const token = getToken();
    if (!token) return openConnectionDialog();
    const current = ++profileRequest;
    showProfile();
    profileStatus.textContent = '正在读取跨会话记忆…';
    savePlayerProfile.disabled = clearPlayerProfile.disabled = addProfileIssue.disabled = true;
    profileDialog.showModal();
    try {
      const record = await requestProfile(token, 'GET');
      if (current !== profileRequest || token !== getToken()) return;
      showProfile(record.profile);
      profileStatus.textContent = record.updated_at ? `上次保存 ${new Date(record.updated_at).toLocaleString()}` : '';
      savePlayerProfile.disabled = clearPlayerProfile.disabled = false;
    } catch (error) {
      if (current === profileRequest) profileStatus.textContent = error.message;
    }
  });

  $('closePlayerProfile').addEventListener('click', () => profileDialog.close());
  profileDialog.addEventListener('close', () => { profileRequest += 1; });
  addProfileIssue.addEventListener('click', () => addIssueRow());

  async function updateProfile(method, payload) {
    const token = getToken();
    if (!token) return;
    const current = ++profileRequest;
    savePlayerProfile.disabled = clearPlayerProfile.disabled = true;
    try {
      const record = await requestProfile(token, method, payload);
      if (current !== profileRequest || token !== getToken()) return;
      showProfile(record.profile);
      profileStatus.textContent = method === 'DELETE' ? '已清空跨会话记忆。' : '已保存，新会话会使用这些记忆。';
    } catch (error) {
      if (current === profileRequest) profileStatus.textContent = error.message;
    } finally {
      if (current === profileRequest && token === getToken()) savePlayerProfile.disabled = clearPlayerProfile.disabled = false;
    }
  }

  profileForm.addEventListener('submit', event => {
    event.preventDefault();
    if (savePlayerProfile.disabled) return;
    const recurringIssues = [...profileIssues.children].map(row => ({
      summary: row.querySelector('.profile-issue-summary').value.trim(),
      match_ids: row.querySelector('.profile-issue-matches').value.trim().split(/[\s,，、]+/).filter(Boolean),
    }));
    void updateProfile('PUT', {
      preferred_position: profilePosition.value || null,
      answer_style: profileStyle.value || null,
      recurring_issues: recurringIssues,
    });
  });

  clearPlayerProfile.addEventListener('click', () => {
    if (window.confirm('清空当前用户保存的常玩位置、回答偏好和重复问题？')) void updateProfile('DELETE');
  });

  /* ------------------------------------------------------------------ *
   * 只读分享链接
   * ------------------------------------------------------------------ */

  // 分享链接形如 /?share=<token>：只读取那一局，不能提问或写任何目标。
  async function loadSharedMatch() {
    const token = new URLSearchParams(window.location.search).get('share');
    if (!token) return false;
    try {
      const response = await fetch(`/shares/${encodeURIComponent(token)}`, { cache: 'no-store' });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || `分享链接不可用（HTTP ${response.status}）`);
      stopReview();
      replaceMatch(result);
      state.isDemo = false;
      state.readOnly = true;
      state.shareToken = token;
      state.sessionId = `share-${result.match_id}`;
      renderCurrentMatch();
      renderClientHistory();
      setText('historyCount', '只读分享，不读取你的客户端');
      setText('sourceNote', `这局由 ${result.shared_by || '其他玩家'} 分享，只读查看。`);
      setText('dataSourceText', '只读分享');
      setClass('dataSourceBadge', 'is-live', true);
      chatMessages.replaceChildren();
      appendAssistantMessage(
        `这是 ${result.shared_by || '其他玩家'} 分享的对局 ${result.match_id}。可以查看经济走势、关键时刻和各面板，但只读分享不支持提问。`,
        [{ source: `${result.match_id}@gold-timeline` }]);
      chatInput.disabled = true;
      sendButton.disabled = true;
      chatInput.placeholder = '只读分享对局，提问需要自己的访问令牌';
      setText('chatMode', '只读分享');
      document.dispatchEvent(new Event('reflow-chat-state'));
      $('shareButton').disabled = true;
      $('clientSyncButton').disabled = true;
      showToast('已载入只读分享对局');
      return true;
    } catch (error) {
      showToast(error.message);
      return false;
    }
  }

  // 生成分享链接并复制到剪贴板，复制失败时把链接显示出来。
  async function createShareLink() {
    const token = getToken();
    if (!token) {
      openConnectionDialog();
      return;
    }
    if (state.isDemo) {
      showToast('请先读取并载入一局真实对局再分享');
      return;
    }
    const button = $('shareButton');
    button.disabled = true;
    try {
      const response = await fetch('/shares', {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ game_id: String(demoMatch.match_id) })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || `无法生成分享链接（HTTP ${response.status}）`);
      const url = `${window.location.origin}/?share=${encodeURIComponent(result.token)}`;
      let copied = false;
      try {
        await navigator.clipboard?.writeText(url);
        copied = true;
      } catch {
        copied = false;
      }
      showToast(copied ? '只读分享链接已复制，7 天内有效' : `只读分享链接：${url}`);
    } catch (error) {
      showToast(error.message);
    } finally {
      button.disabled = false;
    }
  }

  $('shareButton').addEventListener('click', () => createShareLink());

  /* ------------------------------------------------------------------ *
   * 视图切换
   * ------------------------------------------------------------------ */

  const viewTabs = [...document.querySelectorAll('.view-tab[data-view-target]')];
  const viewHashes = new Set(viewTabs.map(tab => tab.hash));

  function setView(hash = window.location.hash, { focus = false } = {}) {
    const target = viewTabs.find(tab => tab.hash === hash) || viewTabs[0];
    const view = target.dataset.viewTarget;
    const changed = document.body.dataset.view !== view;
    document.body.dataset.view = view;
    viewTabs.forEach(tab => {
      const active = tab === target;
      tab.classList.toggle('is-active', active);
      if (active) tab.setAttribute('aria-current', 'page');
      else tab.removeAttribute('aria-current');
    });
    if (changed) {
      window.scrollTo({ top: 0, behavior: reducedMotion() ? 'auto' : 'smooth' });
      document.dispatchEvent(new CustomEvent('reflow-view', { detail: { view } }));
    }
    if (view === 'overview') requestAnimationFrame(() => drawChart());
    if (focus) {
      const headingId = { harness: 'harnessTitle', trends: 'trendsTitle', compare: 'compareTitle', weekly: 'weeklyTitle', overview: 'matchHeadline' }[view];
      const heading = headingId ? document.getElementById(headingId) : null;
      if (heading) {
        heading.setAttribute('tabindex', '-1');
        heading.focus({ preventScroll: true });
      }
    }
  }

  viewTabs.forEach(tab => {
    tab.addEventListener('click', event => {
      event.preventDefault();
      if (window.location.hash !== tab.hash) history.pushState(null, '', tab.hash);
      setView(tab.hash, { focus: true });
    });
  });
  window.addEventListener('hashchange', () => {
    if (viewHashes.has(window.location.hash)) setView();
  });
  document.addEventListener('reflow-view', event => {
    if (event.detail?.view === 'harness') document.dispatchEvent(new Event('reflow-harness-open'));
  });

  // 趋势页选择某局：回到复盘视图并载入该局。
  document.addEventListener('reflow-open-game', async event => {
    const gameId = event.detail?.gameId;
    if (!gameId) return;
    if (!getToken()) {
      openConnectionDialog();
      return;
    }
    if (window.location.hash !== '#overview') history.pushState(null, '', '#overview');
    setView('#overview');
    await selectClientMatch(gameId);
  });

  /* ------------------------------------------------------------------ *
   * 事件绑定
   * ------------------------------------------------------------------ */

  $('chatForm').addEventListener('submit', event => {
    event.preventDefault();
    if (state.sending) {
      stopReview({ notify: true });
      return;
    }
    sendMessage(chatInput.value);
  });

  chatInput.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendMessage(chatInput.value);
    }
  });

  chatInput.addEventListener('input', () => {
    chatInput.style.height = 'auto';
    chatInput.style.height = `${Math.min(chatInput.scrollHeight, 130)}px`;
  });

  document.querySelectorAll('#suggestions button').forEach(button => {
    button.addEventListener('click', () => sendMessage(button.textContent));
  });

  // 其他面板（例如对位知识）请求把一个问题直接交给教练。
  document.addEventListener('reflow-ask', event => {
    const question = event.detail?.question;
    if (!question) return;
    window.location.hash = '#overview';
    chatInput.value = question;
    sendMessage(question);
  });

  $('clientSyncButton').addEventListener('click', () => loadClientMatches());

  $('askPrimary').addEventListener('click', () => {
    const panel = document.querySelector('.coach-panel');
    panel?.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' });
    setTimeout(() => chatInput.focus({ preventScroll: true }), reducedMotion() ? 0 : 350);
  });

  $('minutePrev').addEventListener('click', () => stepMinute(-1));
  $('minuteNext').addEventListener('click', () => stepMinute(1));

  document.querySelectorAll('[data-chart-mode]').forEach(button => {
    button.addEventListener('click', () => {
      state.chartMode = button.dataset.chartMode;
      // 等级差、补刀差和散金只比较个人与对位，切到这些模式时回到个人范围。
      if (METRIC_MODES[state.chartMode]) state.chartScope = 'personal';
      syncChartControls();
      selectMinute(state.minute);
    });
  });

  document.querySelectorAll('[data-chart-scope]').forEach(button => {
    button.addEventListener('click', () => {
      if (button.disabled) return;
      state.chartScope = button.dataset.chartScope;
      if (state.chartMode !== 'gold' && state.chartMode !== 'delta') state.chartMode = 'delta';
      syncChartControls();
      selectMinute(state.minute);
    });
  });

  $('mainContent').addEventListener('click', event => {
    const button = event.target.closest('button[data-minute]');
    if (!button) return;
    selectMinute(button.dataset.minute);
    if (button.classList.contains('moment-card')) {
      $('gold-analysis').scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'nearest' });
    }
  });

  $('analyzeReplayLink').addEventListener('click', event => {
    event.preventDefault();
    $('replay-analysis').scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' });
    const start = $('replayClientStart');
    if (!start.matches(':disabled')) start.value = clock(currentFrame()?.timestamp_ms ?? state.minute * 60000);
    start.focus({ preventScroll: true });
  });

  $('exportButton').addEventListener('click', () => {
    const exportData = {
      exported_at: new Date().toISOString(),
      selected_minute: state.minute,
      selected_frame: currentFrame(),
      note: state.isDemo ? '合成演示数据，不代表真实对局。' : '本机 League Client 返回的真实对局数据。',
      match: demoMatch
    };
    const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = el('a', { href: url, download: `reflow-${demoMatch.match_id}-${state.minute}m.json` });
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    showToast('复盘数据已导出为 JSON');
  });

  if (window.ResizeObserver) {
    let frame = 0;
    new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const width = Math.round(chart.getBoundingClientRect().width || 0);
        if (width && width === chartGeometry.width) return;
        drawChart();
      });
    }).observe($('chartWrap'));
  } else {
    window.addEventListener('resize', () => drawChart());
  }

  /* ------------------------------------------------------------------ *
   * 导出给其他脚本
   * ------------------------------------------------------------------ */

  Object.assign(R, {
    state, demoMatch, demoSummary, championById, setChampionImage, clock, signed, number,
    queueName, matchResultText, getToken, openConnectionDialog, showToast, selectMinute,
    sendMessage, stopReview, bindReplayToChat, replayMatchKey, renderChampions, updateSourceLabels, el, icon
  });

  /* ------------------------------------------------------------------ *
   * 启动
   * ------------------------------------------------------------------ */

  setView();
  renderDemoChat();
  renderDemoHistory();
  renderCurrentMatch();
  updateConnectionUI();
  loadChampionCatalog();
  // 分享链接优先：只读查看，不触发客户端战绩轮询。
  loadSharedMatch().then(shared => {
    if (shared) return;
    retryClientMatches();
  });
  window.addEventListener('focus', retryClientMatches);
  setInterval(retryClientMatches, 20000);
})();
