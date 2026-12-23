/* ==========================================================================
   VIEW 5: Economic Growth (#growth)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  ICONS,
  isSeriesAvailable,
  getSeries,
  formatQuarterLabel,
  getUnavailableHint,
  renderSeriesValue,
  formatSeriesDelta,
  inferSeriesTone,
  buildObjectiveTag,
  renderProvenanceBadge,
  readingGuideHTML,
  kpiRibbonItem,
  renderHeatCell
} from '../core.js';

const { isNum, toNum, escapeHtml, formatValue, formatSignedDelta } = C;

export function renderGrowthView(root) {
  const gr = state.data.growth || {};
  const gdpNow = getSeries('growth', 'GDPNOW');
  const gdpReal = getSeries('growth', 'GDP_REAL_QOQ_SAAR');
  const indpro = getSeries('growth', 'INDPRO');
  const permit = getSeries('growth', 'PERMIT');
  const rrsfs = getSeries('growth', 'RRSFS');

  const rrsfsMomStr = (isSeriesAvailable(rrsfs) && isNum(rrsfs.latest.mom))
    ? '环比 MoM ' + formatSignedDelta(rrsfs.latest.mom, '%', 2)
    : '';
  const indproExtraParts = [];
  if (isSeriesAvailable(indpro) && isNum(indpro.latest.yoy)) {
    indproExtraParts.push('YoY ' + formatSignedDelta(indpro.latest.yoy, '%', 2));
  }
  if (isSeriesAvailable(indpro) && isNum(indpro.latest.ann_3m)) {
    indproExtraParts.push('3M折年 ' + formatSignedDelta(indpro.latest.ann_3m, '%', 2));
  }
  const indproSubStr = indproExtraParts.join(' · ');
  const indproTagOverride = isSeriesAvailable(indpro) && isNum(indpro.latest.percentile_5y)
    ? {
        text: `绝对产出水位分位 · 近 5 年 ${Math.round(toNum(indpro.latest.percentile_5y))}%`,
        tone: toNum(indpro.latest.percentile_5y) >= 80 ? 'hot' : toNum(indpro.latest.percentile_5y) <= 20 ? 'cool' : 'anchor'
      }
    : null;

  const gdpNowSub = (gdpNow && gdpNow.latest && gdpNow.latest.period_label)
    ? gdpNow.latest.period_label
    : ((gdpNow && gdpNow.latest && gdpNow.latest.date) ? formatQuarterLabel(gdpNow.latest.date) + ' 实时预测' : '');
  const gdpRealSub = (gdpReal && gdpReal.latest && gdpReal.latest.date)
    ? '最新季度 ' + formatQuarterLabel(gdpReal.latest.date)
    : '';

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">经济增长</h2>' +
    '<p class="view-lead">以亚特兰大联储 GDPNow 填补季度官方 GDP 发布空窗，并采用稳定免费的官方真钱实体序列（工业产出 + 新屋营建许可 + 实际零售销售）追踪周期领先信号。</p>' +
    '</div>' +
    '</div>' +

    // Real-time GDPNow vs Official Quarterly GDP
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">实时估算（GDPNow）vs 官方季度实际 GDP</h3>' +
    '<span class="section-meta">折年率 QoQ SAAR (%)</span>' +
    '</div>' +
    '<div class="data-sheet">' +
    readingGuideHTML('官方季度实际 GDP 滞后发布且经历三次估值；亚特兰大联储 GDPNow 随月度消费、库存与贸易数据实时滚动更新当季增速，消除宏观监测盲区。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('亚特兰大联储 GDPNow', renderSeriesValue(gdpNow), gdpNowSub, 'warn') +
    kpiRibbonItem('官方实际 GDP 折年率', renderSeriesValue(gdpReal), gdpRealSub, 'anchor') +
    kpiRibbonItem('实际零售销售 RRSFS', renderSeriesValue(rrsfs), rrsfsMomStr || '剔除通胀消费硬指标', inferSeriesTone(rrsfs)) +
    '</div>' +
    '<div class="chart-host" id="chart-growth-gdp"></div>' +
    '</div>' +
    '</section>' +

    // Physical Leading Signals (INDPRO & PERMIT & RRSFS)
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">实体真钱领先信号（替代软数据问卷）</h3>' +
    '<span class="section-meta">工业产出 + 新屋营建许可 + 实际零售销售 · Federal Reserve / Census Bureau</span>' +
    '</div>' +
    '<div class="split-3col">' +
    renderGrowthSignalSheet('工业产出指数（INDPRO）', 'chart-growth-indpro', indpro, '衡量美国制造业、采矿与公用事业实际产出，客观替代商业版权受限的 ISM 制造业调查指数。', indproSubStr, indproTagOverride) +
    renderGrowthSignalSheet('新屋营建许可（PERMIT）', 'chart-growth-permit', permit, '地产是对利率最敏感的周期先行部门，营建许可领先新屋开工与居民耐用品消费。') +
    renderGrowthSignalSheet('实际零售销售同比（RRSFS）', 'chart-growth-rrsfs', rrsfs, '剔除通胀后的真实零售与餐饮消费同比/环比增速，真金白银检验占美国 GDP 近七成的居民消费韧性。', rrsfsMomStr) +
    '</div>' +
    '</section>' +

    // Secondary Collapsible Depth Zone: Quarterly GDP Components (Collapsed by default!)
    '<details class="secondary-depth">' +
    '<summary>' +
    '<div class="depth-summary-left">' +
    '<span class="depth-title">季度 GDP 分项贡献详表（消费 / 投资 / 政府 / 净出口）</span>' +
    '<span class="depth-tag">季度滞后分项 · 默认折叠降权</span>' +
    '</div>' +
    '<span class="depth-summary-right">展开查看 ' + ICONS.chevronDown + '</span>' +
    '</summary>' +
    '<div class="secondary-depth-body">' +
    readingGuideHTML('拆解个人消费（PCE）、私人国内投资（含库存）、政府支出与净出口对实际 GDP 折年率的百分点拉动，识别增长质量。') +
    renderGdpComponentsTableHTML(gr.gdp_components) +
    '</div>' +
    '</details>';

  // Render charts
  const highlight = isSeriesAvailable(gdpNow)
    ? { date: gdpNow.latest.date || 'Nowcast', value: toNum(gdpNow.latest.value), label: 'GDPNow' }
    : null;

  C.renderBarChart(document.getElementById('chart-growth-gdp'), {
    data: gdpReal ? gdpReal.history : [],
    highlightPoint: highlight,
    windowKey: state.timeWindow,
    height: 260,
    seriesName: '实际 GDP 季调折年率',
    unit: '%',
    deltaUnit: 'pp',
    xFormat: 'quarter',
    decimals: 1,
    thresholds: [{ value: 0, label: '0.0% 荣枯线', tone: 'hot' }]
  });

  C.renderLineChart(document.getElementById('chart-growth-indpro'), {
    windowKey: state.timeWindow,
    height: 210,
    series: [{ key: 'INDPRO', name: '工业产出 INDPRO', data: indpro ? indpro.history : [], color: C.COLORS.navy, area: true, unit: (indpro && indpro.unit) || '', decimals: 1 }],
    emptyTitle: '工业产出指数（INDPRO）暂缺',
    emptySub: getUnavailableHint(indpro)
  });

  C.renderLineChart(document.getElementById('chart-growth-permit'), {
    windowKey: state.timeWindow,
    height: 210,
    series: [{ key: 'PERMIT', name: '新屋营建许可 PERMIT', data: permit ? permit.history : [], color: C.COLORS.pine, area: true, unit: (permit && permit.unit) || 'K', decimals: 0 }],
    emptyTitle: '新屋营建许可（PERMIT）暂缺',
    emptySub: getUnavailableHint(permit)
  });

  C.renderLineChart(document.getElementById('chart-growth-rrsfs'), {
    windowKey: state.timeWindow,
    height: 210,
    leftUnit: '%',
    leftDecimals: 1,
    thresholds: [{ value: 0, label: '0.0% 荣枯线', tone: 'hot' }],
    series: [{ key: 'RRSFS', name: '实际零售销售同比 RRSFS', data: rrsfs ? rrsfs.history : [], color: C.COLORS.ochre, area: true, unit: '%', decimals: 2 }],
    emptyTitle: '实际零售销售（RRSFS）暂缺',
    emptySub: getUnavailableHint(rrsfs)
  });
}

function renderGrowthSignalSheet(title, chartId, s, guide, extraSub, tagOverride) {
  const tag = tagOverride || buildObjectiveTag(s);
  const deltaStr = formatSeriesDelta(s);
  const subNote = [deltaStr, extraSub].filter(Boolean).join(' · ');
  return (
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<h4 class="sheet-title">' + escapeHtml(title) + '</h4>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(s) +
    '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
    '</div>' +
    '</div>' +
    readingGuideHTML(guide) +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + renderSeriesValue(s) + '</span>' +
    (subNote ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(subNote) + '</span>' : '') +
    '</div>' +
    '<div class="chart-host" id="' + chartId + '"></div>' +
    C.renderPercentileBarHTML(s && s.latest ? s.latest.percentile_5y : null, s && s.latest ? s.latest.percentile_3y : null, tag.tone) +
    '</div>'
  );
}

function renderGdpComponentsTableHTML(comps) {
  const rows = Array.isArray(comps)
    ? comps
    : (comps && (comps.contributions || comps.items || comps.rows || comps.components)) || [];
  if (!Array.isArray(rows) || rows.length === 0) {
    return '<div class="metric-label-sub">当前暂无季度 GDP 分项贡献明细。</div>';
  }
  const hasRate = rows.some((r) => isNum(r.rate) || isNum(r.qoq_saar));
  const metaLine = comps && comps.period
    ? '<div class="metric-label-sub tabular">' + escapeHtml(comps.period) +
      (comps.released_at ? ' · 发布日 ' + escapeHtml(comps.released_at) : '') +
      (comps.source ? ' · ' + escapeHtml(comps.source) : '') + '</div>'
    : '';
  const identityLine = comps && comps.identity && comps.identity.formula
    ? '<p class="sheet-footnote tabular">' + escapeHtml(comps.identity.label || '恒等式') + '：' + escapeHtml(comps.identity.formula) + '</p>'
    : '';
  return (
    metaLine +
    '<div class="table-scroll"><table class="ledger-table">' +
    '<thead><tr><th>分项</th><th class="is-num">增长贡献 (pp)</th>' + (hasRate ? '<th class="is-num">增速 (%)</th>' : '') + '<th>说明</th></tr></thead>' +
    '<tbody>' +
    rows.map((r) => {
      const contrib = isNum(r.contribution) ? toNum(r.contribution) : (isNum(r.value) ? toNum(r.value) : null);
      const rate = isNum(r.rate) ? toNum(r.rate) : (isNum(r.qoq_saar) ? toNum(r.qoq_saar) : null);
      return (
        '<tr>' +
        '<td><strong>' + escapeHtml(r.label || r.name || '—') + '</strong></td>' +
        '<td class="is-num tabular">' + (contrib !== null ? renderHeatCell(contrib, 'pp', 999, -0.01) : 'N/A') + '</td>' +
        (hasRate ? '<td class="is-num tabular">' + (rate !== null ? formatValue(rate, '%', 1) : '—') + '</td>' : '') +
        '<td class="metric-label-sub">' + escapeHtml(r.note || '—') + '</td>' +
        '</tr>'
      );
    }).join('') +
    '</tbody></table></div>' +
    identityLine
  );
}
