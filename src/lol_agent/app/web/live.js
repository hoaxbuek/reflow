/*
 * 实时对局伴侣：仅在已连接 Agent 且本机 League Client 处于对局中时显示，
 * 读取 /client/live 的脱敏摘要并按固定间隔轮询；离线或未开局时静默隐藏，不弹提示。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { el, clock, number, state, getToken } = R;
  const $ = id => document.getElementById(id);

  const LIVE_POLL_MS = 10000;
  const POSITION_LABELS = { TOP: '上单', JUNGLE: '打野', MIDDLE: '中单', BOTTOM: '射手', UTILITY: '辅助' };
  const SIDE_LABELS = { ORDER: '蓝方', CHAOS: '红方' };

  let generation = 0;
  let requestController = null;
  let pollTimer = null;

  function hideBanner() {
    const banner = $('liveCompanion');
    if (banner) banner.hidden = true;
  }

  function stopPolling() {
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function schedulePolling() {
    stopPolling();
    pollTimer = setTimeout(() => {
      pollTimer = null;
      void refreshLive();
    }, LIVE_POLL_MS);
  }

  function objectiveSummary(side) {
    if (!side) return '—';
    return `小龙 ${side.dragons ?? 0} · 先锋 ${side.heralds ?? 0} · 大龙 ${side.barons ?? 0} · 推塔 ${side.turrets ?? 0}`;
  }

  function renderLive(data) {
    const banner = $('liveCompanion');
    if (!banner) return;
    const player = data.player || {};
    const team = data.team || {};
    const objectives = data.objectives || {};
    const queue = data.queue || {};
    const champion = data.champion?.name || '未知英雄';
    const teamLabel = team.label || SIDE_LABELS[player.team] || '—';
    const position = POSITION_LABELS[player.position] || '';
    $('livePhase').textContent = data.phase === 'InProgress' ? '进行中 / In game' : (data.phase || '进行中');
    $('liveSource').textContent = data.source === 'lcu' ? 'LCU' : (data.source || 'LCU');
    $('liveChampion').textContent = champion;
    $('liveMeta').textContent = [queue.name || '实时对局', position, data.stale ? '缓存快照' : null]
      .filter(Boolean).join(' · ');
    $('liveTime').textContent = clock(Math.round((data.game_time_seconds || 0) * 1000));
    $('liveKda').textContent = [player.kills, player.deaths, player.assists]
      .map(value => (Number.isFinite(value) ? value : '—')).join(' / ');
    $('liveCs').textContent = Number.isFinite(player.cs) ? number(player.cs) : '—';
    $('liveGold').textContent = Number.isFinite(player.gold) ? number(player.gold) : '—';
    $('liveLevel').textContent = Number.isFinite(player.level) ? `${player.level} 级` : '—';
    $('liveTeam').textContent = Number.isFinite(team.kills)
      ? `${teamLabel} ${team.kills}/${team.deaths}/${team.assists}` : teamLabel;
    const objectiveBox = $('liveObjectives');
    if (objectiveBox) {
      const order = objectives.ORDER || {};
      const chaos = objectives.CHAOS || {};
      objectiveBox.replaceChildren(
        el('span', { class: 'live-objective-side', text: `蓝方：${objectiveSummary(order)}` }),
        el('span', { class: 'live-objective-side', text: `红方：${objectiveSummary(chaos)}` })
      );
    }
    $('liveNote').textContent = `${data.message || '数据来自本机客户端，仅显示当前对局摘要。'} 每 ${LIVE_POLL_MS / 1000} 秒刷新，离线或未开局时自动隐藏。`;
    banner.hidden = false;
  }

  async function refreshLive() {
    const token = getToken();
    if (!token || state.readOnly || document.hidden) {
      hideBanner();
      stopPolling();
      return;
    }
    const current = ++generation;
    requestController?.abort();
    const controller = new AbortController();
    requestController = controller;
    try {
      const response = await fetch('/client/live', {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal,
        cache: 'no-store'
      });
      const data = await response.json().catch(() => ({}));
      if (current !== generation || token !== getToken() || controller.signal.aborted) return;
      if (!response.ok || !data.available || !data.in_game) {
        hideBanner();
        stopPolling();
        return;
      }
      renderLive(data);
      schedulePolling();
    } catch {
      // 离线、断网或请求被取消时静默降级为隐藏，不打扰用户。
      if (current === generation && !controller.signal.aborted) {
        hideBanner();
        stopPolling();
      }
    }
  }

  function restartLive() {
    generation += 1;
    requestController?.abort();
    requestController = null;
    stopPolling();
    hideBanner();
    void refreshLive();
  }

  document.addEventListener('reflow-agent-token-change', restartLive);
  window.addEventListener('focus', () => {
    if (getToken() && !state.readOnly && !document.hidden && pollTimer === null) void refreshLive();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      generation += 1;
      requestController?.abort();
      stopPolling();
    } else if (getToken() && !state.readOnly) {
      void refreshLive();
    }
  });

  R.live = { refresh: refreshLive, stop: () => { stopPolling(); hideBanner(); } };
  void refreshLive();
})();
