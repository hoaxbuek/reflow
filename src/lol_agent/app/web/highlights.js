/*
 * 精彩时间窗与战报卡片：优先读取缓存接口（/matches/{id}/highlights 或 /shares/{token}/highlights），
 * 演示数据或接口不可用时按当前时间线做确定性本地推导。所有窗口仅包含时间窗元数据，
 * 未附带或生成回放视频，也不推断未记录的原因。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { el, clock, signed, number, state, demoMatch, getToken, showToast } = R;
  const $ = id => document.getElementById(id);

  const LIMIT = 5;
  const EVENT_PAD_MS = 5000;
  const CLUSTER_GAP_MS = 45000;
  const CLUSTER_SPAN_MS = 90000;
  const MEDIA_NOTE = '未提供或生成回放视频；精彩时间窗仅包含缓存时间线、关键事件与经济波动的元数据，可用于在客户端回放中定位。';
  const KIND_LABELS = {
    gold_crossing: '经济反超',
    gold_swing: '经济波动',
    skirmish: '多人击杀',
    objective: '大型资源',
    building: '建筑摧毁',
    kill: '英雄击杀',
    death: '玩家阵亡',
    event: '关键事件'
  };
  const EVENT_KIND_LABELS = { CHAMPION_KILL: '英雄击杀', BUILDING_KILL: '建筑摧毁', ELITE_MONSTER_KILL: '大型野怪击杀' };

  let requestSeq = 0;
  let controller = null;

  const stamp = frame => frame.timestamp_ms ?? frame.minute * 60000;

  function setStatus(text) {
    $('highlightsStatus').textContent = text;
  }

  function participantLabel(match, id) {
    if (id === null || id === undefined) return '未知参赛者';
    const participant = (match.participants || []).find(item => item.participant_id === id);
    if (!participant) return `${id} 号`;
    const label = participant.is_player ? '玩家' : `${id} 号`;
    return participant.champion_id ? `${label}(英雄 ${participant.champion_id})` : label;
  }

  function eventText(match, event) {
    const time = clock(event.timestamp_ms);
    const killer = participantLabel(match, event.killer_id);
    const victim = participantLabel(match, event.victim_id);
    const assists = (event.assisting_ids || []).map(id => participantLabel(match, id)).join('、');
    const position = event.position && Number.isFinite(event.position.x) && Number.isFinite(event.position.y)
      ? `(${event.position.x},${event.position.y})` : '位置未知';
    const assistText = assists ? `，助攻 ${assists}` : '';
    if (event.kind === 'CHAMPION_KILL') return `${time} ${killer} 击杀 ${victim}${assistText}，位置 ${position}`;
    if (event.kind === 'BUILDING_KILL') {
      const lane = event.lane_type ? `，路线 ${event.lane_type}` : '';
      return `${time} ${killer} 摧毁 ${event.target || '建筑'}${lane}${assistText}，位置 ${position}`;
    }
    if (event.kind === 'ELITE_MONSTER_KILL') {
      return `${time} ${killer} 击杀 ${event.target || '大型野怪'}${assistText}，位置 ${position}`;
    }
    return `${time} ${event.kind}，位置 ${position}`;
  }

  function frameText(match, frame) {
    const parts = [`${match.match_id} 第 ${frame.minute} 分钟快照：累计金币 ${number(frame.player_gold)}`];
    if (Number.isFinite(frame.opponent_gold)) {
      parts.push(`对位 ${number(frame.opponent_gold)}，经济差 ${signed(frame.player_gold - frame.opponent_gold)} 金币`);
    }
    const own = (Number.isFinite(frame.lane_cs) || Number.isFinite(frame.jungle_cs))
      ? (frame.lane_cs || 0) + (frame.jungle_cs || 0) : null;
    if (own !== null) parts.push(`补刀 ${own}`);
    const other = (Number.isFinite(frame.opponent_lane_cs) || Number.isFinite(frame.opponent_jungle_cs))
      ? (frame.opponent_lane_cs || 0) + (frame.opponent_jungle_cs || 0) : null;
    if (other !== null) parts.push(`对位补刀 ${other}`);
    return parts.join('，');
  }

  function eventEntries(match) {
    const sorted = (match.key_events || [])
      .map((event, index) => ({ event, index }))
      .sort((left, right) => (
        (left.event.timestamp_ms || 0) - (right.event.timestamp_ms || 0)
        || String(left.event.kind).localeCompare(String(right.event.kind))
        || (left.event.killer_id || 0) - (right.event.killer_id || 0)
        || (left.event.victim_id || 0) - (right.event.victim_id || 0)
        || left.index - right.index));
    const sources = {};
    const entries = sorted.map(({ event }, index) => {
      const source = `${match.match_id}@event-${index + 1}`;
      const text = eventText(match, event);
      sources[source] = text;
      return { event, source, text };
    });
    return { entries, sources };
  }

  function eventPayload(entry) {
    const event = entry.event;
    return {
      timestamp_ms: event.timestamp_ms,
      kind: event.kind,
      killer_id: event.killer_id,
      victim_id: event.victim_id,
      assisting_ids: [...(event.assisting_ids || [])],
      target: event.target,
      lane_type: event.lane_type,
      position: event.position,
      source: entry.source,
      text: entry.text
    };
  }

  function eventPlayerInvolved(event, playerId) {
    if (playerId === null || playerId === undefined) return false;
    return event.killer_id === playerId || event.victim_id === playerId
      || (event.assisting_ids || []).includes(playerId);
  }

  function deltasFor(match) {
    const frames = match.frames || [];
    const personal = frames.map(frame => (Number.isFinite(frame.opponent_gold)
      ? frame.player_gold - frame.opponent_gold : null));
    if (personal.some(Number.isFinite)) return { scope: 'personal', deltas: personal };
    const points = match.gold_points || [];
    const deltas = frames.map(frame => {
      const time = stamp(frame);
      const point = points.reduce((best, item) => (
        !best || Math.abs(item.timestamp_ms - time) < Math.abs(best.timestamp_ms - time) ? item : best), null);
      return point && Math.abs(point.timestamp_ms - time) <= 1000 && Number.isFinite(point.team_delta)
        ? point.team_delta : null;
    });
    return { scope: 'team', deltas };
  }

  function momentsLocal(frames, deltas) {
    if (typeof goldMoments === 'function') return goldMoments(frames, deltas);
    const moments = [];
    let lastNonzero = null;
    for (let index = 1; index < frames.length; index += 1) {
      const before = deltas[index - 1];
      const after = deltas[index];
      if (!Number.isFinite(before) || !Number.isFinite(after)) { lastNonzero = null; continue; }
      if (stamp(frames[index]) - stamp(frames[index - 1]) > 65000) { lastNonzero = null; continue; }
      if (before !== 0) lastNonzero = index - 1;
      const reversal = lastNonzero !== null && deltas[lastNonzero] * after < 0;
      const change = after - before;
      if (change === 0) continue;
      const startIndex = reversal ? lastNonzero : index - 1;
      moments.push({
        index, startIndex, before: deltas[startIndex], after,
        change: after - deltas[startIndex], reversal
      });
    }
    return moments;
  }

  function largestLocal(frames, deltas) {
    let best = null;
    for (let index = 1; index < frames.length; index += 1) {
      const before = deltas[index - 1];
      const after = deltas[index];
      if (!Number.isFinite(before) || !Number.isFinite(after)) continue;
      if (stamp(frames[index]) - stamp(frames[index - 1]) > 65000) continue;
      const change = after - before;
      if (change !== 0 && (!best || Math.abs(change) > Math.abs(best.change))) {
        best = { startIndex: index - 1, index, before, after, change };
      }
    }
    return best;
  }

  function localHighlights(match) {
    const frames = match.frames || [];
    const frameMinutes = new Map(frames.map(frame => [frame.minute, frame]));
    const { entries, sources } = eventEntries(match);
    const windows = [];

    function addSource(source, text) {
      if (source && text && !sources[source]) sources[source] = text;
    }

    function snapshotFor(timestampMs) {
      if (!frames.length) return null;
      const best = frames.reduce((nearest, frame) => (
        Math.abs(stamp(frame) - timestampMs) < Math.abs(stamp(nearest) - timestampMs) ? frame : nearest), frames[0]);
      if (Math.abs(stamp(best) - timestampMs) > 65000) return null;
      const source = `${match.match_id}@${best.minute}m`;
      addSource(source, frameText(match, best));
      return { minute: best.minute, source };
    }

    const { scope, deltas } = deltasFor(match);
    const scopeLabel = scope === 'team' ? '全队' : '对位';
    const goldSource = `${match.match_id}@gold-timeline`;
    addSource(goldSource, `${match.match_id} ${scopeLabel}逐分钟经济差序列`);
    const detailsBetween = (start, end) => entries
      .filter(entry => start < entry.event.timestamp_ms && entry.event.timestamp_ms <= end)
      .map(eventPayload);
    const crossingRanges = new Set();

    momentsLocal(frames, deltas).forEach(moment => {
      const startFrame = frames[moment.startIndex];
      const endFrame = frames[moment.index];
      if (!startFrame || !endFrame) return;
      const start = stamp(startFrame);
      const end = stamp(endFrame);
      const before = moment.before;
      const after = moment.after;
      const change = after - before;
      crossingRanges.add(`${start}-${end}`);
      const direction = after > 0 ? '我方反超' : '敌方反超';
      const details = detailsBetween(start, end);
      const counts = {};
      details.forEach(detail => { counts[detail.kind] = (counts[detail.kind] || 0) + 1; });
      const summary = Object.entries(counts)
        .map(([kind, count]) => `${EVENT_KIND_LABELS[kind] || kind} ${count} 次`).join('、');
      let reason = `${scopeLabel}经济差在 ${clock(start)}–${clock(end)} 由 ${signed(before)} 变为 ${signed(after)} 金币`
        + `（变化 ${signed(change)}），${direction}`;
      reason += summary ? `；同期记录到${summary}。` : '。';
      const evidence = [goldSource];
      [startFrame.minute, endFrame.minute].forEach(minute => {
        if (frameMinutes.has(minute)) {
          const source = `${match.match_id}@${minute}m`;
          evidence.push(source);
          addSource(source, frameText(match, frameMinutes.get(minute)));
        }
      });
      details.forEach(detail => {
        evidence.push(detail.source);
        addSource(detail.source, detail.text);
      });
      windows.push({
        id: `hl:gold-crossing:${start}-${end}`,
        kind: 'gold_crossing',
        title: `${clock(start)}–${clock(end)} ${direction}`,
        reason,
        start_ms: start,
        end_ms: end,
        start_label: clock(start),
        end_label: clock(end),
        anchor_ms: end,
        player_involved: entries.some(entry => start < entry.event.timestamp_ms && entry.event.timestamp_ms <= end
          && eventPlayerInvolved(entry.event, match.player_id)),
        evidence: [...new Set(evidence)],
        events: details,
        gold: { scope, before, after, change },
        score: 62 + Math.min(38, Math.floor(Math.abs(change) / 50)) + (details.length ? 8 : 0)
      });
    });

    const largest = largestLocal(frames, deltas);
    if (largest && !crossingRanges.has(`${stamp(frames[largest.startIndex])}-${stamp(frames[largest.index])}`)) {
      const start = stamp(frames[largest.startIndex]);
      const end = stamp(frames[largest.index]);
      const details = detailsBetween(start, end);
      const counts = {};
      details.forEach(detail => { counts[detail.kind] = (counts[detail.kind] || 0) + 1; });
      const summary = Object.entries(counts)
        .map(([kind, count]) => `${EVENT_KIND_LABELS[kind] || kind} ${count} 次`).join('、');
      let reason = `相邻快照中${scopeLabel}经济差变化最大：${clock(start)}–${clock(end)} `
        + `${signed(largest.before)} → ${signed(largest.after)} 金币（变化 ${signed(largest.change)}）`;
      if (summary) reason += `；同期记录到${summary}`;
      reason += '。';
      const evidence = [goldSource];
      [frames[largest.startIndex].minute, frames[largest.index].minute].forEach(minute => {
        if (frameMinutes.has(minute)) {
          const source = `${match.match_id}@${minute}m`;
          evidence.push(source);
          addSource(source, frameText(match, frameMinutes.get(minute)));
        }
      });
      details.forEach(detail => {
        evidence.push(detail.source);
        addSource(detail.source, detail.text);
      });
      windows.push({
        id: `hl:gold-swing:${start}-${end}`,
        kind: 'gold_swing',
        title: `${clock(start)}–${clock(end)} 最大经济波动`,
        reason,
        start_ms: start,
        end_ms: end,
        start_label: clock(start),
        end_label: clock(end),
        anchor_ms: start,
        player_involved: entries.some(entry => start < entry.event.timestamp_ms && entry.event.timestamp_ms <= end
          && eventPlayerInvolved(entry.event, match.player_id)),
        evidence: [...new Set(evidence)],
        events: details,
        gold: { scope, before: largest.before, after: largest.after, change: largest.change },
        score: 55 + Math.min(38, Math.floor(Math.abs(largest.change) / 50)) + (details.length ? 8 : 0)
      });
    }

    const clusters = [];
    let current = [];
    entries.forEach(entry => {
      const timestamp = entry.event.timestamp_ms || 0;
      if (current.length) {
        const previous = current[current.length - 1].event.timestamp_ms || 0;
        const span = timestamp - (current[0].event.timestamp_ms || 0);
        if (timestamp - previous > CLUSTER_GAP_MS || span > CLUSTER_SPAN_MS) {
          clusters.push(current);
          current = [];
        }
      }
      current.push(entry);
    });
    if (current.length) clusters.push(current);

    clusters.forEach(cluster => {
      const events = cluster.map(entry => entry.event);
      const first = events[0].timestamp_ms || 0;
      const last = events[events.length - 1].timestamp_ms || 0;
      const start = Math.max(0, first - EVENT_PAD_MS);
      const end = last + EVENT_PAD_MS;
      const counts = {};
      events.forEach(event => { counts[event.kind] = (counts[event.kind] || 0) + 1; });
      const playerId = match.player_id;
      const playerInvolved = events.some(event => eventPlayerInvolved(event, playerId));
      let kind = 'event';
      let title = '关键事件';
      if (counts.ELITE_MONSTER_KILL) {
        kind = 'objective';
        const target = events.find(event => event.kind === 'ELITE_MONSTER_KILL' && event.target)?.target;
        title = target ? `大型资源 · ${target}` : '大型资源';
      } else if ((counts.CHAMPION_KILL || 0) >= 2) {
        kind = 'skirmish';
        title = `多人击杀 · ${counts.CHAMPION_KILL} 次`;
      } else if (counts.BUILDING_KILL) {
        kind = 'building';
        const targets = [...new Set(events.filter(event => event.kind === 'BUILDING_KILL' && event.target)
          .map(event => event.target))];
        title = targets.length ? `建筑摧毁 · ${targets.join('、')}` : '建筑摧毁';
      } else if ((counts.CHAMPION_KILL || 0) === 1) {
        const kill = events.find(event => event.kind === 'CHAMPION_KILL');
        if (playerId !== null && playerId !== undefined && kill.killer_id === playerId) {
          kind = 'kill'; title = '玩家击杀';
        } else if (playerId !== null && playerId !== undefined && kill.victim_id === playerId) {
          kind = 'death'; title = '玩家阵亡';
        } else {
          kind = 'kill'; title = '英雄击杀';
        }
      }
      const reason = `记录到 ${cluster.length} 个关键事件：${cluster.map(entry => entry.text).join('；')}。`;
      const evidence = cluster.map(entry => entry.source);
      cluster.forEach(entry => addSource(entry.source, entry.text));
      const snapshot = snapshotFor(first);
      if (snapshot) evidence.push(snapshot.source);
      const priority = { CHAMPION_KILL: 0, ELITE_MONSTER_KILL: 1, BUILDING_KILL: 2 };
      const anchor = events.reduce((best, event) => (
        (priority[event.kind] ?? 3) < (priority[best.kind] ?? 3)
        || ((priority[event.kind] ?? 3) === (priority[best.kind] ?? 3)
          && (event.timestamp_ms || 0) < (best.timestamp_ms || 0)) ? event : best), events[0]);
      let score = 40;
      if (kind === 'objective') score = 78 + 4 * cluster.length + (playerInvolved ? 6 : 0);
      else if (kind === 'skirmish') score = 68 + 7 * counts.CHAMPION_KILL + (playerInvolved ? 6 : 0);
      else if (kind === 'building') score = 58 + 3 * cluster.length + (playerInvolved ? 4 : 0);
      else if (kind === 'kill' || kind === 'death') score = 52 + (playerInvolved ? 6 : 0);
      windows.push({
        id: `hl:events:${start}-${end}`,
        kind,
        title,
        reason,
        start_ms: start,
        end_ms: end,
        start_label: clock(start),
        end_label: clock(end),
        anchor_ms: anchor.timestamp_ms,
        player_involved: playerInvolved,
        evidence: [...new Set(evidence)],
        events: cluster.map(eventPayload),
        event_counts: counts,
        score
      });
    });

    const unique = new Map();
    windows.forEach(window => { if (!unique.has(window.id)) unique.set(window.id, window); });
    const ordered = [...unique.values()].sort((left, right) => (
      right.score - left.score
      || left.start_ms - right.start_ms
      || String(left.id).localeCompare(String(right.id))));
    const selected = ordered.slice(0, LIMIT).map((window, index) => {
      const { score, ...clean } = window;
      return { ...clean, rank: index + 1 };
    });
    const evidenceIds = [...new Set(selected.flatMap(window => window.evidence || []))];
    const usedSources = {};
    evidenceIds.forEach(id => { if (sources[id]) usedSources[id] = sources[id]; });
    return {
      game_id: match.match_id,
      match_id: match.match_id,
      available: true,
      count: selected.length,
      total_candidates: ordered.length,
      limit: LIMIT,
      windows: selected,
      evidence_ids: evidenceIds,
      sources: usedSources,
      media: {
        video_available: false,
        replay_file_available: false,
        kind: 'metadata_only',
        note: MEDIA_NOTE,
        note_en: 'Metadata only - no replay video is attached or fabricated.'
      },
      limitations: [
        '仅基于当前时间线、经济差与事件记录整理时间窗，不推断未记录的原因或操作意图。',
        '事件时间窗为事件前后约 5 秒的定位范围，经济时间窗为相邻快照区间；没有绑定回放视频。'
      ],
      data_policy: 'client_derivation',
      generated_at: new Date().toISOString()
    };
  }

  function nearestMinuteFor(timestampMs) {
    const frames = demoMatch.frames || [];
    if (!frames.length) return Math.max(1, Math.min(120, Math.round((timestampMs || 0) / 60000)));
    const nearest = frames.reduce((best, frame) => (
      Math.abs(stamp(frame) - timestampMs) < Math.abs(stamp(best) - timestampMs) ? frame : best), frames[0]);
    return nearest.minute;
  }

  function renderEmpty(message) {
    $('highlightsBadge').textContent = '0 条';
    $('highlightsList').replaceChildren(el('li', { class: 'insights-empty', text: message }));
    $('highlightsMediaNote').textContent = MEDIA_NOTE;
  }

  function render(payload, statusOverride) {
    const list = $('highlightsList');
    list.replaceChildren();
    const windows = payload.windows || [];
    $('highlightsBadge').textContent = `${windows.length} 条`;
    const media = payload.media || {};
    $('highlightsMediaNote').textContent = media.note || MEDIA_NOTE;
    const policy = payload.data_policy === 'client_derivation' ? '本地推导' : '缓存接口';
    setStatus(statusOverride
      || `共 ${payload.total_candidates ?? windows.length} 个候选时间窗，展示前 ${windows.length} 个 · ${policy} · 仅时间窗元数据。`);
    if (!windows.length) {
      list.append(el('li', { class: 'insights-empty', text: '缓存时间线没有可提取的关键事件或经济波动。' }));
      return;
    }
    const sources = payload.sources || {};
    windows.forEach((item, index) => {
      const row = el('li', { class: `highlight-item kind-${item.kind || 'event'}` });
      const head = el('div', { class: 'highlight-head' });
      head.append(el('span', { class: 'highlight-rank', text: `#${item.rank ?? index + 1}` }));
      const startLabel = item.start_label || clock(item.start_ms || 0);
      const endLabel = item.end_label || clock(item.end_ms || 0);
      head.append(el('span', {
        class: 'highlight-time',
        text: startLabel === endLabel ? startLabel : `${startLabel}–${endLabel}`
      }));
      head.append(el('strong', { class: 'highlight-title', text: item.title || '关键时段' }));
      head.append(el('span', { class: 'highlight-kind', text: KIND_LABELS[item.kind] || item.kind || '事件' }));
      row.append(head);
      row.append(el('p', { class: 'highlight-reason', text: item.reason || '' }));
      const evidence = item.evidence || item.evidence_ids || [];
      if (evidence.length) {
        const chips = el('div', { class: 'highlight-evidence' });
        evidence.forEach(source => {
          chips.append(el('code', { class: 'highlight-source', text: source, title: sources[source] || '' }));
        });
        row.append(chips);
      }
      if (item.gold && Number.isFinite(item.gold.change)) {
        const scopeLabel = item.gold.scope === 'team' ? '全队' : '对位';
        row.append(el('span', {
          class: 'highlight-gold',
          text: `${scopeLabel} ${signed(item.gold.before)} → ${signed(item.gold.after)}（${signed(item.gold.change)}）`
        }));
      }
      const minute = nearestMinuteFor(item.anchor_ms ?? item.start_ms ?? 0);
      row.append(el('button', {
        type: 'button', class: 'link-button highlight-jump', dataset: { minute: String(minute) },
        text: `查看 ${minute} 分钟`
      }));
      list.append(row);
    });
  }

  function shareEndpoint(suffix) {
    return `/shares/${encodeURIComponent(state.shareToken)}/${suffix}`;
  }

  function updateCardButtons() {
    const disabled = state.isDemo || !demoMatch?.match_id;
    ['recapCardDownload', 'recapCardJson'].forEach(id => {
      const button = $(id);
      if (!button) return;
      button.disabled = disabled;
      button.title = disabled ? '读取真实对局后可导出战报卡片' : '导出带注释的战报卡片（仅时间窗元数据）';
    });
  }

  async function refresh() {
    const match = demoMatch;
    const seq = ++requestSeq;
    controller?.abort();
    const current = new AbortController();
    controller = current;
    updateCardButtons();
    if (!match?.match_id) { renderEmpty('当前没有可整理的对局。'); return; }
    if (state.isDemo) {
      render(localHighlights(match), '演示数据 · 本地确定性推导，仅时间窗元数据。');
      return;
    }
    const token = getToken();
    const headers = {};
    let url = null;
    if (state.readOnly && state.shareToken) {
      url = shareEndpoint(`highlights?limit=${LIMIT}`);
    } else if (token) {
      url = `/matches/${encodeURIComponent(match.match_id)}/highlights?limit=${LIMIT}`;
      headers.Authorization = `Bearer ${token}`;
    }
    if (!url) {
      render(localHighlights(match), '未连接缓存接口，已按当前时间线本地推导（仅时间窗元数据）。');
      return;
    }
    setStatus('正在读取缓存时间线中的精彩时间窗…');
    try {
      const response = await fetch(url, { headers, signal: current.signal, cache: 'no-store' });
      const payload = await response.json().catch(() => ({}));
      if (seq !== requestSeq || current.signal.aborted) return;
      if (!response.ok) throw new Error(payload.detail || `读取失败（HTTP ${response.status}）`);
      render(payload, null);
    } catch (error) {
      if (seq !== requestSeq || current.signal.aborted) return;
      render(localHighlights(match),
        `缓存接口暂不可用（${error.message}），已按当前时间线本地推导；仅时间窗元数据。`);
    }
  }

  async function downloadCard(format) {
    if (state.isDemo) {
      showToast('演示数据没有缓存对局，读取真实对局后可导出战报卡片');
      return;
    }
    const headers = {};
    if (!(state.readOnly && state.shareToken)) {
      const token = getToken();
      if (!token) { R.openConnectionDialog(); return; }
      headers.Authorization = `Bearer ${token}`;
    }
    const url = state.readOnly && state.shareToken
      ? shareEndpoint(`recap-card?format=${format}`)
      : `/matches/${encodeURIComponent(demoMatch.match_id)}/recap-card?format=${format}`;
    const button = $(format === 'json' ? 'recapCardJson' : 'recapCardDownload');
    button.disabled = true;
    try {
      const response = await fetch(url, { headers, cache: 'no-store' });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || `战报卡片导出失败（HTTP ${response.status}）`);
      }
      const blob = await response.blob();
      const urlObject = URL.createObjectURL(blob);
      const link = el('a', {
        href: urlObject,
        download: `reflow-recap-${demoMatch.match_id}.${format === 'json' ? 'json' : 'png'}`
      });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(urlObject), 1000);
      showToast(format === 'json' ? '战报卡片 JSON 已导出' : '战报卡片 PNG 已导出');
    } catch (error) {
      showToast(error.message);
    } finally {
      updateCardButtons();
    }
  }

  $('recapCardDownload').addEventListener('click', () => void downloadCard('png'));
  $('recapCardJson').addEventListener('click', () => void downloadCard('json'));
  document.addEventListener('reflow-match-change', () => void refresh());
  document.addEventListener('reflow-agent-token-change', () => void refresh());
  document.addEventListener('reflow-view', event => {
    if (event.detail?.view === 'overview') void refresh();
  });
  document.addEventListener('reflow-goto-minute', event => {
    const minute = Number(event.detail?.minute);
    if (Number.isFinite(minute)) {
      document.querySelectorAll('.highlight-jump').forEach(button => {
        const selected = Number(button.dataset.minute) === minute;
        button.classList.toggle('is-active', selected);
        button.setAttribute('aria-pressed', String(selected));
      });
    }
  });

  R.highlights = { localHighlights, refresh };
  void refresh();
})();
