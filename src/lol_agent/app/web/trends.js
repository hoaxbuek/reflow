/*
 * 多局趋势页：读取最近 N 局的 10 分钟对位差、补刀差和死亡数，
 * 画成逐局柱状图并给出最近三场相对之前的均值变化。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { el, signed, number } = R;
  const $ = id => document.getElementById(id);
  const SVG_NS = 'http://www.w3.org/2000/svg';

  const svgEl = (tag, attributes = {}, text) => {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attributes).forEach(([key, value]) => node.setAttribute(key, value));
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const CHARTS = {
    gold: { id: 'trendsGoldChart', key: 'gold_delta', label: '对位差', unit: '金币', signed: true },
    cs: { id: 'trendsCsChart', key: 'cs_delta', label: '补刀差', unit: '刀', signed: true },
    deaths: { id: 'trendsDeathChart', key: 'deaths', label: '死亡数', unit: '次', signed: false }
  };

  let request = null;
  let payload = null;

  const EMPTY_TRENDS = {
    count: 0,
    verified: 0,
    matches: [],
    series: { gold_delta: [], cs_delta: [], deaths: [] },
    average: {},
    trend: {}
  };

  // 没有令牌时展示标明来源的合成数据。
  const DEMO_TRENDS = (() => {
    const games = [
      ['DEMO-CN-121', -780, -22, 6], ['DEMO-CN-122', -520, -14, 5], ['DEMO-CN-123', -640, -18, 7],
      ['DEMO-CN-124', -310, -9, 4], ['DEMO-CN-125', -240, -6, 3], ['DEMO-CN-126', -410, -12, 2],
      ['DEMO-CN-127', -160, -4, 3], ['DEMO-CN-128', -90, -1, 2]
    ];
    const matches = games.map(([gameId, gold, cs, deaths], index) => ({
      game_id: gameId,
      champion_id: index % 2 ? 157 : 103,
      win: index % 3 !== 1,
      position: 'MIDDLE',
      available: true,
      gold_delta: gold,
      cs_delta: cs,
      deaths,
      source: `${gameId}@10m`
    }));
    const series = {
      gold_delta: matches.map(match => match.gold_delta),
      cs_delta: matches.map(match => match.cs_delta),
      deaths: matches.map(match => match.deaths)
    };
    return {
      count: matches.length,
      verified: matches.length,
      pending: 0,
      matches,
      series,
      average: { gold_delta: -394, cs_delta: -10.5, deaths: 4 },
      trend: { gold_delta: 400, cs_delta: 11.5, deaths: -1.7 },
      demo: true
    };
  })();

  /* ------------------------------------------------------------------ *
   * 图表
   * ------------------------------------------------------------------ */

  function drawChart(spec, values) {
    const svg = $(spec.id);
    if (!svg) return;
    const width = Math.max(240, Math.round(svg.getBoundingClientRect().width || svg.parentElement?.clientWidth || 320));
    const height = 132;
    const margin = { top: 12, right: 8, bottom: 18, left: 34 };
    svg.replaceChildren();
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

    const usable = values.filter(Number.isFinite);
    if (!usable.length) {
      svg.append(svgEl('text', { x: width / 2, y: height / 2, 'text-anchor': 'middle', class: 'chart-axis-label' }, '暂无可用数据'));
      return;
    }
    const plotWidth = width - margin.left - margin.right;
    const plotHeight = height - margin.top - margin.bottom;
    const symmetric = spec.signed;
    const peak = Math.max(1, ...usable.map(value => Math.abs(value)));
    const yMax = peak;
    const yMin = symmetric ? -peak : 0;
    const y = value => margin.top + (yMax - value) * plotHeight / (yMax - yMin);
    const slot = plotWidth / Math.max(1, values.length);
    const barWidth = Math.max(4, slot * 0.56);

    // 零轴：有符号指标画中线，无符号指标画底线。
    const baseline = 0;
    svg.append(svgEl('line', {
      x1: margin.left, x2: width - margin.right, y1: y(baseline), y2: y(baseline),
      class: symmetric ? 'chart-zero' : 'chart-grid'
    }));
    svg.append(svgEl('text', {
      x: margin.left - 6, y: margin.top + 8, 'text-anchor': 'end', class: 'chart-axis-label'
    }, spec.signed ? signed(Math.round(yMax)) : String(Math.round(yMax))));

    values.forEach((value, index) => {
      const x = margin.left + slot * index + (slot - barWidth) / 2;
      if (!Number.isFinite(value)) {
        svg.append(svgEl('text', {
          x: x + barWidth / 2, y: height - margin.bottom - 4, 'text-anchor': 'middle', class: 'chart-axis-label'
        }, '–'));
        return;
      }
      const top = Math.min(y(baseline), y(value));
      const barHeight = Math.max(1.6, Math.abs(y(baseline) - y(value)));
      const positive = value >= 0;
      svg.append(svgEl('rect', {
        x, y: top, width: barWidth, height: barHeight, rx: 2,
        class: spec.signed
          ? (positive ? 'chart-delta-bar-positive' : 'chart-delta-bar-negative')
          : 'chart-bar-plain'
      }));
      svg.append(svgEl('title', {}, `${index + 1} 局 · ${spec.label} ${spec.signed ? signed(value) : value} ${spec.unit}`));
    });
  }

  function drawAll(data) {
    drawChart(CHARTS.gold, data.series.gold_delta);
    drawChart(CHARTS.cs, data.series.cs_delta);
    drawChart(CHARTS.deaths, data.series.deaths);
  }

  /* ------------------------------------------------------------------ *
   * 渲染
   * ------------------------------------------------------------------ */

  function trendText(value, spec) {
    if (!Number.isFinite(value)) return '最近六场数据不足，暂不能比较';
    const better = spec.signed ? value > 0 : value < 0;
    const worse = spec.signed ? value < 0 : value > 0;
    const amount = Math.abs(value);
    const rounded = Number.isInteger(amount) ? amount : amount.toFixed(1);
    if (!better && !worse) return '最近三场与之前持平';
    return `最近三场均值${better ? '优于' : '差于'}之前 ${rounded} ${spec.unit}`;
  }

  function render(data) {
    payload = data;
    const demo = Boolean(data.demo);
    let status = '客户端没有返回近期对局。';
    if (demo) {
      status = '当前为合成演示趋势，连接 Agent 后自动读取真实对局。';
    } else if (data.count) {
      status = `共读取 ${data.count} 局，其中 ${data.verified} 局有可核对的 10 分钟快照${data.pending ? `，${data.pending} 局待同步时间线` : ''}。`;
    }
    $('trendsStatus').textContent = status;
    $('trendsCount').textContent = `${data.verified}/${data.count} 局`;

    // 汇总卡片
    const cards = $('trendsCards');
    cards.replaceChildren();
    const specs = [CHARTS.gold, CHARTS.cs, CHARTS.deaths];
    specs.forEach(spec => {
      const average = data.average[spec.key];
      const trend = data.trend[spec.key];
      const card = el('article', { class: 'trends-card' });
      card.append(el('span', { class: 'trends-card-label', text: `平均${spec.label}` }));
      card.append(el('strong', {
        text: Number.isFinite(average) ? `${spec.signed ? signed(average) : average}` : '—'
      }));
      card.append(el('small', { text: `${spec.unit} · ${trendText(trend, spec)}` }));
      cards.append(card);
    });

    drawAll(data);

    // 逐局明细
    const list = $('trendsList');
    list.replaceChildren();
    data.matches.forEach((match, index) => {
      const row = el('li', { class: `trends-row${match.available ? '' : ' is-pending'}` });
      row.append(el('span', { class: 'trends-index', text: String(index + 1) }));
      const champion = R.championById(match.champion_id);
      row.append(el('strong', { class: 'trends-game', text: match.game_id }));
      row.append(el('span', { class: 'trends-champion', text: champion.name }));
      row.append(el('span', {
        class: `trends-result${match.win === true ? ' is-win' : match.win === false ? ' is-loss' : ''}`,
        text: match.win === true ? '胜利' : match.win === false ? '失败' : '结果未知'
      }));
      if (match.available) {
        row.append(el('span', { class: 'trends-metric', text: `经济 ${Number.isFinite(match.gold_delta) ? signed(match.gold_delta) : '—'}` }));
        row.append(el('span', { class: 'trends-metric', text: `补刀 ${Number.isFinite(match.cs_delta) ? signed(match.cs_delta) : '—'}` }));
        row.append(el('span', { class: 'trends-metric', text: `死亡 ${Number.isFinite(match.deaths) ? match.deaths : '—'}` }));
      } else {
        row.append(el('span', { class: 'trends-metric', text: match.reason || '待同步' }));
      }
      row.append(el('button', {
        class: 'link-button', type: 'button', text: '查看这局',
        dataset: { gameId: String(match.game_id) }
      }));
      list.append(row);
    });
    if (!list.childElementCount) {
      list.append(el('li', { class: 'insight-empty', text: '还没有可展示的对局。' }));
    }
  }

  /* ------------------------------------------------------------------ *
   * 数据加载
   * ------------------------------------------------------------------ */

  async function load() {
    const token = R.getToken();
    request?.abort();
    request = null;
    if (!token) {
      render(DEMO_TRENDS);
      return;
    }
    const controller = new AbortController();
    request = controller;
    $('trendsStatus').textContent = '正在读取最近对局的时间线…';
    try {
      const response = await fetch('/trends?limit=20', {
        headers: { Authorization: `Bearer ${token}` }, signal: controller.signal, cache: 'no-store'
      });
      const data = await response.json().catch(() => ({}));
      if (controller.signal.aborted || token !== R.getToken()) return;
      if (!response.ok) throw new Error(data.detail || `趋势读取失败（HTTP ${response.status}）`);
      if (!Number.isInteger(data.count) || data.count < 0) throw new Error('趋势接口返回的数据格式不正确。');
      render(data.count ? data : EMPTY_TRENDS);
    } catch (error) {
      if (!controller.signal.aborted && token === R.getToken()) {
        $('trendsStatus').textContent = error.message;
      }
    } finally {
      if (request === controller) request = null;
    }
  }

  function open() {
    requestAnimationFrame(() => drawAll(payload));
    if (R.getToken() && !request) void load();
  }

  function resetConnection() {
    request?.abort();
    request = null;
    render(R.getToken() ? EMPTY_TRENDS : DEMO_TRENDS);
    if (document.body.dataset.view === 'trends') open();
  }

  /* ------------------------------------------------------------------ *
   * 绑定
   * ------------------------------------------------------------------ */

  $('trendsRefresh').addEventListener('click', load);

  $('trendsList').addEventListener('click', event => {
    const button = event.target.closest('button[data-game-id]');
    if (!button) return;
    const gameId = button.dataset.gameId;
    document.dispatchEvent(new CustomEvent('reflow-open-game', { detail: { gameId } }));
  });

  document.addEventListener('reflow-view', event => {
    if (event.detail?.view === 'trends') open();
  });
  document.addEventListener('reflow-agent-token-change', resetConnection);

  document.addEventListener('reflow-match-change', () => {
    if (document.body.dataset.view === 'trends' && payload) requestAnimationFrame(() => drawAll(payload));
  });

  window.addEventListener('resize', () => {
    if (payload && document.body.dataset.view === 'trends') drawAll(payload);
  });

  resetConnection();
})();
