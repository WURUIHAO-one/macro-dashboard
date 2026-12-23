/* ==========================================================================
   VIEW 2B: Prop Desk — Vol Surface, CFTC COT Positioning & Cross-Asset Tape (#desk)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  isSeriesAvailable,
  getSeries,
  getAlignedPair,
  getValueOnDate,
  getUnavailableHint,
  renderSeriesValue,
  inferDecimals,
  formatSeriesDelta,
  inferSeriesTone,
  buildObjectiveTag,
  renderProvenanceBadge,
  readingGuideHTML,
  kpiRibbonItem
} from '../core.js';

const { isNum, toNum, normalizeZero, escapeHtml, formatValue, formatSignedDelta } = C;

function formatContracts(val, signed) {
  if (!isNum(val)) return 'N/A';
  const n = normalizeZero(val, 0);
  const sign = signed && n > 0 ? '+' : '';
  return sign + n.toLocaleString('en-US');
}

function formatCompactContracts(val, signed) {
  if (!isNum(val)) return 'N/A';
  const n = toNum(val);
  const abs = Math.abs(n);
  if (abs >= 1000000) {
    const scaled = normalizeZero(n / 1000000, 2);
    const sign = scaled < 0 ? '-' : (signed && scaled > 0 ? '+' : '');
    return sign + Math.abs(scaled).toFixed(2) + 'M';
  }
  if (abs >= 1000) {
    const scaled = normalizeZero(n / 1000, 1);
    const sign = scaled < 0 ? '-' : (signed && scaled > 0 ? '+' : '');
    return sign + Math.abs(scaled).toFixed(1) + 'K';
  }
  const clean = normalizeZero(n, 0);
  const sign = clean < 0 ? '-' : (signed && clean > 0 ? '+' : '');
  return sign + Math.abs(clean).toLocaleString('en-US');
}

function cotCrowdingBadge(pct3y, netVal) {
  if (!isNum(pct3y)) return { text: '分位待同步', tone: 'neutral' };
  const p = Math.round(toNum(pct3y));
  const n = isNum(netVal) ? toNum(netVal) : null;
  if (p >= 85) {
    return {
      text: (n !== null && n < 0) ? `3Y 偏多极值 · ${p}% 分位 (净空极低)` : `极度拥挤多头 · 3Y ${p}% 分位`,
      tone: 'hot'
    };
  }
  if (p <= 15) {
    return {
      text: (n !== null && n > 0) ? `3Y 偏空极值 · ${p}% 分位 (净多极低)` : `极度拥挤空头 · 3Y ${p}% 分位`,
      tone: 'hot'
    };
  }
  if (p >= 70) {
    return { text: `偏多区间 · 3Y ${p}% 分位`, tone: 'warn' };
  }
  if (p <= 30) {
    return { text: `偏空区间 · 3Y ${p}% 分位`, tone: 'warn' };
  }
  const dir = n !== null ? (n >= 0 ? '净多中性' : '净空中性') : '中性区间';
  return { text: `${dir} · 3Y ${p}% 分位`, tone: 'anchor' };
}

export function renderDeskView(root) {
  const desk = state.data.desk || {};
  const vix = getSeries('markets', 'VIXCLS');
  const dgs10 = getSeries('markets', 'DGS10');
  const hyOas = getSeries('markets', 'BAMLH0A0HYM2');
  const usJpSpread = getSeries('markets', 'US10Y_JP10Y_SPREAD');
  const jp10y = getSeries('markets', 'JP10Y');

  const vix9d = getSeries('desk', 'VIX9D');
  const vix3m = getSeries('desk', 'VIX3M');
  const vvix = getSeries('desk', 'VVIX');
  const skew = getSeries('desk', 'SKEW');
  const r3m = getSeries('desk', 'VIX_VIX3M_RATIO');
  const r9d = getSeries('desk', 'VIX9D_VIX_RATIO');
  const move = getSeries('desk', 'MOVE');
  const iwmSpy = getSeries('desk', 'IWM_SPY_RATIO');
  const rspSpy = getSeries('desk', 'RSP_SPY_RATIO');
  const smhSpot = getSeries('desk', 'SMH');
  const smhSpy = getSeries('desk', 'SMH_SPY_RATIO');
  const smhRv20 = getSeries('desk', 'SMH_RV_20D');
  const cuAu = getSeries('desk', 'COPPER_GOLD_RATIO');
  const dexjpus = getSeries('desk', 'DEXJPUS');
  const igOas = getSeries('desk', 'BAMLC0A0CM');

  const volSnap = Array.isArray(desk.vol_curve_snapshot) ? desk.vol_curve_snapshot : [];
  const volCone = desk.vol_cone || null;
  const cdxCredit = desk.cdx_credit || null;
  const cdxIg = cdxCredit && cdxCredit.indices ? cdxCredit.indices.CDX_IG_5Y : null;
  const cdxHy = cdxCredit && cdxCredit.indices ? cdxCredit.indices.CDX_HY_5Y : null;
  const hasCdx = Boolean((cdxIg && cdxIg.status === 'ok') || (cdxHy && cdxHy.status === 'ok'));
  const cotList = Array.isArray(desk.cot_positioning) ? desk.cot_positioning : [];

  // Strict same-date alignment for derived vol ratios & spreads (eliminates cross-day arithmetic mismatch)
  const aligned3m = getAlignedPair(vix, vix3m);
  const aligned9d = getAlignedPair(vix9d, vix);
  const usJpDate = (usJpSpread && usJpSpread.latest && usJpSpread.latest.date) || null;
  const jp10yOnUsJp = getValueOnDate(jp10y, usJpDate);
  const deskUsJpSub = jp10yOnUsJp && usJpDate
    ? `JP10Y ${formatValue(jp10yOnUsJp.value, '%', 3)} (${usJpDate.slice(5)})`
    : (isSeriesAvailable(jp10y) ? 'JP10Y ' + formatValue(jp10y.latest.value, '%', 3) : formatSeriesDelta(usJpSpread));

  // Term structure badge (Contango vs Backwardation)
  const r3mVal = aligned3m && isNum(aligned3m.ratio)
    ? aligned3m.ratio
    : (isSeriesAvailable(r3m) ? toNum(r3m.latest.value) : null);
  const termBadge = r3mVal === null
    ? { text: '期限结构待同步', tone: 'neutral' }
    : r3mVal >= 1.0
      ? { text: '贴水倒挂 Backwardation (≥1.00)', tone: 'hot' }
      : { text: '正常升水 Contango (<1.00)', tone: 'cool' };

  const r9dVal = aligned9d && isNum(aligned9d.ratio)
    ? aligned9d.ratio
    : (isSeriesAvailable(r9d) ? toNum(r9d.latest.value) : null);
  const eventBadge = r9dVal === null
    ? { text: '事件溢价待同步', tone: 'neutral' }
    : r9dVal >= 1.0
      ? { text: '短期事件溢价偏高 (>1.00)', tone: 'hot' }
      : { text: '短端事件定价温和', tone: 'cool' };

  const vvixVal = isSeriesAvailable(vvix) ? toNum(vvix.latest.value) : null;
  const skewVal = isSeriesAvailable(skew) ? toNum(skew.latest.value) : null;
  const tailBadge = vvixVal === null
    ? { text: '尾险数据待同步', tone: 'neutral' }
    : vvixVal >= 125
      ? { text: 'VVIX ≥ 125 剧烈波动警戒', tone: 'hot' }
      : vvixVal >= 110
        ? { text: 'VVIX ≥ 110 尾险观察带', tone: 'warn' }
        : (skewVal !== null && skewVal >= 145)
          ? { text: 'SKEW ≥ 145 左尾保护极贵', tone: 'hot' }
          : (skewVal !== null && skewVal >= 135)
            ? { text: 'SKEW ≥ 135 左尾偏度偏高', tone: 'warn' }
            : { text: '尾险溢价温和', tone: 'cool' };

  const moveVal = isSeriesAvailable(move) ? toNum(move.latest.value) : null;
  const moveBadge = moveVal === null
    ? { text: 'MOVE 暂不可用', tone: 'neutral' }
    : moveVal >= 120
      ? { text: '≥120 抵押品承压红线', tone: 'hot' }
      : moveVal >= 100
        ? { text: '≥100 债市波动警戒', tone: 'warn' }
        : { text: '<100 债市波动可控', tone: 'cool' };

  const spread9d30d = aligned9d
    ? formatSignedDelta(aligned9d.spread, 'pts', 2)
    : 'N/A';

  const snapDate = desk.vol_curve_as_of || (volSnap.find((p) => p && (p.aligned_date || p.date)) || {}).date || (aligned3m && aligned3m.date) || '—';

  const cdxDays = cdxCredit && isNum(cdxCredit.sample_trading_days)
    ? toNum(cdxCredit.sample_trading_days)
    : (cdxIg && Array.isArray(cdxIg.history) ? cdxIg.history.length : 0);
  const cdxStart = (cdxCredit && cdxCredit.sample_start_date) ||
    (cdxIg && Array.isArray(cdxIg.history) && cdxIg.history[0] ? cdxIg.history[0].date : '2026-11-27');
  const cdxDisclosureText = (cdxCredit && cdxCredit.sample_disclosure) ||
    `样本积累期 · 仅 ${cdxDays} 个交易日（自 ${cdxStart} 起，暂不计跨周期分位）`;

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">波动与筹码 · Prop Desk</h2>' +
    '<p class="view-lead">纯真钱交易台：只盯真金白银成交价格、期权隐含曲面定价与美国 CFTC 强制披露机构期货头寸，零问卷与主观预测。</p>' +
    '</div>' +
    '</div>' +

    // In-page quick anchors
    '<div class="sub-anchor-bar" id="desk-anchor-bar" aria-label="交易台板块快速定位">' +
    '<span class="sub-anchor-label">交易台分区</span>' +
    '<button type="button" class="sub-anchor-btn is-highlight" data-jump="sec-desk-vol">期权波动率曲面 &amp; MOVE</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-desk-cot">CFTC COT 机构持仓 (ES / NQ / ZN / 6J)</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-desk-cross">跨资产真钱校验 (广度 / 铜金比 / 信用分层)</button>' +
    '</div>' +

    // SECTION 1: Vol Surface & Bond Volatility (MOVE)
    '<section class="editorial-section" id="sec-desk-vol">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">期权波动率曲面 &amp; 债市波动率（Vol Surface + MOVE）</h3>' +
    '<span class="section-meta">CBOE 官方日频曲面 + ICE BofA MOVE · 实盘隐含定价</span>' +
    '</div>' +

    // 4 Core Temperature Cards (Broadsheet 4-col)
    '<div class="broadsheet-4col">' +
    // Card 1: VIX / VIX3M Term Structure (Strictly same-date aligned)
    '<article class="broadsheet-col" data-aligned-date="' + escapeHtml(aligned3m ? aligned3m.date : '') + '">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">VIX / VIX3M 期限结构</h4>' +
    '<div class="card-head-badges">' + renderProvenanceBadge(r3m) + '<span class="series-code">30D / 3M</span></div>' +
    '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + (r3mVal !== null ? escapeHtml(formatValue(r3mVal, 'ratio', 3)) : '<span class="tone-neutral">N/A</span>') + '</span>' +
    (formatSeriesDelta(r3m) ? '<span class="metric-delta tabular tone-' + termBadge.tone + '">' + escapeHtml(formatSeriesDelta(r3m)) + '</span>' : '') +
    '</div>' +
    '<span class="status-stamp is-' + termBadge.tone + '">' + escapeHtml(termBadge.text) + '</span>' +
    C.renderPercentileBarHTML(r3m && r3m.latest ? r3m.latest.percentile_5y : null, r3m && r3m.latest ? r3m.latest.percentile_3y : null, termBadge.tone) +
    '<div class="sub-metrics">' +
    '<div class="sub-metric-row"><span class="sub-metric-k">VIX (30D)</span><span class="sub-metric-v tabular">' + (aligned3m ? escapeHtml(formatValue(aligned3m.a, 'pts', 2)) : renderSeriesValue(vix)) + '</span></div>' +
    '<div class="sub-metric-row"><span class="sub-metric-k">VIX3M (3M)</span><span class="sub-metric-v tabular">' + (aligned3m ? escapeHtml(formatValue(aligned3m.b, 'pts', 2)) : renderSeriesValue(vix3m)) + '</span></div>' +
    (aligned3m ? '<div class="sub-metric-row"><span class="sub-metric-k">对齐交易日</span><span class="sub-metric-v tabular">对齐日 ' + escapeHtml(aligned3m.date) + '</span></div>' : '') +
    '</div>' +
    '</article>' +

    // Card 2: VIX9D / VIX Event Premium (Strictly same-date aligned)
    '<article class="broadsheet-col" data-aligned-date="' + escapeHtml(aligned9d ? aligned9d.date : '') + '">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">VIX9D / VIX 短期事件溢价</h4>' +
    '<div class="card-head-badges">' + renderProvenanceBadge(r9d) + '<span class="series-code">9D / 30D</span></div>' +
    '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + (r9dVal !== null ? escapeHtml(formatValue(r9dVal, 'ratio', 3)) : '<span class="tone-neutral">N/A</span>') + '</span>' +
    (formatSeriesDelta(r9d) ? '<span class="metric-delta tabular tone-' + eventBadge.tone + '">' + escapeHtml(formatSeriesDelta(r9d)) + '</span>' : '') +
    '</div>' +
    '<span class="status-stamp is-' + eventBadge.tone + '">' + escapeHtml(eventBadge.text) + '</span>' +
    C.renderPercentileBarHTML(r9d && r9d.latest ? r9d.latest.percentile_5y : null, r9d && r9d.latest ? r9d.latest.percentile_3y : null, eventBadge.tone) +
    '<div class="sub-metrics">' +
    '<div class="sub-metric-row"><span class="sub-metric-k">VIX9D / VIX</span><span class="sub-metric-v tabular">' + (aligned9d ? escapeHtml(formatValue(aligned9d.a, 'pts', 2) + ' / ' + formatValue(aligned9d.b, 'pts', 2)) : renderSeriesValue(vix9d)) + '</span></div>' +
    '<div class="sub-metric-row"><span class="sub-metric-k">9D − 30D 利差</span><span class="sub-metric-v tabular">' + escapeHtml(spread9d30d) + '</span></div>' +
    (aligned9d ? '<div class="sub-metric-row"><span class="sub-metric-k">对齐交易日</span><span class="sub-metric-v tabular">对齐日 ' + escapeHtml(aligned9d.date) + '</span></div>' : '') +
    '</div>' +
    '</article>' +

    // Card 3: VVIX & SKEW Tail Risk
    '<article class="broadsheet-col">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">VVIX / SKEW 尾险温度</h4>' +
    '<div class="card-head-badges">' + renderProvenanceBadge(vvix) + '<span class="series-code">CBOE TAIL</span></div>' +
    '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + renderSeriesValue(vvix) + '</span>' +
    (formatSeriesDelta(vvix) ? '<span class="metric-delta tabular tone-' + tailBadge.tone + '">' + escapeHtml(formatSeriesDelta(vvix)) + '</span>' : '') +
    '</div>' +
    '<span class="status-stamp is-' + tailBadge.tone + '">' + escapeHtml(tailBadge.text) + '</span>' +
    C.renderPercentileBarHTML(vvix && vvix.latest ? vvix.latest.percentile_5y : null, vvix && vvix.latest ? vvix.latest.percentile_3y : null, tailBadge.tone) +
    '<div class="sub-metrics">' +
    '<div class="sub-metric-row"><span class="sub-metric-k">SKEW 左尾偏度</span><span class="sub-metric-v tabular">' + renderSeriesValue(skew) + '</span></div>' +
    '<div class="sub-metric-row"><span class="sub-metric-k">SKEW 近 5 年分位</span><span class="sub-metric-v tabular">' + (skew && skew.latest && isNum(skew.latest.percentile_5y) ? Math.round(toNum(skew.latest.percentile_5y)) + '%' : 'N/A') + '</span></div>' +
    '</div>' +
    '</article>' +

    // Card 4: MOVE Bond Volatility
    '<article class="broadsheet-col">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">MOVE 美债波动率</h4>' +
    '<div class="card-head-badges">' + renderProvenanceBadge(move) + '<span class="series-code">BOND VOL</span></div>' +
    '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + renderSeriesValue(move) + '</span>' +
    (formatSeriesDelta(move) ? '<span class="metric-delta tabular tone-' + moveBadge.tone + '">' + escapeHtml(formatSeriesDelta(move)) + '</span>' : '') +
    '</div>' +
    '<span class="status-stamp is-' + moveBadge.tone + '">' + escapeHtml(moveBadge.text) + '</span>' +
    C.renderPercentileBarHTML(move && move.latest ? move.latest.percentile_5y : null, move && move.latest ? move.latest.percentile_3y : null, moveBadge.tone) +
    '<div class="sub-metrics">' +
    '<div class="sub-metric-row"><span class="sub-metric-k">最新收盘日</span><span class="sub-metric-v tabular">' + escapeHtml((move && move.latest && move.latest.date) || 'N/A') + '</span></div>' +
    '<div class="sub-metric-row"><span class="sub-metric-k">10Y 美债 DGS10</span><span class="sub-metric-v tabular">' + renderSeriesValue(dgs10) + '</span></div>' +
    '</div>' +
    '</article>' +
    '</div>' +

    // Dual Deep Charts under Vol Surface
    '<div class="split-equal" style="margin-top:20px">' +
    // Left: VIX/VIX3M Term Structure History (Switchable to VIX9D/VIX or VIX vs VIX3M)
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title" id="desk-vol-left-title">' + getDeskVolLeftTitle() + '</h4>' +
    '<p class="sheet-subtitle tabular">最新交易日：' + escapeHtml((r3m && r3m.latest && r3m.latest.date) || 'N/A') + ' · CBOE 官方收盘</p>' +
    '</div>' +
    '<div class="segmented-control" id="desk-vol-left-ctrl">' +
    '<button type="button" class="seg-btn' + (state.deskVolLeftMode === 'ratio3m' ? ' is-active' : '') + '" data-vol-left="ratio3m">VIX / VIX3M</button>' +
    '<button type="button" class="seg-btn' + (state.deskVolLeftMode === 'ratio9d' ? ' is-active' : '') + '" data-vol-left="ratio9d">VIX9D / VIX</button>' +
    '<button type="button" class="seg-btn' + (state.deskVolLeftMode === 'levels' ? ' is-active' : '') + '" data-vol-left="levels">VIX vs VIX3M</button>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('VIX / VIX3M 突破 1.00 红线进入贴水倒挂（Backwardation），说明机构抢购近月保护、波动率曲面承压；切换 VIX9D / VIX 可提前捕捉单周重磅事件（FOMC / CPI）前的超短端定价溢价。') +
    '<div class="chart-host" id="chart-desk-vol-left"></div>' +
    '</div>' +

    // Right: Current Vol Curve Shape (9D -> 30D -> 3M) + MOVE / VVIX / SKEW History
    '<div class="data-sheet">' +
    '<div class="desk-curve-block">' +
    '<div class="desk-curve-head">' +
    '<span class="desk-curve-title">当日波动率期限曲面（9D → 30D → 3M）</span>' +
    '<span class="status-stamp is-' + termBadge.tone + ' tabular">对齐日 ' + escapeHtml(snapDate) + ' · ' + (r3mVal !== null && r3mVal >= 1 ? '贴水倒挂' : '正常升水') + '</span>' +
    '</div>' +
    '<div class="chart-host is-volcurve" id="chart-desk-vol-curve"></div>' +
    '</div>' +
    '<div class="desk-right-divider"></div>' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title" id="desk-vol-right-title">' + getDeskVolRightTitle() + '</h4>' +
    '</div>' +
    '<div class="segmented-control" id="desk-vol-right-ctrl">' +
    '<button type="button" class="seg-btn' + (state.deskVolRightMode === 'move' ? ' is-active' : '') + '" data-vol-right="move">MOVE 债市</button>' +
    '<button type="button" class="seg-btn' + (state.deskVolRightMode === 'vvix' ? ' is-active' : '') + '" data-vol-right="vvix">VVIX</button>' +
    '<button type="button" class="seg-btn' + (state.deskVolRightMode === 'skew' ? ' is-active' : '') + '" data-vol-right="skew">SKEW 尾偏</button>' +
    '</div>' +
    '</div>' +
    '<div class="chart-host" id="chart-desk-vol-right"></div>' +
    '</div>' +
    '</div>' +
    renderSpyVolConeSheetHTML(volCone) +
    '</section>' +

    // SECTION 2: CFTC COT Institutional Futures Positioning
    '<section class="editorial-section" id="sec-desk-cot">' +
    '<div class="section-bar">' +
    '<div>' +
    '<h3 class="section-title">CFTC COT 机构真金白银期货持仓（TFF 周频）</h3>' +
    '<span class="section-meta">美国商品期货交易委员会官方强制披露 · 杠杆基金（对冲基金）vs 资管机构（长线真钱）</span>' +
    '</div>' +
    '<div class="section-controls">' +
    '<span class="nav-controls-label">持仓口径</span>' +
    '<div class="segmented-control" id="desk-cot-unit-ctrl">' +
    '<button type="button" class="seg-btn' + (state.deskCotUnit === 'net' ? ' is-active' : '') + '" data-cot-unit="net">净手数 (Contracts)</button>' +
    '<button type="button" class="seg-btn' + (state.deskCotUnit === 'pct_oi' ? ' is-active' : '') + '" data-cot-unit="pct_oi">占未平仓 (% OI)</button>' +
    '</div>' +
    '</div>' +
    '</div>' +
    '<div class="cot-grid" id="desk-cot-grid">' +
    (cotList.length > 0
      ? cotList.map(renderDeskCotCardHTML).join('')
      : '<div class="chart-empty"><div class="chart-empty-title">CFTC COT 机构持仓数据暂不可用</div><div class="chart-empty-sub">运行 scripts/fetch_macro.py 拉取官方 CFTC TFF 接口后自动展示。</div></div>') +
    '</div>' +
    '</section>' +

    // SECTION 3: Cross-Asset Real-Money Tape (2x2)
    '<section class="editorial-section" id="sec-desk-cross">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">跨资产真钱校验（Cross-Asset Tape）</h3>' +
    '<span class="section-meta">小盘风险偏好 · 等权广度 · 铜金比 vs 10Y 美债 · 信用分层与美日套息</span>' +
    '</div>' +
    '<div class="cross-asset-grid">' +
    // Panel 1: IWM / SPY
    renderCrossAssetRatioSheet('小盘 / 大盘风险偏好比（IWM / SPY）', 'chart-desk-iwm-spy', iwmSpy, '罗素 2000 相对标普 500 强弱直接检验美国本土周期与中小盘融资环境：比率持续走弱说明风险偏好收缩至权重蓝筹。') +
    // Panel 2: RSP / SPY
    renderCrossAssetRatioSheet('等权 / 市值加权广度比（RSP / SPY）', 'chart-desk-rsp-spy', rspSpy, '标普 500 等权 ETF 除以市值加权 ETF：比率抬升代表赚钱效应向全市场扩散，创新低代表指数高度依赖头部巨头抱团。') +
    // Panel 3: Copper / Gold + 10Y Treasury Overlay Toggle
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">铜金比（Copper / Gold × 1000）vs 10Y 美债</h4>' +
    '<p class="sheet-subtitle tabular">最新：' + escapeHtml((cuAu && cuAu.latest && cuAu.latest.date) || 'N/A') + ' · COMEX 期货真钱定价</p>' +
    '</div>' +
    '<button type="button" class="btn-outline" id="btn-toggle-cuau-dgs10">' +
    (state.deskCuAuOverlayDgs10 ? '隐藏 10Y 美债叠加' : '叠加 10Y 美债') +
    '</button>' +
    '</div>' +
    readingGuideHTML('铜反映工业扩张需求，金反映避险与货币对冲：当 10Y 美债收益率与铜金比同向走高说明增长定价驱动，显著背离往往指向财政供给或避险溢价主导。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('铜金比 (×1000)', renderSeriesValue(cuAu, { decimals: 3 }), formatSeriesDelta(cuAu), inferSeriesTone(cuAu)) +
    kpiRibbonItem('10Y 美债 DGS10', renderSeriesValue(dgs10), formatSeriesDelta(dgs10), 'anchor') +
    kpiRibbonItem('近 5 年分位', cuAu && cuAu.latest && isNum(cuAu.latest.percentile_5y) ? escapeHtml(Math.round(toNum(cuAu.latest.percentile_5y)) + '%') : 'N/A', '铜金比历史水位', 'neutral') +
    '</div>' +
    '<div class="chart-host" id="chart-desk-cu-au"></div>' +
    C.renderPercentileBarHTML(cuAu && cuAu.latest ? cuAu.latest.percentile_5y : null, cuAu && cuAu.latest ? cuAu.latest.percentile_3y : null, inferSeriesTone(cuAu)) +
    '</div>' +
    // Panel 4: Credit Stratification (IG OAS vs HY OAS), CFTC 5Y CDX & USD/JPY Carry
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title" id="desk-credit-title">' + getDeskCreditTitle() + '</h4>' +
    '<p class="sheet-subtitle tabular" id="desk-credit-sub">' + getDeskCreditSub() + '</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(state.deskCreditTab === 'usdjpy' ? dexjpus : state.deskCreditTab === 'cdx' ? cdxCredit : igOas) +
    '<div class="segmented-control" id="desk-credit-ctrl">' +
    '<button type="button" class="seg-btn' + (state.deskCreditTab === 'oas' ? ' is-active' : '') + '" data-desk-credit="oas">IG vs HY OAS</button>' +
    (hasCdx ? '<button type="button" class="seg-btn' + (state.deskCreditTab === 'cdx' ? ' is-active' : '') + '" data-desk-credit="cdx">CFTC 5Y CDX</button>' : '') +
    '<button type="button" class="seg-btn' + (state.deskCreditTab === 'usdjpy' ? ' is-active' : '') + '" data-desk-credit="usdjpy">USD / JPY</button>' +
    '</div>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('高收益债利差（HY OAS）率先反映低评级企业违约风险，投资级利差（IG OAS）走阔标志系统性信用收紧；切换 CFTC 5Y CDX 可核验 DTCC 互换仓库主力掉期真实成交（IG bp / HY pts），切换 USD/JPY 可叠加美日 10Y 利差（US10Y − JP10Y）对照上方 6J 日元期货空头拥挤度。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('高收益 HY OAS', renderSeriesValue(hyOas), formatSeriesDelta(hyOas), inferSeriesTone(hyOas)) +
    kpiRibbonItem('投资级 IG OAS', renderSeriesValue(igOas), isSeriesAvailable(igOas) ? formatSeriesDelta(igOas) : '待 FRED Key', inferSeriesTone(igOas)) +
    (hasCdx
      ? kpiRibbonItem(
          '5Y CDX IG / HY',
          escapeHtml((cdxIg && isNum(cdxIg.value) ? cdxIg.value.toFixed(1) + 'bp' : 'N/A') + ' · ' + (cdxHy && isNum(cdxHy.value) ? cdxHy.value.toFixed(2) : 'N/A')),
          'DTCC SDR ' + escapeHtml((cdxCredit && cdxCredit.as_of_date) ? cdxCredit.as_of_date.slice(5) : ''),
          'anchor'
        )
      : '') +
    kpiRibbonItem('USD / JPY 汇率', renderSeriesValue(dexjpus), isSeriesAvailable(dexjpus) ? formatSeriesDelta(dexjpus) : '待 FRED Key', 'anchor') +
    kpiRibbonItem('美日 10Y 利差', renderSeriesValue(usJpSpread), deskUsJpSub, 'warn') +
    '</div>' +
    (hasCdx
      ? '<div class="cdx-disclosure-note tabular" id="desk-cdx-disclosure"' + (state.deskCreditTab === 'cdx' ? '' : ' hidden') + '>' + escapeHtml(cdxDisclosureText) + '</div>'
      : '') +
    '<div class="chart-host" id="chart-desk-credit-fx"></div>' +
    '<div id="desk-credit-pct-host"' + (state.deskCreditTab === 'oas' ? '' : ' hidden') + '>' +
    C.renderPercentileBarHTML(
      igOas && igOas.latest ? igOas.latest.percentile_5y : null,
      igOas && igOas.latest ? igOas.latest.percentile_3y : null,
      inferSeriesTone(igOas),
      {
        pct20y: igOas && igOas.latest ? igOas.latest.percentile_20y : null,
        zscore20y: igOas && igOas.latest ? igOas.latest.zscore_20y : null,
        regimeBasis: igOas && igOas.latest ? igOas.latest.regime_basis : '20y_structural',
        isFred3yCap: true
      }
    ) +
    '</div>' +
    '</div>' +
    '</div>' +
    // Compact SMH Semiconductor Spot Lens row (SMH/SPY relative strength & SMH 20D RV)
    '<div class="split-equal" style="margin-top:16px">' +
    renderCrossAssetRatioSheet(
      '半导体 / 大盘相对强弱比（SMH / SPY）',
      'chart-desk-smh-spy',
      smhSpy,
      'VanEck 半导体 ETF（SMH 现货收盘 ' + (isSeriesAvailable(smhSpot) ? formatValue(smhSpot.latest.value, 'USD', 2) : 'N/A') + '）相对标普 500（SPY）按共同交易日对齐的相对强弱比，监测 AI 与半导体资本开支周期的超额动量。'
    ) +
    renderCrossAssetRatioSheet(
      'SMH 20日年化实现波动率（20D RV）',
      'chart-desk-smh-rv20',
      smhRv20,
      '基于 SMH 近 20 个交易日对数收益率样本标准差年化（√252 × 100%，与上方 SPY 波动率锥 20D RV 口径完全一致），监测半导体核心高贝塔资产的真实波动水位。'
    ) +
    '</div>' +
    '</section>';

  bindDeskInteractions(desk);
  drawDeskCharts(desk);
}

function getDeskVolLeftTitle() {
  if (state.deskVolLeftMode === 'ratio9d') return 'VIX9D / VIX 短期事件溢价比走势';
  if (state.deskVolLeftMode === 'levels') return 'VIX (30D) vs VIX3M (3M) 绝对水平双线';
  return 'VIX / VIX3M 波动率期限结构比走势';
}

function getDeskVolRightTitle() {
  if (state.deskVolRightMode === 'vvix') return 'VVIX 波动率的波动率走势（110 / 125 警戒）';
  if (state.deskVolRightMode === 'skew') return 'SKEW 左尾偏度走势（135 / 145 警戒）';
  return 'ICE BofA MOVE 美债波动率走势（100 / 120 警戒）';
}

function renderDeskCotCardHTML(cot) {
  const isPct = state.deskCotUnit === 'pct_oi';
  const levPct3y = (isPct && isNum(cot.lev_pct_oi_percentile_3y))
    ? cot.lev_pct_oi_percentile_3y
    : cot.lev_percentile_3y;
  const amPct3y = (isPct && isNum(cot.asset_mgr_pct_oi_percentile_3y))
    ? cot.asset_mgr_pct_oi_percentile_3y
    : cot.asset_mgr_percentile_3y;
  const crowd = cotCrowdingBadge(levPct3y, isPct ? cot.lev_net_pct_oi : cot.lev_net);
  const levMain = isPct
    ? (isNum(cot.lev_net_pct_oi) ? formatSignedDelta(cot.lev_net_pct_oi, '%', 2) : 'N/A')
    : formatCompactContracts(cot.lev_net, true);
  const amMain = isPct
    ? (isNum(cot.asset_mgr_net_pct_oi) ? formatSignedDelta(cot.asset_mgr_net_pct_oi, '%', 2) : 'N/A')
    : formatCompactContracts(cot.asset_mgr_net, true);
  const lev1w = isNum(cot.lev_delta_1w) ? '1W ' + formatCompactContracts(cot.lev_delta_1w, true) + ' 手' : '';
  const am1w = isNum(cot.asset_mgr_delta_1w) ? '1W ' + formatCompactContracts(cot.asset_mgr_delta_1w, true) + ' 手' : '';
  const levTone = isNum(cot.lev_net) ? (toNum(cot.lev_net) >= 0 ? 'cool' : 'hot') : 'neutral';
  const amTone = isNum(cot.asset_mgr_net) ? (toNum(cot.asset_mgr_net) >= 0 ? 'anchor' : 'warn') : 'neutral';

  return (
    '<article class="data-sheet cot-card">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<div class="cot-title-line">' +
    '<span class="cot-code-stamp">' + escapeHtml(cot.code) + '</span>' +
    '<h4 class="sheet-title">' + escapeHtml(cot.name) + '</h4>' +
    '</div>' +
    '<p class="sheet-subtitle tabular">' + escapeHtml(cot.exchange || 'CME') + ' · 代码 ' + escapeHtml(cot.contract_code) + ' · 截至 ' + escapeHtml(cot.latest_date || 'N/A') + ' · OI ' + escapeHtml(formatCompactContracts(cot.open_interest, false)) + '</p>' +
    '</div>' +
    '<span class="status-stamp is-' + crowd.tone + ' tabular">' + escapeHtml(crowd.text) + '</span>' +
    '</div>' +
    (cot.focus ? '<p class="cot-focus-note">' + escapeHtml(cot.focus) + '</p>' : '') +
    '<div class="cot-dual-metrics">' +
    '<div class="cot-metric-box">' +
    '<div class="cot-metric-head">' +
    '<span class="cot-metric-label"><span class="tt-dot" style="background:' + C.COLORS.vermilion + '"></span>杠杆基金净头寸</span>' +
    (lev1w ? '<span class="cot-metric-delta tabular">' + escapeHtml(lev1w) + '</span>' : '') +
    '</div>' +
    '<div class="cot-metric-val tabular tone-' + levTone + '">' + escapeHtml(levMain) + (isPct ? ' <small>OI</small>' : ' <small>手</small>') + '</div>' +
    C.renderPercentileBarHTML(null, levPct3y, crowd.tone) +
    '</div>' +
    '<div class="cot-metric-box">' +
    '<div class="cot-metric-head">' +
    '<span class="cot-metric-label"><span class="tt-dot" style="background:' + C.COLORS.navy + '"></span>资管机构净头寸</span>' +
    (am1w ? '<span class="cot-metric-delta tabular">' + escapeHtml(am1w) + '</span>' : '') +
    '</div>' +
    '<div class="cot-metric-val tabular tone-' + amTone + '">' + escapeHtml(amMain) + (isPct ? ' <small>OI</small>' : ' <small>手</small>') + '</div>' +
    C.renderPercentileBarHTML(null, amPct3y, 'anchor') +
    '</div>' +
    '</div>' +
    '<div class="chart-host" id="chart-cot-' + escapeHtml(cot.code) + '"></div>' +
    '</article>'
  );
}

function getDeskCreditTitle() {
  if (state.deskCreditTab === 'usdjpy') return '美日套息汇率（USD / JPY）vs 美日 10Y 利差';
  if (state.deskCreditTab === 'cdx') return 'CFTC 5Y CDX 信用指数掉期（IG bp / HY pts）';
  return '信用利差分层（IG OAS vs HY OAS）';
}

function getDeskCreditSub() {
  if (state.deskCreditTab === 'usdjpy') return 'USD/JPY 即期汇率叠加 US10Y − JP10Y 利差，联动 6J 日元期货监测套息平仓';
  if (state.deskCreditTab === 'cdx') return 'DTCC 互换数据仓库（SDR）5Y 主力合约新成交加权均价 · 右轴价格倒置：向上=信用恶化';
  return '投资级 vs 高收益级风险定价分层';
}

function renderSpyVolConeSheetHTML(volCone) {
  const wins = volCone && Array.isArray(volCone.windows) ? volCone.windows : [];
  const w20 = wins.find((w) => w.window === '20D');
  const vrp20 = w20 && isNum(w20.iv_minus_rv) ? toNum(w20.iv_minus_rv) : null;
  const coneStamp = vrp20 === null
    ? '<span class="status-stamp is-neutral">VRP 待同步</span>'
    : vrp20 >= 2.0
      ? '<span class="status-stamp is-hot tabular">20D VRP ' + escapeHtml(formatSignedDelta(vrp20, ' pts', 2)) + ' · IV 相对 RV 偏贵</span>'
      : vrp20 <= -2.0
        ? '<span class="status-stamp is-cool tabular">20D VRP ' + escapeHtml(formatSignedDelta(vrp20, ' pts', 2)) + ' · IV 相对 RV 偏便宜</span>'
        : '<span class="status-stamp is-anchor tabular">20D VRP ' + escapeHtml(formatSignedDelta(vrp20, ' pts', 2)) + ' · 隐含与实现接近</span>';

  const boxesHtml = wins.map((w) => {
    const hasVrp = isNum(w.iv_minus_rv);
    const vrpVal = hasVrp ? toNum(w.iv_minus_rv) : null;
    const pillCls = !hasVrp ? 'is-neutral' : (vrpVal >= 0 ? 'is-rich' : 'is-cheap');
    const pillTxt = !hasVrp
      ? '无 6M 官方 IV 对照'
      : 'VRP ' + formatSignedDelta(vrpVal, ' pts', 2) + (vrpVal >= 0 ? ' 偏贵' : ' 偏便宜');
    return (
      '<div class="vrp-window-box">' +
      '<div class="vrp-window-head">' +
      '<span class="vrp-window-label tabular">' + escapeHtml(w.window) + ' 窗口</span>' +
      '<span class="vrp-window-pct tabular">5Y ' + Math.round(toNum(w.current_rv_pct)) + '% 分位</span>' +
      '</div>' +
      '<div class="vrp-window-vals tabular">' +
      '<span>RV <strong>' + toNum(w.current_rv).toFixed(2) + '</strong></span>' +
      '<span>' + (isNum(w.iv) ? escapeHtml(w.iv_source || 'IV') + ' <strong class="tone-hot">' + toNum(w.iv).toFixed(2) + '</strong>' : '中位 ' + toNum(w.median).toFixed(1)) + '</span>' +
      '</div>' +
      '<span class="vrp-pill tabular ' + pillCls + '">' + escapeHtml(pillTxt) + '</span>' +
      '</div>'
    );
  }).join('');

  return (
    '<div class="data-sheet vol-cone-sheet" id="card-desk-vol-cone">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">SPY 波动率锥（5Y RV 分位通道 vs 当前 IV 定位）</h4>' +
    '<p class="sheet-subtitle tabular">对齐日 ' + escapeHtml((volCone && (volCone.aligned_date || volCone.as_of_date)) || 'N/A') + ' · 5 年滚动实现波动率（年化 √252）同日对照 CBOE VIX9D / VIX / VIX3M</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(volCone) +
    coneStamp +
    '</div>' +
    '</div>' +
    readingGuideHTML('灰带为 SPY 过去 5 年各期限实现波动率（RV）的 P25–P75 四分位通道，浅灰虚线为 5Y 极值包络，深藏青折线为当前实现波动 RV，砖红菱形为当前期权隐含波动 IV。VRP = IV − RV 为正代表期权偏贵（卖波占优），为负代表期权相对已实现波动偏便宜（买保划算）。') +
    '<div class="vol-cone-legend">' +
    '<span class="vol-cone-legend-item"><i class="vc-swatch-outer"></i>5Y Min–Max 包络</span>' +
    '<span class="vol-cone-legend-item"><i class="vc-swatch-band"></i>5Y P25–P75 核心通道</span>' +
    '<span class="vol-cone-legend-item"><i class="vc-swatch-line is-dashed"></i>5Y 中位数</span>' +
    '<span class="vol-cone-legend-item"><i class="vc-swatch-line"></i>当前实现波动 RV (SPY)</span>' +
    '<span class="vol-cone-legend-item"><i class="vc-swatch-diamond"></i>当前隐含波动 IV (VIX9D / VIX / VIX3M)</span>' +
    '</div>' +
    '<div class="chart-host" id="chart-desk-vol-cone"></div>' +
    (boxesHtml ? '<div class="vol-cone-vrp-strip">' + boxesHtml + '</div>' : '') +
    '</div>'
  );
}

function renderCrossAssetRatioSheet(title, chartId, s, guide) {
  const tag = buildObjectiveTag(s);
  const dec = inferDecimals(s);
  return (
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">' + escapeHtml(title) + '</h4>' +
    '<p class="sheet-subtitle tabular">最新：' + escapeHtml((s && s.latest && s.latest.date) || 'N/A') + ' · ' + escapeHtml((s && s.source_series) || '') + '</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(s) +
    '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
    '</div>' +
    '</div>' +
    readingGuideHTML(guide) +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-lg tabular">' + renderSeriesValue(s, { decimals: dec }) + '</span>' +
    (formatSeriesDelta(s) ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(formatSeriesDelta(s)) + '</span>' : '') +
    '</div>' +
    '<div class="chart-host" id="' + chartId + '"></div>' +
    C.renderPercentileBarHTML(s && s.latest ? s.latest.percentile_5y : null, s && s.latest ? s.latest.percentile_3y : null, tag.tone) +
    '</div>'
  );
}

function bindDeskInteractions(desk) {
  const anchorBar = document.getElementById('desk-anchor-bar');
  if (anchorBar) {
    anchorBar.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-jump]');
      if (!btn) return;
      const target = document.getElementById(btn.dataset.jump);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  const volLeftCtrl = document.getElementById('desk-vol-left-ctrl');
  if (volLeftCtrl) {
    volLeftCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-vol-left]');
      if (!btn) return;
      state.deskVolLeftMode = btn.dataset.volLeft;
      volLeftCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      const titleEl = document.getElementById('desk-vol-left-title');
      if (titleEl) titleEl.textContent = getDeskVolLeftTitle();
      drawDeskVolLeftChart();
    });
  }

  const volRightCtrl = document.getElementById('desk-vol-right-ctrl');
  if (volRightCtrl) {
    volRightCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-vol-right]');
      if (!btn) return;
      state.deskVolRightMode = btn.dataset.volRight;
      volRightCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      const titleEl = document.getElementById('desk-vol-right-title');
      if (titleEl) titleEl.textContent = getDeskVolRightTitle();
      drawDeskVolRightChart();
    });
  }

  const cotCtrl = document.getElementById('desk-cot-unit-ctrl');
  const cotGrid = document.getElementById('desk-cot-grid');
  if (cotCtrl && cotGrid) {
    cotCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-cot-unit]');
      if (!btn) return;
      state.deskCotUnit = btn.dataset.cotUnit;
      cotCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      const cotList = Array.isArray(desk.cot_positioning) ? desk.cot_positioning : [];
      cotGrid.innerHTML = cotList.map(renderDeskCotCardHTML).join('');
      drawDeskCotCharts(cotList);
    });
  }

  const cuAuBtn = document.getElementById('btn-toggle-cuau-dgs10');
  if (cuAuBtn) {
    cuAuBtn.addEventListener('click', () => {
      state.deskCuAuOverlayDgs10 = !state.deskCuAuOverlayDgs10;
      cuAuBtn.textContent = state.deskCuAuOverlayDgs10 ? '隐藏 10Y 美债叠加' : '叠加 10Y 美债';
      drawDeskCuAuChart();
    });
  }

  const creditCtrl = document.getElementById('desk-credit-ctrl');
  if (creditCtrl) {
    creditCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-desk-credit]');
      if (!btn) return;
      state.deskCreditTab = btn.dataset.deskCredit;
      creditCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      const titleEl = document.getElementById('desk-credit-title');
      if (titleEl) titleEl.textContent = getDeskCreditTitle();
      const subEl = document.getElementById('desk-credit-sub');
      if (subEl) subEl.textContent = getDeskCreditSub();
      const discEl = document.getElementById('desk-cdx-disclosure');
      if (discEl) discEl.hidden = state.deskCreditTab !== 'cdx';
      const pctHost = document.getElementById('desk-credit-pct-host');
      if (pctHost) pctHost.hidden = state.deskCreditTab !== 'oas';
      drawDeskCreditFxChart(desk);
    });
  }
}

function drawDeskVolLeftChart() {
  const host = document.getElementById('chart-desk-vol-left');
  if (!host) return;
  if (state.deskVolLeftMode === 'ratio9d') {
    const r9d = getSeries('desk', 'VIX9D_VIX_RATIO');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 295,
      leftUnit: 'ratio',
      leftDecimals: 2,
      thresholds: [{ value: 1.0, label: '1.00 短期事件溢价线', tone: 'warn' }],
      series: [{
        key: 'VIX9D_VIX_RATIO',
        name: 'VIX9D / VIX 短期比',
        data: r9d ? r9d.history : [],
        color: C.COLORS.ochre,
        area: true,
        unit: 'ratio',
        decimals: 3
      }]
    });
  } else if (state.deskVolLeftMode === 'levels') {
    const vix = getSeries('markets', 'VIXCLS');
    const vix3m = getSeries('desk', 'VIX3M');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 295,
      leftDecimals: 1,
      thresholds: [{ value: 20, label: '20 波动中枢', tone: 'warn' }],
      series: [
        { key: 'VIXCLS', name: 'VIX (30D)', data: vix ? vix.history : [], color: C.COLORS.vermilion, unit: 'pts', decimals: 2 },
        { key: 'VIX3M', name: 'VIX3M (3M)', data: vix3m ? vix3m.history : [], color: C.COLORS.navy, dash: '4 3', unit: 'pts', decimals: 2 }
      ]
    });
  } else {
    const r3m = getSeries('desk', 'VIX_VIX3M_RATIO');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 295,
      leftUnit: 'ratio',
      leftDecimals: 2,
      thresholds: [{ value: 1.0, label: '1.00 贴水倒挂红线', tone: 'hot' }],
      series: [{
        key: 'VIX_VIX3M_RATIO',
        name: 'VIX / VIX3M 期限比',
        data: r3m ? r3m.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: 'ratio',
        decimals: 3
      }]
    });
  }
}

function drawDeskVolRightChart() {
  const host = document.getElementById('chart-desk-vol-right');
  if (!host) return;
  if (state.deskVolRightMode === 'vvix') {
    const vvix = getSeries('desk', 'VVIX');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 195,
      leftDecimals: 0,
      thresholds: [
        { value: 110, label: '110 观察线', tone: 'warn', align: 'left' },
        { value: 125, label: '125 警戒线', tone: 'hot' }
      ],
      series: [{ key: 'VVIX', name: 'CBOE VVIX', data: vvix ? vvix.history : [], color: C.COLORS.ochre, area: true, unit: 'pts', decimals: 2 }]
    });
  } else if (state.deskVolRightMode === 'skew') {
    const skew = getSeries('desk', 'SKEW');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 195,
      leftDecimals: 0,
      thresholds: [
        { value: 135, label: '135 观察线', tone: 'warn', align: 'left' },
        { value: 145, label: '145 警戒线', tone: 'hot' }
      ],
      series: [{ key: 'SKEW', name: 'CBOE SKEW', data: skew ? skew.history : [], color: C.COLORS.navy, area: true, unit: 'pts', decimals: 2 }]
    });
  } else {
    const move = getSeries('desk', 'MOVE');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 195,
      leftDecimals: 0,
      thresholds: [
        { value: 100, label: '100 警戒线', tone: 'warn', align: 'left' },
        { value: 120, label: '120 抵押品承压', tone: 'hot' }
      ],
      series: [{ key: 'MOVE', name: 'ICE BofA MOVE', data: move ? move.history : [], color: C.COLORS.vermilion, area: true, unit: 'pts', decimals: 2 }],
      emptyTitle: 'MOVE 债市波动率暂不可用',
      emptySub: getUnavailableHint(move)
    });
  }
}

function drawDeskCotCharts(cotList) {
  const isPct = state.deskCotUnit === 'pct_oi';
  (cotList || []).forEach((cot) => {
    const host = document.getElementById('chart-cot-' + cot.code);
    if (!host) return;
    const hist = Array.isArray(cot.history) ? cot.history : [];
    const levPts = hist.map((p) => ({ date: p.date, value: isPct ? p.lev_net_pct_oi : p.lev_net }));
    const amPts = hist.map((p) => ({ date: p.date, value: isPct ? p.asset_mgr_net_pct_oi : p.asset_mgr_net }));
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 200,
      leftUnit: isPct ? '%' : 'contracts_axis',
      leftDecimals: isPct ? 0 : undefined,
      includeZero: true,
      thresholds: [{ value: 0, label: '0 轴多空分水岭', tone: 'neutral' }],
      series: [
        {
          key: cot.code + '_LEV',
          name: '杠杆基金净头寸',
          data: levPts,
          color: C.COLORS.vermilion,
          unit: isPct ? '%' : '手',
          decimals: isPct ? 2 : 0
        },
        {
          key: cot.code + '_AM',
          name: '资管机构净头寸',
          data: amPts,
          color: C.COLORS.navy,
          unit: isPct ? '%' : '手',
          decimals: isPct ? 2 : 0
        }
      ],
      emptyTitle: cot.name + ' COT 历史暂不可用',
      emptySub: '待 CFTC TFF 官方接口返回周频持仓历史。'
    });
  });
}

function drawDeskCuAuChart() {
  const host = document.getElementById('chart-desk-cu-au');
  if (!host) return;
  const cuAu = getSeries('desk', 'COPPER_GOLD_RATIO');
  const dgs10 = getSeries('markets', 'DGS10');
  const series = [
    {
      key: 'COPPER_GOLD_RATIO',
      name: '铜金比 (×1000)',
      data: cuAu ? cuAu.history : [],
      color: C.COLORS.ochre,
      area: !state.deskCuAuOverlayDgs10,
      axis: 'left',
      unit: 'ratio',
      decimals: 3
    }
  ];
  if (state.deskCuAuOverlayDgs10 && isSeriesAvailable(dgs10)) {
    series.push({
      key: 'DGS10',
      name: '10Y 美债 (右轴)',
      data: dgs10.history,
      color: C.COLORS.navy,
      dash: '4 3',
      axis: 'right',
      unit: '%',
      decimals: 2
    });
  }
  C.renderLineChart(host, {
    windowKey: state.timeWindow,
    height: 215,
    leftUnit: 'ratio',
    leftDecimals: 2,
    rightUnit: '%',
    rightDecimals: 2,
    series,
    emptyTitle: '铜金比暂不可用',
    emptySub: getUnavailableHint(cuAu)
  });
}

function drawDeskCreditFxChart(desk) {
  const host = document.getElementById('chart-desk-credit-fx');
  if (!host) return;
  const deskData = desk || state.data.desk || {};
  if (state.deskCreditTab === 'cdx') {
    const cdx = deskData.cdx_credit || {};
    const ig = cdx.indices && cdx.indices.CDX_IG_5Y;
    const hy = cdx.indices && cdx.indices.CDX_HY_5Y;
    const series = [];
    if (ig && Array.isArray(ig.history) && ig.history.length >= 2) {
      series.push({
        key: 'CDX_IG_5Y',
        name: 'CDX.NA.IG 5Y 利差 (左轴 bp)',
        data: ig.history,
        color: C.COLORS.navy,
        axis: 'left',
        unit: 'bps',
        decimals: 1
      });
    }
    if (hy && Array.isArray(hy.history) && hy.history.length >= 2) {
      series.push({
        key: 'CDX_HY_5Y',
        name: 'CDX.NA.HY 5Y 价格 (右轴倒置 pts)',
        data: hy.history,
        color: C.COLORS.vermilion,
        dash: '4 3',
        axis: 'right',
        unit: 'pts',
        decimals: 2
      });
    }
    C.renderLineChart(host, {
      windowKey: 'MAX',
      height: 215,
      leftUnit: 'bps',
      leftDecimals: 1,
      rightUnit: 'pts',
      rightDecimals: 1,
      invertRightAxis: true,
      series,
      emptyTitle: 'CFTC 5Y CDX 掉期数据暂不可用',
      emptySub: '待 DTCC CFTC SDR 官方每日成交报告同步。'
    });
  } else if (state.deskCreditTab === 'usdjpy') {
    const fx = getSeries('desk', 'DEXJPUS');
    const usJp = getSeries('markets', 'US10Y_JP10Y_SPREAD');
    const fxSeries = [{
      key: 'DEXJPUS',
      name: 'USD / JPY 即期汇率 (左轴)',
      data: fx ? fx.history : [],
      color: C.COLORS.navy,
      area: !isSeriesAvailable(usJp),
      axis: 'left',
      unit: 'JPY',
      decimals: 2
    }];
    if (isSeriesAvailable(usJp)) {
      fxSeries.push({
        key: 'US10Y_JP10Y_SPREAD',
        name: 'US10Y − JP10Y 利差 (右轴 %)',
        data: usJp.history,
        color: C.COLORS.ochre,
        dash: '4 3',
        axis: 'right',
        unit: '%',
        decimals: 2
      });
    }
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 215,
      leftDecimals: 1,
      rightUnit: '%',
      rightDecimals: 2,
      thresholds: [{ value: 155, label: '155 日元干预关注区', tone: 'warn', align: 'left' }],
      series: fxSeries,
      emptyTitle: 'USD / JPY 汇率（DEXJPUS）待 FRED_API_KEY 同步',
      emptySub: getUnavailableHint(fx)
    });
  } else {
    const hy = getSeries('markets', 'BAMLH0A0HYM2');
    const ig = getSeries('desk', 'BAMLC0A0CM');
    const series = [];
    if (isSeriesAvailable(hy)) {
      series.push({
        key: 'BAMLH0A0HYM2',
        name: '高收益债 HY OAS',
        data: hy.history,
        color: C.COLORS.vermilion,
        axis: 'left',
        unit: '%',
        decimals: 2
      });
    }
    if (isSeriesAvailable(ig)) {
      series.push({
        key: 'BAMLC0A0CM',
        name: '投资级 IG OAS',
        data: ig.history,
        color: C.COLORS.navy,
        axis: 'left',
        unit: '%',
        decimals: 2
      });
    }
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 215,
      leftUnit: '%',
      leftDecimals: 1,
      thresholds: [{ value: 4.0, label: 'HY 400bps 压力警示', tone: 'warn' }],
      series,
      emptyTitle: '信用利差序列暂不可用',
      emptySub: getUnavailableHint(ig)
    });
  }
}

function drawDeskCharts(desk) {
  const volCurveHost = document.getElementById('chart-desk-vol-curve');
  if (volCurveHost) {
    C.renderVolCurveChart(volCurveHost, {
      points: Array.isArray(desk.vol_curve_snapshot) ? desk.vol_curve_snapshot : [],
      height: 126
    });
  }
  const volConeHost = document.getElementById('chart-desk-vol-cone');
  if (volConeHost) {
    C.renderVolConeChart(volConeHost, {
      windows: desk.vol_cone && Array.isArray(desk.vol_cone.windows) ? desk.vol_cone.windows : [],
      height: 255
    });
  }
  drawDeskVolLeftChart();
  drawDeskVolRightChart();
  drawDeskCotCharts(Array.isArray(desk.cot_positioning) ? desk.cot_positioning : []);

  const iwmSpy = getSeries('desk', 'IWM_SPY_RATIO');
  const iwmHost = document.getElementById('chart-desk-iwm-spy');
  if (iwmHost) {
    C.renderLineChart(iwmHost, {
      windowKey: state.timeWindow,
      height: 215,
      leftUnit: 'ratio',
      leftDecimals: 3,
      series: [{
        key: 'IWM_SPY_RATIO',
        name: 'IWM / SPY 风险偏好比',
        data: iwmSpy ? iwmSpy.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: 'ratio',
        decimals: 4
      }],
      emptyTitle: 'IWM / SPY 暂不可用',
      emptySub: getUnavailableHint(iwmSpy)
    });
  }

  const rspSpy = getSeries('desk', 'RSP_SPY_RATIO');
  const rspHost = document.getElementById('chart-desk-rsp-spy');
  if (rspHost) {
    C.renderLineChart(rspHost, {
      windowKey: state.timeWindow,
      height: 215,
      leftUnit: 'ratio',
      leftDecimals: 3,
      series: [{
        key: 'RSP_SPY_RATIO',
        name: 'RSP / SPY 市场广度比',
        data: rspSpy ? rspSpy.history : [],
        color: C.COLORS.pine,
        area: true,
        unit: 'ratio',
        decimals: 4
      }],
      emptyTitle: 'RSP / SPY 暂不可用',
      emptySub: getUnavailableHint(rspSpy)
    });
  }

  const smhSpy = getSeries('desk', 'SMH_SPY_RATIO');
  const smhSpyHost = document.getElementById('chart-desk-smh-spy');
  if (smhSpyHost) {
    C.renderLineChart(smhSpyHost, {
      windowKey: state.timeWindow,
      height: 215,
      leftUnit: 'ratio',
      leftDecimals: 3,
      series: [{
        key: 'SMH_SPY_RATIO',
        name: 'SMH / SPY 相对强弱比',
        data: smhSpy ? smhSpy.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: 'ratio',
        decimals: 4
      }],
      emptyTitle: 'SMH / SPY 暂不可用',
      emptySub: getUnavailableHint(smhSpy)
    });
  }

  const smhRv20 = getSeries('desk', 'SMH_RV_20D');
  const smhRvHost = document.getElementById('chart-desk-smh-rv20');
  if (smhRvHost) {
    C.renderLineChart(smhRvHost, {
      windowKey: state.timeWindow,
      height: 215,
      leftUnit: '%',
      leftDecimals: 0,
      thresholds: [
        { value: 30, label: '30% 波动偏高', tone: 'warn', align: 'left' },
        { value: 45, label: '45% 高波动警戒', tone: 'hot' }
      ],
      series: [{
        key: 'SMH_RV_20D',
        name: 'SMH 20D 实现波动率',
        data: smhRv20 ? smhRv20.history : [],
        color: C.COLORS.vermilion,
        area: true,
        unit: '%',
        decimals: 2
      }],
      emptyTitle: 'SMH 20D RV 暂不可用',
      emptySub: getUnavailableHint(smhRv20)
    });
  }

  drawDeskCuAuChart();
  drawDeskCreditFxChart();
}
