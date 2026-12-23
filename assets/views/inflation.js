/* ==========================================================================
   VIEW 3: Inflation Transmission Chain (#inflation)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  ICONS,
  savePrefs,
  isSeriesAvailable,
  getSeries,
  getAlignedPair,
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

const { isNum, toNum, normalizeZero, escapeHtml, formatValue, formatSignedDelta } = C;

export function renderInflationView(root) {
  const inf = state.data.inflation || {};
  const ppi = getSeries('inflation', 'PPI_YOY');
  const cpi = getSeries('inflation', 'CPI_YOY');
  const coreCpi = getSeries('inflation', 'CPI_CORE_YOY');
  const corePce = getSeries('inflation', 'PCE_CORE_YOY');
  const t5y = getSeries('inflation', 'T5YIFR');
  const t5yie = getSeries('inflation', 'T5YIE');
  const exp1y = getSeries('inflation', 'EXPINF1YR');
  const exp2y = getSeries('inflation', 'EXPINF2YR');
  const slope2y5y = getSeries('inflation', 'INFL_EXP_SLOPE_2Y_5Y5Y');
  const medCpi = getSeries('inflation', 'MEDIAN_CPI');
  const trimPce = getSeries('inflation', 'TRIMMED_PCE');
  const wti = getSeries('inflation', 'WTI_CRUDE');
  const wtiTag = buildObjectiveTag(wti);

  const slopeVal = isSeriesAvailable(slope2y5y) ? toNum(slope2y5y.latest.value) : null;
  const beAligned = getAlignedPair(t5yie, t5y);
  const beSpread5y = beAligned ? normalizeZero(beAligned.spread, 2) : null;
  const beAlignedSub = beAligned ? '对齐日 ' + beAligned.date : '日频实时利差对照';
  const slopeBadge = slopeVal !== null
    ? (slopeVal > 0.15
        ? `<span class="status-stamp is-hot tabular">2Y − 5Y5Y ${escapeHtml(formatSignedDelta(slopeVal, 'pp', 2))} · 短期冲击高于远期锚</span>`
        : slopeVal < -0.15
          ? `<span class="status-stamp is-warn tabular">2Y − 5Y5Y ${escapeHtml(formatSignedDelta(slopeVal, 'pp', 2))} · 远期锚偏高</span>`
          : `<span class="status-stamp is-cool tabular">2Y − 5Y5Y ${escapeHtml(formatSignedDelta(slopeVal, 'pp', 2))} · 期限结构平缓</span>`)
    : beSpread5y !== null
      ? `<span class="status-stamp is-anchor tabular">5Y BE − 5Y5Y ${escapeHtml(formatSignedDelta(beSpread5y, 'pp', 2))} · 1Y/2Y 待 FRED 同步</span>`
      : '<span class="status-stamp">待同步短端通胀预期</span>';

  const metricLabels = { yoy: 'YoY 同比', mom: 'MoM 环比', ann_3m: '3M 年化动量' };

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">通胀传导链</h2>' +
    '<p class="view-lead">追踪上游生产端（PPI）→ 居民端（CPI）→ 联储目标锚（核心 PCE）→ 市场远期预期（5Y5Y）的完整传导斜率与粘性结构。</p>' +
    '</div>' +
    '<div class="view-header-actions">' +
    '<span class="nav-controls-label">动量口径</span>' +
    '<div class="segmented-control" id="inf-metric-ctrl">' +
    Object.entries(metricLabels).map(([k, lbl]) =>
      '<button type="button" class="seg-btn' + (state.inflationMetric === k ? ' is-active' : '') + '" data-inf-metric="' + k + '">' + lbl + '</button>'
    ).join('') +
    '</div>' +
    '</div>' +
    '</div>' +

    // Main Multi-Series Transmission Chart
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">上游 → 居民 → 联储锚 → 市场预期联动总图</h3>' +
    '<span class="section-meta">2.0% 联储长期目标基准线 · 点击图例独立开关序列</span>' +
    '</div>' +
    '<div class="data-sheet">' +
    readingGuideHTML('PPI 领先反映上游成本压力，核心 PCE 是美联储 2.0% 目标官方锚；切换「3M 年化动量」可比同比更早捕捉近期通胀加速或二次回落拐点。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('上游 PPI 同比', renderSeriesValue(ppi), formatSeriesDelta(ppi), inferSeriesTone(ppi)) +
    kpiRibbonItem('总体 CPI 同比', renderSeriesValue(cpi), formatSeriesDelta(cpi), inferSeriesTone(cpi)) +
    kpiRibbonItem('核心 CPI 同比', renderSeriesValue(coreCpi), formatSeriesDelta(coreCpi), inferSeriesTone(coreCpi)) +
    kpiRibbonItem('核心 PCE 同比', renderSeriesValue(corePce), formatSeriesDelta(corePce), inferSeriesTone(corePce)) +
    kpiRibbonItem('5Y5Y 远期预期', renderSeriesValue(t5y), formatSeriesDelta(t5y), inferSeriesTone(t5y)) +
    '</div>' +
    '<div class="chart-legend" id="legend-inflation"></div>' +
    '<div class="chart-host" id="chart-inflation-main"></div>' +
    '</div>' +
    '</section>' +

    // Short-End vs Forward Inflation Expectations Slope (v4.0)
    '<section class="editorial-section" id="section-inflation-expectations">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">短端 vs 远端通胀预期斜率（1Y / 2Y / 5Y BE vs 5Y5Y）</h3>' +
    slopeBadge +
    '</div>' +
    '<div class="split-equal">' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">短端 / 中期 / 远期通胀预期曲线对比</h4>' +
    '<p class="sheet-subtitle">分组对照：克利夫兰模型组 (1Y/2Y · 物理测度) vs TIPS Breakeven 组 (5Y/5Y5Y · 市场盈亏平衡)</p>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('1Y/2Y 属克利夫兰联储物理测度模型（已剥离流动性折价），5Y BE / 5Y5Y 属含 TIPS 流动性折价的市场盈亏平衡率，两组不可直接跨组相减；若 5Y5Y 远期锚稳守 2.0%–2.3% 而短端走高，说明市场仅定价一次性供给冲击。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('1Y 预期 (EXPINF1YR)', renderSeriesValue(exp1y), isSeriesAvailable(exp1y) ? formatSeriesDelta(exp1y) : '待 FRED 同步', inferSeriesTone(exp1y)) +
    kpiRibbonItem('2Y 预期 (EXPINF2YR)', renderSeriesValue(exp2y), isSeriesAvailable(exp2y) ? formatSeriesDelta(exp2y) : '待 FRED 同步', inferSeriesTone(exp2y)) +
    kpiRibbonItem('5Y Breakeven', renderSeriesValue(t5yie), formatSeriesDelta(t5yie), inferSeriesTone(t5yie)) +
    kpiRibbonItem('5Y5Y 远期锚', renderSeriesValue(t5y), formatSeriesDelta(t5y), inferSeriesTone(t5y)) +
    '</div>' +
    '<div class="chart-legend" style="margin-bottom:6px">' +
    '<span class="legend-toggle" style="cursor:default"><span class="legend-swatch" style="background:#B83B28"></span>克利夫兰模型组 (1Y/2Y · 物理测度)</span>' +
    '<span class="legend-toggle" style="cursor:default"><span class="legend-swatch" style="background:#1B365D"></span>TIPS Breakeven 组 (5Y/5Y5Y · 市场盈亏平衡)</span>' +
    '</div>' +
    '<div class="chart-host" id="chart-inf-exp-curve"></div>' +
    '</div>' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">2Y − 5Y5Y 同源期限斜率（INFL_EXP_SLOPE）</h4>' +
    '<p class="sheet-subtitle tabular">同源克利夫兰 2Y − 5Y5Y 纯期限斜率（物理测度，已剔除 TIPS 流动性溢价差）· 正值=短期冲击偏高</p>' +
    '</div>' +
    '</div>' +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('2Y − 5Y5Y 斜率', isSeriesAvailable(slope2y5y) ? escapeHtml(formatSignedDelta(slope2y5y.latest.value, 'pp', 2)) : 'N/A', isSeriesAvailable(slope2y5y) ? formatSeriesDelta(slope2y5y) : '待 FRED_API_KEY 同步', slopeVal !== null ? (slopeVal > 0.15 ? 'hot' : slopeVal < -0.15 ? 'warn' : 'cool') : 'neutral') +
    kpiRibbonItem('5Y BE − 5Y5Y', beSpread5y !== null ? escapeHtml(formatSignedDelta(beSpread5y, 'pp', 2)) : 'N/A', beAlignedSub, beSpread5y !== null && beSpread5y > 0.15 ? 'hot' : 'anchor') +
    '</div>' +
    '<div class="chart-host" id="chart-inf-exp-slope"></div>' +
    '</div>' +
    '</div>' +
    '</section>' +

    // Cleveland Fed Real-Time Inflation Nowcasting Editorial Strip (v2.3)
    renderInflationNowcastHTML(inf.nowcast) +

    // Sticky Inflation Panel (Median CPI & Trimmed Mean PCE)
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">粘性通胀监测面板</h3>' +
    '<span class="section-meta">剔除极端波动项后的底层趋势</span>' +
    '</div>' +
    '<div class="split-equal">' +
    renderStickyCardHTML('中位数 CPI（克利夫兰联储）', 'MEDIAN_CPI', medCpi, '剔除单月极端涨跌项后的中位数分布，对服务业粘性通胀尤为敏感。') +
    renderStickyCardHTML('截尾均值 PCE（达拉斯联储）', 'TRIMMED_PCE', trimPce, '截去上下尾部极端分项后的 PCE 读数，反映广谱通胀中枢位置。') +
    '</div>' +
    '</section>' +

    // Energy Supply Cross-Check Anchor: WTI Crude Oil (v2.1)
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">能源供给验证锚：WTI 原油现货价格</h3>' +
    '<span class="section-meta">区分「能源供给冲击型通胀」与「核心服务粘性」 · ' + escapeHtml((wti && wti.source) || 'EIA') + '</span>' +
    '</div>' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">WTI 库欣原油现货价格（USD/bbl）</h4>' +
    '<p class="sheet-subtitle tabular">最新交易日：' + escapeHtml((wti && wti.latest && wti.latest.date) || 'N/A') + '</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(wti) +
    '<span class="status-stamp is-' + wtiTag.tone + '">' + escapeHtml(wtiTag.text) + '</span>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('WTI 原油经汽油与运输成本直接拉动总体 CPI / PPI：若油价冲高而中位数 CPI 与核心服务回落，属于外生能源冲击；若油价平稳而核心服务粘性不减，则需警惕内生通胀顽固。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('WTI 现货价', renderSeriesValue(wti), formatSeriesDelta(wti), wtiTag.tone) +
    kpiRibbonItem('近 5 年分位', wti && wti.latest && isNum(wti.latest.percentile_5y) ? escapeHtml(Math.round(toNum(wti.latest.percentile_5y)) + '%') : 'N/A', '历史油价区间位置', 'neutral') +
    kpiRibbonItem('总体 CPI 同比', renderSeriesValue(cpi), formatSeriesDelta(cpi), inferSeriesTone(cpi)) +
    kpiRibbonItem('核心 CPI 同比', renderSeriesValue(coreCpi), formatSeriesDelta(coreCpi), inferSeriesTone(coreCpi)) +
    '</div>' +
    '<div class="chart-host" id="chart-inflation-wti"></div>' +
    C.renderPercentileBarHTML(wti && wti.latest ? wti.latest.percentile_5y : null, wti && wti.latest ? wti.latest.percentile_3y : null, wtiTag.tone) +
    '</div>' +
    renderEnergyInventoriesHTML(inf.energy_inventories) +
    '</section>' +

    // Hierarchical Breakdown Table + Interactive Comparison Chart (CPI / PCE / PPI)
    '<section class="editorial-section" id="section-inflation-breakdown">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">分项层级拆解与走势对比</h3>' +
    '<div class="section-controls">' +
    '<div class="segmented-control" id="bd-tab-ctrl">' +
    '<button type="button" class="seg-btn' + (state.breakdownTab === 'cpi' ? ' is-active' : '') + '" data-bd="cpi">CPI 分项</button>' +
    '<button type="button" class="seg-btn' + (state.breakdownTab === 'pce' ? ' is-active' : '') + '" data-bd="pce">PCE 分项</button>' +
    '<button type="button" class="seg-btn' + (state.breakdownTab === 'ppi' ? ' is-active' : '') + '" data-bd="ppi">PPI 分项</button>' +
    '</div>' +
    '<button type="button" class="btn-outline" id="btn-expand-all-bd">展开全部层级</button>' +
    '</div>' +
    '</div>' +
    '<div class="data-sheet">' +
    readingGuideHTML('默认勾选最具结构代表性的 4 条主线（高波动能源/汽油/二手车默认隐藏，以免压扁纵轴）；点击表格每行左侧色点或图例可自由叠加/移除曲线（最多 6 条），点击展开箭头查看下属细分项与曲线开关互不干扰。') +
    '<div class="bd-chart-panel">' +
    '<div class="bd-chart-toolbar">' +
    '<div class="bd-chart-heading">' +
    '<h4 class="bd-chart-title" id="bd-chart-title">分项走势对比</h4>' +
    '<span class="bd-chart-count tabular" id="bd-chart-count">已选 0/6</span>' +
    '</div>' +
    '<div class="bd-chart-actions">' +
    '<span class="bd-chart-notice" id="bd-chart-notice" hidden></span>' +
    '<button type="button" class="btn-outline btn-xs" id="btn-reset-bd-chart">重置默认</button>' +
    '</div>' +
    '</div>' +
    '<div class="chart-legend bd-chart-legend" id="legend-inflation-breakdown"></div>' +
    '<div class="chart-host bd-chart-host" id="chart-inflation-breakdown"></div>' +
    '</div>' +
    '<div id="inflation-breakdown-host"></div>' +
    '</div>' +
    '</section>';

  bindInflationInteractions(inf);
  drawInflationCharts(medCpi, trimPce, inf.energy_inventories);
  updateInflationBreakdown(inf);
}

function renderEnergyInventoriesHTML(ei) {
  if (!ei || (ei.status !== 'ok' && ei.status !== 'partial')) return '';
  const crude = ei.crude_commercial;
  const gas = ei.gasoline_total;
  if ((!crude || crude.status !== 'ok') && (!gas || gas.status !== 'ok')) return '';

  function invCard(item, chartId, swatchCls) {
    if (!item || item.status !== 'ok') return '';
    const pct = isNum(item.vs_5y_avg_pct) ? toNum(item.vs_5y_avg_pct) : null;
    const mbbl = isNum(item.vs_5y_avg_mbbl) ? toNum(item.vs_5y_avg_mbbl) : null;
    const tone = pct === null ? 'neutral' : (pct <= -3.0 ? 'hot' : pct >= 3.0 ? 'cool' : 'anchor');
    const stampText = pct === null
      ? '季节性待同步'
      : (pct < 0 ? '低于 5Y 均值 ' : pct > 0 ? '高于 5Y 均值 ' : '持平 5Y 均值 ') + formatSignedDelta(pct, '%', 2);
    const years = Array.isArray(item.baseline_years) && item.baseline_years.length >= 2
      ? `${item.baseline_years[0]}–${item.baseline_years[item.baseline_years.length - 1]}`
      : '5Y';
    return (
      '<div class="data-sheet" id="card-eia-' + escapeHtml(item.code || chartId) + '">' +
      '<div class="sheet-header">' +
      '<div class="sheet-title-group">' +
      '<h4 class="sheet-title">' + escapeHtml(item.name) + ' · 5Y 季节性偏离</h4>' +
      '<p class="sheet-subtitle tabular">EIA ' + escapeHtml(item.code || '') + ' · 截至 ' + escapeHtml(item.latest_date || 'N/A') + ' (第 ' + escapeHtml(item.latest_week || '—') + ' 周) · 基准 ' + escapeHtml(years) + '</p>' +
      '</div>' +
      '<div class="card-head-badges">' +
      renderProvenanceBadge(item) +
      '<span class="status-stamp is-' + tone + ' tabular">' + escapeHtml(stampText) + '</span>' +
      '</div>' +
      '</div>' +
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('最新周度库存', isNum(item.latest_mbbl) ? escapeHtml(toNum(item.latest_mbbl).toFixed(2) + 'M bbl') : 'N/A', isNum(item.delta_1w_mbbl) ? '1W ' + formatSignedDelta(item.delta_1w_mbbl, 'M', 2) : '', 'anchor') +
      kpiRibbonItem('5Y 同期均值', isNum(item.avg_5y_mbbl) ? escapeHtml(toNum(item.avg_5y_mbbl).toFixed(2) + 'M bbl') : 'N/A', `${years} 五年季节区间`, 'neutral') +
      kpiRibbonItem('偏离 5Y 均值', mbbl !== null ? escapeHtml(formatSignedDelta(mbbl, 'M', 2)) : 'N/A', pct !== null ? formatSignedDelta(pct, '%', 2) : '', tone) +
      '</div>' +
      '<div class="seasonal-legend">' +
      '<span class="vol-cone-legend-item"><i class="vc-swatch-band"></i>5Y Min–Max 季节性区间</span>' +
      '<span class="vol-cone-legend-item"><i class="vc-swatch-line is-dashed"></i>5Y 同期均值</span>' +
      '<span class="vol-cone-legend-item"><i class="vc-swatch-line ' + swatchCls + '"></i>近 52 周实际库存</span>' +
      '</div>' +
      '<div class="chart-host" id="' + chartId + '"></div>' +
      '</div>'
    );
  }

  return (
    '<div class="split-equal" id="sec-eia-inventories" style="margin-top:16px">' +
    invCard(crude, 'chart-eia-crude-seasonal', '') +
    invCard(gas, 'chart-eia-gas-seasonal', 'is-ochre') +
    '</div>'
  );
}

function renderInflationNowcastHTML(nc) {
  if (!nc || nc.status !== 'ok' || !Array.isArray(nc.monthly) || nc.monthly.length === 0) {
    return '';
  }
  const upd = nc.updated_date || '—';
  const srcUrl = nc.source_url || 'https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting';

  function fmtCell(mom, yoy) {
    if (mom === null && yoy === null) {
      return '<span class="nowcast-released-pill">官方已公布</span>';
    }
    const cleanMom = isNum(mom) ? normalizeZero(mom, 2) : null;
    const cleanYoy = isNum(yoy) ? normalizeZero(yoy, 2) : null;
    const momStr = cleanMom !== null ? ((cleanMom > 0 ? '+' : '') + cleanMom.toFixed(2) + '%') : '—';
    const yoyStr = cleanYoy !== null ? (cleanYoy.toFixed(2) + '%') : '—';
    const tone = cleanYoy !== null ? (cleanYoy >= 3.0 ? 'hot' : (cleanYoy >= 2.4 ? 'warn' : 'cool')) : 'neutral';
    return (
      '<div class="nowcast-cell">' +
      '<span class="nowcast-yoy tabular tone-' + tone + '">' + escapeHtml(yoyStr) + '</span>' +
      '<span class="nowcast-mom tabular">MoM ' + escapeHtml(momStr) + '</span>' +
      '</div>'
    );
  }

  const rowsHtml = nc.monthly.map((m) => (
    '<tr>' +
    '<td class="tabular"><strong>' + escapeHtml(m.period) + '</strong><span class="cal-sub-time">待公布预测</span></td>' +
    '<td class="is-num">' + fmtCell(m.cpi_mom, m.cpi_yoy) + '</td>' +
    '<td class="is-num">' + fmtCell(m.core_cpi_mom, m.core_cpi_yoy) + '</td>' +
    '<td class="is-num">' + fmtCell(m.pce_mom, m.pce_yoy) + '</td>' +
    '<td class="is-num">' + fmtCell(m.core_pce_mom, m.core_pce_yoy) + '</td>' +
    '</tr>'
  )).join('');

  return (
    '<section class="editorial-section" id="section-cleveland-nowcast">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">克利夫兰联储实时通胀 Nowcast（官方模型锚）</h3>' +
    '<span class="section-meta tabular">模型更新：' + escapeHtml(upd) + ' · ' +
    '<a href="' + escapeHtml(srcUrl) + '" target="_blank" rel="noopener noreferrer" class="col-link">Cleveland Fed 官方源 ↗</a></span>' +
    '</div>' +
    '<div class="nowcast-band">' +
    '<div class="nowcast-band-intro">' +
    '<span class="nowcast-badge">模型实时跟踪</span>' +
    '<span class="nowcast-intro-text">克利夫兰联储结合高频油价、周度汽油零售价与最新 CPI/PPI 逐日更新尚未公布的当月/下月通胀估算（主显 YoY 同比，辅显 MoM 环比）；已发布官方读数的分项自动留空标示「官方已公布」，绝不替代正式数据。</span>' +
    '</div>' +
    '<div class="table-scroll"><table class="ledger-table nowcast-table">' +
    '<thead><tr>' +
    '<th>统计月份</th>' +
    '<th class="is-num">总体 CPI (YoY / MoM)</th>' +
    '<th class="is-num">核心 CPI (YoY / MoM)</th>' +
    '<th class="is-num">总体 PCE (YoY / MoM)</th>' +
    '<th class="is-num">核心 PCE (YoY / MoM)</th>' +
    '</tr></thead>' +
    '<tbody>' + rowsHtml + '</tbody>' +
    '</table></div>' +
    '</div>' +
    '</section>'
  );
}

function renderStickyCardHTML(title, key, s, guide) {
  const avail = isSeriesAvailable(s);
  const tag = buildObjectiveTag(s);
  return (
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">' + escapeHtml(title) + '</h4>' +
    '<p class="sheet-subtitle">' + escapeHtml(guide) + '</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(s) +
    '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
    '</div>' +
    '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + (avail ? escapeHtml(formatValue(s.latest.value, s.unit || '%', 2)) : '<span class="tone-neutral">N/A</span>') + '</span>' +
    (avail && formatSeriesDelta(s) ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(formatSeriesDelta(s)) + '</span>' : '') +
    '</div>' +
    '<div class="chart-host is-compact" id="spark-sticky-' + key + '"></div>' +
    C.renderPercentileBarHTML(s && s.latest ? s.latest.percentile_5y : null, s && s.latest ? s.latest.percentile_3y : null, tag.tone) +
    '</div>'
  );
}

function pickInflationHistory(s, mode) {
  if (!s) return [];
  if (mode === 'mom') return Array.isArray(s.history_mom) ? s.history_mom : [];
  if (mode === 'ann_3m') return Array.isArray(s.history_3m_ann) ? s.history_3m_ann : [];
  return Array.isArray(s.history) ? s.history : [];
}

function drawInflationCharts(medCpi, trimPce, energyInventories) {
  const mainHost = document.getElementById('chart-inflation-main');
  const legHost = document.getElementById('legend-inflation');
  const mode = state.inflationMetric;

  const defs = [
    { key: 'PPI_YOY', name: 'PPI 生产端', color: C.COLORS.slate, dash: '4 3' },
    { key: 'CPI_YOY', name: '总体 CPI', color: C.COLORS.ochre },
    { key: 'CPI_CORE_YOY', name: '核心 CPI', color: C.COLORS.vermilion, width: 2.2 },
    { key: 'PCE_CORE_YOY', name: '核心 PCE (联储锚)', color: C.COLORS.navy, width: 2.4 },
    { key: 'T5YIFR', name: '5Y5Y 远期预期', color: C.COLORS.pine, dash: '2 2' }
  ];

  const series = defs.map((d) => {
    const s = getSeries('inflation', d.key);
    // T5YIFR is always an annualized market expectation level, show on YoY & 3M Ann views
    const data = d.key === 'T5YIFR'
      ? (mode === 'mom' ? [] : (s && Array.isArray(s.history) ? s.history : []))
      : pickInflationHistory(s, mode);
    return {
      ...d,
      data,
      unit: '%',
      decimals: mode === 'mom' ? 2 : 1
    };
  });

  if (legHost) {
    legHost.innerHTML = series.map((s) => {
      const noData = s.data.length === 0;
      const hidden = state.inflationHidden.has(s.key) || noData;
      return (
        '<button type="button" class="legend-toggle' + (hidden ? ' is-hidden' : '') + '" data-inf-toggle="' + s.key + '"' + (noData ? ' disabled title="该口径暂无历史序列"' : '') + '>' +
        '<span class="legend-swatch' + (s.dash ? ' is-dashed' : '') + '" style="background:' + s.color + ';color:' + s.color + '"></span>' +
        escapeHtml(s.name) + (noData ? ' (N/A)' : '') +
        '</button>'
      );
    }).join('');

    legHost.onclick = (e) => {
      const btn = e.target.closest('[data-inf-toggle]');
      if (!btn || btn.disabled) return;
      const k = btn.dataset.infToggle;
      if (state.inflationHidden.has(k)) state.inflationHidden.delete(k);
      else state.inflationHidden.add(k);
      drawInflationCharts(medCpi, trimPce);
    };
  }

  if (mainHost) {
    const thresholds = mode === 'mom'
      ? [{ value: 0.17, label: '0.17% (对应 2% 年化)', tone: 'anchor' }]
      : [{ value: 2.0, label: '2.0% 联储通胀目标', tone: 'hot' }];
    C.renderLineChart(mainHost, {
      windowKey: state.timeWindow,
      height: 280,
      leftUnit: '%',
      leftDecimals: mode === 'mom' ? 2 : 1,
      thresholds,
      thresholdDiffKey: 'PCE_CORE_YOY',
      hiddenKeys: state.inflationHidden,
      series,
      emptyTitle: '当前口径暂无历史序列',
      emptySub: '部分序列在环比 / 3M 年化口径下暂未提供历史点位，可切回「YoY 同比」查看完整曲线。'
    });
  }

  // Sticky sparklines
  [['MEDIAN_CPI', medCpi, C.COLORS.vermilion], ['TRIMMED_PCE', trimPce, C.COLORS.navy]].forEach(([k, s, col]) => {
    const el = document.getElementById('spark-sticky-' + k);
    if (el) {
      C.renderSparkline(el, {
        data: s ? s.history : [],
        windowKey: state.timeWindow,
        color: col,
        name: (s && s.name) || k,
        unit: '%',
        decimals: 2,
        thresholds: [{ value: 2.0, tone: 'hot' }]
      });
    }
  });

  // Short-End vs Long-End Inflation Expectations Curves & Slope (v4.0)
  const expCurveHost = document.getElementById('chart-inf-exp-curve');
  if (expCurveHost) {
    const exp1y = getSeries('inflation', 'EXPINF1YR');
    const exp2y = getSeries('inflation', 'EXPINF2YR');
    const t5yie = getSeries('inflation', 'T5YIE');
    const t5y = getSeries('inflation', 'T5YIFR');
    const expSeries = [
      { key: 'EXPINF1YR', name: '克利夫兰模型 1Y (物理测度)', data: exp1y ? exp1y.history : [], color: C.COLORS.vermilion, unit: '%', decimals: 2 },
      { key: 'EXPINF2YR', name: '克利夫兰模型 2Y (物理测度)', data: exp2y ? exp2y.history : [], color: C.COLORS.ochre, unit: '%', decimals: 2 },
      { key: 'T5YIE', name: 'TIPS 5Y Breakeven (市场)', data: t5yie ? t5yie.history : [], color: C.COLORS.navy, width: 2.1, unit: '%', decimals: 2 },
      { key: 'T5YIFR', name: 'TIPS 5Y5Y 远期锚 (市场)', data: t5y ? t5y.history : [], color: C.COLORS.pine, dash: '4 3', width: 2.0, unit: '%', decimals: 2 }
    ].filter((s) => Array.isArray(s.data) && s.data.length >= 2);

    C.renderLineChart(expCurveHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 2,
      thresholds: [
        { value: 2.0, label: '2.0% 联储锚', tone: 'anchor' },
        { value: 2.5, label: '2.5% 偏热警戒', tone: 'warn' }
      ],
      thresholdDiffKey: 'T5YIFR',
      series: expSeries,
      emptyTitle: '通胀预期曲线暂不可用',
      emptySub: '待 Treasury 5Y/10Y 曲线或 FRED 通胀预期序列同步。'
    });
  }

  const expSlopeHost = document.getElementById('chart-inf-exp-slope');
  if (expSlopeHost) {
    const slope = getSeries('inflation', 'INFL_EXP_SLOPE_2Y_5Y5Y');
    C.renderLineChart(expSlopeHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: 'pp',
      leftDecimals: 2,
      includeZero: true,
      shadeBelowZero: true,
      thresholds: [{ value: 0.0, label: '0.00pp 期限平水线', tone: 'anchor' }],
      series: [{
        key: 'INFL_EXP_SLOPE_2Y_5Y5Y',
        name: '2Y − 5Y5Y 斜率 (pp)',
        data: slope ? slope.history : [],
        color: C.COLORS.ochre,
        area: true,
        unit: 'pp',
        decimals: 2
      }],
      emptyTitle: '2Y − 5Y5Y 斜率待 FRED_API_KEY 同步',
      emptySub: '配置 FRED_API_KEY 后将自动拉取克利夫兰联储 EXPINF1YR / EXPINF2YR 并绘出月频斜率曲线；左侧 5Y Breakeven vs 5Y5Y 已实时直连美债曲线。'
    });
  }

  // WTI Crude Oil Energy Anchor Chart
  const wtiHost = document.getElementById('chart-inflation-wti');
  const wti = getSeries('inflation', 'WTI_CRUDE');
  if (wtiHost) {
    C.renderLineChart(wtiHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: 'USD/bbl',
      leftDecimals: 0,
      thresholds: [
        { value: 80, label: '$80 能源传导压力带', tone: 'warn' },
        { value: 90, label: '$90 能源冲击警戒', tone: 'hot' }
      ],
      series: [{
        key: 'WTI_CRUDE',
        name: 'WTI 原油现货价',
        data: wti ? wti.history : [],
        color: C.COLORS.ochre,
        area: true,
        unit: 'USD/bbl',
        decimals: 2
      }],
      emptyTitle: 'WTI 原油序列暂不可用',
      emptySub: getUnavailableHint(wti)
    });
  }

  // EIA 5Y Seasonal Energy Inventories (Crude ex-SPR & Total Gasoline)
  const ei = energyInventories || (state.data.inflation && state.data.inflation.energy_inventories);
  if (ei) {
    const crudeHost = document.getElementById('chart-eia-crude-seasonal');
    if (crudeHost && ei.crude_commercial && Array.isArray(ei.crude_commercial.recent_52w)) {
      C.renderSeasonalBandChart(crudeHost, {
        data: ei.crude_commercial.recent_52w,
        color: C.COLORS.navy,
        unit: 'M bbl',
        height: 225,
        ariaLabel: 'EIA 美国商业原油库存（不含SPR）5年季节性通道图'
      });
    }
    const gasHost = document.getElementById('chart-eia-gas-seasonal');
    if (gasHost && ei.gasoline_total && Array.isArray(ei.gasoline_total.recent_52w)) {
      C.renderSeasonalBandChart(gasHost, {
        data: ei.gasoline_total.recent_52w,
        color: C.COLORS.ochre,
        unit: 'M bbl',
        height: 225,
        ariaLabel: 'EIA 美国汽油总库存5年季节性通道图'
      });
    }
  }
}

const BREAKDOWN_MAX_SERIES = 6;
const BREAKDOWN_DEFAULTS = {
  cpi: ['all_items', 'core_services', 'core_goods', 'food'],
  pce: ['pce_supercore', 'pce_services', 'pce_goods', 'pce_housing'],
  ppi: ['ppi_core_bls', 'ppi_goods', 'ppi_core_goods', 'ppi_services']
};
const BREAKDOWN_TAB_NAMES = {
  cpi: 'CPI 分项',
  pce: 'PCE 分项',
  ppi: 'PPI 分项'
};

function pickBreakdownNodeHistory(node, mode) {
  if (!node) return [];
  if (mode === 'mom') return Array.isArray(node.history_mom) ? node.history_mom : [];
  if (mode === 'ann_3m') return Array.isArray(node.history_3m_ann) ? node.history_3m_ann : [];
  return Array.isArray(node.history) ? node.history : [];
}

function hasAnyBreakdownHistory(node) {
  return Boolean(
    node && (
      (Array.isArray(node.history) && node.history.length >= 2) ||
      (Array.isArray(node.history_mom) && node.history_mom.length >= 2) ||
      (Array.isArray(node.history_3m_ann) && node.history_3m_ann.length >= 2)
    )
  );
}

function flattenBreakdownNodes(nodes) {
  const out = [];
  const walk = (n) => {
    out.push(n);
    if (Array.isArray(n.children)) n.children.forEach(walk);
  };
  (nodes || []).forEach(walk);
  return out;
}

function getDefaultBreakdownSelection(tabKey, allNodes) {
  const byId = new Map(allNodes.map((n) => [n.id, n]));
  const preferred = (BREAKDOWN_DEFAULTS[tabKey] || []).filter((id) => hasAnyBreakdownHistory(byId.get(id)));
  if (preferred.length > 0) return preferred.slice(0, BREAKDOWN_MAX_SERIES);
  return allNodes.filter(hasAnyBreakdownHistory).slice(0, 4).map((n) => n.id);
}

function getBreakdownSelectedIds(tabKey, allNodes) {
  const byId = new Map(allNodes.map((n) => [n.id, n]));
  if (!Array.isArray(state.breakdownSelected[tabKey])) {
    state.breakdownSelected[tabKey] = getDefaultBreakdownSelection(tabKey, allNodes);
  } else {
    state.breakdownSelected[tabKey] = state.breakdownSelected[tabKey].filter((id) => byId.has(id));
  }
  return state.breakdownSelected[tabKey];
}

function getBreakdownColorMap(selectedIds) {
  const palette = C.BREAKDOWN_PALETTE || [C.COLORS.navy, C.COLORS.vermilion, C.COLORS.pine, C.COLORS.ochre];
  const map = new Map();
  selectedIds.forEach((id, idx) => {
    map.set(id, palette[idx % palette.length]);
  });
  return map;
}

function normalizeBreakdownTree(raw, tabKey) {
  if (!raw) return [];
  // Real schema: cpi_breakdown has { tree: { id, label, ..., children: [...] } }
  if (raw.tree && typeof raw.tree === 'object') {
    const rootNode = normalizeTreeNode(raw.tree, 'root');
    if (tabKey && rootNode.children.length > 0 && !state.expandedNodes.has('__init_' + tabKey)) {
      state.expandedNodes.add('__init_' + tabKey);
      state.expandedNodes.add(tabKey + ':' + rootNode.id);
      // Also expand Core CPI by default so all 4 default structural lines are visible immediately
      const coreChild = rootNode.children.find((ch) => ch.id === 'core');
      if (coreChild && coreChild.children.length > 0) {
        state.expandedNodes.add(tabKey + ':' + coreChild.id);
      }
    }
    return [rootNode];
  }
  const list = Array.isArray(raw) ? raw : (raw.items || raw.rows || raw.components || []);
  if (!Array.isArray(list)) return [];

  // Prepend BEA official supercore for PCE if present
  let flat = list.slice();
  if (raw.supercore && typeof raw.supercore === 'object' && !flat.some((x) => /supercore/i.test(String(x.label || '')))) {
    flat.unshift({ ...raw.supercore, id: raw.supercore.id || 'pce_supercore' });
  }
  // Prepend BLS official Core PPI & Wall Street Core PPI for PPI if present
  if (tabKey === 'ppi') {
    if (raw.core_wallstreet && typeof raw.core_wallstreet === 'object' && !flat.some((x) => x.id === 'ppi_core_ws')) {
      flat.unshift({
        ...raw.core_wallstreet,
        id: raw.core_wallstreet.id || 'ppi_core_ws',
        label: '核心 PPI（华尔街：剔除食品/能源）',
        series_id: raw.core_wallstreet.series_id || raw.core_wallstreet.series || 'WPUFD49104/WPSFD49104',
        note: '华尔街传统口径，仅剔除食品与能源'
      });
    }
    if (raw.core_bls && typeof raw.core_bls === 'object' && !flat.some((x) => x.id === 'ppi_core_bls')) {
      flat.unshift({
        ...raw.core_bls,
        id: raw.core_bls.id || 'ppi_core_bls',
        label: '核心 PPI（BLS：剔除食品/能源/贸易）',
        series_id: raw.core_bls.series_id || raw.core_bls.series || 'WPUFD49116/WPSFD49116',
        note: 'BLS 主口径，排除贸易服务利润波动'
      });
    }
  }

  // Group flat items by `parent` if present (e.g., ppi_breakdown), attaching to existing real parent node
  const hasParents = flat.some((it) => it && it.parent);
  if (hasParents) {
    const top = [];
    const topByLabel = new Map();
    const firstInit = Boolean(tabKey && !state.expandedNodes.has('__init_' + tabKey));

    flat.forEach((it, idx) => {
      if (!it || it.parent) return;
      const node = normalizeTreeNode(it, 'n-' + idx);
      top.push(node);
      topByLabel.set(String(node.label), node);
    });

    flat.forEach((it, idx) => {
      if (!it || !it.parent) return;
      const node = normalizeTreeNode(it, 'n-' + idx);
      const pKey = String(it.parent);
      let parentNode = topByLabel.get(pKey);
      if (!parentNode) {
        parentNode = {
          id: 'grp-' + topByLabel.size,
          label: pKey,
          code: '',
          weight: null,
          mom: null,
          yoy: null,
          ann3m: null,
          note: '',
          history: [],
          history_mom: [],
          history_3m_ann: [],
          children: []
        };
        top.push(parentNode);
        topByLabel.set(pKey, parentNode);
      }
      parentNode.children.push(node);
      if (firstInit) {
        state.expandedNodes.add(tabKey + ':' + parentNode.id);
      }
    });

    if (tabKey) state.expandedNodes.add('__init_' + tabKey);
    return top;
  }

  return flat.map((item, idx) => normalizeTreeNode(item, 'n-' + idx));
}

function normalizeTreeNode(item, fallbackId) {
  const id = String(item.id || item.series_id || item.seriesId || fallbackId);
  const mom = isNum(item.mom) ? toNum(item.mom) : (isNum(item.value) ? toNum(item.value) : null);
  const yoy = isNum(item.yoy) ? toNum(item.yoy) : null;
  const ann3m = isNum(item.ann_3m) ? toNum(item.ann_3m) : null;
  const weight = isNum(item.weight) ? toNum(item.weight) : (isNum(item.weight_pct) ? toNum(item.weight_pct) : null);
  const children = Array.isArray(item.children)
    ? item.children.map((ch, i) => normalizeTreeNode(ch, id + '-' + i))
    : [];
  return {
    id,
    label: item.label || item.name || id,
    code: item.series_id || item.seriesId || item.series || '',
    weight,
    mom,
    yoy,
    ann3m,
    note: item.note || '',
    history: Array.isArray(item.history) ? item.history : [],
    history_mom: Array.isArray(item.history_mom) ? item.history_mom : [],
    history_3m_ann: Array.isArray(item.history_3m_ann) ? item.history_3m_ann : [],
    children
  };
}

function drawInflationBreakdownChart(inf) {
  const tabKey = state.breakdownTab;
  const raw = inf ? inf[tabKey + '_breakdown'] : null;
  const nodes = normalizeBreakdownTree(raw, tabKey);
  const allNodes = flattenBreakdownNodes(nodes);
  const byId = new Map(allNodes.map((n) => [n.id, n]));
  const selectedIds = getBreakdownSelectedIds(tabKey, allNodes);
  const colorMap = getBreakdownColorMap(selectedIds);
  const mode = state.inflationMetric;
  const metricLabels = { yoy: 'YoY 同比', mom: 'MoM 环比', ann_3m: '3M 年化动量' };

  const titleEl = document.getElementById('bd-chart-title');
  if (titleEl) {
    titleEl.textContent = (BREAKDOWN_TAB_NAMES[tabKey] || tabKey.toUpperCase()) + '走势对比 · ' + (metricLabels[mode] || 'YoY 同比');
  }
  const countEl = document.getElementById('bd-chart-count');
  if (countEl) {
    countEl.textContent = '已选 ' + selectedIds.length + '/' + BREAKDOWN_MAX_SERIES;
  }
  const noticeEl = document.getElementById('bd-chart-notice');
  if (noticeEl) {
    if (state.breakdownNotice) {
      noticeEl.textContent = state.breakdownNotice;
      noticeEl.hidden = false;
    } else {
      noticeEl.textContent = '';
      noticeEl.hidden = true;
    }
  }

  const series = selectedIds
    .map((id) => {
      const node = byId.get(id);
      if (!node) return null;
      const data = pickBreakdownNodeHistory(node, mode);
      const latestPt = data.length > 0 ? data[data.length - 1] : null;
      return {
        key: node.id,
        name: node.label,
        data,
        latestVal: latestPt ? latestPt.value : null,
        color: colorMap.get(node.id) || C.COLORS.navy,
        width: node.id === 'all_items' || node.id === 'pce_supercore' || node.id === 'ppi_core_bls' ? 2.4 : 2.0,
        unit: '%',
        decimals: mode === 'mom' ? 2 : 1
      };
    })
    .filter(Boolean);

  const legHost = document.getElementById('legend-inflation-breakdown');
  if (legHost) {
    if (series.length === 0) {
      legHost.innerHTML = '<span class="metric-label-sub">当前未勾选对比分项，请点击下方表格行左侧色点叠加曲线，或点击「重置默认」。</span>';
    } else {
      legHost.innerHTML = series
        .map((s) => {
          const noData = s.data.length < 2;
          const cleanLatest = isNum(s.latestVal) ? normalizeZero(s.latestVal, s.decimals) : null;
          const valStr = cleanLatest !== null
            ? ((cleanLatest > 0 ? '+' : '') + cleanLatest.toFixed(s.decimals) + '%')
            : 'N/A';
          return (
            '<button type="button" class="legend-toggle bd-legend-chip' + (noData ? ' is-hidden' : '') + '" data-bd-legend-remove="' + escapeHtml(s.key) + '" title="点击移出对比图">' +
            '<span class="legend-swatch" style="background:' + s.color + '"></span>' +
            '<span class="bd-legend-name">' + escapeHtml(s.name) + '</span>' +
            '<span class="bd-legend-val tabular">' + escapeHtml(noData ? '暂无历史' : valStr) + '</span>' +
            '<span class="bd-legend-x" aria-hidden="true">×</span>' +
            '</button>'
          );
        })
        .join('');
    }
  }

  const chartHost = document.getElementById('chart-inflation-breakdown');
  if (chartHost) {
    const thresholds = mode === 'mom'
      ? [{ value: 0.0, label: '0.0% 零轴', tone: 'neutral' }]
      : [{ value: 2.0, label: '2.0% 联储通胀目标', tone: 'hot' }];
    C.renderLineChart(chartHost, {
      windowKey: state.timeWindow,
      height: 268,
      leftUnit: '%',
      leftDecimals: mode === 'mom' ? 2 : 1,
      includeZero: mode === 'mom',
      thresholds,
      series,
      ariaLabel: (BREAKDOWN_TAB_NAMES[tabKey] || '通胀分项') + '走势对比折线图',
      emptyTitle: selectedIds.length === 0 ? '未选择任何对比分项' : '所选分项当前口径暂无历史序列',
      emptySub: selectedIds.length === 0
        ? '请点击下方分项拆解表每行左侧色点勾选最多 6 条曲线，或点击右上角「重置默认」。'
        : '部分细分项暂无官方连续历史序列，可勾选其他分项或点击「重置默认」。'
    });
  }
}

function renderBreakdownTreeHTML(raw, tabKey) {
  const nodes = normalizeBreakdownTree(raw, tabKey);
  if (nodes.length === 0) {
    return '<div class="chart-empty"><div class="chart-empty-title">暂无 ' + escapeHtml(tabKey.toUpperCase()) + ' 分项拆解数据</div><div class="chart-empty-sub">合入 Schema v2 inflation.json 后自动渲染父子分项权重与涨跌热度。</div></div>';
  }

  const allNodes = flattenBreakdownNodes(nodes);
  const selectedIds = getBreakdownSelectedIds(tabKey, allNodes);
  const colorMap = getBreakdownColorMap(selectedIds);
  const mode = state.inflationMetric;
  const sparkRef = mode === 'mom' ? 0.0 : 2.0;
  const sparkDec = mode === 'mom' ? 2 : 1;
  const sparkHeaderLabel = mode === 'mom' ? '近 18M (MoM)' : mode === 'ann_3m' ? '近 18M (3M年化)' : '近 18M (YoY)';

  const checkAny = (list, pred) => list.some((n) => pred(n) || checkAny(n.children || [], pred));
  const hasWeight = checkAny(nodes, (n) => n.weight !== null);
  const hasAnn3m = checkAny(nodes, (n) => n.ann3m !== null);
  const rows = [];

  function pushNode(node, depth) {
    const hasKids = node.children.length > 0;
    const expanded = state.expandedNodes.has(tabKey + ':' + node.id);
    const isSelected = colorMap.has(node.id);
    const seriesColor = colorMap.get(node.id) || '';
    const hasHist = pickBreakdownNodeHistory(node, mode).length >= 2;
    const canToggle = hasAnyBreakdownHistory(node);

    const depthCls = depth === 1 ? 'tree-row-child' : depth >= 2 ? 'tree-row-depth-2' : '';
    const rowCls = [
      hasKids ? 'tree-row-parent' : '',
      depthCls,
      isSelected ? 'is-charted' : ''
    ].filter(Boolean).join(' ');

    const momCell = renderHeatCell(node.mom, '%', 0.25, 0.0, 2);
    const yoyCell = renderHeatCell(node.yoy, '%', 3.0, 2.0);
    const ann3Cell = renderHeatCell(node.ann3m, '%', 3.0, 2.0);

    const sparkData = pickBreakdownNodeHistory(node, mode);
    const sparkDefaultColor =
      mode === 'mom'
        ? (isNum(node.mom) && node.mom >= 0.3 ? C.COLORS.vermilion : isNum(node.mom) && node.mom <= 0 ? C.COLORS.pine : C.COLORS.ink2)
        : (isNum(mode === 'ann_3m' ? node.ann3m : node.yoy) && toNum(mode === 'ann_3m' ? node.ann3m : node.yoy) >= 3.0
            ? C.COLORS.vermilion
            : isNum(mode === 'ann_3m' ? node.ann3m : node.yoy) && toNum(mode === 'ann_3m' ? node.ann3m : node.yoy) <= 2.0
              ? C.COLORS.pine
              : C.COLORS.ink2);
    const sparkHtml = C.renderInlineSparklineSVG(sparkData, {
      months: 18,
      color: isSelected ? seriesColor : sparkDefaultColor,
      refValue: sparkRef,
      unit: '%',
      decimals: sparkDec,
      selected: isSelected,
      label: node.label
    });

    const dotStyle = isSelected ? ' style="--series-color:' + seriesColor + '"' : '';
    const dotTitle = !canToggle
      ? '该分项暂无官方历史序列'
      : isSelected
        ? '已叠加到折线图，点击移除'
        : '点击叠加到上方折线图对比';

    const toggleDotBtn =
      '<button type="button" class="bd-series-toggle' +
      (isSelected ? ' is-selected' : '') +
      (!canToggle ? ' is-disabled' : '') +
      '" data-bd-series-toggle="' + escapeHtml(node.id) + '"' +
      dotStyle +
      ' aria-pressed="' + (isSelected ? 'true' : 'false') + '"' +
      ' title="' + escapeHtml(dotTitle) + '"' +
      (!canToggle ? ' disabled' : '') + '>' +
      '<span class="bd-series-dot"></span>' +
      '</button>';

    const labelPart = hasKids
      ? '<button type="button" class="tree-toggle-btn" data-tree-id="' + escapeHtml(tabKey + ':' + node.id) + '" aria-expanded="' + (expanded ? 'true' : 'false') + '">' +
        ICONS.caret + '<span>' + escapeHtml(node.label) + '</span></button>'
      : (canToggle
          ? '<button type="button" class="bd-leaf-label-btn" data-bd-series-toggle="' + escapeHtml(node.id) + '" title="' + escapeHtml(dotTitle) + '">' + escapeHtml(node.label) + '</button>'
          : '<span class="bd-leaf-label-plain">' + escapeHtml(node.label) + '</span>');

    rows.push(
      '<tr class="' + rowCls + '">' +
      '<td>' +
      '<div class="bd-name-cell">' +
      toggleDotBtn +
      '<div class="bd-name-main">' +
      labelPart +
      (node.code ? '<span class="series-code">' + escapeHtml(node.code) + (!hasHist ? ' · 暂无历史' : '') + '</span>' : '') +
      '</div>' +
      '</div>' +
      '</td>' +
      (hasWeight ? '<td class="is-num tabular">' + (node.weight !== null ? node.weight.toFixed(1) + '%' : '—') + '</td>' : '') +
      '<td class="is-num tabular' + (mode === 'mom' ? ' is-active-metric' : '') + '">' + momCell + '</td>' +
      '<td class="is-num tabular' + (mode === 'yoy' ? ' is-active-metric' : '') + '">' + yoyCell + '</td>' +
      (hasAnn3m ? '<td class="is-num tabular' + (mode === 'ann_3m' ? ' is-active-metric' : '') + '">' + ann3Cell + '</td>' : '') +
      '<td class="bd-spark-cell">' + sparkHtml + '</td>' +
      '<td class="metric-label-sub">' + escapeHtml(node.note || '—') + '</td>' +
      '</tr>'
    );

    if (hasKids && expanded) {
      node.children.forEach((ch) => pushNode(ch, depth + 1));
    }
  }

  nodes.forEach((n) => pushNode(n, 0));

  const metaPeriod = raw && raw.period ? `统计期：${raw.period}` + (raw.released_at ? ` · 发布日：${raw.released_at}` : '') + (raw.source ? ` · ${raw.source}` : '') : '';

  return (
    (metaPeriod ? '<div class="metric-label-sub tabular" style="margin-bottom:8px">' + escapeHtml(metaPeriod) + '</div>' : '') +
    '<div class="table-scroll">' +
    '<table class="ledger-table bd-ledger-table">' +
    '<thead><tr>' +
    '<th>分项名称 <span class="th-hint">（点色点叠加曲线）</span></th>' +
    (hasWeight ? '<th class="is-num">权重</th>' : '') +
    '<th class="is-num' + (mode === 'mom' ? ' is-active-metric' : '') + '">环比 MoM</th>' +
    '<th class="is-num' + (mode === 'yoy' ? ' is-active-metric' : '') + '">同比 YoY</th>' +
    (hasAnn3m ? '<th class="is-num' + (mode === 'ann_3m' ? ' is-active-metric' : '') + '">3M 年化</th>' : '') +
    '<th class="bd-spark-th">' + escapeHtml(sparkHeaderLabel) + '</th>' +
    '<th>结构说明</th>' +
    '</tr></thead>' +
    '<tbody>' + rows.join('') + '</tbody>' +
    '</table>' +
    '</div>'
  );
}

function syncExpandAllButton(inf) {
  const expandAllBtn = document.getElementById('btn-expand-all-bd');
  if (!expandAllBtn) return;
  const tabKey = state.breakdownTab;
  const nodes = normalizeBreakdownTree(inf ? inf[tabKey + '_breakdown'] : null, tabKey);
  const parentIds = [];
  const walk = (n) => {
    if (n.children.length > 0) {
      parentIds.push(tabKey + ':' + n.id);
      n.children.forEach(walk);
    }
  };
  nodes.forEach(walk);
  if (parentIds.length === 0) {
    expandAllBtn.hidden = true;
    return;
  }
  expandAllBtn.hidden = false;
  const allOpen = parentIds.every((id) => state.expandedNodes.has(id));
  expandAllBtn.textContent = allOpen ? '收起全部层级' : '展开全部层级';
}

function updateInflationBreakdown(inf) {
  const bdHost = document.getElementById('inflation-breakdown-host');
  if (bdHost) {
    bdHost.innerHTML = renderBreakdownTreeHTML(inf[state.breakdownTab + '_breakdown'], state.breakdownTab);
  }
  drawInflationBreakdownChart(inf);
  syncExpandAllButton(inf);
}

function toggleBreakdownSeries(inf, nodeId) {
  const tabKey = state.breakdownTab;
  const nodes = normalizeBreakdownTree(inf[tabKey + '_breakdown'], tabKey);
  const allNodes = flattenBreakdownNodes(nodes);
  const target = allNodes.find((n) => n.id === nodeId);
  if (!target || !hasAnyBreakdownHistory(target)) return;

  const current = getBreakdownSelectedIds(tabKey, allNodes).slice();
  const idx = current.indexOf(nodeId);
  if (idx >= 0) {
    current.splice(idx, 1);
    state.breakdownSelected[tabKey] = current;
    state.breakdownNotice = '';
  } else {
    if (current.length >= BREAKDOWN_MAX_SERIES) {
      state.breakdownNotice = '最多同时对比 ' + BREAKDOWN_MAX_SERIES + ' 条曲线，请先取消勾选任意一项再叠加';
      drawInflationBreakdownChart(inf);
      return;
    }
    current.push(nodeId);
    state.breakdownSelected[tabKey] = current;
    state.breakdownNotice = '';
  }
  updateInflationBreakdown(inf);
}

function bindInflationInteractions(inf) {
  const metricCtrl = document.getElementById('inf-metric-ctrl');
  if (metricCtrl) {
    metricCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-inf-metric]');
      if (!btn) return;
      state.inflationMetric = btn.dataset.infMetric;
      savePrefs();
      state.breakdownNotice = '';
      metricCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      drawInflationCharts(getSeries('inflation', 'MEDIAN_CPI'), getSeries('inflation', 'TRIMMED_PCE'));
      updateInflationBreakdown(inf);
    });
  }

  const bdCtrl = document.getElementById('bd-tab-ctrl');
  const bdHost = document.getElementById('inflation-breakdown-host');
  if (bdCtrl && bdHost) {
    bdCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-bd]');
      if (!btn) return;
      state.breakdownTab = btn.dataset.bd;
      state.breakdownNotice = '';
      bdCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      updateInflationBreakdown(inf);
    });

    bdHost.addEventListener('click', (e) => {
      const seriesBtn = e.target.closest('[data-bd-series-toggle]');
      if (seriesBtn && !seriesBtn.disabled) {
        e.stopPropagation();
        toggleBreakdownSeries(inf, seriesBtn.dataset.bdSeriesToggle);
        return;
      }
      const treeBtn = e.target.closest('[data-tree-id]');
      if (!treeBtn) return;
      const tid = treeBtn.dataset.treeId;
      if (state.expandedNodes.has(tid)) state.expandedNodes.delete(tid);
      else state.expandedNodes.add(tid);
      bdHost.innerHTML = renderBreakdownTreeHTML(inf[state.breakdownTab + '_breakdown'], state.breakdownTab);
      syncExpandAllButton(inf);
    });
  }

  const bdLegHost = document.getElementById('legend-inflation-breakdown');
  if (bdLegHost) {
    bdLegHost.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-bd-legend-remove]');
      if (!btn) return;
      toggleBreakdownSeries(inf, btn.dataset.bdLegendRemove);
    });
  }

  const resetBtn = document.getElementById('btn-reset-bd-chart');
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      const tabKey = state.breakdownTab;
      const nodes = normalizeBreakdownTree(inf[tabKey + '_breakdown'], tabKey);
      const allNodes = flattenBreakdownNodes(nodes);
      state.breakdownSelected[tabKey] = getDefaultBreakdownSelection(tabKey, allNodes);
      state.breakdownNotice = '';
      updateInflationBreakdown(inf);
    });
  }

  const expandAllBtn = document.getElementById('btn-expand-all-bd');
  if (expandAllBtn && bdHost) {
    expandAllBtn.addEventListener('click', () => {
      const nodes = normalizeBreakdownTree(inf[state.breakdownTab + '_breakdown'], state.breakdownTab);
      const parentIds = [];
      const walk = (n) => {
        if (n.children.length > 0) {
          parentIds.push(state.breakdownTab + ':' + n.id);
          n.children.forEach(walk);
        }
      };
      nodes.forEach(walk);
      const allOpen = parentIds.length > 0 && parentIds.every((id) => state.expandedNodes.has(id));
      if (allOpen) {
        parentIds.forEach((id) => state.expandedNodes.delete(id));
      } else {
        parentIds.forEach((id) => state.expandedNodes.add(id));
      }
      bdHost.innerHTML = renderBreakdownTreeHTML(inf[state.breakdownTab + '_breakdown'], state.breakdownTab);
      syncExpandAllButton(inf);
    });
  }
}
