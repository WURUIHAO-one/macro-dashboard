/* ==========================================================================
   VIEW 1: Macro Pulse (#pulse)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  ICONS,
  isSeriesAvailable,
  getSeries,
  formatSeriesDelta,
  inferSeriesTone,
  buildObjectiveTag,
  readingGuideHTML,
  getEventTimestampMs,
  formatCountdown,
  getUpcomingTier1Events,
  formatSepRate
} from '../core.js';

const { isNum, toNum, escapeHtml, formatValue, formatSignedDelta } = C;

export function renderPulseView(root) {
  const ov = state.data.overview || {};
  const mkt = state.data.markets || {};
  const tgaDaily = mkt.treasury_plumbing && mkt.treasury_plumbing.tga_daily ? mkt.treasury_plumbing.tga_daily : null;

  // Build 4 Trader Thermometers (prefer overview.thermometers, gracefully enrich/fallback)
  const thermometers = buildThermometers(ov, mkt, tgaDaily);
  const divergences = Array.isArray(ov.divergences) ? ov.divergences : [];
  const regime = normalizeRegime(ov.regime);
  const chain = normalizeTransmissionChain(ov.transmission_chain);
  const catalysts = getUpcomingTier1Events().slice(0, 4);

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">宏观主线总览</h2>' +
    '<p class="view-lead">15 秒速览增长 × 通胀象限、跨维度背离雷达、美联储政策锚、美元净流动性（含财政 TGA 抽放水）与风险定价水位。</p>' +
    '</div>' +
    '</div>' +

    // Section: 4-Column Broadsheet Trader Thermometers
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">交易员四维温度计</h3>' +
    '<span class="section-meta">客观读数 · 历史分位尺标 · 点击栏目直达支柱深度页</span>' +
    '</div>' +
    '<div class="broadsheet-4col">' +
    thermometers.map(renderThermometerCol).join('') +
    '</div>' +
    '</section>' +

    // Section: Cross-Dimensional Divergence Radar (v4.0)
    '<section class="editorial-section" id="sec-divergence-radar">' +
    renderDivergenceRadarHTML(divergences) +
    '</section>' +

    // Section: Growth x Inflation 4-Quadrant Trajectory + Lagged vs High-Freq Inflection Pulse
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">增长 × 通胀四象限迁移轨迹</h3>' +
    '<span class="section-meta">绝对水平底线规则 · 独立动量二阶导 · 后视镜 vs 挡风玻璃对照</span>' +
    '</div>' +
    '<div class="split-asymmetric">' +
    '<div class="data-sheet">' +
    readingGuideHTML('横轴以萨姆规则、失业率/续请同比、实际 GDP/GDPNow 与实际零售绝对增速守住扩张/收缩底线；纵轴结合核心通胀相对 2.0% 绝对偏离与 3M 年化二阶导，避免滚动 Z-score 洗白高位风险。') +
    '<div class="chart-host is-quadrant" id="chart-pulse-quadrant"></div>' +
    '</div>' +
    renderRegimeBriefHTML(regime) +
    '</div>' +
    renderInflectionComparisonHTML(regime.inflectionPulse) +
    '</section>' +

    // Section: 4-Stage Causal Transmission Chain
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">四阶段宏观因果传导链</h3>' +
    '<span class="section-meta">点击任意阶段跳转对应支柱页</span>' +
    '</div>' +
    '<div class="transmission-chain">' +
    chain.map(renderChainStage).join('') +
    '</div>' +
    '</section>' +

    // Section: Upcoming Tier 1 Catalysts
    '<section class="editorial-section">' +
    '<div class="section-bar">' +
    '<h3 class="section-title">近期 Tier 1 高波动催化事件</h3>' +
    '<a href="#calendar" class="col-link">查看全部排期 →</a>' +
    '</div>' +
    (catalysts.length > 0
      ? '<div class="catalyst-grid">' + catalysts.map(renderCatalystCard).join('') + '</div>'
      : '<div class="chart-empty"><div class="chart-empty-title">暂无待发布 Tier 1 催化事件</div></div>') +
    '</section>';

  const qEl = document.getElementById('chart-pulse-quadrant');
  if (qEl) {
    C.renderQuadrantChart(qEl, { trajectory: regime.trajectory });
  }

  const divSec = document.getElementById('sec-divergence-radar');
  if (divSec) {
    divSec.addEventListener('click', (e) => {
      const toggleBtn = e.target.closest('#btn-toggle-div-details');
      if (!toggleBtn) return;
      state.divExpanded = !state.divExpanded;
      divSec.innerHTML = renderDivergenceRadarHTML(divergences);
    });
  }
}

function divStatusTone(st) {
  if (st === 'divergence') return 'hot';
  if (st === 'mild_split') return 'warn';
  if (st === 'aligned') return 'cool';
  return 'neutral';
}

function renderDivergenceCardHTML(d) {
  const tone = divStatusTone(d.status);
  const route = escapeHtml(d.target_route || '#markets');
  const left = d.left_leg || {};
  const right = d.right_leg || {};
  return (
    '<a href="' + route + '" class="div-card is-' + escapeHtml(d.status || 'na') + '" data-div-id="' + escapeHtml(d.id || '') + '">' +
    '<div class="div-card-head">' +
    '<h4 class="div-card-title">' + escapeHtml(d.title || '') + '</h4>' +
    '<span class="status-stamp is-' + tone + '">' + escapeHtml(d.status_label || '同向共振') + '</span>' +
    '</div>' +
    '<div class="div-legs">' +
    '<div class="div-leg">' +
    '<span class="div-leg-label">' + escapeHtml(left.label || '') + '</span>' +
    '<span class="div-leg-val tabular tone-' + escapeHtml(normalizeTone(left.tone)) + '">' + escapeHtml(left.value || 'N/A') + '</span>' +
    '</div>' +
    '<span class="div-vs" aria-hidden="true">vs</span>' +
    '<div class="div-leg">' +
    '<span class="div-leg-label">' + escapeHtml(right.label || '') + '</span>' +
    '<span class="div-leg-val tabular tone-' + escapeHtml(normalizeTone(right.tone)) + '">' + escapeHtml(right.value || 'N/A') + '</span>' +
    '</div>' +
    '</div>' +
    '<p class="div-note">' + escapeHtml(d.objective_note || '') + '</p>' +
    '<div class="div-card-foot">' +
    (d.trigger_rule ? '<span class="div-rule">阈值：' + escapeHtml(d.trigger_rule) + '</span>' : '<span></span>') +
    '<span class="col-link">查看支柱 ' + ICONS.arrowRight + '</span>' +
    '</div>' +
    '</a>'
  );
}

function renderDivergenceCompactRowHTML(d) {
  const tone = divStatusTone(d.status);
  const route = escapeHtml(d.target_route || '#markets');
  const left = d.left_leg || {};
  const right = d.right_leg || {};
  return (
    '<a href="' + route + '" class="div-ref-row is-' + escapeHtml(d.status || 'na') + '" data-div-id="' + escapeHtml(d.id || '') + '">' +
    '<div class="div-ref-title">' +
    '<span class="status-stamp is-' + tone + '">' + escapeHtml(d.status_label || '同向共振') + '</span>' +
    '<span class="div-ref-name">' + escapeHtml(d.title || '') + '</span>' +
    '</div>' +
    '<div class="div-ref-legs tabular">' +
    '<span class="div-ref-leg"><span class="div-ref-k">' + escapeHtml(left.label || '') + '</span> <strong>' + escapeHtml(left.value || 'N/A') + '</strong></span>' +
    '<span class="div-ref-sep">vs</span>' +
    '<span class="div-ref-leg"><span class="div-ref-k">' + escapeHtml(right.label || '') + '</span> <strong>' + escapeHtml(right.value || 'N/A') + '</strong></span>' +
    '</div>' +
    '<span class="div-ref-jump">' + ICONS.arrowRight + '</span>' +
    '</a>'
  );
}

function renderDivergenceRadarHTML(divergences) {
  if (!Array.isArray(divergences) || divergences.length === 0) {
    return (
      '<div class="section-bar">' +
      '<h3 class="section-title">跨维度背离雷达（Divergence Radar）</h3>' +
      '<span class="section-meta">待同步 5 组跨资产信号监控</span>' +
      '</div>' +
      '<div class="div-quiet-banner">' +
      '<span class="status-stamp is-neutral">待数据就绪</span>' +
      '<span class="div-quiet-text">运行 v4.0 数据管道后自动监测 5 组核心宏观信号背离。</span>' +
      '</div>'
    );
  }

  const triggered = divergences.filter((d) => d.status === 'divergence');
  const others = divergences.filter((d) => d.status !== 'divergence');
  const mildCnt = divergences.filter((d) => d.status === 'mild_split').length;
  const alignedCnt = divergences.filter((d) => d.status === 'aligned').length;

  const metaCounts = `${triggered.length} 显著背离 · ${mildCnt} 轻度分化 · ${alignedCnt} 同向共振`;

  if (triggered.length === 0) {
    return (
      '<div class="section-bar">' +
      '<h3 class="section-title">跨维度背离雷达（Divergence Radar）</h3>' +
      '<div class="section-controls">' +
      '<span class="section-meta tabular">双边极端 + ≥5 交易日防噪音阈值 · ' + escapeHtml(metaCounts) + '</span>' +
      '<button type="button" class="btn-outline btn-xs" id="btn-toggle-div-details">' +
      (state.divExpanded ? '收起双边细目' : '展开详细口径') +
      '</button>' +
      '</div>' +
      '</div>' +
      '<div class="div-radar-shell is-quiet">' +
      '<div class="div-quiet-banner">' +
      '<span class="status-stamp is-cool">无显著背离</span>' +
      '<div class="div-quiet-copy">' +
      '<strong class="div-quiet-headline">当前无显著跨维度背离 · 5 组核心宏观信号未出现极端打架</strong>' +
      '<span class="div-quiet-sub">严格要求双边同时落入极端分位/硬阈值且持续 ≥5 个交易日才触发红灯；下方保留 5 组实时双边只读参考，点击直达对应支柱页。</span>' +
      '</div>' +
      '</div>' +
      (state.divExpanded
        ? '<div class="div-cards-grid">' + divergences.map(renderDivergenceCardHTML).join('') + '</div>'
        : '<div class="div-ref-list">' + divergences.map(renderDivergenceCompactRowHTML).join('') + '</div>') +
      '</div>'
    );
  }

  return (
    '<div class="section-bar">' +
    '<h3 class="section-title">跨维度背离雷达（Divergence Radar）</h3>' +
    '<span class="section-meta tabular">双边极端 + ≥5 交易日严格触发 · ' + escapeHtml(metaCounts) + '</span>' +
    '</div>' +
    '<div class="div-radar-shell is-triggered">' +
    '<div class="div-cards-grid">' +
    triggered.map(renderDivergenceCardHTML).join('') +
    '</div>' +
    (others.length > 0
      ? '<div class="div-ref-header">其余常态 / 轻度分化参考（点击跳转对应支柱）</div>' +
        '<div class="div-ref-list">' + others.map(renderDivergenceCompactRowHTML).join('') + '</div>'
      : '') +
    '</div>'
  );
}

function buildThermometers(ov, mkt, tgaDaily) {
  if (Array.isArray(ov.thermometers) && ov.thermometers.length >= 4) {
    return ov.thermometers.slice(0, 4).map((t, idx) => {
      const pm = t.primary_metric || null;
      const rawSubs = Array.isArray(t.secondary_metrics)
        ? t.secondary_metrics
        : (Array.isArray(t.sub_metrics || t.secondary || t.items) ? (t.sub_metrics || t.secondary || t.items) : []);
      const subs = rawSubs.map((m) => {
        const lblStr = String(m.label || m.name || '');
        const isSignedMetric = Boolean(m.signed) || /变动|SOFR[−-]IORB|2Y[−-]EFFR|ACM|萨姆/i.test(lblStr);
        let dec = m.unit === 'ratio' ? 3 : undefined;
        if (/SOFR[−-]IORB/i.test(lblStr)) dec = 1;
        else if (/2Y[−-]EFFR/i.test(lblStr)) dec = 0;
        else if (/TGA\s*(每日余额|4周变动)|ACM|萨姆/i.test(lblStr)) dec = 2;
        let valDisp = m.value_display || (
          isNum(m.value)
            ? (/FOMC\s*目标中点/i.test(lblStr)
                ? formatSepRate(m.value)
                : (isSignedMetric ? formatSignedDelta(m.value, m.unit, dec) : formatValue(m.value, m.unit, dec)))
            : 'N/A'
        );
        if (/VIX\s*\/\s*VIX3M/i.test(lblStr) && isNum(m.value)) {
          const regimeTag = toNum(m.value) >= 1.0 ? ' 倒挂' : ' 升水';
          valDisp += regimeTag;
        }
        return {
          label: lblStr,
          value_display: valDisp
        };
      });

      // Enrich USD Liquidity thermometer with TGA daily balance if not already included
      const isLiq = idx === 1 || /流动|liquid/i.test(String(t.id || t.title || t.name || ''));
      if (isLiq && tgaDaily && isNum(tgaDaily.balance_b_usd)) {
        const hasTga = subs.some((m) => /TGA/i.test(String(m.label || '')));
        if (!hasTga) {
          const d4 = isNum(tgaDaily.delta_4w_b_usd) ? ' (' + formatSignedDelta(tgaDaily.delta_4w_b_usd, '$B', 1) + ' 4W)' : '';
          subs.push({
            label: '财政 TGA 余额',
            value_display: formatValue(tgaDaily.balance_b_usd, '$B', 1) + d4
          });
        }
      }

      const primaryVal = pm ? pm.value : t.value;
      const primaryUnit = pm ? pm.unit : t.unit;
      const primaryDelta = pm ? pm.delta : t.delta;
      const primaryDeltaUnit = pm ? (pm.delta_unit || pm.unit) : (t.delta_unit || t.unit);
      const primaryPct = pm && isNum(pm.percentile) ? pm.percentile : t.percentile_5y;
      const tone = normalizeTone(t.status_tone || t.tone);
      const defaultStatus = tone === 'hot' ? '偏热 / 偏紧' : tone === 'cool' ? '温和 / 宽松' : (pm && pm.date ? `最新 ${pm.date}` : '');

      return {
        title: t.title || t.name || '维度',
        metricLabel: (pm && pm.label) || t.primary_label || t.metric_name || t.subtitle || '',
        valueText: t.value_display || (isNum(primaryVal) ? formatValue(primaryVal, primaryUnit, undefined) : 'N/A'),
        deltaText: t.delta_display || (isNum(primaryDelta) ? formatSignedDelta(primaryDelta, primaryDeltaUnit, primaryDeltaUnit === 'bps' ? 0 : undefined) : ''),
        statusText: t.status_label || t.tag || t.status || defaultStatus,
        tone,
        pct5y: primaryPct,
        pct3y: t.percentile_3y,
        subs: subs.slice(0, 4),
        targetRoute: String(t.target_view || t.route || defaultRouteForThermo(idx)).replace(/^#/, '')
      };
    });
  }

  // Fallback synthesis from pillar series if overview.thermometers absent
  const dgs2 = getSeries('markets', 'DGS2');
  const netLiq = getSeries('markets', 'NET_LIQUIDITY');
  const vix = getSeries('markets', 'VIXCLS');
  const hy = getSeries('markets', 'BAMLH0A0HYM2');
  const nfci = getSeries('markets', 'NFCI');
  const corePce = getSeries('inflation', 'PCE_CORE_YOY');
  const gdpNow = getSeries('growth', 'GDPNOW');
  const sahm = getSeries('labor', 'SAHMREALTIME');

  const tgaSubVal = tgaDaily && isNum(tgaDaily.balance_b_usd)
    ? formatValue(tgaDaily.balance_b_usd, '$B', 0) + (isNum(tgaDaily.delta_4w_b_usd) ? ` (${formatSignedDelta(tgaDaily.delta_4w_b_usd, '$B', 0)} 4W)` : '')
    : 'N/A';

  return [
    {
      title: '政策与利率锚',
      metricLabel: '联邦基金目标区间 / 2Y 美债',
      valueText: (mkt.fomc && (mkt.fomc.target_range || mkt.fomc.current_range)) || (isSeriesAvailable(dgs2) ? formatValue(dgs2.latest.value, '%', 2) : 'N/A'),
      deltaText: formatSeriesDelta(dgs2),
      statusText: mkt.fomc && mkt.fomc.next_meeting ? '下次 FOMC ' + mkt.fomc.next_meeting : '政策利率锚',
      tone: 'anchor',
      pct5y: dgs2 && dgs2.latest ? dgs2.latest.percentile_5y : null,
      pct3y: dgs2 && dgs2.latest ? dgs2.latest.percentile_3y : null,
      subs: [
        { label: '2Y 美债收益率', value: isSeriesAvailable(dgs2) ? formatValue(dgs2.latest.value, '%', 2) : 'N/A' },
        { label: '10Y TIPS 实际利率', value: isSeriesAvailable(getSeries('markets', 'DFII10')) ? formatValue(getSeries('markets', 'DFII10').latest.value, '%', 2) : 'N/A' }
      ],
      targetRoute: 'markets'
    },
    {
      title: '美元净流动性水位',
      metricLabel: 'WALCL − TGA − ON RRP',
      valueText: isSeriesAvailable(netLiq) ? formatValue(netLiq.latest.value, netLiq.unit || '$T', 2) : 'N/A',
      deltaText: formatSeriesDelta(netLiq),
      statusText: isSeriesAvailable(netLiq) ? buildObjectiveTag(netLiq).text : '待同步流动性序列',
      tone: inferSeriesTone(netLiq),
      pct5y: netLiq && netLiq.latest ? netLiq.latest.percentile_5y : null,
      pct3y: netLiq && netLiq.latest ? netLiq.latest.percentile_3y : null,
      subs: [
        { label: '财政 TGA 余额', value: tgaSubVal },
        { label: '隔夜逆回购 ON RRP', value: isSeriesAvailable(getSeries('markets', 'RRPONTSYD')) ? formatValue(getSeries('markets', 'RRPONTSYD').latest.value, getSeries('markets', 'RRPONTSYD').unit || '$B', 0) : 'N/A' }
      ],
      targetRoute: 'markets'
    },
    {
      title: '波动率与信用风险',
      metricLabel: 'VIX 恐慌指数',
      valueText: isSeriesAvailable(vix) ? formatValue(vix.latest.value, '', 2) : 'N/A',
      deltaText: formatSeriesDelta(vix),
      statusText: isSeriesAvailable(vix) ? buildObjectiveTag(vix).text : '待同步风险指标',
      tone: inferSeriesTone(vix),
      pct5y: vix && vix.latest ? vix.latest.percentile_5y : null,
      pct3y: vix && vix.latest ? vix.latest.percentile_3y : null,
      subs: [
        { label: '高收益信用利差 HY OAS', value: isSeriesAvailable(hy) ? formatValue(hy.latest.value, '%', 2) : 'N/A' },
        { label: '芝加哥联储 NFCI', value: isSeriesAvailable(nfci) ? formatValue(nfci.latest.value, '', 2) : 'N/A' }
      ],
      targetRoute: 'markets'
    },
    {
      title: '增长与通胀主线',
      metricLabel: '核心 PCE 同比',
      valueText: isSeriesAvailable(corePce) ? formatValue(corePce.latest.value, '%', 1) : 'N/A',
      deltaText: formatSeriesDelta(corePce),
      statusText: isSeriesAvailable(corePce) ? buildObjectiveTag(corePce).text : '待同步增长通胀',
      tone: inferSeriesTone(corePce),
      pct5y: corePce && corePce.latest ? corePce.latest.percentile_5y : null,
      pct3y: corePce && corePce.latest ? corePce.latest.percentile_3y : null,
      subs: [
        { label: 'GDPNow 实时估算', value: isSeriesAvailable(gdpNow) ? formatValue(gdpNow.latest.value, '%', 1) : 'N/A' },
        { label: '萨姆规则指标', value: isSeriesAvailable(sahm) ? formatValue(sahm.latest.value, 'pp', 2) : 'N/A' }
      ],
      targetRoute: 'inflation'
    }
  ];
}

function defaultRouteForThermo(idx) {
  return ['markets', 'markets', 'desk', 'inflation'][idx] || 'pulse';
}

function normalizeTone(t) {
  const s = String(t || '').toLowerCase();
  if (['hot', 'red', 'danger', 'alert', 'tight', 'tightening', 'bad', 'stress'].includes(s)) return 'hot';
  if (['cool', 'green', 'ok', 'ease', 'easing', 'positive', 'good'].includes(s)) return 'cool';
  if (['warn', 'amber', 'ochre'].includes(s)) return 'warn';
  if (['anchor', 'navy', 'info'].includes(s)) return 'anchor';
  return 'neutral';
}

function renderThermometerCol(t) {
  const subsHtml = (t.subs || []).map((s) =>
    '<div class="sub-metric-row">' +
    '<span class="sub-metric-k">' + escapeHtml(s.label || s.name || '') + '</span>' +
    '<span class="sub-metric-v tabular">' + escapeHtml(s.value_display || (s.value !== undefined && s.value !== null ? s.value : 'N/A')) + '</span>' +
    '</div>'
  ).join('');

  return (
    '<article class="broadsheet-col">' +
    '<div class="broadsheet-col-head">' +
    '<h4 class="broadsheet-col-title">' + escapeHtml(t.title) + '</h4>' +
    '<a href="#' + escapeHtml(t.targetRoute) + '" class="col-link">深潜 →</a>' +
    '</div>' +
    (t.metricLabel ? '<div class="metric-label-sub">' + escapeHtml(t.metricLabel) + '</div>' : '') +
    '<div class="metric-primary-row">' +
    '<div class="metric-value-lg tabular">' + escapeHtml(t.valueText) + '</div>' +
    (t.deltaText ? '<div class="metric-delta tabular tone-' + t.tone + '">' + escapeHtml(t.deltaText) + '</div>' : '') +
    '</div>' +
    (t.statusText ? '<span class="status-stamp is-' + t.tone + '">' + escapeHtml(t.statusText) + '</span>' : '') +
    C.renderPercentileBarHTML(t.pct5y, t.pct3y, t.tone) +
    '<div class="sub-metrics">' + subsHtml + '</div>' +
    '</article>'
  );
}

function inferQuadrantName(x, y) {
  if (!isNum(x) || !isNum(y)) return '—';
  if (x >= 0 && y >= 20) return '再通胀 Reflation';
  if (x < 0 && y >= 20) return '滞胀 Stagflation';
  if (x >= 0 && y < 20) return '金发姑娘 Goldilocks';
  return '收缩 Contraction';
}

function normalizeRegime(reg) {
  if (!reg) {
    return {
      label: '待数据就绪',
      growthScore: null,
      inflationScore: null,
      basisNote: '待合入 Schema v2 overview.json，系统将基于官方增长与通胀序列自动计算四象限坐标与迁移轨迹。',
      trajectory: []
    };
  }
  const rawTrail = reg.trajectory || reg.path || reg.history || [];
  const trajectory = Array.isArray(rawTrail)
    ? rawTrail.map((p) => {
        const x = isNum(p.x) ? toNum(p.x) : (isNum(p.growth) ? toNum(p.growth) : (isNum(p.growth_score) ? toNum(p.growth_score) : null));
        const y = isNum(p.y) ? toNum(p.y) : (isNum(p.inflation) ? toNum(p.inflation) : (isNum(p.inflation_score) ? toNum(p.inflation_score) : null));
        return {
          date: p.date || p.period || '',
          x,
          y,
          quadrant: p.quadrant_label || p.quadrant || p.label || inferQuadrantName(x, y)
        };
      }).filter((p) => isNum(p.x) && isNum(p.y))
    : [];

  const last = trajectory.length ? trajectory[trajectory.length - 1] : null;
  return {
    quadrant: reg.quadrant || '',
    label: reg.quadrant_label || reg.current_quadrant || reg.label || reg.name || (last && last.quadrant) || '待定',
    growthScore: isNum(reg.growth_score) ? toNum(reg.growth_score) : (isNum(reg.x) ? toNum(reg.x) : (last ? last.x : null)),
    inflationScore: isNum(reg.inflation_score) ? toNum(reg.inflation_score) : (isNum(reg.y) ? toNum(reg.y) : (last ? last.y : null)),
    infMomDelta: isNum(reg.inflation_momentum_delta) ? toNum(reg.inflation_momentum_delta) : null,
    infMomLabel: reg.inflation_momentum_label || '',
    grMomDelta: isNum(reg.growth_momentum_delta) ? toNum(reg.growth_momentum_delta) : null,
    grMomLabel: reg.growth_momentum_label || '',
    basisNote: reg.basis_note || reg.methodology || reg.summary || '基于官方实体增长绝对底线与核心通胀相对 2% 目标偏离度合成。',
    inflectionPulse: reg.inflection_pulse || null,
    trajectory
  };
}

function renderRegimeBriefHTML(regime) {
  const scoreDec = (isNum(regime.growthScore) && Math.abs(regime.growthScore) >= 5) ? 1 : 2;
  const trailRows = regime.trajectory.slice(-6).reverse().map((p, idx) =>
    '<div class="regime-trail-row' + (idx === 0 ? ' is-current' : '') + '">' +
    '<span class="tabular">' + escapeHtml(p.date || '—') + '</span>' +
    '<span>' + escapeHtml(p.quadrant || '—') + '</span>' +
    '<span class="tabular">G ' + formatSignedDelta(p.x, '', scoreDec) + ' · I ' + formatSignedDelta(p.y, '', scoreDec) + '</span>' +
    '</div>'
  ).join('');

  const infMomTone = regime.infMomDelta === null
    ? 'neutral'
    : (regime.infMomDelta >= 0.25 ? 'hot' : regime.infMomDelta <= -0.25 ? 'cool' : 'warn');
  const grMomTone = regime.grMomDelta === null
    ? 'neutral'
    : (regime.grMomDelta >= 0.5 ? 'cool' : regime.grMomDelta <= -0.3 ? 'warn' : 'anchor');

  const ip = regime.inflectionPulse || null;
  const showReflationDecelWarn = Boolean(
    ip && ip.high_freq_deceleration_warning && regime.quadrant === 'reflation'
  );
  const showAnyDecelWarn = Boolean(ip && ip.high_freq_deceleration_warning);

  const momentumBadgesHtml = (regime.infMomLabel || regime.grMomLabel)
    ? '<div class="regime-momentum-strip">' +
      (regime.infMomLabel
        ? '<div class="regime-mom-pill is-' + infMomTone + '">' +
          '<span class="regime-mom-k">通胀二阶导 (3M年化−YoY)</span>' +
          '<span class="regime-mom-v tabular">' +
          (regime.infMomDelta !== null ? escapeHtml(formatSignedDelta(regime.infMomDelta, 'pp', 2)) + ' · ' : '') +
          escapeHtml(regime.infMomLabel) +
          '</span></div>'
        : '') +
      (regime.grMomLabel
        ? '<div class="regime-mom-pill is-' + grMomTone + '">' +
          '<span class="regime-mom-k">增长边际动量</span>' +
          '<span class="regime-mom-v tabular">' +
          (regime.grMomDelta !== null ? escapeHtml(formatSignedDelta(regime.grMomDelta, 'pp', 2)) + ' · ' : '') +
          escapeHtml(regime.grMomLabel) +
          '</span></div>'
        : '') +
      '</div>'
    : '';

  return (
    '<div class="regime-brief">' +
    '<div class="regime-headline">' +
    '<h4 class="regime-name">' + escapeHtml(regime.label) + '</h4>' +
    (showReflationDecelWarn
      ? '<span class="status-stamp is-hot inflection-warning-badge">再通胀表象 · 高频增长拐头警示</span>'
      : (showAnyDecelWarn
          ? '<span class="status-stamp is-warn inflection-warning-badge">高频增长拐头警示</span>'
          : '<span class="status-stamp is-anchor">绝对底线象限</span>')) +
    '</div>' +
    (showAnyDecelWarn && ip.warning_label
      ? '<div class="inflection-alert-line tabular">' + escapeHtml(ip.warning_label) + '</div>'
      : '') +
    '<div class="regime-coords">' +
    '<div class="regime-axis-item">' +
    '<span class="kpi-ribbon-label">增长绝对底线轴 (X)</span>' +
    '<span class="metric-value-md tabular">' + (isNum(regime.growthScore) ? formatSignedDelta(regime.growthScore, '', scoreDec) : 'N/A') + '</span>' +
    '</div>' +
    '<div class="regime-axis-item">' +
    '<span class="kpi-ribbon-label">通胀综合压力轴 (Y)</span>' +
    '<span class="metric-value-md tabular">' + (isNum(regime.inflationScore) ? formatSignedDelta(regime.inflationScore, '', scoreDec) : 'N/A') + '</span>' +
    '</div>' +
    '</div>' +
    momentumBadgesHtml +
    '<p class="regime-basis"><strong>口径说明：</strong>' + escapeHtml(regime.basisNote) + '</p>' +
    (trailRows
      ? '<div><div class="kpi-ribbon-label" style="margin-bottom:6px">近 6 期迁移记录</div><div class="regime-trail-list">' + trailRows + '</div></div>'
      : '') +
    '</div>'
  );
}

function renderInflectionComparisonHTML(ip) {
  if (!ip) return '';
  const lag = ip.lagged_hard_level || {};
  const gdpLbl = lag.gdp_period ? `${lag.gdp_period} 实际 GDP` : '季度实际 GDP';
  const gdpVal = isNum(lag.gdp_saar) ? formatValue(lag.gdp_saar, '%', 1) : 'N/A';
  const unrateVal = isNum(lag.unrate) ? formatValue(lag.unrate, '%', 1) : 'N/A';
  const sahmVal = isNum(lag.sahm) ? formatSignedDelta(lag.sahm, 'pp', 2) : 'N/A';
  const corePceVal = isNum(lag.core_pce) ? formatValue(lag.core_pce, '%', 2) : 'N/A';

  const nfpLatest = isNum(ip.nfp_latest_k) ? formatSignedDelta(ip.nfp_latest_k, 'K', 0) : 'N/A';
  const nfp3m = isNum(ip.nfp_3m_avg_k) ? formatSignedDelta(ip.nfp_3m_avg_k, 'K', 0) : 'N/A';
  const gdpNowLbl = ip.gdpnow_period ? `GDPNow (${ip.gdpnow_period})` : 'GDPNow 实时估算';
  const gdpNowVal = isNum(ip.gdpnow_value) ? formatValue(ip.gdpnow_value, '%', 2) : 'N/A';
  const claimsVal = (isNum(ip.icsa_latest_k) || isNum(ip.ccsa_latest_k))
    ? `${isNum(ip.icsa_latest_k) ? formatValue(ip.icsa_latest_k, 'K', 0) : 'N/A'} / ${isNum(ip.ccsa_latest_k) ? formatValue(ip.ccsa_latest_k, 'K', 0) : 'N/A'}` +
      (isNum(ip.ccsa_yoy) ? ` (续请YoY ${formatSignedDelta(ip.ccsa_yoy, '%', 1)})` : '')
    : 'N/A';
  const iwmVal = isNum(ip.iwm_spy_pct_5y) ? `5Y ${Math.round(toNum(ip.iwm_spy_pct_5y))}% 分位` : 'N/A';

  return (
    '<div class="inflection-compare-grid" id="pulse-inflection-compare">' +
    '<div class="inflection-col is-lagged">' +
    '<div class="inflection-col-head">' +
    '<h4 class="inflection-col-title">滞后硬水平（后视镜）</h4>' +
    '<span class="status-stamp is-anchor">已确认存量读数</span>' +
    '</div>' +
    '<div class="inflection-metrics">' +
    '<div class="inflection-row"><span>' + escapeHtml(gdpLbl) + '</span><strong class="tabular">' + escapeHtml(gdpVal) + '</strong></div>' +
    '<div class="inflection-row"><span>失业率 U-3</span><strong class="tabular">' + escapeHtml(unrateVal) + '</strong></div>' +
    '<div class="inflection-row"><span>萨姆规则指标</span><strong class="tabular">' + escapeHtml(sahmVal) + '</strong></div>' +
    '<div class="inflection-row"><span>核心 PCE 同比</span><strong class="tabular">' + escapeHtml(corePceVal) + '</strong></div>' +
    '</div>' +
    '</div>' +
    '<div class="inflection-col is-highfreq' + (ip.high_freq_deceleration_warning ? ' is-warning' : '') + '">' +
    '<div class="inflection-col-head">' +
    '<h4 class="inflection-col-title">高频拐点脉冲（挡风玻璃）</h4>' +
    (ip.high_freq_deceleration_warning
      ? '<span class="status-stamp is-hot">边际减速信号</span>'
      : '<span class="status-stamp is-cool">高频脉冲平稳</span>') +
    '</div>' +
    '<div class="inflection-metrics">' +
    '<div class="inflection-row"><span>新增非农最新 / 3M均值</span><strong class="tabular' + (isNum(ip.nfp_3m_avg_k) && toNum(ip.nfp_3m_avg_k) < 80 ? ' tone-hot' : '') + '">' + escapeHtml(nfpLatest) + ' / ' + escapeHtml(nfp3m) + '</strong></div>' +
    '<div class="inflection-row"><span>' + escapeHtml(gdpNowLbl) + '</span><strong class="tabular' + (isNum(ip.gdpnow_value) && toNum(ip.gdpnow_value) < 1.8 ? ' tone-warn' : '') + '">' + escapeHtml(gdpNowVal) + '</strong></div>' +
    '<div class="inflection-row"><span>初请 / 续请失业金</span><strong class="tabular">' + escapeHtml(claimsVal) + '</strong></div>' +
    '<div class="inflection-row"><span>小盘/大盘广度 (IWM/SPY)</span><strong class="tabular' + (isNum(ip.iwm_spy_pct_5y) && toNum(ip.iwm_spy_pct_5y) <= 25 ? ' tone-warn' : '') + '">' + escapeHtml(iwmVal) + '</strong></div>' +
    '</div>' +
    '</div>' +
    '</div>'
  );
}

function normalizeTransmissionChain(raw) {
  const defaults = [
    { step: 'I', title: '领先与市场定价', summary: '周度初请、营建许可、5Y5Y 远期通胀预期与美债期限利差先行反映预期变化。', targetRoute: 'markets', metrics: [] },
    { step: 'II', title: '实体同步数据', summary: '非农就业、核心 CPI / PCE 与工业产出确认经济与通胀的实体运行斜率。', targetRoute: 'inflation', metrics: [] },
    { step: 'III', title: '联储与财政管道', summary: 'FOMC 利率锚、QT 缩表节奏与财政部 TGA / 发债久期结构共同决定美元净流动性。', targetRoute: 'markets', metrics: [] },
    { step: 'IV', title: '风险资产定价', summary: '10Y TIPS 实际利率、信用利差 HY OAS、VIX 与美元强弱直接映射权益估值分母。', targetRoute: 'markets', metrics: [] }
  ];
  if (!Array.isArray(raw) || raw.length === 0) return defaults;
  const numerals = ['I', 'II', 'III', 'IV'];
  const idRouteMap = {
    leading_market: 'markets',
    real_activity: 'inflation',
    fed_policy: 'markets',
    risk_assets: 'markets'
  };
  return raw.slice(0, 4).map((item, i) => ({
    step: item.step || numerals[i] || String(item.stage || i + 1),
    title: item.title || defaults[i].title,
    summary: item.summary || item.subtitle || item.reading || item.description || defaults[i].summary,
    targetRoute: String(item.target_view || item.route || idRouteMap[item.id] || defaults[i].targetRoute).replace(/^#/, ''),
    metrics: Array.isArray(item.key_metrics || item.metrics) ? (item.key_metrics || item.metrics) : []
  }));
}

function renderChainStage(st) {
  const metricsHtml = (st.metrics || []).map((m) => {
    const valStr = m.value_display || (isNum(m.value) ? formatValue(m.value, m.unit, undefined) : 'N/A');
    return '<span>' + escapeHtml(m.label || m.name || '') + ' <strong class="tabular">' + escapeHtml(valStr) + '</strong></span>';
  }).join('');
  return (
    '<a href="#' + escapeHtml(st.targetRoute) + '" class="chain-stage">' +
    '<div class="chain-stage-head">' +
    '<span class="chain-stage-step">STAGE ' + escapeHtml(st.step) + '</span>' +
    ICONS.arrowRight +
    '</div>' +
    '<h4 class="chain-stage-title">' + escapeHtml(st.title) + '</h4>' +
    '<p class="chain-stage-summary">' + escapeHtml(st.summary) + '</p>' +
    (metricsHtml ? '<div class="chain-stage-metrics">' + metricsHtml + '</div>' : '') +
    '</a>'
  );
}

function renderCatalystCard(ev) {
  const ms = getEventTimestampMs(ev);
  const primaryTime = state.tz === 'ET' ? (ev.release_et || ev.release_bjt) : (ev.release_bjt || ev.release_et);
  const hasPrev = ev.previous !== null && ev.previous !== undefined && ev.previous !== '';
  const hasCons = ev.consensus !== null && ev.consensus !== undefined && ev.consensus !== '';
  const hasNowcast = ev.nowcast !== null && ev.nowcast !== undefined && ev.nowcast !== '';
  const isInflationEv = ['CPI', 'PCE'].includes(String(ev.indicator || '').toUpperCase());

  const rowsHtml =
    '<div class="catalyst-anchors">' +
    '<div class="catalyst-anchor-row">' +
    '<span class="catalyst-anchor-label">前值' + (ev.previous_source ? ' · ' + escapeHtml(ev.previous_source) : '') + '</span>' +
    '<span class="catalyst-anchor-val tabular">' + (hasPrev ? escapeHtml(ev.previous) : '<span class="is-muted">待前月公布</span>') + '</span>' +
    '</div>' +
    '<div class="catalyst-anchor-row">' +
    '<span class="catalyst-anchor-label">市场预期' + (hasCons && ev.consensus_source ? ' · ' + escapeHtml(ev.consensus_source) : '') + '</span>' +
    (hasCons
      ? '<span class="catalyst-anchor-val is-cons tabular">' + escapeHtml(ev.consensus) + '</span>'
      : '<span class="catalyst-anchor-hint">T-7d 窗内自动拉取</span>') +
    '</div>' +
    (hasNowcast
      ? '<div class="catalyst-anchor-row is-nowcast">' +
        '<span class="catalyst-anchor-label">克利夫兰联储 Nowcast' + (ev.nowcast_updated_at ? ' · ' + escapeHtml(ev.nowcast_updated_at.slice(5)) : '') + '</span>' +
        '<span class="catalyst-anchor-val is-nowcast tabular">' + escapeHtml(ev.nowcast) + '</span>' +
        '</div>'
      : (isInflationEv
        ? '<div class="catalyst-anchor-row">' +
          '<span class="catalyst-anchor-label">克利夫兰联储 Nowcast</span>' +
          '<span class="catalyst-anchor-hint">进入统计月后自动同步</span>' +
          '</div>'
        : '')) +
    '</div>';

  return (
    '<a href="#calendar" class="catalyst-item">' +
    '<div class="catalyst-head">' +
    '<span class="tier-tag">Tier 1</span>' +
    '<span class="metric-delta tabular tone-hot">' + escapeHtml(formatCountdown(ms)) + '</span>' +
    '</div>' +
    '<div class="catalyst-title">' + escapeHtml(ev.title || ev.indicator) + '</div>' +
    '<div class="catalyst-meta tabular">' + escapeHtml(primaryTime || '时间待定') + '</div>' +
    rowsHtml +
    '</a>'
  );
}
