/*
 * 训练目标：读取进度、以当前对局为基准写入、结束目标。
 * 支持补刀差（cs）、对位经济差（gold）和死亡数（deaths）三种指标。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { state, demoMatch, getToken, el } = R;
  const $ = id => document.getElementById(id);

  const form = $('csGoalForm');
  const save = $('csGoalSave');
  const end = $('csGoalDelete');
  const status = $('csGoalStatus');
  const result = $('csGoalResult');
  const metricSelect = $('csGoalMetric');
  const thresholdInput = $('csGoalDeficit');
  const thresholdLabel = $('csGoalThresholdLabel');
  const thresholdUnit = $('csGoalThresholdUnit');
  const positions = { TOP: '上路', JUNGLE: '打野', MIDDLE: '中路', BOTTOM: '下路', UTILITY: '辅助' };
  const labels = { met: '达标', missed: '未达标', unavailable: '无法判断' };
  const endpoint = '/training/goal';

  // 每种指标的阈值语义、单位和默认值。
  const METRICS = {
    cs: { label: '补刀差', unit: '刀', hint: '最多落后', min: 0, max: 200, step: 1, value: 10, unitText: '刀' },
    gold: { label: '对位经济差', unit: '金币', hint: '最多落后', min: 0, max: 20000, step: 100, value: 1000, unitText: '金币' },
    deaths: { label: '死亡数', unit: '次', hint: '整局不超过', min: 0, max: 30, step: 1, value: 3, unitText: '次' }
  };

  let pending = null;
  let writing = false;
  let shouldRefresh = false;

  function metricOf(goalOrRequest) {
    return METRICS[goalOrRequest?.metric] || METRICS.cs;
  }

  function syncThresholdInput({ reset = false } = {}) {
    const spec = metricOf({ metric: metricSelect.value });
    thresholdLabel.textContent = spec.hint;
    thresholdUnit.textContent = spec.unitText;
    thresholdInput.min = String(spec.min);
    thresholdInput.max = String(spec.max);
    thresholdInput.step = String(spec.step);
    if (reset) thresholdInput.value = String(spec.value);
  }

  function updateControls() {
    save.disabled = writing || !getToken() || state.isDemo;
    end.disabled = writing;
  }

  function describe(sample, spec) {
    if (sample.metric === 'deaths') return `整局死亡 ${sample.player_value} 次`;
    if (sample.delta === null || sample.delta === undefined) return sample.reason || '暂无法核对';
    const verb = sample.metric === 'gold' ? '经济' : '补刀';
    return `${verb} ${sample.player_value} 对 ${sample.opponent_value}，差值 ${sample.delta}`;
  }

  function render(progress) {
    const goal = progress.goal;
    result.replaceChildren();
    result.hidden = end.hidden = !goal;
    shouldRefresh = Boolean(goal && !progress.notice && progress.same_position !== progress.required);
    if (!goal) {
      status.textContent = '暂无目标。选中一场真实对局后可以设置。';
      return;
    }
    const spec = metricOf(goal);
    const position = positions[goal.baseline.position] || '';
    status.textContent = progress.notice || `${position}已纳入 ${progress.same_position}/${progress.required} 局，${progress.verified || 0} 局可判断，${progress.met || 0} 局达标。`;
    if (progress.unknown_times) status.textContent += `另有 ${progress.unknown_times} 局缺少开局时间，未纳入排序。`;

    const threshold = goal.threshold ?? goal.max_deficit;
    const rule = goal.metric === 'deaths'
      ? `整局死亡 ≤ ${threshold} 次`
      : `10 分钟${spec.label} ≥ −${threshold} ${spec.unitText}`;
    result.append(el('p', {
      class: 'training-goal',
      text: `目标：${rule}。基准局 ${goal.baseline.game_id}：${describe(goal.baseline, spec)}。`
    }));
    if (goal.baseline.source) result.append(el('small', { class: 'training-source', text: goal.baseline.source }));

    const list = el('ul', { class: 'training-list' });
    for (const match of progress.matches) {
      const item = el('li', { class: `training-item is-${match.status}` });
      item.append(el('span', { class: 'training-game', text: match.game_id }));
      item.append(el('span', { class: `training-badge is-${match.status}`, text: labels[match.status] || match.status }));
      item.append(el('span', { class: 'training-detail', text: describe(match, spec) }));
      if (match.source) item.append(el('small', { class: 'training-source', text: match.source }));
      list.append(item);
    }
    if (list.childElementCount) result.append(list);
  }

  async function refresh() {
    updateControls();
    const token = getToken();
    if (!token || writing || pending) return;
    const controller = new AbortController();
    pending = controller;
    try {
      const response = await fetch(endpoint, {
        headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store',
        signal: controller.signal,
      });
      const payload = await response.json();
      if (token !== getToken() || controller.signal.aborted) return;
      if (!response.ok) throw new Error(payload.detail || '无法读取训练进度');
      render(payload);
      if (payload.goal) {
        metricSelect.value = payload.goal.metric || 'cs';
        syncThresholdInput();
        thresholdInput.value = String(payload.goal.threshold ?? payload.goal.max_deficit ?? '');
      }
    } catch (error) {
      if (!controller.signal.aborted && token === getToken()) status.textContent = error.message;
    } finally {
      if (pending === controller) pending = null;
    }
  }

  async function write(method, body) {
    const token = getToken();
    if (!token || writing) return;
    pending?.abort();
    pending = null;
    writing = true;
    updateControls();
    try {
      const response = await fetch(endpoint, {
        method,
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || '无法更新训练目标');
      }
    } catch (error) {
      if (token === getToken()) status.textContent = error.message;
      return;
    } finally {
      writing = false;
      updateControls();
    }
    await refresh();
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (state.isDemo) return;
    write('POST', {
      game_id: String(demoMatch.match_id),
      metric: metricSelect.value,
      threshold: Number(thresholdInput.value)
    });
  });
  metricSelect.addEventListener('change', () => syncThresholdInput({ reset: true }));
  end.addEventListener('click', () => write('DELETE'));
  document.addEventListener('reflow-match-change', updateControls);
  document.addEventListener('reflow-history-refresh', refresh);
  document.addEventListener('reflow-agent-token-change', () => {
    pending?.abort();
    pending = null;
    render({ goal: null, matches: [] });
    refresh();
  });
  setInterval(() => {
    if (shouldRefresh && !document.hidden) refresh();
  }, 60000);
  syncThresholdInput();
  updateControls();
  refresh();
})();
