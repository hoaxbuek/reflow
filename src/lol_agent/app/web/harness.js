/*
 * Harness 评测：套件读取、任务启动、轮询进度、报告矩阵与 JSON 下载。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const { getToken, openConnectionDialog, showToast, el } = R;
  const $ = id => document.getElementById(id);

  const harnessForm = $('harnessForm');
  const harnessSuite = $('harnessSuite');
  const harnessModels = $('harnessModels');
  const harnessRunButton = $('harnessRunButton');
  const harnessProgress = $('harnessProgress');
  const harnessEmpty = $('harnessEmpty');
  const harnessStatus = $('harnessStatus');
  const harnessProgressText = $('harnessProgressText');
  const harnessProgressBar = $('harnessProgressBar');
  const harnessReport = $('harnessReport');
  const harnessMatrix = $('harnessMatrix');
  const harnessSummary = $('harnessSummary');
  const harnessFailureCount = $('harnessFailureCount');
  const harnessFailures = $('harnessFailures');
  const harnessComparison = $('harnessComparison');
  const harnessComparisonBody = $('harnessComparisonBody');
  const harnessRunLabel = harnessRunButton.querySelector('span');
  let harnessSuitesLoaded = false;
  let harnessReportData = null;
  let harnessPollTimer = null;
  let harnessEpoch = 0;

  const HARNESS_POLL_INTERVAL = 2000;
  const HARNESS_POLL_MAX_RETRIES = 5;
  const HARNESS_POLL_MAX_DELAY = 10000;

  const harnessHeaders = () => ({ 'Content-Type': 'application/json', Authorization: `Bearer ${getToken()}` });

  const harnessPercent = value => (Number.isFinite(value) ? `${Math.round(value * 100)}%` : '—');

  function harnessDuration(value) {
    if (!Number.isFinite(value)) return '—';
    return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
  }

  function setHarnessBusy(busy) {
    harnessForm.querySelectorAll('input, select, button').forEach(element => { element.disabled = busy; });
    harnessRunLabel.textContent = busy ? '运行中…' : '运行 Harness';
    harnessRunButton.classList.toggle('is-busy', busy);
  }

  function setHarnessProgress(completed, total, currentProfile, currentCase) {
    harnessEmpty.hidden = true;
    harnessProgress.hidden = false;
    const percent = total ? Math.min(100, Math.round(completed / total * 100)) : 0;
    harnessProgressBar.max = Math.max(1, total);
    harnessProgressBar.value = completed;
    harnessProgressText.textContent = `${completed} / ${total} · ${percent}%`;
    harnessStatus.textContent = currentCase
      ? `正在运行 ${currentProfile} / ${currentCase}`
      : '正在整理报告…';
  }

  async function loadHarnessSuites() {
    if (!getToken() || harnessSuitesLoaded) return;
    const epoch = harnessEpoch;
    try {
      const response = await fetch('/harness/suites', { headers: harnessHeaders() });
      if (!response.ok) return;
      const { suites } = await response.json();
      if (epoch !== harnessEpoch || !Array.isArray(suites) || !suites.length) return;
      const current = harnessSuite.value;
      harnessSuite.replaceChildren();
      suites.forEach(suite => {
        harnessSuite.append(el('option', {
          value: suite.id,
          text: `${suite.id} · ${suite.description || `${suite.cases} 条用例`}`
        }));
      });
      if (suites.some(suite => suite.id === current)) harnessSuite.value = current;
      harnessSuitesLoaded = true;
    } catch {
      /* 套件列表读取失败时保留内置选项 */
    }
  }

  function renderHarnessSummary(report) {
    const profiles = report.profiles || [];
    const evaluated = profiles.filter(profile => profile.metrics.evaluated > 0);
    const best = evaluated.length ? Math.max(...evaluated.map(profile => profile.metrics.pass_rate)) : null;
    const fastest = evaluated.length ? Math.min(...evaluated.map(profile => profile.metrics.avg_elapsed_ms)) : null;
    const cases = Math.max(0, ...profiles.map(profile => profile.metrics.cases || 0));
    const stats = [
      ['Profile', String(profiles.length), '本次比较的运行配置'],
      ['覆盖用例', String(cases), report.suite],
      ['最高通过率', harnessPercent(best), '通过数 / 已执行数'],
      ['最快平均耗时', harnessDuration(fastest), '不含跳过用例'],
    ];
    harnessSummary.replaceChildren(...stats.map(([label, value, note]) => {
      const card = el('article', { class: 'harness-stat' });
      card.append(el('span', { text: label }), el('strong', { text: value }), el('small', { text: note }));
      return card;
    }));
  }

  function renderHarnessMatrix(report) {
    harnessMatrix.replaceChildren();
    report.profiles.forEach(profile => {
      const metric = profile.metrics;
      const row = el('tr');
      const values = [
        profile.id,
        profile.model || 'deterministic',
        `${metric.passed}/${metric.evaluated}`,
        String(metric.skipped),
        metric.evaluated ? harnessPercent(metric.pass_rate) : '—',
        metric.evaluated ? harnessDuration(metric.avg_elapsed_ms) : '—',
        metric.evaluated ? harnessDuration(metric.p95_elapsed_ms) : '—',
        harnessPercent(metric.tool_success_rate),
        metric.evaluated ? harnessPercent(metric.citation_rate) : '—',
      ];
      values.forEach((value, index) => {
        const cell = el('td');
        if (index === 0) cell.append(el('strong', { text: value }));
        else if (index === 1) cell.append(el('code', { text: value }));
        else cell.textContent = value;
        if (index === 4 && metric.evaluated) cell.classList.add(metric.pass_rate === 1 ? 'is-pass' : 'is-fail');
        row.append(cell);
      });
      harnessMatrix.append(row);
    });
  }

  function renderHarnessComparison(report) {
    const baseline = report.profiles[0];
    const comparison = baseline?.metrics.evaluated ? (report.comparison || []).filter(item =>
      report.profiles.some(profile => profile.id === item.profile && profile.metrics.evaluated)
    ) : [];
    harnessComparison.hidden = !comparison.length;
    harnessComparisonBody.replaceChildren();
    comparison.forEach(item => {
      const chip = el('div', { class: 'harness-delta' });
      chip.append(el('strong', { text: item.profile }));
      chip.append(el('span', {
        class: item.pass_rate_delta >= 0 ? 'is-pass' : 'is-fail',
        text: `通过率 ${item.pass_rate_delta >= 0 ? '+' : ''}${(item.pass_rate_delta * 100).toFixed(1)} 个百分点`
      }));
      chip.append(el('span', {
        class: item.avg_elapsed_ms_delta <= 0 ? 'is-pass' : 'is-fail',
        text: `耗时 ${item.avg_elapsed_ms_delta >= 0 ? '+' : ''}${Math.round(item.avg_elapsed_ms_delta)}ms`
      }));
      harnessComparisonBody.append(chip);
    });
  }

  function renderHarnessFailures(report) {
    const failed = [];
    report.profiles.forEach(profile => {
      profile.cases.filter(item => item.status === 'failed').forEach(item => failed.push({ profile: profile.id, item }));
    });
    harnessFailureCount.textContent = String(failed.length);
    harnessFailures.replaceChildren();
    if (!failed.length) {
      harnessFailures.append(el('p', { class: 'harness-empty', text: '没有失败用例。' }));
      return;
    }
    failed.forEach(({ profile, item }) => {
      const details = el('details', { class: 'harness-failure' });
      const summary = el('summary');
      summary.append(el('strong', { text: `${profile} / ${item.id}` }));
      summary.append(el('span', { text: item.error_type || '断言未通过' }));
      const body = el('div', { class: 'harness-failure-body' });
      if (item.answer) body.append(el('p', { text: item.answer.slice(0, 320) }));
      if (item.error) body.append(el('p', { text: `${item.error_type}: ${item.error}` }));
      const checks = el('div', { class: 'harness-failure-checks' });
      Object.entries(item.checks || {}).forEach(([name, ok]) => {
        checks.append(el('span', { class: ok ? 'is-pass' : 'is-fail', text: `${name}: ${ok ? 'pass' : 'fail'}` }));
      });
      body.append(checks);
      details.append(summary, body);
      harnessFailures.append(details);
    });
  }

  function renderHarnessReport(report) {
    harnessReportData = report;
    harnessEmpty.hidden = true;
    harnessProgress.hidden = true;
    harnessReport.hidden = false;
    $('harnessReportTitle').textContent = `${String(report.suite).toUpperCase()} · Harness 报告`;
    const generated = new Date(report.generated_at);
    $('harnessReportMeta').textContent = `${report.profiles.length} 个 Profile · ${Number.isNaN(generated.getTime()) ? '生成时间未知' : generated.toLocaleString('zh-CN')}`;
    renderHarnessSummary(report);
    renderHarnessMatrix(report);
    renderHarnessComparison(report);
    renderHarnessFailures(report);
  }

  function harnessPollError(message, retryable) {
    const error = new Error(message);
    error.retryable = retryable;
    return error;
  }

  function scheduleHarnessPoll(runId, epoch, attempt, delay) {
    harnessPollTimer = setTimeout(() => pollHarnessJob(runId, epoch, attempt), delay);
  }

  async function pollHarnessJob(runId, epoch, failures = 0) {
    try {
      const response = await fetch(`/harness/runs/${runId}`, { headers: harnessHeaders() });
      const job = await response.json().catch(() => ({}));
      if (epoch !== harnessEpoch) return;
      if (!response.ok) {
        const transient = response.status === 429 || response.status === 408 || response.status >= 500;
        throw harnessPollError(job.detail || `读取 Harness 状态失败（HTTP ${response.status}）`, transient);
      }
      const progress = job.progress || {};
      setHarnessProgress(progress.completed || 0, progress.total || 0, progress.current_profile, progress.current_case);
      if (job.status === 'completed') {
        harnessStatus.textContent = '评测完成';
        setHarnessBusy(false);
        renderHarnessReport(job.report);
        showToast('Harness 评测完成');
        return;
      }
      if (job.status === 'failed') {
        throw harnessPollError(job.error || 'Harness 运行失败', false);
      }
      scheduleHarnessPoll(runId, epoch, 0, HARNESS_POLL_INTERVAL);
    } catch (error) {
      if (epoch !== harnessEpoch) return;
      if (error.retryable !== false && failures < HARNESS_POLL_MAX_RETRIES) {
        const attempt = failures + 1;
        const delay = Math.min(HARNESS_POLL_MAX_DELAY, 500 * 2 ** (attempt - 1));
        harnessStatus.textContent = `读取 Harness 状态暂时失败，正在重试（${attempt}/${HARNESS_POLL_MAX_RETRIES}）…`;
        scheduleHarnessPoll(runId, epoch, attempt, delay);
        return;
      }
      setHarnessBusy(false);
      const message = error.message || 'Harness 运行失败';
      harnessStatus.textContent = failures ? `${message}（已重试 ${failures} 次）` : message;
      showToast(harnessStatus.textContent);
    }
  }

  harnessForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (!getToken()) {
      openConnectionDialog();
      showToast('先保存访问令牌，再运行 Harness');
      return;
    }
    const profiles = [...harnessForm.querySelectorAll('.harness-check input:checked')].map(input => input.value);
    const models = harnessModels.value.split(',').map(value => value.trim()).filter(Boolean);
    if (!profiles.length && !models.length) {
      showToast('至少选择一个 Profile 或输入一个模型');
      return;
    }
    if (models.length > 2) {
      showToast('一次最多比较两个额外模型');
      return;
    }
    clearTimeout(harnessPollTimer);
    const epoch = ++harnessEpoch;
    setHarnessBusy(true);
    harnessReport.hidden = true;
    harnessEmpty.hidden = true;
    harnessProgress.hidden = false;
    harnessStatus.textContent = '正在创建评测任务…';
    harnessProgressText.textContent = '0 / 0';
    harnessProgressBar.value = 0;
    try {
      const response = await fetch('/harness/runs', {
        method: 'POST',
        headers: harnessHeaders(),
        body: JSON.stringify({ suite: harnessSuite.value, profiles, models }),
      });
      const job = await response.json().catch(() => ({}));
      if (epoch !== harnessEpoch) return;
      if (!response.ok) throw new Error(job.detail || `无法启动 Harness（HTTP ${response.status}）`);
      pollHarnessJob(job.id, epoch);
    } catch (error) {
      if (epoch !== harnessEpoch) return;
      setHarnessBusy(false);
      harnessStatus.textContent = error.message || '无法启动 Harness';
      showToast(harnessStatus.textContent);
    }
  });

  $('harnessDownload').addEventListener('click', () => {
    if (!harnessReportData) return;
    const blob = new Blob([JSON.stringify(harnessReportData, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = el('a', { href: url, download: `reflow-harness-${harnessReportData.suite}.json` });
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  });

  document.addEventListener('reflow-harness-open', loadHarnessSuites);
  document.addEventListener('reflow-agent-token-change', () => {
    harnessEpoch += 1;
    clearTimeout(harnessPollTimer);
    harnessSuitesLoaded = false;
    harnessReportData = null;
    harnessProgress.hidden = true;
    harnessReport.hidden = true;
    harnessEmpty.hidden = false;
    setHarnessBusy(false);
    if (document.body.dataset.view === 'harness') loadHarnessSuites();
  });

  if (getToken() || document.body.dataset.view === 'harness') loadHarnessSuites();
})();
