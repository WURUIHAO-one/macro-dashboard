/* ==========================================================================
   VIEW 2: Fed, Treasury, Rates & Liquidity (#markets) — Core Trader View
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
  inferSeriesTone,
  buildObjectiveTag,
  renderProvenanceBadge,
  readingGuideHTML,
  kpiRibbonItem,
  renderUpcomingAuctionsTableHTML,
  getEventTimestampMs,
  formatCountdown,
  getUpcomingTier1Events,
  getAlignedPair,
  getValueOnDate,
  getCommonLatestDate,
  formatSepRate
} from '../core.js';

const { isNum, toNum, escapeHtml, formatValue, formatSignedDelta } = C;

export function renderMarketsView(root) {
  const mkt = state.data.markets || {};
  const fomc = mkt.fomc || {};
  const directives = mkt.fed_policy_directives || {};
  const tools = directives.policy_tools || {};
  const plumbing = mkt.treasury_plumbing || {};
  const tgaDaily = plumbing.tga_daily || null;
  const issuanceMix = Array.isArray(plumbing.issuance_mix_monthly) ? plumbing.issuance_mix_monthly : [];
  const upcomingAuctions = Array.isArray(plumbing.upcoming_auctions) ? plumbing.upcoming_auctions : [];
  const auctions = Array.isArray(plumbing.recent_key_auctions) ? plumbing.recent_key_auctions : [];

  const netLiq = getSeries('markets', 'NET_LIQUIDITY');
  const walcl = getSeries('markets', 'WALCL');
  const tgaSer = getSeries('markets', 'WTREGEN');
  const rrp = getSeries('markets', 'RRPONTSYD');
  const sofr = getSeries('markets', 'SOFR');
  const sofrP75 = getSeries('markets', 'SOFR_P75');
  const sofrP99 = getSeries('markets', 'SOFR_P99');
  const sofr99Spread = getSeries('markets', 'SOFR_99_MEDIAN_SPREAD');
  const srfUsage = getSeries('markets', 'SRF_USAGE');
  const discountWin = getSeries('markets', 'WLCFLPCL');
  const effr = getSeries('markets', 'EFFR');
  const sofrIorb = getSeries('markets', 'SOFR_IORB_SPREAD');
  const wresbal = getSeries('markets', 'WRESBAL');
  const resBankAssets = getSeries('markets', 'RESERVES_BANK_ASSETS_RATIO');
  const resGdp = getSeries('markets', 'RESERVES_GDP_RATIO');
  const totbkcr = getSeries('markets', 'TOTBKCR');
  const mip = mkt.market_implied_path || null;

  const dgs2 = getSeries('markets', 'DGS2');
  const dgs10 = getSeries('markets', 'DGS10');
  const t10y2y = getSeries('markets', 'T10Y2Y');
  const t10y3m = getSeries('markets', 'T10Y3M');
  const dfii10 = getSeries('markets', 'DFII10');
  const sp500 = getSeries('markets', 'SP500');
  const dgs2Effr = getSeries('markets', 'DGS2_EFFR_SPREAD');
  const acmTp10 = getSeries('markets', 'ACM_TP10');
  const dxyIce = getSeries('markets', 'DXY');
  const dtwex = getSeries('markets', 'DTWEXBGS');
  const jp10y = getSeries('markets', 'JP10Y');
  const usJpSpread = getSeries('markets', 'US10Y_JP10Y_SPREAD');

  const condKeys = [
    { key: 'VIXCLS', title: 'VIX 波动率指数', color: C.COLORS.vermilion },
    { key: 'BAMLH0A0HYM2', title: '高收益信用利差 HY OAS', color: C.COLORS.ochre },
    { key: 'NFCI', title: '芝加哥联储金融条件 NFCI', color: C.COLORS.navy },
    { key: 'CP_TBILL_SPREAD', title: '3M AA 商票 − 国库券利差', color: C.COLORS.vermilion },
    { key: 'DTWEXBGS', title: '广义贸易加权美元指数', color: C.COLORS.pine }
  ];

  // FOMC target range
  const targetRange = tools.fed_funds_target || fomc.range_text || fomc.target_range || fomc.current_range || 'N/A';
  const nextFomcEv = getUpcomingTier1Events().find((e) => /FOMC/i.test(String(e.indicator || e.title)));
  const nextFomcCountdown = nextFomcEv
    ? formatCountdown(getEventTimestampMs(nextFomcEv))
    : (fomc.next_meeting_period || fomc.next_meeting || '待排期');
  const latestDecisionDate = fomc.latest_meeting_date || fomc.latest_decision_date || fomc.decision_date || 'N/A';
  const latestActionText = fomc.action || fomc.latest_action || '';
  const isNetLiqPartial = (netLiq && netLiq.status === 'partial') || (walcl && walcl.status === 'partial');

  // TGA facts (2dp precision matching #pulse)
  const tgaValStr = tgaDaily && isNum(tgaDaily.balance_b_usd) ? formatValue(tgaDaily.balance_b_usd, '$B', 2) : 'N/A';
  const tgaD1w = tgaDaily && isNum(tgaDaily.delta_1w_b_usd) ? toNum(tgaDaily.delta_1w_b_usd) : null;
  const tgaD4w = tgaDaily && isNum(tgaDaily.delta_4w_b_usd) ? toNum(tgaDaily.delta_4w_b_usd) : null;
  const tgaDirectionBadge = tgaD4w !== null
    ? (tgaD4w > 0
        ? `<span class="status-stamp is-hot">近 4 周财政抽水 ${escapeHtml(formatSignedDelta(tgaD4w, '$B', 2))}</span>`
        : tgaD4w < 0
          ? `<span class="status-stamp is-cool">近 4 周财政放水 ${escapeHtml(formatSignedDelta(tgaD4w, '$B', 2))}</span>`
          : '<span class="status-stamp">近 4 周基本持平</span>')
    : '<span class="status-stamp">待同步 TGA 日频数据</span>';

  // Same-date aligned Net Liquidity KPI components (H.4.1 Wednesday anchor)
  const netLiqDate = (netLiq && netLiq.latest && netLiq.latest.date) || null;
  const walclAligned = getValueOnDate(walcl, netLiqDate);
  const tgaAligned = getValueOnDate(tgaSer, netLiqDate);
  const rrpAligned = getValueOnDate(rrp, netLiqDate);
  const rrpLatestDate = (rrp && rrp.latest && rrp.latest.date) || null;
  const rrpAlignedValHtml = rrpAligned
    ? escapeHtml(formatValue(rrpAligned.value, rrp && rrp.unit ? rrp.unit : 'B USD', 2))
    : renderSeriesValue(rrp);
  const rrpAlignedSub = rrpAligned && netLiqDate
    ? (rrpLatestDate && rrpLatestDate !== netLiqDate && isSeriesAvailable(rrp)
        ? `对齐日 ${netLiqDate.slice(5)} · 最新 ${rrpLatestDate.slice(5)} ${formatValue(rrp.latest.value, rrp.unit || 'B USD', 2)}`
        : `对齐日 ${netLiqDate.slice(5)}`)
    : formatSeriesDelta(rrp);

  // Same-date aligned 2Y / 10Y / Spreads KPI strip
  const ratesAlignedDate = getCommonLatestDate([dgs2, dgs10, t10y2y, t10y3m]);
  const dgs2Al = getValueOnDate(dgs2, ratesAlignedDate);
  const dgs10Al = getValueOnDate(dgs10, ratesAlignedDate);
  const t10y2yAl = getValueOnDate(t10y2y, ratesAlignedDate);
  const t10y3mAl = getValueOnDate(t10y3m, ratesAlignedDate);
  const t10y2yLatestDate = (t10y2y && t10y2y.latest && t10y2y.latest.date) || null;
  const ratesAlignSub = ratesAlignedDate
    ? `对齐日 ${ratesAlignedDate}` + (t10y2yLatestDate && t10y2yLatestDate !== ratesAlignedDate && isSeriesAvailable(t10y2y)
        ? ` · 最新 ${t10y2yLatestDate.slice(5)} 10Y-2Y ${formatSignedDelta(t10y2y.latest.value, 'pp', 2)}`
        : '')
    : '';
  const t10y2yDispVal = t10y2yAl
    ? escapeHtml(formatSignedDelta(t10y2yAl.value, 'pp', 2))
    : (isSeriesAvailable(t10y2y) ? escapeHtml(formatSignedDelta(t10y2y.latest.value, 'pp', 2)) : '<span class="tone-neutral">N/A</span>');
  const t10y3mDispVal = t10y3mAl
    ? escapeHtml(formatSignedDelta(t10y3mAl.value, 'pp', 2))
    : (isSeriesAvailable(t10y3m) ? escapeHtml(formatSignedDelta(t10y3m.latest.value, 'pp', 2)) : '<span class="tone-neutral">N/A</span>');
  const t10y2yAlDelta = (t10y2yAl && isNum(t10y2yAl.prevValue))
    ? formatSignedDelta((t10y2yAl.value - t10y2yAl.prevValue) * 100, 'bp', 0)
    : formatSeriesDelta(t10y2y);
  const t10y3mAlDelta = (t10y3mAl && isNum(t10y3mAl.prevValue))
    ? formatSignedDelta((t10y3mAl.value - t10y3mAl.prevValue) * 100, 'bp', 0)
    : formatSeriesDelta(t10y3m);

  // Same-date aligned US10Y - JP10Y KPI strip
  const usJpPair = getAlignedPair(dgs10, jp10y);
  const usJpDate = (usJpSpread && usJpSpread.latest && usJpSpread.latest.date) || (usJpPair && usJpPair.date) || null;
  const dgs10UsJp = getValueOnDate(dgs10, usJpDate);
  const jp10yUsJp = getValueOnDate(jp10y, usJpDate);
  const jp10yLatestDate = (jp10y && jp10y.latest && jp10y.latest.date) || null;
  const usJpSubNote = (usJpDate ? `对齐日 ${usJpDate}` : '对齐日 N/A') +
    ' · 日本财务省 MOF 官方日债 CSV' +
    (jp10yLatestDate && usJpDate && jp10yLatestDate !== usJpDate && isSeriesAvailable(jp10y)
      ? ` · 最新 JP10Y (${jp10yLatestDate.slice(5)}) ${formatValue(jp10y.latest.value, '%', 3)}`
      : '');

  // Latest issuance bills share & MTD subtitle
  const latestIss = issuanceMix.length > 0 ? issuanceMix[issuanceMix.length - 1] : null;
  const billsShareStr = latestIss && isNum(latestIss.bills_share_pct)
    ? formatValue(latestIss.bills_share_pct, '%', 1) + (latestIss.is_mtd ? ' (MTD)' : '')
    : 'N/A';
  const latestIssMonthText = latestIss
    ? (latestIss.is_mtd
        ? `${latestIss.month} (MTD${latestIss.as_of_date ? ' 截至 ' + String(latestIss.as_of_date).slice(5) : ''})`
        : latestIss.month)
    : 'N/A';

  // SOFR-IORB badge & WRESBAL badge
  const siVal = isSeriesAvailable(sofrIorb) ? toNum(sofrIorb.latest.value) : null;
  const s99Val = isSeriesAvailable(sofr99Spread) ? toNum(sofr99Spread.latest.value) : null;
  const srfVal = isSeriesAvailable(srfUsage) ? toNum(srfUsage.latest.value) : null;
  const dwVal = isSeriesAvailable(discountWin) ? toNum(discountWin.latest.value) : null;
  const sofrPctNote = (isSeriesAvailable(sofrP75) && isSeriesAvailable(sofrP99))
    ? 'P75 ' + formatValue(sofrP75.latest.value, '%', 2) + ' · P99 ' + formatValue(sofrP99.latest.value, '%', 2)
    : 'NY Fed SOFR 分位';
  const siBadge = siVal === null
    ? '<span class="status-stamp">待同步 SOFR−IORB</span>'
    : siVal > 0
      ? `<span class="status-stamp is-hot">高于 0bp 紧绷红线 (${escapeHtml(formatSignedDelta(siVal, 'bp', 1))})</span>`
      : `<span class="status-stamp is-cool">回购充裕 (${escapeHtml(formatSignedDelta(siVal, 'bp', 1))})</span>`;

  const wrVal = isSeriesAvailable(wresbal) ? toNum(wresbal.latest.value) : null;
  const rbaVal = isSeriesAvailable(resBankAssets) ? toNum(resBankAssets.latest.value) : null;
  const rgdpVal = isSeriesAvailable(resGdp) ? toNum(resGdp.latest.value) : null;
  const wrBadge = rbaVal !== null
    ? (rbaVal < 12.0
        ? `<span class="status-stamp is-hot">准备金/银行资产 ${rbaVal.toFixed(1)}% (&lt;12% LCLoR红线)</span>`
        : rbaVal < 13.0
          ? `<span class="status-stamp is-warn">准备金/银行资产 ${rbaVal.toFixed(1)}% (12–13% 警戒带)</span>`
          : `<span class="status-stamp is-cool">准备金/银行资产 ${rbaVal.toFixed(1)}% (充裕带)</span>`)
    : rgdpVal !== null
      ? (rgdpVal < 10.0
          ? `<span class="status-stamp is-hot">准备金/GDP ${rgdpVal.toFixed(1)}% (&lt;10% LCLoR红线)</span>`
          : rgdpVal < 11.0
            ? `<span class="status-stamp is-warn">准备金/GDP ${rgdpVal.toFixed(1)}% (10–11% 警戒带)</span>`
            : `<span class="status-stamp is-cool">准备金/GDP ${rgdpVal.toFixed(1)}% (充裕带)</span>`)
      : wrVal === null
        ? '<span class="status-stamp">待同步准备金序列</span>'
        : wrVal < 3.0
          ? `<span class="status-stamp is-warn">低于 $3.0T 参考带 (${escapeHtml(formatValue(wrVal, '$T', 2))})</span>`
          : `<span class="status-stamp is-cool">高于 $3.0T 充裕带 (${escapeHtml(formatValue(wrVal, '$T', 2))})</span>`;

  const mipDomGap = mip && isNum(mip.dominant_gap_bps)
    ? toNum(mip.dominant_gap_bps)
    : (mip && isNum(mip.market_vs_sep_gap_bps) ? toNum(mip.market_vs_sep_gap_bps) : null);
  const mipGapTone = mipDomGap === null ? 'neutral' : (mipDomGap >= 25 ? 'hot' : mipDomGap <= -25 ? 'cool' : (Math.abs(mipDomGap) >= 15 ? 'warn' : 'anchor'));
  const mipBadgeText = (mip && (mip.multi_horizon_gap_label || mip.market_vs_sep_label)) || '';
  const mipGapBadge = mipBadgeText
    ? '<span class="status-stamp is-' + mipGapTone + ' tabular">市场 vs 点阵图：' + escapeHtml(mipBadgeText) + '</span>'
    : '';
  const overlayArr = mip && Array.isArray(mip.dotplot_overlay) ? mip.dotplot_overlay : [];
  const hasZqOv = overlayArr.some((o) => o && o.instrument_type === 'CME_ZQ_Futures');
  const hasSofrOv = overlayArr.some((o) => o && o.instrument_type === 'CME_SOFR_Futures');
  const hasFbOv = overlayArr.some((o) => o && o.fallback);
  const mipLegendLabel = (hasZqOv && hasSofrOv)
    ? '市场期货隐含路径（2027 ZQ / 2028 SOFR）'
    : (hasZqOv && hasFbOv)
      ? '市场隐含路径（2027 ZQ / 2028 美债远期兜底）'
      : (hasZqOv ? 'CME ZQ 期货隐含路径' : '美债远期隐含路径（兜底）');

  // DGS2 - EFFR implied pricing badge & SEP 2027 reference
  const deVal = isSeriesAvailable(dgs2Effr) ? toNum(dgs2Effr.latest.value) : null;
  const deBadge = deVal === null
    ? '<span class="status-stamp">待同步利差</span>'
    : deVal > 15
      ? `<span class="status-stamp is-hot">隐含加息定价 ${escapeHtml(formatSignedDelta(deVal, 'bp', 0))}</span>`
      : deVal < -15
        ? `<span class="status-stamp is-cool">隐含降息定价 ${escapeHtml(formatSignedDelta(deVal, 'bp', 0))}</span>`
        : `<span class="status-stamp is-anchor">接近中性 (${escapeHtml(formatSignedDelta(deVal, 'bp', 0))})</span>`;

  const sepPts = normalizeSepPoints(fomc);
  const sep2027 = sepPts.find((p) => p.horizon === '2027');
  const acmTag = buildObjectiveTag(acmTp10);

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">联储・财政与流动性</h2>' +
    '<p class="view-lead">美股与期权交易的核心分母面板：FOMC 政策工具箱、美联储净流动性、银行间资金面压力、财政部 TGA 与发债排期、美债曲线及金融条件温度。</p>' +
    '</div>' +
    '</div>' +

    // Quick in-page sub-anchor strip
    '<div class="sub-anchor-bar" id="markets-anchor-bar" aria-label="板块快速定位">' +
    '<span class="sub-anchor-label">快速跳转</span>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-fomc">FOMC 工具箱</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-netliq">净流动性</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-funding">银行间资金面 (SOFR−IORB / 准备金)</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-treasury">财政 TGA 与发债排期</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-rates">美债曲线与期限溢价</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-conditions">金融条件与风险温度</button>' +
    '</div>' +

    // 1. FOMC Anchor Bar + Policy Tools + Dot Plot
    '<section class="editorial-section" id="sec-fomc">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">FOMC 政策锚与工具箱</h3>' +
    '<span class="section-meta">' + escapeHtml(directives.source || fomc.source || 'Federal Reserve Official') + '</span>' +
    '</div>' +
    '<div class="fomc-anchor-band">' +
    '<div class="fomc-policy-facts">' +
    '<div class="fomc-rate-line">' +
    '<span class="fomc-rate-big tabular">' + escapeHtml(targetRange) + '</span>' +
    '<span class="status-stamp is-anchor">联邦基金目标区间</span>' +
    '</div>' +
    '<div class="fomc-facts-grid">' +
    '<span><span class="fomc-fact-k">最新决议</span><span class="fomc-fact-v tabular">' + escapeHtml(latestDecisionDate) + '</span></span>' +
    (latestActionText ? '<span><span class="fomc-fact-k">决议动作</span><span class="fomc-fact-v">' + escapeHtml(latestActionText) + '</span></span>' : '') +
    (fomc.vote && isNum(fomc.vote.for) ? '<span><span class="fomc-fact-k">投票</span><span class="fomc-fact-v tabular">' + fomc.vote.for + '–' + (fomc.vote.against || 0) + '</span></span>' : '') +
    '<span><span class="fomc-fact-k">下次 FOMC</span><span class="fomc-fact-v tabular tone-hot">' + escapeHtml(nextFomcCountdown) + '</span></span>' +
    '</div>' +
    readingGuideHTML('IORB（准备金余额利率）与 ON RRP 利率构成联邦基金利率走廊上下沿；QT 月度减持上限决定联储资产负债表被动收缩速度。') +
    '</div>' +
    '<div class="dotplot-col">' +
    '<div class="dotplot-col-head">' +
    '<span class="kpi-ribbon-label">SEP 点阵图 vs 市场隐含路径</span>' +
    mipGapBadge +
    '</div>' +
    '<div class="dotplot-legend">' +
    '<span><i class="dp-swatch is-sep"></i>SEP 点阵中位数</span>' +
    '<span><i class="dp-swatch is-mkt"></i>' + escapeHtml(mipLegendLabel) + '</span>' +
    '</div>' +
    '<div class="chart-host is-dotplot" id="chart-fomc-dotplot"></div>' +
    '</div>' +
    renderPolicyToolsStripHTML(tools, targetRange) +
    renderMarketImpliedStripHTML(mip) +
    '</div>' +
    '</section>' +

    // 2. Fed Net Liquidity Core Chart
    '<section class="editorial-section" id="sec-netliq">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">美联储净流动性（美元水龙头）</h3>' +
    '<div class="section-controls">' +
    '<div class="segmented-control" id="netliq-mode-ctrl">' +
    '<button type="button" class="seg-btn' + (state.netLiqMode === 'total' ? ' is-active' : '') + '" data-netliq="total">净流动性</button>' +
    '<button type="button" class="seg-btn' + (state.netLiqMode === 'components' ? ' is-active' : '') + '" data-netliq="components">三项拆解</button>' +
    '<button type="button" class="seg-btn' + (state.netLiqMode === 'overlay' ? ' is-active' : '') + '" data-netliq="overlay">叠加对比</button>' +
    '</div>' +
    '</div>' +
    '</div>' +
    '<div class="data-sheet">' +
    readingGuideHTML('净流动性 = 联储总资产（WALCL）− 财政部一般账户（TGA）− 隔夜逆回购（ON RRP）。资产端扩表或 TGA / ON RRP 下降均客观转化为银行体系准备金扩张。') +
    '<div class="kpi-ribbon" id="netliq-kpi-ribbon">' +
    kpiRibbonItem('净流动性 NET_LIQUIDITY', renderSeriesValue(netLiq), formatSeriesDelta(netLiq) + (netLiqDate ? ' · 对齐日 ' + netLiqDate.slice(5) : ''), inferSeriesTone(netLiq)) +
    kpiRibbonItem('联储总资产 WALCL', walclAligned ? escapeHtml(formatValue(walclAligned.value, walcl && walcl.unit ? walcl.unit : 'M USD', undefined)) : renderSeriesValue(walcl), formatSeriesDelta(walcl), 'anchor') +
    kpiRibbonItem('财政部账户 TGA', tgaAligned ? escapeHtml(formatValue(tgaAligned.value, tgaSer && tgaSer.unit ? tgaSer.unit : 'M USD', undefined)) : renderSeriesValue(tgaSer), formatSeriesDelta(tgaSer), 'warn') +
    kpiRibbonItem('隔夜逆回购 ON RRP', rrpAlignedValHtml, rrpAlignedSub, 'neutral') +
    '</div>' +
    '<div class="chart-legend" id="legend-netliq"></div>' +
    '<div class="chart-host" id="chart-netliq"></div>' +
    '<p class="sheet-footnote tabular">公式：' + escapeHtml(mkt.net_liquidity_formula || 'NET_LIQUIDITY = WALCL - WTREGEN (TGA) - RRPONTSYD (ON RRP)') +
    (isNetLiqPartial ? ' · 注：当前免 Key 模式取自 Fed H.4.1 最新两期周三官方快照，配置 FRED_API_KEY 后将自动解锁 5 年周频完整历史。' : ' · 数据源自 Federal Reserve H.4.1 全量官方周频档案。') + '</p>' +
    '</div>' +
    '</section>' +

    // 2B. Interbank Funding Stress & Bank Reserves (v2.1 Plumbing Loop)
    '<section class="editorial-section" id="sec-funding">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">银行间短期资金面压力与商业银行准备金</h3>' +
    '<span class="section-meta">水电闭环验证 · NY Fed SOFR / EFFR + Fed PRATES IORB + H.4.1 准备金</span>' +
    '</div>' +
    '<div class="split-equal">' +
    // Left: SOFR - IORB Spread & Corridor
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">' + (state.fundingMode === 'spread' ? 'SOFR − IORB 隔夜资金面压力利差' : '短端基准利率走廊（SOFR vs EFFR）') + '</h4>' +
    '<p class="sheet-subtitle tabular">最新交易日：' + escapeHtml((sofr && sofr.latest && sofr.latest.date) || 'N/A') + '</p>' +
    '</div>' +
    '<div class="segmented-control" id="funding-mode-ctrl">' +
    '<button type="button" class="seg-btn' + (state.fundingMode === 'spread' ? ' is-active' : '') + '" data-funding="spread">SOFR−IORB</button>' +
    '<button type="button" class="seg-btn' + (state.fundingMode === 'rates' ? ' is-active' : '') + '" data-funding="rates">SOFR / EFFR</button>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('当 SOFR 持续高于准备金利率 IORB（利差突破 0 bps 红线），说明回购市场国债抵押品供给偏重或银行准备金边际趋紧，是流动性预警的先行哨兵。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('SOFR 隔夜回购', renderSeriesValue(sofr), formatSeriesDelta(sofr), 'anchor') +
    kpiRibbonItem('EFFR 联邦基金', renderSeriesValue(effr), formatSeriesDelta(effr), 'neutral') +
    kpiRibbonItem('SOFR − IORB', isSeriesAvailable(sofrIorb) ? escapeHtml(formatSignedDelta(sofrIorb.latest.value, 'bp', 1)) : 'N/A', formatSeriesDelta(sofrIorb), siVal !== null && siVal > 0 ? 'hot' : 'cool') +
    kpiRibbonItem('准备金利率 IORB', isNum(tools.iorb_pct) ? escapeHtml(formatValue(tools.iorb_pct, '%', 2)) : 'N/A', '官方利率走廊锚', 'anchor') +
    '</div>' +
    '<div class="kpi-ribbon" style="margin-top:8px">' +
    kpiRibbonItem(
      'SOFR 99th−中位',
      isSeriesAvailable(sofr99Spread) ? escapeHtml(formatValue(sofr99Spread.latest.value, 'bp', 1)) : 'N/A',
      sofrPctNote,
      s99Val !== null ? (s99Val >= 20 ? 'hot' : s99Val >= 10 ? 'warn' : 'cool') : 'neutral'
    ) +
    kpiRibbonItem(
      'SRF 常备回购',
      renderSeriesValue(srfUsage, { decimals: 3 }),
      isSeriesAvailable(srfUsage) ? 'NY Fed 隔夜注水 · ' + escapeHtml((srfUsage.latest.date || '').slice(5)) : '待同步 SRF',
      srfVal !== null ? (srfVal >= 10 ? 'hot' : srfVal >= 1 ? 'warn' : 'cool') : 'neutral'
    ) +
    kpiRibbonItem(
      '贴现窗口一级信贷',
      renderSeriesValue(discountWin, { decimals: 3 }),
      isSeriesAvailable(discountWin) ? 'WLCFLPCL 周三 · ' + escapeHtml((discountWin.latest.date || '').slice(5)) : '待同步 WLCFLPCL',
      dwVal !== null ? (dwVal >= 25 ? 'hot' : dwVal >= 10 ? 'warn' : 'anchor') : 'neutral'
    ) +
    '</div>' +
    '<div class="chart-host" id="chart-funding-spread"></div>' +
    '<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">' +
    siBadge +
    '<span class="metric-label-sub tabular">来源：NY Fed Markets API &amp; Fed PRATES</span>' +
    '</div>' +
    '</div>' +

    // Right: Commercial Bank Reserve Balances (WRESBAL) + Post-RRP LCLoR Ratios (v4.0)
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title" id="reserves-chart-title">' + getReservesChartTitle() + '</h4>' +
    '<p class="sheet-subtitle tabular">后 RRP 时代 LCLoR 充裕准备金监测 · 最新：' + escapeHtml((wresbal && wresbal.latest && wresbal.latest.date) || 'N/A') + '</p>' +
    '</div>' +
    '<div class="segmented-control" id="reserves-mode-ctrl">' +
    '<button type="button" class="seg-btn' + (state.reservesMode === 'balance' ? ' is-active' : '') + '" data-reserves="balance">准备金 ($T)</button>' +
    '<button type="button" class="seg-btn' + (state.reservesMode === 'bank_assets' ? ' is-active' : '') + '" data-reserves="bank_assets">占银行资产</button>' +
    '<button type="button" class="seg-btn' + (state.reservesMode === 'gdp' ? ' is-active' : '') + '" data-reserves="gdp">占名义GDP</button>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('ON RRP 接近见底后，银行体系准备金进入后 RRP 时代非线性拐点：周频「准备金 / 商业银行总资产」（12% 红线 / 13% 警戒）为主尺，「准备金 / 名义 GDP」（季频 GDP 前向对齐参考，10% LCLoR 红线 / 11% 警戒）为宏观辅尺。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('准备金余额 WRESBAL', renderSeriesValue(wresbal), formatSeriesDelta(wresbal), wrVal !== null && wrVal < 3.0 ? 'warn' : 'anchor') +
    kpiRibbonItem(
      '准备金 / 银行资产 (主)',
      renderSeriesValue(resBankAssets),
      isSeriesAvailable(resBankAssets) ? '12% 红线 · 13% 警戒' : '待 FRED_API_KEY 同步',
      rbaVal !== null ? (rbaVal < 12.0 ? 'hot' : rbaVal < 13.0 ? 'warn' : 'cool') : 'neutral'
    ) +
    kpiRibbonItem(
      '准备金 / 名义 GDP (辅)',
      renderSeriesValue(resGdp),
      '季频 GDP 前向对齐参考 · 10% 红线',
      rgdpVal !== null ? (rgdpVal < 10.0 ? 'hot' : rgdpVal < 11.0 ? 'warn' : 'cool') : 'neutral'
    ) +
    '</div>' +
    '<div class="chart-host" id="chart-wresbal"></div>' +
    '<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-top:4px">' +
    wrBadge +
    '<span class="metric-label-sub tabular">ON RRP 缓冲垫：' + renderSeriesValue(rrp) + '</span>' +
    '</div>' +
    '</div>' +
    '</div>' +

    // Commercial Bank Credit (TOTBKCR) compact strip under Bank Reserves
    renderTotbkcrStripHTML(totbkcr) +
    '</section>' +

    // 3. Treasury Plumbing: TGA Daily + Issuance Mix + Upcoming & Key Auctions
    '<section class="editorial-section" id="sec-treasury">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">财政部流动性管道与发债节奏</h3>' +
    '<span class="section-meta">' + escapeHtml(plumbing.source || 'U.S. Treasury Fiscal Data & TreasuryDirect') + '</span>' +
    '</div>' +
    '<div class="split-equal">' +
    // Left: TGA Daily Balance
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">财政部 TGA 账户每日水位</h4>' +
    '<p class="sheet-subtitle tabular">最新交易日：' + escapeHtml((tgaDaily && tgaDaily.latest_date) || 'N/A') + '</p>' +
    '</div>' +
    tgaDirectionBadge +
    '</div>' +
    readingGuideHTML('TGA 账户上升 = 财政发债/收税从市场抽水；TGA 下降 = 财政支出向银行体系放水，日频变化领先周频联储资产表。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('TGA 最新余额', escapeHtml(tgaValStr), '', 'anchor') +
    kpiRibbonItem('近 1 周净变动', tgaD1w !== null ? escapeHtml(formatSignedDelta(tgaD1w, '$B', 2)) : 'N/A', tgaD1w !== null ? (tgaD1w > 0 ? '抽水' : tgaD1w < 0 ? '放水' : '持平') : '', tgaD1w > 0 ? 'hot' : tgaD1w < 0 ? 'cool' : 'neutral') +
    kpiRibbonItem('近 4 周净变动', tgaD4w !== null ? escapeHtml(formatSignedDelta(tgaD4w, '$B', 2)) : 'N/A', tgaD4w !== null ? (tgaD4w > 0 ? '抽水' : tgaD4w < 0 ? '放水' : '持平') : '', tgaD4w > 0 ? 'hot' : tgaD4w < 0 ? 'cool' : 'neutral') +
    '</div>' +
    '<div class="chart-host" id="chart-tga-daily"></div>' +
    '</div>' +
    // Right: Monthly Issuance Mix Stacked Bar
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">月度发债久期结构与短债占比</h4>' +
    '<p class="sheet-subtitle tabular">最新月份：' + escapeHtml(latestIssMonthText) + ' · 按结算日统计总发行额（含短债到期滚续）</p>' +
    '</div>' +
    '<span class="status-stamp is-anchor tabular">短债占比 ' + escapeHtml(billsShareStr) + '</span>' +
    '</div>' +
    readingGuideHTML('短债（Bills）占比高 = 财政更多靠短期货币市场融资，客观上减轻中长端附息债（Notes/Bonds）供给与期限溢价压力。') +
    '<div class="chart-legend">' +
    '<span class="legend-toggle" style="cursor:default"><span class="legend-swatch" style="background:#1B365D"></span>短债 Bills ($B)</span>' +
    '<span class="legend-toggle" style="cursor:default"><span class="legend-swatch" style="background:#8C6239"></span>中长债 Notes/Bonds ($B)</span>' +
    '<span class="legend-toggle" style="cursor:default"><span class="legend-swatch" style="background:#1F6F54"></span>TIPS / FRN ($B)</span>' +
    '<span class="legend-toggle" style="cursor:default"><span class="legend-swatch" style="background:#B83B28"></span>短债占比 Bills Share (右轴 %)</span>' +
    '</div>' +
    '<div class="chart-host" id="chart-issuance-mix"></div>' +
    '</div>' +
    '</div>' +

    // Upcoming Auctions & Recent Key Coupon Auctions Panel (v2.1 Dual / Switchable)
    '<div class="data-sheet" style="margin-top:20px">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">财政部发债排期（含结算抽水日）与近期关键拍卖结果</h4>' +
    '<p class="sheet-subtitle">结算抽水日（Issue Date）= 资金真正从市场划入财政部 TGA 账户的抽水日；中标倍数越高说明一级市场买盘越充裕。</p>' +
    '</div>' +
    '<div class="segmented-control" id="auction-tab-ctrl">' +
    '<button type="button" class="seg-btn' + (state.auctionTab === 'both' ? ' is-active' : '') + '" data-auc-tab="both">双表总览</button>' +
    '<button type="button" class="seg-btn' + (state.auctionTab === 'upcoming' ? ' is-active' : '') + '" data-auc-tab="upcoming">即将发债 (' + upcomingAuctions.length + ')</button>' +
    '<button type="button" class="seg-btn' + (state.auctionTab === 'recent' ? ' is-active' : '') + '" data-auc-tab="recent">近期关键结果 (' + auctions.length + ')</button>' +
    '</div>' +
    '</div>' +
    '<div id="auctions-panel-host">' +
    renderAuctionsPanelHTML(upcomingAuctions, auctions) +
    '</div>' +
    '</div>' +
    '</section>' +

    // 4. Treasury Yield Curve, Market Implied Path & Term Premia
    '<section class="editorial-section" id="sec-rates">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">美债收益率曲线、隐含利率路径与期限溢价</h3>' +
    '<span class="section-meta">估值分母核心曲线 · 市场定价 vs FOMC 点阵图交叉验证</span>' +
    '</div>' +
    '<div class="split-equal">' +
    // Left: Yield Curve Levels / Spreads
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">' + (state.ratesMode === 'levels' ? '2Y vs 10Y 美债名义收益率' : '美债期限利差（10Y-2Y & 10Y-3M）') + '</h4>' +
    (ratesAlignSub ? '<p class="sheet-subtitle tabular">' + escapeHtml(ratesAlignSub) + '</p>' : '') +
    '</div>' +
    '<div class="segmented-control" id="rates-mode-ctrl">' +
    '<button type="button" class="seg-btn' + (state.ratesMode === 'levels' ? ' is-active' : '') + '" data-rates="levels">利率水平</button>' +
    '<button type="button" class="seg-btn' + (state.ratesMode === 'spreads' ? ' is-active' : '') + '" data-rates="spreads">期限利差</button>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('2Y 美债锚定市场对未来政策路径定价，10Y 锚定长期名义折现率；利差跌破 0.00% 虚线即进入倒挂区间。') +
    '<div class="kpi-ribbon" id="rates-kpi-ribbon">' +
    kpiRibbonItem('2Y 美债 DGS2', dgs2Al ? escapeHtml(formatValue(dgs2Al.value, '%', 2)) : renderSeriesValue(dgs2), formatSeriesDelta(dgs2), 'anchor') +
    kpiRibbonItem('10Y 美债 DGS10', dgs10Al ? escapeHtml(formatValue(dgs10Al.value, '%', 2)) : renderSeriesValue(dgs10), formatSeriesDelta(dgs10), 'anchor') +
    kpiRibbonItem('10Y-2Y 利差', t10y2yDispVal, t10y2yAlDelta, inferSeriesTone(t10y2y)) +
    kpiRibbonItem('10Y-3M 利差', t10y3mDispVal, t10y3mAlDelta, inferSeriesTone(t10y3m)) +
    '</div>' +
    '<div class="chart-host" id="chart-rates"></div>' +
    C.renderPercentileBarHTML(
      t10y2y && t10y2y.latest ? t10y2y.latest.percentile_5y : null,
      t10y2y && t10y2y.latest ? t10y2y.latest.percentile_3y : null,
      inferSeriesTone(t10y2y),
      {
        pct20y: t10y2y && t10y2y.latest ? t10y2y.latest.percentile_20y : null,
        zscore20y: t10y2y && t10y2y.latest ? t10y2y.latest.zscore_20y : null,
        regimeBasis: t10y2y && t10y2y.latest ? t10y2y.latest.regime_basis : '20y_structural'
      }
    ) +
    '</div>' +

    // Right: 10Y TIPS Real Yield vs SP500 Dual Axis
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">10Y TIPS 实际利率 vs 标普 500</h4>' +
    '</div>' +
    '<button type="button" class="btn-outline" id="btn-toggle-sp500">' +
    (state.showSp500Overlay ? '隐藏 SP500 叠加' : '叠加 SP500 对比') +
    '</button>' +
    '</div>' +
    readingGuideHTML('10Y TIPS 实际利率剔除了通胀预期，是长久期成长股估值的无风险真实贴现率；右轴叠加 SP500 便于观察估值分母与指数的背离。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('10Y TIPS 实际利率', renderSeriesValue(dfii10), formatSeriesDelta(dfii10), inferSeriesTone(dfii10)) +
    kpiRibbonItem('S&P 500 指数', renderSeriesValue(sp500), formatSeriesDelta(sp500), 'anchor') +
    '</div>' +
    '<div class="chart-host" id="chart-real-sp500"></div>' +
    C.renderPercentileBarHTML(
      dfii10 && dfii10.latest ? dfii10.latest.percentile_5y : null,
      dfii10 && dfii10.latest ? dfii10.latest.percentile_3y : null,
      inferSeriesTone(dfii10),
      {
        pct20y: dfii10 && dfii10.latest ? dfii10.latest.percentile_20y : null,
        zscore20y: dfii10 && dfii10.latest ? dfii10.latest.zscore_20y : null,
        regimeBasis: dfii10 && dfii10.latest ? dfii10.latest.regime_basis : '20y_structural'
      }
    ) +
    '</div>' +
    '</div>' +

    // Second row: DGS2 - EFFR Market Implied Spread + NY Fed ACM 10Y Term Premia
    '<div class="split-equal" style="margin-top:20px">' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">2Y − EFFR 市场隐含利率差（对照点阵图）</h4>' +
    '<p class="sheet-subtitle tabular">最新：' + escapeHtml((dgs2Effr && dgs2Effr.latest && dgs2Effr.latest.date) || 'N/A') + '</p>' +
    '</div>' +
    deBadge +
    '</div>' +
    readingGuideHTML('2Y 美债减当前 EFFR 直接量化市场实时押注的未来加息（>0bp）或降息（<0bp）幅度，可与 FOMC SEP 利率中位数即时对照。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('2Y − EFFR 利差', isSeriesAvailable(dgs2Effr) ? escapeHtml(formatSignedDelta(dgs2Effr.latest.value, 'bp', 0)) : 'N/A', formatSeriesDelta(dgs2Effr), deVal !== null && deVal > 15 ? 'hot' : deVal !== null && deVal < -15 ? 'cool' : 'anchor') +
    kpiRibbonItem('2Y 美债收益率', renderSeriesValue(dgs2), '', 'anchor') +
    kpiRibbonItem('当前 EFFR', renderSeriesValue(effr), '', 'neutral') +
    kpiRibbonItem('SEP 2027 中位数', sep2027 ? escapeHtml(formatSepRate(sep2027.median)) : 'N/A', 'FOMC 点阵图对照', 'warn') +
    '</div>' +
    '<div class="chart-host" id="chart-dgs2-effr"></div>' +
    '</div>' +

    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">纽约联储 ACM 10Y 美债期限溢价（ACM_TP10）</h4>' +
    '<p class="sheet-subtitle tabular">最新：' + escapeHtml((acmTp10 && acmTp10.latest && acmTp10.latest.date) || 'N/A') + ' · NY Fed 官方日频模型</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(acmTp10) +
    '<span class="status-stamp is-' + acmTag.tone + '">' + escapeHtml(acmTag.text) + '</span>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('将 10Y 名义收益率剥离政策路径预期后，剩余部分即期限溢价：持续走高反映市场对财政赤字发债与长久期波动要求更高风险补偿。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('ACM 10Y 期限溢价', renderSeriesValue(acmTp10), formatSeriesDelta(acmTp10), acmTag.tone) +
    kpiRibbonItem(
      '20Y 跨周期分位',
      acmTp10 && acmTp10.latest && isNum(acmTp10.latest.percentile_20y) ? escapeHtml(Math.round(toNum(acmTp10.latest.percentile_20y)) + '%') : 'N/A',
      acmTp10 && acmTp10.latest && isNum(acmTp10.latest.zscore_20y) ? 'Z ' + (toNum(acmTp10.latest.zscore_20y) > 0 ? '+' : '') + toNum(acmTp10.latest.zscore_20y).toFixed(2) : '跨周期溢价水位',
      'neutral'
    ) +
    kpiRibbonItem('10Y 名义收益率', renderSeriesValue(dgs10), '', 'anchor') +
    '</div>' +
    '<div class="chart-host" id="chart-acm-tp10"></div>' +
    C.renderPercentileBarHTML(
      acmTp10 && acmTp10.latest ? acmTp10.latest.percentile_5y : null,
      acmTp10 && acmTp10.latest ? acmTp10.latest.percentile_3y : null,
      acmTag.tone,
      {
        pct20y: acmTp10 && acmTp10.latest ? acmTp10.latest.percentile_20y : null,
        zscore20y: acmTp10 && acmTp10.latest ? acmTp10.latest.zscore_20y : null,
        regimeBasis: acmTp10 && acmTp10.latest ? acmTp10.latest.regime_basis : '20y_structural'
      }
    ) +
    '</div>' +
    '</div>' +

    // Third row (v4.3): Daily ICE DXY & Official Japan MOF US10Y-JP10Y Carry Spread
    '<div class="split-equal" style="margin-top:20px" id="sec-dxy-usjp">' +
    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">ICE 美元指数（DXY · 日频实时）</h4>' +
    '<p class="sheet-subtitle tabular">最新：' + escapeHtml((dxyIce && dxyIce.latest && dxyIce.latest.date) || 'N/A') + ' · DX-Y.NYB 免 Key 5Y 日频</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(dxyIce) +
    '<span class="status-stamp is-' + buildObjectiveTag(dxyIce).tone + '">' + escapeHtml(buildObjectiveTag(dxyIce).text) + '</span>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('DXY 为交易台高频美元锚（欧元/日元等六大主要货币权重），与下方广义贸易加权美元（DTWEXBGS）互补监测全球美元金融条件收紧/放松传导。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('ICE 美元指数 DXY', renderSeriesValue(dxyIce, { decimals: 2 }), formatSeriesDelta(dxyIce), inferSeriesTone(dxyIce)) +
    kpiRibbonItem('广义美元 DTWEXBGS', renderSeriesValue(dtwex), formatSeriesDelta(dtwex), 'neutral') +
    kpiRibbonItem('近 5 年分位', dxyIce && dxyIce.latest && isNum(dxyIce.latest.percentile_5y) ? escapeHtml(Math.round(toNum(dxyIce.latest.percentile_5y)) + '%') : 'N/A', 'DXY 5Y 历史水位', 'anchor') +
    '</div>' +
    '<div class="chart-host" id="chart-markets-dxy"></div>' +
    C.renderPercentileBarHTML(dxyIce && dxyIce.latest ? dxyIce.latest.percentile_5y : null, dxyIce && dxyIce.latest ? dxyIce.latest.percentile_3y : null, inferSeriesTone(dxyIce)) +
    '</div>' +

    '<div class="data-sheet">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">美日 10Y 利差（US10Y − JP10Y · 套息传导）</h4>' +
    '<p class="sheet-subtitle tabular">' + escapeHtml(usJpSubNote) + '</p>' +
    '</div>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(usJpSpread) +
    '<span class="status-stamp is-' + buildObjectiveTag(usJpSpread).tone + '">' + escapeHtml(buildObjectiveTag(usJpSpread).text) + '</span>' +
    '</div>' +
    '</div>' +
    readingGuideHTML('美日 10 年期国债利差（DGS10 − 日本财务省官方 10Y JGB，按完全相同交易日严格对齐）是日元套息交易（Carry Trade）与全球跨境流动性再定价的核心驱动尺。') +
    '<div class="kpi-ribbon" id="usjp-kpi-ribbon">' +
    kpiRibbonItem('US10Y − JP10Y 利差', renderSeriesValue(usJpSpread, { decimals: 2 }), formatSeriesDelta(usJpSpread), 'warn') +
    kpiRibbonItem('美国 10Y (DGS10)', dgs10UsJp ? escapeHtml(formatValue(dgs10UsJp.value, '%', 2)) : renderSeriesValue(dgs10), usJpDate ? '对齐日 ' + usJpDate.slice(5) : '', 'anchor') +
    kpiRibbonItem('日本 10Y (JP10Y)', jp10yUsJp ? escapeHtml(formatValue(jp10yUsJp.value, '%', 3)) : renderSeriesValue(jp10y, { decimals: 3 }), usJpDate ? '对齐日 ' + usJpDate.slice(5) : formatSeriesDelta(jp10y), inferSeriesTone(jp10y)) +
    '</div>' +
    '<div class="chart-host" id="chart-markets-usjp"></div>' +
    C.renderPercentileBarHTML(usJpSpread && usJpSpread.latest ? usJpSpread.latest.percentile_5y : null, usJpSpread && usJpSpread.latest ? usJpSpread.latest.percentile_3y : null, 'anchor') +
    '</div>' +
    '</div>' +
    '</section>' +

    // 5. Financial Conditions & Risk Thermometer 5-Panel (with 20Y Cross-Cycle Percentiles & CP-TBill Spread)
    '<section class="editorial-section" id="sec-conditions">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">金融条件、商票融资与风险温度计</h3>' +
    '<span class="section-meta">结构指标优先 20Y 跨周期分位 · Z-score · 战术指标 3Y/5Y 分位</span>' +
    '</div>' +
    '<div class="conditions-grid is-5col">' +
    condKeys.map((cfg) => renderConditionCellHTML(cfg, getSeries('markets', cfg.key))).join('') +
    '</div>' +
    '</section>';

  // Bind events & Draw Charts
  bindMarketsInteractions(root, mkt, upcomingAuctions, auctions);
  drawMarketsCharts(mkt, fomc, tgaDaily, issuanceMix, condKeys);
}

function getReservesChartTitle() {
  if (state.reservesMode === 'bank_assets') return '准备金 / 商业银行总资产（LCLoR 主比率）';
  if (state.reservesMode === 'gdp') return '准备金 / 名义 GDP（季频 GDP 前向对齐参考）';
  return '商业银行准备金余额（WRESBAL）';
}

function renderMarketImpliedStripHTML(mip) {
  if (!mip || mip.status !== 'ok') return '';
  const meetings = Array.isArray(mip.meeting_implied) ? mip.meeting_implied : [];
  const srcTag = mip.source === 'CME_ZQ_Futures' ? 'CME ZQ 期货主源' : '美债远期兜底';
  const meetingCells = meetings.slice(0, 4).map((m) => {
    const bps = isNum(m.cumulative_change_bps) ? toNum(m.cumulative_change_bps) : null;
    const bpTone = bps === null ? 'neutral' : (bps >= 12 ? 'hot' : bps <= -12 ? 'cool' : 'anchor');
    return (
      '<div class="mip-cell">' +
      '<span class="mip-cell-head tabular">' + escapeHtml(m.meeting_date || m.period || '') + ' FOMC</span>' +
      '<span class="mip-cell-val tabular">' + (isNum(m.implied_rate) ? escapeHtml(formatValue(m.implied_rate, '%', 2)) : 'N/A') +
      (bps !== null ? ' <em class="tone-' + bpTone + '">' + escapeHtml(formatSignedDelta(bps, 'bp', 0)) + '</em>' : '') + '</span>' +
      '<span class="mip-cell-sub tabular">' + escapeHtml(m.clean_month_symbol || '') +
      (isNum(m.clean_month_price) ? ' @ ' + toNum(m.clean_month_price).toFixed(3) : '') +
      (m.jumped_clean_month ? ' · Clean Month' : '') + '</span>' +
      '</div>'
    );
  }).join('');

  const fwdStr = [
    isNum(mip.fwd_3m3m) ? '3m3m ' + formatValue(mip.fwd_3m3m, '%', 2) : null,
    isNum(mip.fwd_6m6m) ? '6m6m ' + formatValue(mip.fwd_6m6m, '%', 2) : null,
    isNum(mip.fwd_1y1y) ? '1y1y ' + formatValue(mip.fwd_1y1y, '%', 2) : null
  ].filter(Boolean).join(' · ');

  return (
    '<div class="mip-strip">' +
    '<div class="mip-strip-head">' +
    '<span class="kpi-ribbon-label">市场隐含政策路径（Clean Month 跳月剥离会前天数）</span>' +
    '<div class="card-head-badges">' +
    renderProvenanceBadge(mip) +
    '<span class="metric-label-sub tabular">' + escapeHtml(srcTag) +
    (fwdStr ? ' · 美债远期参考：' + escapeHtml(fwdStr) : '') + '</span>' +
    '</div>' +
    '</div>' +
    (meetingCells ? '<div class="mip-grid">' + meetingCells + '</div>' : '') +
    '</div>'
  );
}

function renderPolicyToolsStripHTML(tools, targetRange) {
  const items = [
    { label: '联邦基金目标区间', val: tools.fed_funds_target || targetRange || 'N/A' },
    { label: '准备金利率 IORB', val: isNum(tools.iorb_pct) ? formatValue(tools.iorb_pct, '%', 2) : 'N/A' },
    { label: '隔夜逆回购利率 ON RRP', val: isNum(tools.on_rrp_rate_pct) ? formatValue(tools.on_rrp_rate_pct, '%', 2) : 'N/A' },
    { label: 'QT 国债月减持上限', val: isNum(tools.qt_treasury_cap_b_usd) ? formatValue(tools.qt_treasury_cap_b_usd, '$B', 0) + '/月' : 'N/A' },
    { label: 'QT MBS 月减持上限', val: isNum(tools.qt_mbs_cap_b_usd) ? formatValue(tools.qt_mbs_cap_b_usd, '$B', 0) + '/月' : 'N/A' }
  ];
  return (
    '<div class="policy-tools-strip">' +
    items.map((it) =>
      '<div class="policy-tool-cell">' +
      '<span class="policy-tool-label">' + escapeHtml(it.label) + '</span>' +
      '<span class="policy-tool-val tabular' + (it.val === 'N/A' ? ' tone-neutral' : '') + '">' + escapeHtml(it.val) + '</span>' +
      '</div>'
    ).join('') +
    (tools.note ? '<p class="policy-tool-note">' + escapeHtml(tools.note) + '</p>' : '') +
    '</div>'
  );
}

function renderAuctionsPanelHTML(upcoming, recent) {
  if (state.auctionTab === 'upcoming') {
    return renderUpcomingAuctionsTableHTML(upcoming);
  }
  if (state.auctionTab === 'recent') {
    return renderAuctionsTableHTML(recent);
  }
  // Dual view: Upcoming Schedule + Recent Key Coupon Results side-by-side / cleanly stacked
  return (
    '<div class="split-equal">' +
    '<div>' +
    '<div class="auction-subhead">' +
    '<h5 class="auction-subhead-title">即将发债排期（含规模与结算抽水日）</h5>' +
    '<span class="metric-label-sub tabular">共 ' + upcoming.length + ' 期 · TreasuryDirect</span>' +
    '</div>' +
    renderUpcomingAuctionsTableHTML(upcoming.slice(0, 10)) +
    '</div>' +
    '<div>' +
    '<div class="auction-subhead">' +
    '<h5 class="auction-subhead-title">近期关键中长债拍卖结果（2Y / 5Y / 10Y / 30Y）</h5>' +
    '<span class="metric-label-sub tabular">最新 ' + recent.length + ' 期</span>' +
    '</div>' +
    renderAuctionsTableHTML(recent.slice(0, 10)) +
    '</div>' +
    '</div>'
  );
}

function renderAuctionsTableHTML(auctions) {
  if (!Array.isArray(auctions) || auctions.length === 0) {
    return '<div class="chart-empty"><div class="chart-empty-title">暂无近期中长债拍卖记录</div><div class="chart-empty-sub">合入财政部 Fiscal Data 拍卖序列后将自动展示 2Y / 5Y / 10Y / 30Y 投标倍数与中标利率。</div></div>';
  }
  const rows = auctions.map((a) => {
    const btc = isNum(a.bid_to_cover) ? toNum(a.bid_to_cover) : null;
    const btcTone = btc === null ? 'is-na' : (btc >= 2.5 ? 'is-cool' : btc < 2.25 ? 'is-hot' : 'is-neutral');
    const term = a.security_term || a.security_type || '—';
    const aucDate = a.auction_date || a.record_date || '—';
    const issDate = a.issue_date || '—';
    const offer = isNum(a.offering_b_usd) ? formatValue(a.offering_b_usd, '$B', 1) : (isNum(a.accepted_b_usd) ? formatValue(a.accepted_b_usd, '$B', 1) : 'N/A');
    const acc = isNum(a.accepted_b_usd) ? formatValue(a.accepted_b_usd, '$B', 1) : null;
    const sizeStr = (acc && acc !== offer) ? `${offer} / ${acc}` : offer;
    const hy = isNum(a.high_yield) ? formatValue(a.high_yield, '%', 3) : 'N/A';
    const dealerPct = isNum(a.primary_dealer_pct) ? toNum(a.primary_dealer_pct) : null;
    const indPct = isNum(a.indirect_bidder_pct) ? toNum(a.indirect_bidder_pct) : null;
    const dirPct = isNum(a.direct_bidder_pct) ? toNum(a.direct_bidder_pct) : null;
    const tailVal = isNum(a.tail_bps) ? toNum(a.tail_bps) : null;
    const hmBps = isNum(a.high_minus_median_bps) ? toNum(a.high_minus_median_bps) : null;
    const tailTitle = a.tail_note
      ? String(a.tail_note) + (hmBps !== null ? ` (参考：High−Median=${formatSignedDelta(hmBps, 'bp', 1)}，非WI尾差)` : '')
      : '';
    const tailHtml = tailVal !== null
      ? '<span class="heat-cell ' + (tailVal > 1.5 ? 'is-hot' : tailVal < -0.5 ? 'is-cool' : 'is-neutral') + '">' + escapeHtml(formatSignedDelta(tailVal, 'bp', 1)) + '</span>'
      : '<span class="metric-label-sub" title="' + escapeHtml(tailTitle) + '">N/A</span>';
    return (
      '<tr>' +
      '<td class="tabular"><strong>' + escapeHtml(aucDate) + '</strong><span class="cal-sub-time">结算 ' + escapeHtml(issDate) + '</span></td>' +
      '<td><strong>' + escapeHtml(term) + '</strong>' + (a.security_type ? ' <span class="metric-label-sub">' + escapeHtml(a.security_type) + '</span>' : '') + '</td>' +
      '<td class="is-num tabular">' + escapeHtml(sizeStr) + '</td>' +
      '<td class="is-num tabular"><span class="heat-cell ' + btcTone + '">' + (btc !== null ? btc.toFixed(2) + 'x' : 'N/A') + '</span></td>' +
      '<td class="is-num tabular"><strong>' + escapeHtml(hy) + '</strong></td>' +
      '<td class="is-num tabular">' + (dealerPct !== null ? dealerPct.toFixed(1) + '%' : 'N/A') + '</td>' +
      '<td class="is-num tabular">' + (indPct !== null ? indPct.toFixed(1) + '%' : 'N/A') + '</td>' +
      '<td class="is-num tabular">' + (dirPct !== null ? dirPct.toFixed(1) + '%' : 'N/A') + '</td>' +
      '<td class="is-num tabular">' + tailHtml + '</td>' +
      '</tr>'
    );
  }).join('');

  return (
    '<div class="table-scroll">' +
    '<table class="ledger-table">' +
    '<thead><tr>' +
    '<th>拍卖日 / 结算日</th>' +
    '<th>期限与券种</th>' +
    '<th class="is-num">发行 / 获配</th>' +
    '<th class="is-num">投标倍数</th>' +
    '<th class="is-num">中标利率</th>' +
    '<th class="is-num" title="Primary Dealer 占竞争性获配比">Dealer%</th>' +
    '<th class="is-num" title="Indirect Bidder（海外/央行等）占竞争性获配比">Indirect%</th>' +
    '<th class="is-num" title="Direct Bidder 占竞争性获配比">Direct%</th>' +
    '<th class="is-num" title="High Yield - WI（官方源无盘中 OTC WI 报价时严格显示 N/A）">Tail</th>' +
    '</tr></thead>' +
    '<tbody>' + rows + '</tbody>' +
    '</table>' +
    '</div>'
  );
}

function renderConditionCellHTML(cfg, s) {
  const tag = buildObjectiveTag(s);
  const valStr = isSeriesAvailable(s) ? formatValue(s.latest.value, s.unit || '', inferDecimals(s)) : 'N/A';
  const dStr = formatSeriesDelta(s);
  const lat = (s && s.latest) || {};
  return (
    '<article class="condition-cell">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">' + escapeHtml(cfg.title) + '</h4>' +
    '<div class="card-head-badges">' + renderProvenanceBadge(s) + '<span class="series-code">' + escapeHtml((s && s.source_series) || cfg.key) + '</span></div>' +
    '</div>' +
    '<div class="metric-primary-row">' +
    '<span class="metric-value-md tabular">' + escapeHtml(valStr) + '</span>' +
    (dStr ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(dStr) + '</span>' : '') +
    '</div>' +
    '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
    '<div class="chart-host is-compact" id="spark-' + escapeHtml(cfg.key) + '"></div>' +
    C.renderPercentileBarHTML(lat.percentile_5y, lat.percentile_3y, tag.tone, {
      pct20y: lat.percentile_20y,
      zscore20y: lat.zscore_20y,
      regimeBasis: lat.regime_basis,
      sampleYears: lat.regime_sample_years,
      isFred3yCap: Boolean(s && String(s.source || '').toUpperCase() === 'FRED' && (s.id === 'BAMLH0A0HYM2' || s.id === 'BAMLC0A0CM'))
    }) +
    '</article>'
  );
}

function bindMarketsInteractions(root, mkt, upcomingAuctions, recentAuctions) {
  // Sub-anchor jump strip
  const anchorBar = document.getElementById('markets-anchor-bar');
  if (anchorBar) {
    anchorBar.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-jump]');
      if (!btn) return;
      const target = document.getElementById(btn.dataset.jump);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  const netLiqCtrl = document.getElementById('netliq-mode-ctrl');
  if (netLiqCtrl) {
    netLiqCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-netliq]');
      if (!btn) return;
      state.netLiqMode = btn.dataset.netliq;
      state.netLiqHidden.clear();
      netLiqCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      drawNetLiquidityChart();
    });
  }

  const fundingCtrl = document.getElementById('funding-mode-ctrl');
  if (fundingCtrl) {
    fundingCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-funding]');
      if (!btn) return;
      state.fundingMode = btn.dataset.funding;
      fundingCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      const titleEl = fundingCtrl.closest('.sheet-header').querySelector('.sheet-title');
      if (titleEl) {
        titleEl.textContent = state.fundingMode === 'spread'
          ? 'SOFR − IORB 隔夜资金面压力利差'
          : '短端基准利率走廊（SOFR vs EFFR）';
      }
      drawFundingSpreadChart();
    });
  }

  const reservesCtrl = document.getElementById('reserves-mode-ctrl');
  if (reservesCtrl) {
    reservesCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-reserves]');
      if (!btn) return;
      state.reservesMode = btn.dataset.reserves;
      reservesCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      const titleEl = document.getElementById('reserves-chart-title');
      if (titleEl) titleEl.textContent = getReservesChartTitle();
      drawReservesChart();
    });
  }

  const aucCtrl = document.getElementById('auction-tab-ctrl');
  const aucHost = document.getElementById('auctions-panel-host');
  if (aucCtrl && aucHost) {
    aucCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-auc-tab]');
      if (!btn) return;
      state.auctionTab = btn.dataset.aucTab;
      aucCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
      aucHost.innerHTML = renderAuctionsPanelHTML(upcomingAuctions, recentAuctions);
    });
  }

  const ratesCtrl = document.getElementById('rates-mode-ctrl');
  if (ratesCtrl) {
    ratesCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-rates]');
      if (!btn) return;
      state.ratesMode = btn.dataset.rates;
      renderMarketsView(root);
    });
  }

  const spBtn = document.getElementById('btn-toggle-sp500');
  if (spBtn) {
    spBtn.addEventListener('click', () => {
      state.showSp500Overlay = !state.showSp500Overlay;
      spBtn.textContent = state.showSp500Overlay ? '隐藏 SP500 叠加' : '叠加 SP500 对比';
      drawRealVsSp500Chart();
    });
  }
}

function drawFundingSpreadChart() {
  const host = document.getElementById('chart-funding-spread');
  if (!host) return;
  if (state.fundingMode === 'spread') {
    const sp = getSeries('markets', 'SOFR_IORB_SPREAD');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: 'bp',
      leftDecimals: 0,
      thresholds: [{ value: 0, label: '0 bps 回购紧绷警戒线', tone: 'hot' }],
      series: [{
        key: 'SOFR_IORB_SPREAD',
        name: 'SOFR − IORB 利差',
        data: sp ? sp.history : [],
        color: C.COLORS.vermilion,
        area: true,
        unit: 'bp',
        decimals: 1
      }],
      emptyTitle: 'SOFR − IORB 利差暂不可用',
      emptySub: '待 NY Fed SOFR 与 Fed PRATES IORB 管线就绪。'
    });
  } else {
    const sofr = getSeries('markets', 'SOFR');
    const effr = getSeries('markets', 'EFFR');
    C.renderLineChart(host, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 2,
      series: [
        { key: 'SOFR', name: 'SOFR 担保隔夜回购', data: sofr ? sofr.history : [], color: C.COLORS.navy, unit: '%', decimals: 2 },
        { key: 'EFFR', name: 'EFFR 有效联邦基金利率', data: effr ? effr.history : [], color: C.COLORS.ochre, dash: '4 3', unit: '%', decimals: 2 }
      ]
    });
  }
}

function drawReservesChart() {
  const wrHost = document.getElementById('chart-wresbal');
  if (!wrHost) return;
  if (state.reservesMode === 'bank_assets') {
    const rba = getSeries('markets', 'RESERVES_BANK_ASSETS_RATIO');
    C.renderLineChart(wrHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 1,
      thresholds: [
        { value: 13.0, label: '13.0% 警戒带', tone: 'warn' },
        { value: 12.0, label: '12.0% LCLoR 下限红线', tone: 'hot' }
      ],
      series: [{
        key: 'RESERVES_BANK_ASSETS_RATIO',
        name: '准备金 / 商业银行总资产 (%)',
        data: rba ? rba.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: '%',
        decimals: 2
      }],
      emptyTitle: '准备金 / 银行总资产比率暂缺',
      emptySub: getUnavailableHint(rba)
    });
  } else if (state.reservesMode === 'gdp') {
    const rgdp = getSeries('markets', 'RESERVES_GDP_RATIO');
    C.renderLineChart(wrHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 1,
      thresholds: [
        { value: 11.0, label: '11.0% LCLoR 警戒带', tone: 'warn' },
        { value: 10.0, label: '10.0% LCLoR 下限红线', tone: 'hot' }
      ],
      series: [{
        key: 'RESERVES_GDP_RATIO',
        name: '准备金 / 名义 GDP (季频前向对齐 %)',
        data: rgdp ? rgdp.history : [],
        color: C.COLORS.ochre,
        area: true,
        unit: '%',
        decimals: 2
      }],
      emptyTitle: '准备金 / 名义 GDP 比率暂缺',
      emptySub: getUnavailableHint(rgdp)
    });
  } else {
    const wr = getSeries('markets', 'WRESBAL');
    C.renderLineChart(wrHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '$T',
      leftDecimals: 2,
      thresholds: [{ value: 3.0, label: '$3.0T 充裕准备金参考带', tone: 'warn' }],
      series: [{
        key: 'WRESBAL',
        name: '商业银行准备金 WRESBAL',
        data: wr ? wr.history : [],
        color: C.COLORS.pine,
        area: true,
        unit: '$T',
        decimals: 2
      }],
      emptyTitle: '准备金序列暂不可用',
      emptySub: '待 Federal Reserve H.4.1 数据管线同步。'
    });
  }
}

function drawMarketsCharts(mkt, fomc, tgaDaily, issuanceMix, condKeys) {
  // FOMC Dot Plot (+ Market Implied Path overlay)
  const dotHost = document.getElementById('chart-fomc-dotplot');
  if (dotHost) {
    const sepPts = normalizeSepPoints(fomc);
    const overlay = mkt.market_implied_path && Array.isArray(mkt.market_implied_path.dotplot_overlay)
      ? mkt.market_implied_path.dotplot_overlay
      : [];
    C.renderDotPlotChart(dotHost, { points: sepPts, marketOverlay: overlay });
  }

  drawNetLiquidityChart();
  drawFundingSpreadChart();
  drawReservesChart();

  // TOTBKCR Commercial Bank Credit Chart
  const bkcrHost = document.getElementById('chart-totbkcr');
  if (bkcrHost) {
    const bkcr = getSeries('markets', 'TOTBKCR');
    C.renderLineChart(bkcrHost, {
      windowKey: state.timeWindow,
      height: 185,
      leftUnit: '$T',
      leftDecimals: 2,
      series: [{
        key: 'TOTBKCR',
        name: '商业银行信贷总额 TOTBKCR',
        data: bkcr ? bkcr.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: '$T',
        decimals: 2
      }],
      emptyTitle: '商业银行信贷总额（TOTBKCR）暂缺',
      emptySub: getUnavailableHint(bkcr)
    });
  }

  // TGA Daily Chart
  const tgaHost = document.getElementById('chart-tga-daily');
  if (tgaHost) {
    const tgaHist = tgaDaily && Array.isArray(tgaDaily.history) ? tgaDaily.history : [];
    C.renderLineChart(tgaHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '$B',
      leftDecimals: 0,
      series: [{
        key: 'TGA_DAILY',
        name: '财政部 TGA 日频余额',
        data: tgaHist,
        color: C.COLORS.ochre,
        area: true,
        unit: '$B',
        decimals: 1
      }],
      emptyTitle: 'TGA 日频序列暂不可用',
      emptySub: '待 Treasury Fiscal Data 管线写入 treasury_plumbing.tga_daily.history。'
    });
  }

  // Monthly Issuance Stacked Bar Chart
  const issHost = document.getElementById('chart-issuance-mix');
  if (issHost) {
    C.renderStackedBarChart(issHost, {
      data: issuanceMix,
      height: 235,
      emptyTitle: '月度发债结构暂不可用',
      emptySub: '待 Treasury Fiscal Data 管线写入 issuance_mix_monthly。'
    });
  }

  // Rates Chart
  const ratesHost = document.getElementById('chart-rates');
  if (ratesHost) {
    if (state.ratesMode === 'levels') {
      const d2 = getSeries('markets', 'DGS2');
      const d10 = getSeries('markets', 'DGS10');
      C.renderLineChart(ratesHost, {
        windowKey: state.timeWindow,
        height: 245,
        leftUnit: '%',
        leftDecimals: 2,
        series: [
          { key: 'DGS10', name: '10Y 美债 (DGS10)', data: d10 ? d10.history : [], color: C.COLORS.navy, unit: '%', decimals: 2 },
          { key: 'DGS2', name: '2Y 美债 (DGS2)', data: d2 ? d2.history : [], color: C.COLORS.ochre, unit: '%', decimals: 2 }
        ]
      });
    } else {
      const s2 = getSeries('markets', 'T10Y2Y');
      const s3m = getSeries('markets', 'T10Y3M');
      C.renderLineChart(ratesHost, {
        windowKey: state.timeWindow,
        height: 245,
        leftUnit: '%',
        leftDecimals: 2,
        shadeBelowZero: true,
        thresholds: [{ value: 0, label: '0.00% 倒挂线', tone: 'hot' }],
        series: [
          { key: 'T10Y2Y', name: '10Y − 2Y 利差', data: s2 ? s2.history : [], color: C.COLORS.navy, unit: '%', decimals: 2 },
          { key: 'T10Y3M', name: '10Y − 3M 利差', data: s3m ? s3m.history : [], color: C.COLORS.vermilion, dash: '4 3', unit: '%', decimals: 2 }
        ]
      });
    }
  }

  drawRealVsSp500Chart();

  // DGS2 - EFFR Market Implied Rate Spread Chart
  const deHost = document.getElementById('chart-dgs2-effr');
  if (deHost) {
    const de = getSeries('markets', 'DGS2_EFFR_SPREAD');
    C.renderLineChart(deHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: 'bp',
      leftDecimals: 0,
      shadeBelowZero: true,
      thresholds: [{ value: 0, label: '0 bps 政策中性线', tone: 'anchor' }],
      series: [{
        key: 'DGS2_EFFR_SPREAD',
        name: '2Y − EFFR 市场隐含利率差',
        data: de ? de.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: 'bp',
        decimals: 0
      }]
    });
  }

  // NY Fed ACM 10Y Term Premia Chart
  const acmHost = document.getElementById('chart-acm-tp10');
  if (acmHost) {
    const acm = getSeries('markets', 'ACM_TP10');
    C.renderLineChart(acmHost, {
      windowKey: state.timeWindow,
      height: 235,
      leftUnit: '%',
      leftDecimals: 2,
      thresholds: [
        { value: 0, label: '0.00% 零轴', tone: 'neutral' },
        { value: 0.5, label: '+0.50% 溢价偏高', tone: 'warn' }
      ],
      series: [{
        key: 'ACM_TP10',
        name: 'ACM 10Y 期限溢价',
        data: acm ? acm.history : [],
        color: C.COLORS.ochre,
        area: true,
        unit: '%',
        decimals: 2
      }]
    });
  }

  // v4.3 Daily ICE DXY & Official Japan MOF US10Y-JP10Y Spread Charts
  const dxyHost = document.getElementById('chart-markets-dxy');
  if (dxyHost) {
    const dxyIce = getSeries('markets', 'DXY');
    C.renderLineChart(dxyHost, {
      windowKey: state.timeWindow,
      height: 225,
      leftDecimals: 1,
      thresholds: [
        { value: 100.0, label: '100 强弱分水岭', tone: 'neutral', align: 'left' },
        { value: 105.0, label: '105 强美元压力带', tone: 'warn' }
      ],
      series: [{
        key: 'DXY',
        name: 'ICE 美元指数 DXY',
        data: dxyIce ? dxyIce.history : [],
        color: C.COLORS.navy,
        area: true,
        unit: 'pts',
        decimals: 2
      }],
      emptyTitle: 'ICE 美元指数 (DXY) 暂不可用',
      emptySub: getUnavailableHint(dxyIce)
    });
  }

  const usjpHost = document.getElementById('chart-markets-usjp');
  if (usjpHost) {
    const usJp = getSeries('markets', 'US10Y_JP10Y_SPREAD');
    const jp10 = getSeries('markets', 'JP10Y');
    const usjpSeries = [{
      key: 'US10Y_JP10Y_SPREAD',
      name: 'US10Y − JP10Y 利差 (左轴 %)',
      data: usJp ? usJp.history : [],
      color: C.COLORS.ochre,
      area: true,
      axis: 'left',
      unit: '%',
      decimals: 2
    }];
    if (isSeriesAvailable(jp10)) {
      usjpSeries.push({
        key: 'JP10Y',
        name: '日本 10Y JGB (右轴 %)',
        data: jp10.history,
        color: C.COLORS.vermilion,
        dash: '4 3',
        axis: 'right',
        unit: '%',
        decimals: 3
      });
    }
    C.renderLineChart(usjpHost, {
      windowKey: state.timeWindow,
      height: 225,
      leftUnit: '%',
      leftDecimals: 2,
      rightUnit: '%',
      rightDecimals: 2,
      thresholds: [{ value: 2.0, label: '2.0% 套息压缩观察线', tone: 'warn', align: 'left' }],
      series: usjpSeries,
      emptyTitle: '美日 10Y 利差暂不可用',
      emptySub: getUnavailableHint(usJp)
    });
  }

  // 5 Financial Condition Sparklines
  condKeys.forEach((cfg) => {
    const host = document.getElementById('spark-' + cfg.key);
    const s = getSeries('markets', cfg.key);
    if (host) {
      C.renderSparkline(host, {
        data: s ? s.history : [],
        windowKey: state.timeWindow,
        color: cfg.color,
        name: cfg.title,
        unit: s ? s.unit : '',
        decimals: inferDecimals(s),
        thresholds: s ? s.thresholds : [],
        emptyTitle: 'N/A',
        emptySub: getUnavailableHint(s)
      });
    }
  });
}

function scaleSeriesHistory(s, divisor) {
  if (!s || !Array.isArray(s.history)) return [];
  if (!divisor || divisor === 1) return s.history;
  return s.history.map((pt) => ({
    date: pt.date,
    value: isNum(pt.value) ? Number((toNum(pt.value) / divisor).toFixed(4)) : pt.value
  }));
}

function drawNetLiquidityChart() {
  const host = document.getElementById('chart-netliq');
  const legHost = document.getElementById('legend-netliq');
  if (!host) return;

  const netLiq = getSeries('markets', 'NET_LIQUIDITY');
  const walcl = getSeries('markets', 'WALCL');
  const tga = getSeries('markets', 'WTREGEN');
  const rrp = getSeries('markets', 'RRPONTSYD');

  // Normalize WALCL (M USD -> $T) and WTREGEN (M USD -> $B) so dual axes align cleanly
  const walclDiv = walcl && walcl.unit === 'M USD' ? 1e6 : 1;
  const tgaDiv = tga && tga.unit === 'M USD' ? 1e3 : 1;
  const walclHist = scaleSeriesHistory(walcl, walclDiv);
  const tgaHist = scaleSeriesHistory(tga, tgaDiv);

  let series = [];
  if (state.netLiqMode === 'total') {
    series = [
      { key: 'NET_LIQUIDITY', name: '净流动性 NET_LIQUIDITY', data: netLiq ? netLiq.history : [], color: C.COLORS.navy, area: true, unit: '$T', decimals: 2 }
    ];
  } else if (state.netLiqMode === 'components') {
    series = [
      { key: 'WALCL', name: '联储总资产 WALCL (左轴 $T)', data: walclHist, color: C.COLORS.navy, axis: 'left', unit: '$T', decimals: 2 },
      { key: 'WTREGEN', name: '财政部账户 TGA (右轴 $B)', data: tgaHist, color: C.COLORS.ochre, axis: 'right', unit: '$B', decimals: 0 },
      { key: 'RRPONTSYD', name: '隔夜逆回购 ON RRP (右轴 $B)', data: rrp ? rrp.history : [], color: C.COLORS.pine, axis: 'right', dash: '4 3', unit: '$B', decimals: 0 }
    ];
  } else {
    series = [
      { key: 'NET_LIQUIDITY', name: '净流动性 (左轴 $T)', data: netLiq ? netLiq.history : [], color: C.COLORS.navy, width: 2.3, axis: 'left', unit: '$T', decimals: 2 },
      { key: 'WALCL', name: '联储总资产 WALCL (左轴 $T)', data: walclHist, color: C.COLORS.slate, dash: '5 3', axis: 'left', unit: '$T', decimals: 2 },
      { key: 'WTREGEN', name: 'TGA 余额 (右轴 $B)', data: tgaHist, color: C.COLORS.ochre, axis: 'right', unit: '$B', decimals: 0 },
      { key: 'RRPONTSYD', name: 'ON RRP (右轴 $B)', data: rrp ? rrp.history : [], color: C.COLORS.pine, axis: 'right', unit: '$B', decimals: 0 }
    ];
  }

  if (legHost) {
    legHost.innerHTML = series.map((s) =>
      '<button type="button" class="legend-toggle' + (state.netLiqHidden.has(s.key) ? ' is-hidden' : '') + '" data-toggle-key="' + s.key + '">' +
      '<span class="legend-swatch' + (s.dash ? ' is-dashed' : '') + '" style="background:' + s.color + ';color:' + s.color + '"></span>' +
      escapeHtml(s.name) +
      '</button>'
    ).join('');
    legHost.onclick = (e) => {
      const btn = e.target.closest('[data-toggle-key]');
      if (!btn) return;
      const k = btn.dataset.toggleKey;
      if (state.netLiqHidden.has(k)) state.netLiqHidden.delete(k);
      else state.netLiqHidden.add(k);
      drawNetLiquidityChart();
    };
  }

  C.renderLineChart(host, {
    windowKey: state.timeWindow,
    height: 270,
    hiddenKeys: state.netLiqHidden,
    series
  });
}

function drawRealVsSp500Chart() {
  const host = document.getElementById('chart-real-sp500');
  if (!host) return;
  const dfii10 = getSeries('markets', 'DFII10');
  const sp500 = getSeries('markets', 'SP500');
  const series = [
    { key: 'DFII10', name: '10Y TIPS 实际利率 (左轴)', data: dfii10 ? dfii10.history : [], color: C.COLORS.vermilion, axis: 'left', unit: '%', decimals: 2 }
  ];
  if (state.showSp500Overlay) {
    series.push({
      key: 'SP500',
      name: 'S&P 500 (右轴)',
      data: sp500 ? sp500.history : [],
      color: C.COLORS.navy,
      axis: 'right',
      unit: '',
      decimals: 0
    });
  }
  C.renderLineChart(host, {
    windowKey: state.timeWindow,
    height: 245,
    leftUnit: '%',
    leftDecimals: 2,
    rightUnit: '',
    rightDecimals: 0,
    series
  });
}

function normalizeSepPoints(fomc) {
  const raw = fomc.sep_median || fomc.sep || fomc.dot_plot || fomc.projections || [];
  // Find prior SEP median map from sep_by_date (second latest date)
  let priorMap = {};
  if (fomc.sep_by_date && typeof fomc.sep_by_date === 'object') {
    const dates = Object.keys(fomc.sep_by_date).sort();
    if (dates.length >= 2) {
      const priorObj = fomc.sep_by_date[dates[dates.length - 2]];
      if (priorObj && priorObj.median && typeof priorObj.median === 'object') {
        priorMap = priorObj.median;
      }
    }
  }
  if (Array.isArray(raw) && raw.length > 0) {
    return raw.map((p, idx) => {
      const horizon = String(p.horizon || p.year || p.label || ('Y' + (idx + 1)));
      const med = isNum(p.precise) ? toNum(p.precise) : (isNum(p.median) ? toNum(p.median) : (isNum(p.display) ? toNum(p.display) : (isNum(p.value) ? toNum(p.value) : null)));
      const priorVal = isNum(p.prior_median) ? toNum(p.prior_median) : (isNum(p.previous) ? toNum(p.previous) : (isNum(priorMap[horizon]) ? toNum(priorMap[horizon]) : null));
      return {
        horizon,
        median: med,
        prior_median: priorVal,
        isCurrent: Boolean(p.is_current || idx === 0)
      };
    }).filter((p) => isNum(p.median));
  }
  return [];
}

function renderTotbkcrStripHTML(totbkcr) {
  const avail = isSeriesAvailable(totbkcr);
  const yoyVal = avail && isNum(totbkcr.latest.yoy) ? toNum(totbkcr.latest.yoy) : null;
  const yoyStr = yoyVal !== null ? formatSignedDelta(yoyVal, '%', 2) : 'N/A';
  const yoyTone = yoyVal === null ? 'neutral' : (yoyVal < 0 ? 'hot' : yoyVal < 2 ? 'warn' : 'cool');
  return (
    '<div class="data-sheet" style="margin-top:20px" id="sec-totbkcr">' +
    '<div class="sheet-header">' +
    '<div class="sheet-title-group">' +
    '<h4 class="sheet-title">商业银行信贷总额（TOTBKCR · 实体信用派生）</h4>' +
    '<p class="sheet-subtitle tabular">美联储 H.8 周频真金白银放贷口径 · 最新：' + escapeHtml((totbkcr && totbkcr.latest && totbkcr.latest.date) || '待 FRED_API_KEY 同步') + '</p>' +
    '</div>' +
    '<span class="status-stamp is-' + yoyTone + ' tabular">' + (yoyVal !== null ? '同比 YoY ' + escapeHtml(yoyStr) : escapeHtml(getUnavailableHint(totbkcr))) + '</span>' +
    '</div>' +
    readingGuideHTML('银行准备金看「金融体系底池」，商业银行信贷总额（TOTBKCR）看「银行真金白银向实体放贷」：信贷同比转负往往对应信用紧缩向实体传导。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('商业银行信贷总额', renderSeriesValue(totbkcr), formatSeriesDelta(totbkcr), 'anchor') +
    kpiRibbonItem('同比增速 YoY', escapeHtml(yoyStr), '52 周同比变化', yoyTone) +
    kpiRibbonItem('近 5 年分位', avail && isNum(totbkcr.latest.percentile_5y) ? escapeHtml(Math.round(toNum(totbkcr.latest.percentile_5y)) + '%') : 'N/A', '周频历史水位', 'neutral') +
    '</div>' +
    '<div class="chart-host" id="chart-totbkcr"></div>' +
    '</div>'
  );
}
