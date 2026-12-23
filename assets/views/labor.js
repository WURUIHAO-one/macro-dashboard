/* ==========================================================================
   VIEW 4: Labor & Wages (#labor)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  ICONS,
  isSeriesAvailable,
  getSeries,
  getUnavailableHint,
  renderSeriesValue,
  inferDecimals,
  formatSeriesDelta,
  buildObjectiveTag,
  renderProvenanceBadge,
  readingGuideHTML
} from '../core.js';

const { isNum, toNum, escapeHtml, formatValue, formatSignedDelta } = C;

export function renderLaborView(root) {
  const lab = state.data.labor || {};
  const icsa = getSeries('labor', 'ICSA');
  const ccsa = getSeries('labor', 'CCSA');
  const jolts = getSeries('labor', 'JTSJOL');
  const nfp = getSeries('labor', 'NFP_PAYROLLS');
  const unrate = getSeries('labor', 'UNRATE');
  const ahe = getSeries('labor', 'AHE_YOY');
  const sahm = getSeries('labor', 'SAHMREALTIME');
  const eci = getSeries('labor', 'ECI_YOY');

  const sahmVal = isSeriesAvailable(sahm) ? toNum(sahm.latest.value) : null;
  const sahmBadge = sahmVal === null
    ? '<span class="status-stamp">待同步萨姆规则序列</span>'
    : sahmVal >= 0.5
      ? `<span class="status-stamp is-hot tabular">${escapeHtml(formatSignedDelta(sahmVal, 'pp', 2))} · 触及 0.50pp 历史衰退预警线</span>`
      : `<span class="status-stamp is-cool tabular">${escapeHtml(formatSignedDelta(sahmVal, 'pp', 2))} · 低于 0.50pp 预警线 (${formatSignedDelta(sahmVal - 0.5, 'pp', 2)})</span>`;

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">就业与工资</h2>' +
    '<p class="view-lead">遵循「周度高频领先（初请 ICSA + 续请 CCSA）→ 月度同步（非农/失业率/时薪）→ 萨姆规则衰退红线」监测顺序；滞后季度 ECI 默认收于次级深度区。</p>' +
    '</div>' +
    '</div>' +

    // Top 4-Col Broadsheet Strip
    '<section class="editorial-section">' +
    '<div class="broadsheet-4col">' +
    renderLaborKpiCol('周度初请 & 续请失业金', 'ICSA / CCSA 高频拐点', icsa, ccsa, '周度续请 CCSA') +
    renderLaborKpiCol('JOLTS 职位空缺', '劳动力需求热度', jolts) +
    renderLaborKpiCol('非农新增就业 NFP', '月度同步核心', nfp) +
    renderLaborKpiCol('失业率 & 时薪同比', 'UNRATE / AHE YoY', unrate, ahe, '平均时薪同比 AHE') +
    '</div>' +
    '</section>' +

    // Leading Signals Trio (ICSA + CCSA + JOLTS)
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">领先指标：高频裁员流入、续请滞留与企业招聘需求</h3>' +
    '<span class="section-meta">领先非农与失业率拐点 · ICSA / CCSA / JOLTS</span>' +
    '</div>' +
    '<div class="split-3col">' +
    '<div class="data-sheet">' +
    '<h4 class="sheet-title">周度初请失业金（ICSA）</h4>' +
    readingGuideHTML('每周四发布，是劳动力市场边际裁员最快的高频信号；持续抬升往往先于月度失业率跳升。') +
    '<div class="chart-host" id="chart-labor-icsa"></div>' +
    '</div>' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<h4 class="sheet-title">周度续请失业金（CCSA）</h4>' +
    '<span class="status-stamp is-' + buildObjectiveTag(ccsa).tone + '">' + escapeHtml(isSeriesAvailable(ccsa) ? formatValue(ccsa.latest.value, 'K', 0) : '待 FRED Key') + '</span>' +
    '</div>' +
    readingGuideHTML('续请人数衡量失业者找到新工作的耗时：若初请低位但续请持续攀升，说明企业冻结招聘、再就业难度加大。') +
    '<div class="chart-host" id="chart-labor-ccsa"></div>' +
    '</div>' +
    '<div class="data-sheet">' +
    '<h4 class="sheet-title">JOLTS 职位空缺（JTSJOL）</h4>' +
    readingGuideHTML('衡量企业用工需求松紧；空缺回落先压缩岗位冗余，随后才向实际裁员与工资增速传导。') +
    '<div class="chart-host" id="chart-labor-jolts"></div>' +
    '</div>' +
    '</div>' +
    '</section>' +

    // Coincident NFP/UNRATE/AHE + Sahm Rule Dedicated Chart
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">同步读数与萨姆规则预警线</h3>' +
    '<span class="section-meta">核心月度就业与衰退阈值对照</span>' +
    '</div>' +
    '<div class="split-equal">' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<h4 class="sheet-title">月度就业与工资主序列</h4>' +
    '<div class="segmented-control" id="labor-tab-ctrl">' +
    '<button type="button" class="seg-btn' + (state.laborChartTab === 'nfp' ? ' is-active' : '') + '" data-lab-tab="nfp">非农新增</button>' +
    '<button type="button" class="seg-btn' + (state.laborChartTab === 'unrate' ? ' is-active' : '') + '" data-lab-tab="unrate">失业率</button>' +
    '<button type="button" class="seg-btn' + (state.laborChartTab === 'ahe' ? ' is-active' : '') + '" data-lab-tab="ahe">时薪同比</button>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('非农新增与失业率共同决定就业端是否软着陆，平均时薪同比（AHE）直接牵动核心服务通胀粘性。') +
    '<div class="chart-host" id="chart-labor-main"></div>' +
    '</div>' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<h4 class="sheet-title">萨姆规则实时衰退指标（SAHMREALTIME）</h4>' +
    sahmBadge +
    '</div>' +
    readingGuideHTML('当失业率 3 个月移动均值较过去 12 个月低点抬升 ≥ 0.50 个百分点时，历史上均对应美国经济衰退起点。') +
    '<div class="chart-host" id="chart-labor-sahm"></div>' +
    '</div>' +
    '</div>' +
    '</section>' +

    // Secondary Collapsible Depth Zone: Quarterly ECI (Collapsed by default!)
    '<details class="secondary-depth">' +
    '<summary>' +
    '<div class="depth-summary-left">' +
    '<span class="depth-title">季度雇佣成本指数（ECI）深度明细</span>' +
    '<span class="depth-tag">季度滞后项 · 默认折叠降权</span>' +
    '<span class="metric-label-sub tabular">最新同比：' + (isSeriesAvailable(eci) ? formatValue(eci.latest.value, '%', 1) : 'N/A') + '</span>' +
    '</div>' +
    '<span class="depth-summary-right">展开查看 ' + ICONS.chevronDown + '</span>' +
    '</summary>' +
    '<div class="secondary-depth-body">' +
    readingGuideHTML('ECI 按季度发布且覆盖福利与固定岗位结构，较月度时薪更能排除行业结构变动噪音，是联储评估工资—通胀螺旋的滞后确认指标。') +
    '<div class="chart-host" id="chart-labor-eci"></div>' +
    renderEciDetailTableHTML(lab.eci_detail) +
    '</div>' +
    '</details>';

  // Bind & Draw
  const labCtrl = document.getElementById('labor-tab-ctrl');
  if (labCtrl) {
    labCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-lab-tab]');
      if (!btn) return;
      state.laborChartTab = btn.dataset.labTab;
      labCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      drawLaborMainChart(nfp, unrate, ahe);
    });
  }

  C.renderLineChart(document.getElementById('chart-labor-icsa'), {
    windowKey: state.timeWindow,
    height: 235,
    series: [{ key: 'ICSA', name: '初请失业金 ICSA', data: icsa ? icsa.history : [], color: C.COLORS.navy, area: true, unit: (icsa && icsa.unit) || 'K', decimals: 0 }],
    thresholds: icsa && Array.isArray(icsa.thresholds) ? icsa.thresholds : [],
    emptyTitle: '周度初请失业金（ICSA）暂缺',
    emptySub: getUnavailableHint(icsa)
  });

  C.renderLineChart(document.getElementById('chart-labor-ccsa'), {
    windowKey: state.timeWindow,
    height: 235,
    series: [{ key: 'CCSA', name: '续请失业金 CCSA', data: ccsa ? ccsa.history : [], color: C.COLORS.vermilion, area: true, unit: (ccsa && ccsa.unit) || 'K', decimals: 0 }],
    thresholds: ccsa && Array.isArray(ccsa.thresholds) ? ccsa.thresholds : [],
    emptyTitle: '周度续请失业金（CCSA）暂缺',
    emptySub: getUnavailableHint(ccsa)
  });

  C.renderLineChart(document.getElementById('chart-labor-jolts'), {
    windowKey: state.timeWindow,
    height: 235,
    series: [{ key: 'JTSJOL', name: 'JOLTS 职位空缺', data: jolts ? jolts.history : [], color: C.COLORS.ochre, area: true, unit: (jolts && jolts.unit) || 'K', decimals: 0 }]
  });

  drawLaborMainChart(nfp, unrate, ahe);

  C.renderLineChart(document.getElementById('chart-labor-sahm'), {
    windowKey: state.timeWindow,
    height: 235,
    leftUnit: 'pp',
    leftDecimals: 2,
    includeZero: true,
    thresholds: [{ value: 0.50, label: '0.50pp 萨姆衰退预警红线', tone: 'hot' }],
    series: [{ key: 'SAHMREALTIME', name: '萨姆规则指标', data: sahm ? sahm.history : [], color: C.COLORS.vermilion, area: true, unit: 'pp', decimals: 2 }]
  });

  // Draw ECI chart when details opened (and once initially)
  const eciDetails = root.querySelector('.secondary-depth');
  const drawEci = () => {
    const eciHost = document.getElementById('chart-labor-eci');
    if (eciHost) {
      C.renderLineChart(eciHost, {
        windowKey: state.timeWindow,
        height: 210,
        leftUnit: '%',
        leftDecimals: 1,
        series: [{ key: 'ECI_YOY', name: 'ECI 雇佣成本同比', data: eci ? eci.history : [], color: C.COLORS.navy, unit: '%', decimals: 1 }]
      });
    }
  };
  if (eciDetails) {
    eciDetails.addEventListener('toggle', () => {
      if (eciDetails.open) drawEci();
    });
  }
}

function renderLaborKpiCol(title, sub, s, extraS, extraLabel) {
  const tag = buildObjectiveTag(s);
  const valStr = isSeriesAvailable(s) ? formatValue(s.latest.value, s.unit || '', inferDecimals(s)) : 'N/A';
  const dStr = formatSeriesDelta(s);
  const extraHtml = extraS
    ? '<div class="sub-metrics"><div class="sub-metric-row"><span class="sub-metric-k">' + escapeHtml(extraLabel || '辅助指标') + '</span><span class="sub-metric-v tabular">' + renderSeriesValue(extraS) + '</span></div></div>'
    : '<div class="sub-metrics"><div class="sub-metric-row"><span class="sub-metric-k">最新观测期</span><span class="sub-metric-v tabular">' + escapeHtml((s && s.latest && s.latest.date) || '—') + '</span></div></div>';

  return (
    '<article class="broadsheet-col">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">' + escapeHtml(title) + '</h4>' +
    renderProvenanceBadge(s) +
    '</div>' +
    '<div class="metric-label-sub">' + escapeHtml(sub) + '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + escapeHtml(valStr) + '</span>' +
    (dStr ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(dStr) + '</span>' : '') +
    '</div>' +
    '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
    C.renderPercentileBarHTML(
      s && s.latest ? s.latest.percentile_5y : null,
      s && s.latest ? s.latest.percentile_3y : null,
      tag.tone,
      s && s.latest
        ? {
            pct20y: s.latest.percentile_20y,
            zscore20y: s.latest.zscore_20y,
            regimeBasis: s.latest.regime_basis,
            sampleYears: s.latest.regime_sample_years
          }
        : undefined
    ) +
    extraHtml +
    '</article>'
  );
}

function drawLaborMainChart(nfp, unrate, ahe) {
  const host = document.getElementById('chart-labor-main');
  if (!host) return;
  if (state.laborChartTab === 'nfp') {
    C.renderBarChart(host, {
      data: nfp ? nfp.history : [],
      windowKey: state.timeWindow,
      height: 235,
      seriesName: '非农新增就业',
      unit: (nfp && nfp.unit) || 'K',
      decimals: 0
    });
  } else if (state.laborChartTab === 'unrate') {
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 1,
      series: [{ key: 'UNRATE', name: '美国失业率', data: unrate ? unrate.history : [], color: C.COLORS.navy, unit: '%', decimals: 1 }]
    });
  } else {
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 1,
      series: [{ key: 'AHE_YOY', name: '平均时薪同比', data: ahe ? ahe.history : [], color: C.COLORS.ochre, unit: '%', decimals: 1 }]
    });
  }
}

function renderEciDetailTableHTML(eciDetail) {
  const rows = Array.isArray(eciDetail)
    ? eciDetail
    : (eciDetail && (eciDetail.breakdown || eciDetail.rows || eciDetail.items)) || [];
  if (!Array.isArray(rows) || rows.length === 0) {
    return '<div class="metric-label-sub">当前暂无季度 ECI 分项表数据。</div>';
  }
  const warning = eciDetail && eciDetail.caliber_warning && eciDetail.caliber_warning.text
    ? '<p class="sheet-footnote">口径提示（' + escapeHtml(eciDetail.caliber_warning.effective || '') + '）：' + escapeHtml(eciDetail.caliber_warning.text) + '</p>'
    : '';
  return (
    '<div class="table-scroll"><table class="ledger-table">' +
    '<thead><tr><th>分项</th><th class="is-num">季调 3M 环比</th><th class="is-num">12M 同比</th><th>说明</th></tr></thead>' +
    '<tbody>' +
    rows.map((r) => {
      const v3 = isNum(r.value3m) ? r.value3m : (isNum(r.qoq) ? r.qoq : (isNum(r.value) ? r.value : null));
      const v12 = isNum(r.value12m) ? r.value12m : (isNum(r.yoy) ? r.yoy : null);
      return (
        '<tr>' +
        '<td><strong>' + escapeHtml(r.label || r.name || '—') + '</strong></td>' +
        '<td class="is-num tabular">' + (v3 !== null ? formatValue(v3, '%', 1) : 'N/A') + '</td>' +
        '<td class="is-num tabular">' + (v12 !== null ? formatValue(v12, '%', 1) : 'N/A') + '</td>' +
        '<td class="metric-label-sub">' + escapeHtml(r.note || '—') + '</td>' +
        '</tr>'
      );
    }).join('') +
    '</tbody></table></div>' +
    warning
  );
}
