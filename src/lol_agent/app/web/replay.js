/*
 * 回放复盘：时间线、已有短片与客户端录制。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { state, demoMatch, championById, clock, signed, getToken, openConnectionDialog, el } = R;
  const $ = id => document.getElementById(id);

  const replayForm = $('replayForm');
  const replayFile = $('replayFile');
  const replayDrop = $('replayDrop');
  const replayClipFields = $('replayClipFields');
  const replayVideo = $('replayVideo');
  const replayStart = $('replayStart');
  const replayQuestion = $('replayQuestion');
  const replayStatus = $('replayStatus');
  const replayResults = $('replayResults');
  const clientFields = $('replayClientFields');
  const clientStart = $('replayClientStart');
  const clientDuration = $('replayClientDuration');
  const clientMatch = $('replayClientMatch');
  const MAX_REPLAY_SECONDS = 90;
  let replayObjectUrl;
  let replayJob;
  let roflFile;
  let roflJob;
  let roflAwaitingToken = false;
  let replayToken = getToken();
  let clientJob;
  let recordedSeconds = 0;
  let activeMoment = null;

  function updateReplayMatch() {
    if (roflFile) return;
    $('replayMatch').textContent = state.isDemo || (recordedSeconds && !clientMatch.checked)
      ? '分析使用短片画面。'
      : `对局 ${demoMatch.match_id} · 片段将与本局时间线对齐`;
  }

  function resetReplayFile() {
    replayVideo.pause();
    replayVideo.removeAttribute('src');
    replayVideo.load();
    replayVideo.hidden = true;
    if (replayObjectUrl) URL.revokeObjectURL(replayObjectUrl);
    replayObjectUrl = null;
    replayResults.replaceChildren();
    replayResults.hidden = true;
  }

  function waitForReplayVideo(event, signal, action) {
    return new Promise((resolve, reject) => {
      const finish = error => {
        clearTimeout(timer);
        replayVideo.removeEventListener(event, ready);
        replayVideo.removeEventListener('error', failed);
        signal.removeEventListener('abort', aborted);
        if (error) reject(error);
        else resolve();
      };
      const ready = () => finish();
      const failed = () => finish(new Error('浏览器无法解码这个短片，请重新导出为 WebM 或 MP4。'));
      const aborted = () => finish(new DOMException('Aborted', 'AbortError'));
      const timer = setTimeout(failed, 8000);
      replayVideo.addEventListener(event, ready, { once: true });
      replayVideo.addEventListener('error', failed, { once: true });
      signal.addEventListener('abort', aborted, { once: true });
      if (signal.aborted) aborted();
      else {
        try {
          action?.();
        } catch {
          failed();
        }
      }
    });
  }

  async function replayDurationMs(signal) {
    if (replayVideo.error) throw new Error('浏览器无法解码这个短片，请重新导出为 WebM 或 MP4。');
    if (replayVideo.readyState < 2) await waitForReplayVideo('loadeddata', signal);
    if (!Number.isFinite(replayVideo.duration)) {
      // 部分 WebM 录制在浏览器越过最后一帧后才写入时长元数据。
      await waitForReplayVideo('seeked', signal, () => { replayVideo.currentTime = MAX_REPLAY_SECONDS + 1; });
    }
    const duration = Math.round(replayVideo.duration * 1000);
    if (!Number.isFinite(duration) || duration < 1000 || duration > MAX_REPLAY_SECONDS * 1000) {
      throw new Error('请选择可定位且时长在 1 至 90 秒之间的短片。');
    }
    return duration;
  }

  function replayOffsets(duration, start, keyEvents) {
    const last = duration - 100;
    const anchors = keyEvents.map(event => event.timestamp_ms - start)
      .filter(offset => offset >= 0 && offset <= last)
      .sort((a, b) => a - b);
    const offsets = new Set([50, Math.round(last / 2), last]);
    const sampled = new Set([anchors[0], anchors[Math.floor(anchors.length / 2)], anchors.at(-1)]);
    sampled.delete(undefined);
    for (const offset of sampled) {
      offsets.add(Math.max(50, offset - 750));
      offsets.add(Math.min(last, offset + 200));
    }
    for (let i = 1; offsets.size < 8 && i < 8; i += 1) {
      offsets.add(Math.round(last * i / 8));
    }
    return [...offsets].sort((a, b) => a - b);
  }

  async function captureReplayFrames(duration, start, keyEvents, signal) {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 960 / replayVideo.videoWidth, 540 / replayVideo.videoHeight);
    canvas.width = Math.round(replayVideo.videoWidth * scale);
    canvas.height = Math.round(replayVideo.videoHeight * scale);
    const context = canvas.getContext('2d');
    const frames = [];
    for (const offset of replayOffsets(duration, start, keyEvents)) {
      if (Math.abs(replayVideo.currentTime * 1000 - offset) > 2) {
        await waitForReplayVideo('seeked', signal, () => { replayVideo.currentTime = offset / 1000; });
      }
      context.drawImage(replayVideo, 0, 0, canvas.width, canvas.height);
      const jpeg = canvas.toDataURL('image/jpeg', 0.72).split(',', 2)[1];
      if (!jpeg || jpeg.length > 200000) throw new Error('截图生成失败，请选择清晰的短片后重试。');
      frames.push({ offset_ms: offset, jpeg_base64: jpeg });
    }
    return frames;
  }

  function resultSection(title) {
    return el('h3', { text: title });
  }

  function renderReplayResult(result, moment = null) {
    const { evidence, assessment, notice } = result;
    const sources = new Map(evidence.frames.map(frame => [frame.id, frame]));
    const participants = new Map(evidence.participants.map(participant => [participant.participant_id, participant]));
    const participantName = id => {
      const participant = participants.get(id);
      if (participant?.is_player) return '你';
      const champion = championById(participant?.champion_id);
      return champion.key ? champion.name : `参赛者 ${id}`;
    };

    replayResults.replaceChildren();
    if (notice) replayResults.append(el('p', { class: 'replay-notice', text: notice }));
    if (moment) {
      replayResults.append(resultSection('经济反超'));
      replayResults.append(el('p', {
        text: `${clock(moment.start_ms)}–${clock(moment.end_ms)} · ${signed(moment.before)} → ${signed(moment.after)} 金币（变化 ${signed(moment.after - moment.before)}）`
      }));
      if (moment.replay_clip?.anchor_event) {
        replayResults.append(el('p', {
          class: 'replay-limit',
          text: `${moment.replay_clip.anchor_label}：${moment.replay_clip.anchor_event.text}`
        }));
      }
    }
    if (assessment) {
      replayResults.append(resultSection('画面观察'));
      const list = el('ol', { class: 'replay-list' });
      for (const observation of assessment.observations) {
        const item = el('li');
        item.append(el('span', { text: observation.text }));
        const jumps = el('span', { class: 'replay-jumps' });
        for (const id of observation.frame_ids) {
          const frame = sources.get(id);
          if (!frame) continue;
          const button = el('button', { type: 'button', class: 'time-chip', text: clock(frame.game_ms) });
          button.addEventListener('click', () => {
            replayVideo.pause();
            replayVideo.currentTime = frame.offset_ms / 1000;
          });
          jumps.append(button);
        }
        for (const id of observation.timeline_ids || []) jumps.append(el('small', { text: `[${id}]` }));
        if (jumps.childElementCount) item.append(jumps);
        list.append(item);
      }
      replayResults.append(list);
      if (assessment.suggestion) {
        replayResults.append(resultSection('复盘建议'));
        replayResults.append(el('p', { text: assessment.suggestion }));
      }
      replayResults.append(el('p', { class: 'replay-limit', text: assessment.limitations }));
    }
    if (evidence.events.length) {
      replayResults.append(resultSection('同期事件'));
      const list = el('ol', { class: 'replay-list' });
      const labels = { CHAMPION_KILL: '击杀', BUILDING_KILL: '建筑摧毁', ELITE_MONSTER_KILL: '大型野怪击杀' };
      for (const event of evidence.events) {
        const actor = event.killer_id ? participantName(event.killer_id) : '';
        const target = event.victim_id ? participantName(event.victim_id) : event.target || '';
        list.append(el('li', { text: `${clock(event.timestamp_ms)} ${actor} ${labels[event.kind] || event.kind} ${target} [${event.id}]` }));
      }
      replayResults.append(list);
      if (evidence.event_count > evidence.events.length) {
        replayResults.append(el('p', { class: 'replay-limit', text: `显示前 ${evidence.events.length} 条，共 ${evidence.event_count} 条事件。` }));
      }
    }
    if (evidence.gold.length) {
      replayResults.append(resultSection('附近经济快照'));
      const list = el('ul', { class: 'replay-list' });
      for (const point of evidence.gold) {
        const team = Number.isFinite(point.team_delta) ? `全队 ${signed(point.team_delta)} 金币` : '';
        const personal = Number.isFinite(point.personal_delta) ? `个人对比 ${signed(point.personal_delta)} 金币` : '';
        list.append(el('li', { text: `${clock(point.timestamp_ms)} ${[team, personal].filter(Boolean).join(' · ') || '无可用经济差'} [${point.id}]` }));
      }
      replayResults.append(list);
    }
    replayResults.hidden = false;
  }

  function renderRoflResult(result) {
    const { swings, event_counts: counts } = result;
    const describe = range => `${clock(range.start_ms)}–${clock(range.end_ms)} · ${signed(range.before)} → ${signed(range.after)} 金币（变化 ${signed(range.after - range.before)}）`;

    replayResults.replaceChildren();
    replayResults.append(resultSection('逐分钟分析'));
    replayResults.append(el('p', {
      text: `${result.minute_count} 个整分钟快照 · ${counts.CHAMPION_KILL || 0} 次击杀 · ${counts.BUILDING_KILL || 0} 次建筑摧毁 · ${counts.ELITE_MONSTER_KILL || 0} 次大型野怪击杀`
    }));
    if (swings.error) {
      replayResults.append(el('p', { class: 'replay-notice', text: swings.error }));
    } else {
      const scope = swings.scope === 'team' ? '我方全队相对敌方全队' : '个人相对对位玩家';
      replayResults.append(resultSection('经济转折'));
      replayResults.append(el('p', { text: `${scope} · 领先方变化 ${swings.crossings.length} 次` }));
      replayResults.append(el('p', { text: `相邻快照最大变化：${describe(swings.largest)}` }));
      if (swings.crossings.length) {
        const list = el('ol', { class: 'replay-list' });
        for (const range of swings.crossings) {
          const item = el('li');
          item.append(el('span', { text: `${range.after > 0 ? '我方反超' : '敌方反超'} · ${describe(range)}` }));
          if (range.replay_clip) {
            const action = el('button', {
              type: 'button', class: 'time-chip replay-moment-action', text: '复盘这波',
              title: range.replay_clip.anchor_label || '录制这段关键时刻'
            });
            action.addEventListener('click', () => reviewEconomicMoment(range));
            const anchor = el('span', { class: 'replay-jumps' });
            anchor.append(action, el('small', { text: range.replay_clip.anchor_label }));
            item.append(anchor);
          }
          list.append(item);
        }
        replayResults.append(list);
      }
    }
    const events = swings.largest_event_details?.length ? swings.largest_event_details : result.sample_events;
    if (events?.length) {
      replayResults.append(resultSection(swings.largest_event_details?.length ? '最大变化区间的事件' : '早期关键事件'));
      const list = el('ol', { class: 'replay-list' });
      for (const event of events) list.append(el('li', { text: event.text }));
      replayResults.append(list);
    }
    replayResults.append(el('p', { class: 'replay-limit', text: `来源：${result.source}。快照只能定位经济变化的区间，事件按客户端时间戳显示。` }));
    replayResults.hidden = false;
  }

  async function analyzeRoflFile(file) {
    const token = getToken();
    if (!token) {
      roflAwaitingToken = true;
      replayStatus.textContent = '连接 Agent 后会自动分析这个回放。';
      openConnectionDialog();
      return;
    }
    roflAwaitingToken = false;
    const job = new AbortController();
    roflJob = job;
    const timeout = setTimeout(() => job.abort('timeout'), 35000);
    replayStatus.textContent = '正在核对回放并分析本机对局时间线…';
    try {
      if (!/^[a-z][a-z0-9]{0,11}-[1-9][0-9]{0,17}\.rofl$/i.test(file.name)) {
        throw new Error('请使用客户端保存的原始文件名，例如 HN1-对局编号.rofl。');
      }
      const header = new TextDecoder().decode(await file.slice(0, 4).arrayBuffer());
      if (header !== 'RIOT') throw new Error('无法识别这个 ROFL 文件，请选择客户端保存的回放。');
      const response = await fetch('/replay/file-analysis', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ filename: file.name }),
        signal: job.signal
      });
      const result = await response.json().catch(() => ({}));
      if (roflJob !== job || getToken() !== token) return;
      if (response.status === 401) {
        roflAwaitingToken = true;
        openConnectionDialog();
        throw new Error('访问令牌无效，请重新连接 Agent。');
      }
      if (!response.ok) throw new Error(result.detail || `回放分析失败（HTTP ${response.status}）。`);
      R.bindReplayToChat(result.match, 'file', result.replay_ref, { timelineSource: result.timeline_source });
      renderRoflResult(result);
      $('replayMatch').textContent = `回放对局 ${result.match_id} · ${result.server}（${result.timeline_source === 'cache' ? '本地缓存' : '客户端'}时间线）`;
      replayStatus.textContent = result.timeline_source === 'cache' ? '回放时间线分析完成（来源：本地缓存回退）。' : '回放时间线分析完成。';
    } catch (error) {
      if (roflJob !== job) return;
      if (job.signal.reason === 'timeout') replayStatus.textContent = '回放分析超时，请重试。';
      else if (!job.signal.aborted) replayStatus.textContent = error.message || '回放分析失败。';
    } finally {
      clearTimeout(timeout);
      if (roflJob === job) roflJob = null;
    }
  }

  function selectReplayFile(file) {
    if ((replayJob || clientJob) && file) return;
    roflJob?.abort();
    roflJob = null;
    roflFile = null;
    roflAwaitingToken = false;
    resetReplayFile();
    recordedSeconds = 0;
    replayStart.readOnly = false;
    $('replayClientMatchField').hidden = true;
    clientMatch.checked = false;
    replayClipFields.hidden = true;
    replayClipFields.disabled = true;
    replayStatus.textContent = '';
    updateReplayMatch();
    if (!file) return;
    if (/\.rofl$/i.test(file.name)) {
      roflFile = file;
      $('replayMatch').textContent = file.name;
      analyzeRoflFile(file);
      return;
    }
    if (!/\.(webm|mp4)$/i.test(file.name)) {
      replayFile.value = '';
      replayStatus.textContent = '请选择 .rofl 回放或 MP4、WebM 短片。';
      return;
    }
    showClip(file);
  }

  function showClip(blob) {
    replayObjectUrl = URL.createObjectURL(blob);
    replayVideo.src = replayObjectUrl;
    replayVideo.hidden = false;
    replayClipFields.hidden = false;
    replayClipFields.disabled = false;
  }

  function parseReplayTime(value) {
    const parts = /^(\d{1,3}):([0-5]\d)$/.exec(value.trim());
    return parts ? Number(parts[1]) * 60 + Number(parts[2]) : NaN;
  }

  async function useClientReplay(action, options = {}) {
    if (clientJob || replayJob || roflJob) return;
    const token = getToken();
    if (!token) {
      openConnectionDialog();
      replayStatus.textContent = '连接 Agent 后即可使用客户端回放。';
      return;
    }
    const start = options.startSeconds ?? parseReplayTime(clientStart.value);
    const duration = options.durationSeconds ?? clientDuration.valueAsNumber;
    if (action !== 'status' && (!Number.isFinite(start) || start > 7200)) {
      replayStatus.textContent = '请输入有效的开始时间，例如 05:00。';
      return;
    }
    if (action === 'record' && (!Number.isInteger(duration) || duration < 5 || duration > 30)) {
      replayStatus.textContent = '录制时长须为 5 至 30 秒。';
      return;
    }
    const job = new AbortController();
    clientJob = job;
    clientFields.disabled = true;
    replayFile.disabled = true;
    const timeout = setTimeout(() => job.abort('timeout'), action === 'record' ? 105000 : 12000);
    const labels = { status: '正在检测本机回放…', seek: '正在定位…', record: '正在让游戏客户端录制短片…' };
    replayStatus.textContent = labels[action];
    try {
      const headers = { Authorization: `Bearer ${token}` };
      const requestOptions = { headers, signal: job.signal };
      if (action !== 'status') {
        headers['Content-Type'] = 'application/json';
        requestOptions.method = 'POST';
        requestOptions.body = JSON.stringify(action === 'record'
          ? { start_seconds: start, duration_seconds: duration }
          : { start_seconds: start });
      }
      const response = await fetch(`/replay/client/${action}`, requestOptions);
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        if (response.status === 401) openConnectionDialog();
        throw new Error(error.detail || `回放请求失败（HTTP ${response.status}）。`);
      }
      if (action === 'status') {
        const info = await response.json();
        if (job.signal.aborted) return;
        replayStatus.textContent = `已连接 · ${clock(info.time_seconds * 1000)} / ${clock(info.length_seconds * 1000)}${info.recording ? ' · 正在录制' : ''}`;
      } else if (action === 'seek') {
        replayStatus.textContent = `已请求跳至 ${clock(start * 1000)} 并暂停。`;
      } else {
        const video = await response.blob();
        if (job.signal.aborted) return;
        replayFile.value = '';
        selectReplayFile(null);
        recordedSeconds = duration;
        clientMatch.checked = options.matchConfirmed === true && !state.isDemo;
        replayStart.value = clock(start * 1000);
        replayStart.readOnly = true;
        $('replayClientMatchField').hidden = state.isDemo;
        showClip(video);
        updateReplayMatch();
        replayStatus.textContent = '录制完成，可以预览或点击分析短片。';
      }
      return true;
    } catch (error) {
      if (job.signal.reason === 'timeout') replayStatus.textContent = '客户端回放请求超时，请重试。';
      else if (!job.signal.aborted) replayStatus.textContent = error.message || '客户端回放请求失败。';
    } finally {
      clearTimeout(timeout);
      clientFields.disabled = false;
      replayFile.disabled = false;
      clientJob = null;
    }
  }

  async function reviewEconomicMoment(range) {
    const clip = range.replay_clip;
    if (!clip) return;
    clientStart.value = clock(clip.start_ms);
    clientDuration.value = String(Math.ceil(clip.duration_ms / 1000));
    clientMatch.checked = !state.isDemo;
    replayQuestion.value = clip.question;
    replayStatus.textContent = `准备录制 ${clock(clip.start_ms)}–${clock(clip.end_ms)}，完成后面会自动分析…`;
    const recorded = await useClientReplay('record', {
      startSeconds: Math.floor(clip.start_ms / 1000),
      durationSeconds: Math.ceil(clip.duration_ms / 1000),
      matchConfirmed: true
    });
    if (recorded) {
      activeMoment = range;
      replayForm.requestSubmit();
    }
  }

  $('replayClientCheck').addEventListener('click', () => useClientReplay('status'));
  $('replayClientSeek').addEventListener('click', () => useClientReplay('seek'));
  $('replayClientRecord').addEventListener('click', () => useClientReplay('record'));
  clientMatch.addEventListener('change', updateReplayMatch);

  replayFile.addEventListener('change', () => selectReplayFile(replayFile.files[0]));
  replayDrop.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    replayDrop.classList.add('is-dragging');
  });
  replayDrop.addEventListener('dragleave', () => replayDrop.classList.remove('is-dragging'));
  replayDrop.addEventListener('drop', event => {
    event.preventDefault();
    replayDrop.classList.remove('is-dragging');
    if (replayJob || clientJob) return;
    const files = event.dataTransfer.files;
    if (files.length !== 1) {
      replayStatus.textContent = '请一次拖入一个回放文件。';
      return;
    }
    replayFile.files = files;
    selectReplayFile(files[0]);
  });

  document.addEventListener('reflow-agent-token-change', () => {
    const token = getToken();
    if (roflFile && roflAwaitingToken && token) {
      analyzeRoflFile(roflFile);
    } else if (token !== replayToken) {
      clientJob?.abort();
      replayJob?.abort();
      replayFile.value = '';
      replayStart.value = '';
      selectReplayFile(null);
    }
    replayToken = token;
  });

  document.addEventListener('reflow-match-change', () => {
    clientJob?.abort();
    if (roflFile) return;
    replayJob?.abort();
    replayFile.value = '';
    replayStart.value = '';
    selectReplayFile(null);
  });

  replayForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (replayJob || clientJob || !replayVideo.getAttribute('src')) return;
    if (!getToken()) {
      replayStatus.textContent = '保存访问令牌后，再点击分析短片。';
      openConnectionDialog();
      return;
    }
    const job = new AbortController();
    replayJob = job;
    const analysisMoment = activeMoment;
    activeMoment = null;
    clientFields.disabled = true;
    const fields = [...replayForm.querySelectorAll('input, textarea, button')];
    fields.forEach(field => { field.disabled = true; });
    replayVideo.pause();
    replayVideo.controls = false;
    replayResults.hidden = true;
    replayStatus.textContent = '正在从本机短片提取截图…';
    let timeout;

    try {
      const duration = await replayDurationMs(job.signal);
      if (recordedSeconds && Math.abs(duration - recordedSeconds * 1000) > 1000) {
        throw new Error('录制短片的实际时长不符，请重新录制后再分析。');
      }
      const start = parseReplayTime(replayStart.value) * 1000;
      if (!Number.isFinite(start) || start + duration > 7200000) throw new Error('请输入有效的游戏时间。');
      const match = state.isDemo || (recordedSeconds && !clientMatch.checked) ? null : demoMatch;
      const frames = await captureReplayFrames(duration, start, match?.key_events || [], job.signal);
      replayVideo.currentTime = 0;
      replayVideo.controls = true;
      replayStatus.textContent = `已提取 ${frames.length} 张截图，正在核对画面和时间线…`;
      timeout = setTimeout(() => job.abort('timeout'), 120000);
      const response = await fetch('/replay/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${getToken()}` },
        body: JSON.stringify({
          question: replayQuestion.value.trim(),
          match, start_ms: start, duration_ms: duration, frames
        }),
        signal: job.signal
      });
      if (!response.ok) throw new Error(response.status === 401
        ? '访问令牌无效或过期，请重新连接。' : `回放分析请求未完成（HTTP ${response.status}）。`);
      const result = await response.json();
      if (job.signal.aborted) return;
      if (match && result.replay_ref) R.bindReplayToChat(match, 'clip', result.replay_ref);
      renderReplayResult(result, analysisMoment);
      replayStatus.textContent = result.status === 'analyzed' ? '短片分析完成。' : '';
    } catch (error) {
      if (!job.signal.aborted) replayStatus.textContent = error.message || '短片分析失败，请重试。';
      if (job.signal.reason === 'timeout') replayStatus.textContent = '短片分析超时，请重试。';
    } finally {
      clearTimeout(timeout);
      replayVideo.controls = true;
      fields.forEach(field => { field.disabled = false; });
      clientFields.disabled = false;
      replayJob = null;
    }
  });

  updateReplayMatch();
})();
