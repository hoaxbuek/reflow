/*
 * 周报：读取 /reports/weekly，展示趋势、训练目标进度与重复问题，
 * 支持导出 Markdown 和打印/存为 PDF。所有内容来自缓存证据，缺失时明确说明。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { el, signed, getToken } = R;
  const $ = id => document.getElementById(id);
  const POSITIONS = { TOP: '上单', JUNGLE: '打野', MIDDLE: '中单', BOTTOM: '下路', UTILITY: '辅助' };
  const METRIC_LABELS = { cs: '补刀差', gold: '对位经济差', deaths: '死亡数' };
  const METRIC_UNITS = { cs: '刀', gold: '金币', deaths: '次' };
  const STATUS_LABELS = { met: '达标', missed: '未达标', unavailable: '无法判断' };

  const reportNode = $('weeklyReport');
  const actions = $('weeklyActions');
  let payload = null;
  let request = null;

  function setStatus(text) {
    $('weeklyStatus').textContent = text;
  }

  function resultText(win) {
    return win === true ? '胜利' : win === false ? '失败' : '结果未知';
  }

  function trendText(key, value) {
    if (!Number.isFinite(value)) return '最近六场样本不足，暂不能比较';
    const unit = { gold_delta: '金币', cs_delta: '刀', deaths: '次' }[key];
    const better = key === 'deaths' ? value < 0 : value > 0;
    const worse = key === 'deaths' ? value > 0 : value < 0;
    const direction = better ? '改善' : worse ? '变差' : '持平';
    return `最近三场较之前三场 ${signed(value)} ${unit}（${direction}）`;
  }

  function goalRule(goal) {
    const threshold = goal.threshold ?? goal.max_deficit;
    if (goal.metric === 'deaths') return `整局死亡不超过 ${threshold} 次`;
    const label = METRIC_LABELS[goal.metric] || goal.metric;
    const unit = METRIC_UNITS[goal.metric] || '';
    return `10 分钟${label}较对位最多落后 ${threshold} ${unit}`;
  }

  function describeSample(sample) {
    if (sample.metric === 'deaths') return `整局死亡 ${sample.player_value ?? '—'} 次`;
    if (sample.delta === null || sample.delta === undefined) return sample.reason || '暂无法核对';
    const label = METRIC_LABELS[sample.metric] || '补刀差';
    return `10 分钟${label} ${sample.player_value ?? '—'} 对 ${sample.opponent_value ?? '—'}，差值 ${signed(sample.delta)}`;
  }

  function sourceChips(sources) {
    const chips = el('div', { class: 'weekly-sources' });
    (sources || []).forEach(source => chips.append(el('span', { class: 'compare-source', text: source })));
    return chips;
  }

  function render(report) {
    payload = report;
    reportNode.replaceChildren();
    reportNode.hidden = false;
    actions.hidden = !report.markdown;
    const overview = report.overview || {};
    const summary = `缓存 ${overview.games || 0} 场，已同步时间线 ${overview.verified || 0} 场`
      + `${overview.pending ? `，待同步 ${overview.pending} 场` : ''}。`;
    setStatus(report.available ? summary : (report.notices?.[0] || '暂无可缓存的近期对局。'));

    const cards = el('div', { class: 'trends-cards weekly-cards' });
    const averages = report.trends?.average || {};
    const trends = report.trends?.trend || {};
    const cardSpecs = [
      ['缓存对局', `${overview.games || 0} 场`, `可核对 ${overview.verified || 0} 场 · ${overview.wins || 0} 胜 ${overview.losses || 0} 负`],
      ['平均对位经济差', Number.isFinite(averages.gold_delta) ? signed(averages.gold_delta) : '—',
        trendText('gold_delta', trends.gold_delta)],
      ['平均补刀差', Number.isFinite(averages.cs_delta) ? signed(averages.cs_delta) : '—',
        trendText('cs_delta', trends.cs_delta)],
      ['平均死亡数', Number.isFinite(averages.deaths) ? `${averages.deaths}` : '—',
        trendText('deaths', trends.deaths)],
    ];
    cardSpecs.forEach(([label, value, note]) => {
      const card = el('article', { class: 'trends-card' });
      card.append(el('span', { class: 'trends-card-label', text: label }));
      card.append(el('strong', { text: value }));
      card.append(el('small', { text: note }));
      cards.append(card);
    });
    reportNode.append(cards);

    const trainingSection = el('section', { class: 'panel compare-section' });
    const trainingHead = el('div', { class: 'panel-head panel-head-compact' });
    const trainingTitle = el('div', { class: 'panel-head-main' });
    trainingTitle.append(el('p', { class: 'kicker', text: 'TRAINING GOAL' }));
    trainingTitle.append(el('h2', { text: '训练目标进度' }));
    trainingHead.append(trainingTitle);
    trainingSection.append(trainingHead);
    const training = report.training || {};
    if (training.goal) {
      const goal = training.goal;
      const baseline = goal.baseline || {};
      trainingSection.append(el('p', {
        class: 'training-goal',
        text: `目标：${goalRule(goal)}。基准局 ${baseline.game_id}：${describeSample({ ...baseline, metric: goal.metric })}。`,
      }));
      if (training.notice) {
        trainingSection.append(el('p', { class: 'insight-empty', text: training.notice }));
      } else {
        trainingSection.append(el('p', {
          class: 'training-status',
          text: `已确认 ${training.same_position || 0}/${training.required || 3} 场同位置对局，`
            + `核对 ${training.verified || 0} 场，其中 ${training.met || 0} 场达标。`,
        }));
        const list = el('ul', { class: 'training-list' });
        (training.matches || []).forEach(sample => {
          const item = el('li', { class: `training-item is-${sample.status}` });
          item.append(el('span', { class: 'training-game', text: sample.game_id }));
          item.append(el('span', {
            class: `training-badge is-${sample.status}`,
            text: STATUS_LABELS[sample.status] || sample.status,
          }));
          item.append(el('span', {
            class: 'training-detail',
            text: describeSample({ ...sample, metric: sample.metric || goal.metric }),
          }));
          if (sample.source) item.append(el('small', { class: 'training-source', text: sample.source }));
          list.append(item);
        });
        if (list.childElementCount) trainingSection.append(list);
      }
      if (baseline.source) trainingSection.append(el('small', { class: 'training-source', text: `基准快照 ${baseline.source}` }));
    } else {
      trainingSection.append(el('p', { class: 'insight-empty', text: '尚未设置结构化训练目标。' }));
    }
    if (training.note) {
      trainingSection.append(el('p', { class: 'training-status', text: `AI 训练备注：${training.note}` }));
    }
    reportNode.append(trainingSection);

    const weaknessSection = el('section', { class: 'panel compare-section' });
    const weaknessHead = el('div', { class: 'panel-head panel-head-compact' });
    const weaknessTitle = el('div', { class: 'panel-head-main' });
    weaknessTitle.append(el('p', { class: 'kicker', text: 'RECURRING WEAKNESSES' }));
    weaknessTitle.append(el('h2', { text: '重复出现的问题' }));
    weaknessHead.append(weaknessTitle);
    weaknessHead.append(el('span', { class: 'chip', text: `${(report.weaknesses || []).length} 条` }));
    weaknessSection.append(weaknessHead);
    if (report.weaknesses && report.weaknesses.length) {
      const list = el('ul', { class: 'compare-findings' });
      report.weaknesses.forEach(item => {
        const row = el('li', { class: 'compare-finding' });
        row.append(el('p', { class: 'compare-finding-text', text: `${item.title}：${item.text}` }));
        if (item.sources && item.sources.length) row.append(sourceChips(item.sources));
        list.append(row);
      });
      weaknessSection.append(list);
    } else {
      weaknessSection.append(el('p', { class: 'insight-empty', text: '当前缓存数据不足以识别重复问题，未生成推断。' }));
    }
    reportNode.append(weaknessSection);

    if (report.notices && report.notices.length) {
      const noticeSection = el('section', { class: 'panel compare-section' });
      const noticeHead = el('div', { class: 'panel-head panel-head-compact' });
      const noticeTitle = el('div', { class: 'panel-head-main' });
      noticeTitle.append(el('p', { class: 'kicker', text: 'DATA NOTES' }));
      noticeTitle.append(el('h2', { text: '数据说明' }));
      noticeHead.append(noticeTitle);
      noticeSection.append(noticeHead);
      const list = el('ul', { class: 'weekly-notices' });
      report.notices.forEach(notice => list.append(el('li', { text: notice })));
      noticeSection.append(list);
      reportNode.append(noticeSection);
    }

    if (report.matches && report.matches.length) {
      const listSection = el('section', { class: 'panel compare-section' });
      const listHead = el('div', { class: 'panel-head panel-head-compact' });
      const listTitle = el('div', { class: 'panel-head-main' });
      listTitle.append(el('p', { class: 'kicker', text: 'RECENT GAMES' }));
      listTitle.append(el('h2', { text: '逐局摘要' }));
      listHead.append(listTitle);
      listSection.append(listHead);
      const list = el('ul', { class: 'trends-list' });
      report.matches.forEach(match => {
        const item = el('li', { class: `trends-row${match.available ? '' : ' is-pending'}` });
        item.append(el('strong', { class: 'trends-game', text: match.game_id }));
        item.append(el('span', {
          class: 'trends-champion',
          text: match.champion_id ? R.championById(match.champion_id).name : '未知英雄',
        }));
        item.append(el('span', {
          class: `trends-result${match.win === true ? ' is-win' : match.win === false ? ' is-loss' : ''}`,
          text: resultText(match.win),
        }));
        if (match.available) {
          item.append(el('span', { class: 'trends-metric', text: `经济 ${signed(match.gold_delta)}` }));
          item.append(el('span', { class: 'trends-metric', text: `补刀 ${signed(match.cs_delta)}` }));
          item.append(el('span', {
            class: 'trends-metric',
            text: `死亡 ${Number.isFinite(match.deaths) ? match.deaths : '—'}`,
          }));
        } else {
          item.append(el('span', { class: 'trends-metric', text: match.reason || '待同步' }));
        }
        list.append(item);
      });
      listSection.append(list);
      reportNode.append(listSection);
    }

    if (report.markdown) {
      const details = el('details', { class: 'panel compare-evidence' });
      details.append(el('summary', { text: 'Markdown 预览' }));
      details.append(el('pre', { class: 'weekly-markdown', text: report.markdown }));
      reportNode.append(details);
    }
  }

  function clear() {
    payload = null;
    reportNode.replaceChildren();
    reportNode.hidden = true;
    actions.hidden = true;
  }

  function resetConnection() {
    request?.abort();
    request = null;
    clear();
    setStatus(getToken() ? '正在生成基于缓存对局的周报…' : '连接 Agent 后可生成基于缓存对局的周报。');
  }

  async function load() {
    const token = getToken();
    if (!token) {
      resetConnection();
      return;
    }
    request?.abort();
    const controller = new AbortController();
    request = controller;
    setStatus('正在读取缓存战绩和时间线…');
    try {
      const response = await fetch('/reports/weekly?limit=10', {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal,
        cache: 'no-store',
      });
      const data = await response.json().catch(() => ({}));
      if (controller.signal.aborted || token !== getToken()) return;
      if (!response.ok) throw new Error(data.detail || `周报读取失败（HTTP ${response.status}）`);
      render(data);
    } catch (error) {
      if (!controller.signal.aborted && token === getToken()) {
        setStatus(error.message);
      }
    } finally {
      if (request === controller) request = null;
    }
  }

  $('weeklyRefresh').addEventListener('click', () => void load());
  $('weeklyExport').addEventListener('click', () => {
    if (!payload?.markdown) return;
    const blob = new Blob([payload.markdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = el('a', { href: url, download: 'reflow-weekly-report.md' });
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    R.showToast('周报已导出为 Markdown');
  });
  $('weeklyPrint').addEventListener('click', () => window.print());
  document.addEventListener('reflow-view', event => {
    if (event.detail?.view === 'weekly') {
      if (getToken()) void load();
      else resetConnection();
    }
  });
  document.addEventListener('reflow-agent-token-change', () => {
    resetConnection();
    if (document.body.dataset.view === 'weekly' && getToken()) void load();
  });

  resetConnection();
  if (document.body.dataset.view === 'weekly' && getToken()) void load();
})();
