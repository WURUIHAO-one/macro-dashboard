/* ==========================================================================
   US Macro Desk — Core State, Preferences, Lazy Data Loader & Shared Helpers
   Pure Native ES Module · Zero Build · Strict Factual Discipline
   ========================================================================== */

import {
  isNum,
  toNum,
  normalizeZero,
  escapeHtml,
  formatValue,
  formatSignedDelta,
  formatSepRate,
  formatGapBp
} from './charts.js';

export { normalizeZero, formatSepRate, formatGapBp };

export const ROUTES = ['pulse', 'markets', 'desk', 'inflation', 'labor', 'growth', 'calendar', 'speakers'];
export const DEFAULT_ROUTE = 'pulse';
export const ALLOWED_WINDOWS = ['3M', '1Y', '3Y', '5Y', 'MAX'];
export const ALLOWED_TZ = ['BJT', 'ET'];
export const PREFS_STORAGE_KEY = 'us_macro_desk_prefs_v1';

export const DATA_FILES = {
  manifest: './data/manifest.json',
  overview: './data/overview.json',
  markets: './data/markets-liquidity.json',
  desk: './data/desk-vol-positioning.json',
  inflation: './data/inflation.json',
  labor: './data/labor.json',
  growth: './data/growth.json',
  schedule: './data/schedule.json',
  speakers: './data/fed-speakers.json'
};

export const ROUTE_DATASETS = {
  pulse: ['overview', 'schedule'],
  markets: ['markets', 'schedule'],
  desk: ['desk', 'markets', 'schedule'],
  inflation: ['inflation', 'schedule'],
  labor: ['labor', 'schedule'],
  growth: ['growth', 'schedule'],
  calendar: ['schedule', 'markets'],
  speakers: ['speakers', 'markets', 'schedule']
};

export const ROUTE_LABELS = {
  pulse: '宏观主线',
  markets: '联储·财政与流动性',
  desk: '波动与筹码',
  inflation: '通胀传导',
  labor: '就业与工资',
  growth: '经济增长',
  calendar: '事件日历',
  speakers: '联储表态与法案'
};

export const SOURCE_DISPLAY_NAMES = {
  FRED: 'FRED 官方经济数据库',
  BLS: 'BLS 美国劳工统计局',
  Treasury_YieldCurve: '财政部美债收益率曲线',
  Treasury_FiscalData_TGA: '财政部 TGA 日频余额',
  Treasury_Auctions: '财政部国债拍卖结果',
  Treasury_UpcomingAuctions: '财政部即将发债排期',
  NYFed_RRP: '纽约联储隔夜逆回购 (ON RRP)',
  NYFed_SRF: '纽约联储常备回购便利 (SRF)',
  NYFed_SOFR: '纽约联储 SOFR 隔夜回购',
  NYFed_EFFR: '纽约联储 EFFR 有效基金利率',
  Fed_PRATES_IORB: '美联储 IORB 准备金利率',
  NYFed_ACM_TermPremia: '纽约联储 ACM 期限溢价',
  Japan_MOF_JGB: '日本财务省官方 10Y 日债 (MOF JGB)',
  EIA_WTI_Crude: 'EIA WTI 原油现货',
  EIA_Crude_Stocks: 'EIA 商业原油周度库存（不含 SPR）',
  EIA_Gasoline_Stocks: 'EIA 汽油周度总库存',
  CBOE_VIX: 'CBOE VIX 波动率指数',
  CBOE_VolSurface: 'CBOE 波动率期限曲面',
  Yahoo_CrossAsset_MOVE: 'Yahoo 跨资产、DXY 与 MOVE',
  Yahoo_ZQ_FedFundsFutures: 'CME 30天联邦基金期货 (ZQ*.CBT)',
  Yahoo_SR3_SOFRFutures: 'CME 3个月 SOFR 期货 (SR3*.CME)',
  CFTC_COT_TFF: 'CFTC COT 机构期货持仓',
  DTCC_CFTC_CDX: 'DTCC CFTC 5Y CDX 信用指数掉期',
  ChicagoFed_NFCI: '芝加哥联储 NFCI 金融条件',
  ClevelandFed_MedianCPI: '克利夫兰联储中位数 CPI',
  ClevelandFed_Nowcast: '克利夫兰联储通胀 Nowcast',
  ForexFactory_Calendar: 'ForexFactory 一致预期日历',
  DallasFed_TrimmedPCE: '达拉斯联储截尾均值 PCE',
  BEA_NIPA: 'BEA 国民账户 (GDP / PCE)',
  BEA_Official_Releases: 'BEA 官方直连发布源 (RSS / 新闻稿)',
  DOL_Weekly_Claims: 'DOL 劳工部周度初请失业金直连',
  Fed_H41: '美联储 H.4.1 资产负债表',
  Fed_RSS: '美联储官方政策与监管公告',
  Fed_Speeches: '美联储官员官方讲话库'
};

export const state = {
  route: DEFAULT_ROUTE,
  timeWindow: '3Y',
  tz: 'BJT',
  // Interactive view states
  netLiqMode: 'total', // 'total' | 'components' | 'overlay'
  netLiqHidden: new Set(),
  fundingMode: 'spread', // 'spread' | 'rates'
  reservesMode: 'balance', // 'balance' | 'bank_assets' | 'gdp'
  divExpanded: false,
  auctionTab: 'both', // 'both' | 'upcoming' | 'recent'
  ratesMode: 'levels', // 'levels' | 'spreads'
  showSp500Overlay: true,
  directiveFilter: 'all', // 'all' | 'policy' | 'regulation' | 'liquidity'
  speakerId: 'all',
  speakerTopic: 'all', // 'all' | '货币政策' | '通胀' | '就业' | '流动性' | '监管'
  speakerPolicyOnly: true,
  speakerShowAll: false,
  pendingAnchor: null,
  // Prop Desk (#desk) interactive states
  deskVolLeftMode: 'ratio3m', // 'ratio3m' | 'ratio9d' | 'levels'
  deskVolRightMode: 'move', // 'move' | 'vvix' | 'skew'
  deskCotUnit: 'net', // 'net' | 'pct_oi'
  deskCuAuOverlayDgs10: true,
  deskCreditTab: 'oas', // 'oas' | 'usdjpy'
  inflationMetric: 'yoy', // 'yoy' | 'mom' | 'ann_3m'
  inflationHidden: new Set(),
  breakdownTab: 'cpi', // 'cpi' | 'pce' | 'ppi'
  breakdownSelected: {
    cpi: null,
    pce: null,
    ppi: null
  },
  breakdownNotice: '',
  expandedNodes: new Set(),
  laborChartTab: 'nfp', // 'nfp' | 'unrate' | 'ahe'
  calTier: 'all', // 'all' | '1' | '2'
  calStatus: 'all', // 'all' | 'upcoming' | 'released'
  bannerExpanded: false,
  // Loaded data store
  data: {
    manifest: null,
    overview: null,
    markets: null,
    desk: null,
    inflation: null,
    labor: null,
    growth: null,
    schedule: null,
    speakers: null
  },
  loadStatus: {},
  countdownTimer: null
};

// --- Inline Crisp SVG Icons (1.5px stroke, zero emojis) ---
export const ICONS = {
  arrowRight: '<svg class="chain-arrow" viewBox="0 0 14 14" width="14" height="14" aria-hidden="true"><path d="M3 7h8M7.5 3.5L11 7l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  extLink: '<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M4.5 2.5H2.5v7h7v-2M6.5 2.5h3v3M9.5 2.5L5.5 6.5" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  caret: '<svg class="tree-caret" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  chevronDown: '<svg class="depth-chevron" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'
};

// =========================================================================
// Safe localStorage Preferences Persistence (Privacy-mode safe)
// =========================================================================

function toStoredInflationBasis(metric) {
  if (metric === 'mom') return 'mom';
  if (metric === 'ann_3m' || metric === 'ann3m') return 'ann3m';
  return 'yoy';
}

function fromStoredInflationBasis(basis) {
  if (basis === 'mom') return 'mom';
  if (basis === 'ann3m' || basis === 'ann_3m') return 'ann_3m';
  if (basis === 'yoy') return 'yoy';
  return null;
}

export function loadPrefs() {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    const raw = window.localStorage.getItem(PREFS_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return null;

    if (ALLOWED_WINDOWS.includes(parsed.window)) {
      state.timeWindow = parsed.window;
    }
    if (ALLOWED_TZ.includes(parsed.tz)) {
      state.tz = parsed.tz;
    }
    const infMetric = fromStoredInflationBasis(parsed.inflationBasis);
    if (infMetric) {
      state.inflationMetric = infMetric;
    }
    if (typeof parsed.bannerExpanded === 'boolean') {
      state.bannerExpanded = parsed.bannerExpanded;
    }
    return parsed;
  } catch (_) {
    return null;
  }
}

export function savePrefs() {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return false;
    const payload = {
      window: ALLOWED_WINDOWS.includes(state.timeWindow) ? state.timeWindow : '3Y',
      tz: ALLOWED_TZ.includes(state.tz) ? state.tz : 'BJT',
      inflationBasis: toStoredInflationBasis(state.inflationMetric),
      bannerExpanded: Boolean(state.bannerExpanded)
    };
    window.localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(payload));
    return true;
  } catch (_) {
    return false;
  }
}

// =========================================================================
// Route-Based Lazy Data Loader with Versioned Strong Caching & In-Flight Map
// =========================================================================

const dataCache = new Map();
const inflightCache = new Map();
let cacheVersionParam = '';

async function fetchManifest() {
  if (dataCache.has('manifest')) {
    return dataCache.get('manifest');
  }
  if (inflightCache.has('manifest')) {
    return inflightCache.get('manifest');
  }

  const p = (async () => {
    try {
      const res = await fetch(DATA_FILES.manifest, { cache: 'no-cache' });
      if (!res.ok) {
        state.loadStatus.manifest = { ok: false, code: res.status };
        return null;
      }
      const json = await res.json();
      state.loadStatus.manifest = { ok: true, code: 200 };
      state.data.manifest = json;
      dataCache.set('manifest', json);
      const rawVer = (json && (json.generated_at || json.as_of_date)) || '';
      cacheVersionParam = rawVer ? encodeURIComponent(String(rawVer)) : '';
      return json;
    } catch (err) {
      state.loadStatus.manifest = { ok: false, error: err && err.message ? err.message : 'fetch error' };
      return null;
    } finally {
      inflightCache.delete('manifest');
    }
  })();

  inflightCache.set('manifest', p);
  return p;
}

async function fetchDataset(key) {
  if (key === 'manifest') return fetchManifest();
  if (!DATA_FILES[key]) return null;
  if (dataCache.has(key)) {
    return dataCache.get(key);
  }
  if (inflightCache.has(key)) {
    return inflightCache.get(key);
  }

  const p = (async () => {
    // Guarantee manifest version param is resolved before versioned fetches
    if (!dataCache.has('manifest') && !state.loadStatus.manifest) {
      await fetchManifest();
    }
    const base = DATA_FILES[key];
    const url = cacheVersionParam ? `${base}?v=${cacheVersionParam}` : base;
    try {
      // Omit { cache: 'no-cache' } so versioned URLs benefit from browser HTTP strong caching
      const res = await fetch(url);
      if (!res.ok) {
        state.loadStatus[key] = { ok: false, code: res.status };
        return null;
      }
      const json = await res.json();
      state.loadStatus[key] = { ok: true, code: 200 };
      state.data[key] = json;
      dataCache.set(key, json);
      return json;
    } catch (err) {
      state.loadStatus[key] = { ok: false, error: err && err.message ? err.message : 'fetch error' };
      return null;
    } finally {
      inflightCache.delete(key);
    }
  })();

  inflightCache.set(key, p);
  return p;
}

export const dataLoader = {
  loadManifest: fetchManifest,
  loadDataset: fetchDataset,
  getVersionParam: () => cacheVersionParam,
  has: (key) => dataCache.has(key),
  get: (key) => dataCache.get(key) || null,
  isRouteReady(route) {
    const req = ROUTE_DATASETS[route] || ROUTE_DATASETS[DEFAULT_ROUTE];
    return req.every((k) => dataCache.has(k));
  },
  async loadRouteData(route) {
    await fetchManifest();
    const req = ROUTE_DATASETS[route] || ROUTE_DATASETS[DEFAULT_ROUTE];
    await Promise.all(req.map((k) => fetchDataset(k)));
    return req;
  },
  prefetchDataset(key) {
    if (!DATA_FILES[key] || dataCache.has(key) || inflightCache.has(key)) return Promise.resolve(null);
    return fetchDataset(key).catch(() => null);
  },
  prefetchRoute(route) {
    const req = ROUTE_DATASETS[route] || ROUTE_DATASETS[DEFAULT_ROUTE];
    return Promise.all(req.map((k) => this.prefetchDataset(k))).catch(() => null);
  }
};

// =========================================================================
// Same-Date Alignment & Quarter Formatting Helpers (v4.3)
// =========================================================================

export function getAlignedPair(seriesA, seriesB) {
  const histA = seriesA && Array.isArray(seriesA.history) ? seriesA.history : [];
  const histB = seriesB && Array.isArray(seriesB.history) ? seriesB.history : [];
  if (histA.length === 0 || histB.length === 0) return null;
  const mapB = new Map();
  for (const pt of histB) {
    if (pt && pt.date && isNum(pt.value)) {
      mapB.set(String(pt.date), toNum(pt.value));
    }
  }
  for (let i = histA.length - 1; i >= 0; i--) {
    const ptA = histA[i];
    if (!ptA || !ptA.date || !isNum(ptA.value)) continue;
    const d = String(ptA.date);
    if (mapB.has(d)) {
      const a = toNum(ptA.value);
      const b = mapB.get(d);
      return {
        date: d,
        a,
        b,
        ratio: b !== 0 ? a / b : null,
        spread: normalizeZero(a - b, 4)
      };
    }
  }
  return null;
}

export function getValueOnDate(series, isoDate) {
  if (!series || !isoDate) return null;
  const target = String(isoDate).slice(0, 10);
  const hist = Array.isArray(series.history) ? series.history : [];
  for (let i = hist.length - 1; i >= 0; i--) {
    const pt = hist[i];
    if (pt && pt.date && String(pt.date).slice(0, 10) === target && isNum(pt.value)) {
      return {
        date: String(pt.date),
        value: toNum(pt.value),
        prevDate: i > 0 && hist[i - 1] ? String(hist[i - 1].date) : null,
        prevValue: i > 0 && hist[i - 1] && isNum(hist[i - 1].value) ? toNum(hist[i - 1].value) : null
      };
    }
  }
  return null;
}

export function getCommonLatestDate(seriesList) {
  const valid = (Array.isArray(seriesList) ? seriesList : []).filter(
    (s) => s && Array.isArray(s.history) && s.history.length > 0
  );
  if (valid.length === 0) return null;
  const dateSets = valid.slice(1).map((s) => {
    const set = new Set();
    for (const pt of s.history) {
      if (pt && pt.date && isNum(pt.value)) set.add(String(pt.date).slice(0, 10));
    }
    return set;
  });
  const baseHist = valid[0].history;
  for (let i = baseHist.length - 1; i >= 0; i--) {
    const pt = baseHist[i];
    if (!pt || !pt.date || !isNum(pt.value)) continue;
    const d = String(pt.date).slice(0, 10);
    if (dateSets.every((st) => st.has(d))) return d;
  }
  return null;
}

export function formatQuarterLabel(isoDate) {
  if (!isoDate) return '';
  const m = String(isoDate).trim().match(/^(\d{4})-(\d{2})/);
  if (!m) return String(isoDate);
  const yr = m[1];
  const mo = Number(m[2]);
  if (!Number.isFinite(mo) || mo < 1 || mo > 12) return String(isoDate);
  const q = Math.floor((mo - 1) / 3) + 1;
  return `${yr} Q${q}`;
}

// =========================================================================
// Defensive Normalizers & Shared Formatters / UI Components
// =========================================================================

export function isSeriesAvailable(s) {
  return Boolean(
    s &&
    s.status !== 'unavailable' &&
    s.latest &&
    isNum(s.latest.value)
  );
}

export function getSeries(bucket, key) {
  const obj = state.data[bucket];
  if (!obj || !obj.series) return null;
  return obj.series[key] || null;
}

export function getUnavailableHint(s) {
  if (s && s.status_note) return s.status_note;
  if (s && s.error) return s.error;
  if (s && s.source && /FRED/i.test(String(s.source))) {
    return '待配置 FRED_API_KEY 后自动补齐';
  }
  return '当前数据源暂未返回有效读数';
}

export function renderSeriesValue(s, opts) {
  const o = opts || {};
  if (!isSeriesAvailable(s)) {
    return '<span class="tone-neutral">N/A</span>';
  }
  const unit = o.unit !== undefined ? o.unit : (s.unit || '');
  const dec = o.decimals !== undefined ? o.decimals : inferDecimals(s);
  return escapeHtml(formatValue(s.latest.value, unit, dec));
}

export function inferDecimals(s) {
  if (!s) return 2;
  if (isNum(s.decimals)) return toNum(s.decimals);
  const u = String(s.unit || '');
  if (u === 'M USD' || u === '$M') return undefined;
  if (u === 'K' || u === '千人' || u === '$B' || u === 'B') return 0;
  if (s.id === 'SRF_USAGE' || s.id === 'WLCFLPCL') return 3;
  if (u === 'B USD') return 1;
  if (s.id === 'SP500' || s.id === 'ICSA' || s.id === 'CCSA' || s.id === 'NFP_PAYROLLS' || s.id === 'PERMIT' || s.id === 'JTSJOL') return 0;
  if (u === 'index') return 2;
  if (u === '$T' || u === 'T' || u === 'T USD') return 2;
  if (u === 'USD/bbl' || u === 'JPY' || u === 'USD') return 2;
  if (s.id === 'DXY' || s.id === 'US10Y_JP10Y_SPREAD') return 2;
  if (s.id === 'JP10Y') return 3;
  if (u === 'ratio') {
    if (s.id === 'IWM_SPY_RATIO' || s.id === 'RSP_SPY_RATIO' || s.id === 'SMH_SPY_RATIO') return 4;
    return 3;
  }
  if (s.id === 'SOFR_IORB_SPREAD' || s.id === 'SOFR_99_MEDIAN_SPREAD' || s.id === 'CP_TBILL_SPREAD') return 1;
  if (s.id === 'DGS2_EFFR_SPREAD') return 0;
  if (s.id === 'RESERVES_BANK_ASSETS_RATIO' || s.id === 'RESERVES_GDP_RATIO') return 1;
  if (s.id === 'CPI_YOY' || s.id === 'CPI_CORE_YOY') return 2;
  if (s.id === 'PCE_YOY' || s.id === 'PCE_CORE_YOY' || s.id === 'PPI_YOY' || s.id === 'UNRATE') return 1;
  return 2;
}

export function formatSeriesDelta(s) {
  if (!isSeriesAvailable(s) || !isNum(s.latest.delta)) return '';
  const dUnit = s.latest.delta_unit || (s.unit === '%' ? 'pp' : s.unit || '');
  const dec = (dUnit === 'bps' || dUnit === 'bp')
    ? (s.id === 'SOFR_IORB_SPREAD' || s.id === 'SOFR_99_MEDIAN_SPREAD' ? 1 : 0)
    : (s.id === 'SRF_USAGE' || s.id === 'WLCFLPCL' ? 3 : (dUnit === 'M USD' || dUnit === 'B USD' ? undefined : inferDecimals(s)));
  let out = formatSignedDelta(s.latest.delta, dUnit, dec);
  if (isNum(s.latest.delta_span_months) && toNum(s.latest.delta_span_months) > 1 && s.latest.previous_date) {
    const prevMm = String(s.latest.previous_date).slice(5, 7);
    if (prevMm) out += ` (较${prevMm}月)`;
  }
  return out;
}

export function inferSeriesTone(s) {
  if (!isSeriesAvailable(s)) return 'neutral';
  const val = toNum(s.latest.value);
  const sem = String(s.direction_semantics || '').toLowerCase();
  // Check explicit thresholds first
  if (Array.isArray(s.thresholds)) {
    for (const th of s.thresholds) {
      if (!isNum(th.value)) continue;
      const tv = toNum(th.value);
      if (sem.includes('higher_is_hot') || sem.includes('higher_is_tight') || sem.includes('higher_is_risk') || sem.includes('higher_is_stress')) {
        if (val >= tv) return 'hot';
      } else if (sem.includes('lower_is_risk') || sem.includes('below_zero_inverted')) {
        if (val < tv) return 'hot';
      }
    }
  }
  // Fallback by delta semantics
  if (isNum(s.latest.delta)) {
    const d = toNum(s.latest.delta);
    if (sem.includes('higher_is_hot') || sem.includes('higher_is_tight') || sem.includes('higher_is_risk') || sem.includes('higher_is_stress')) {
      return d > 0 ? 'hot' : d < 0 ? 'cool' : 'neutral';
    }
    if (sem.includes('higher_is_ease') || sem.includes('higher_is_expansion') || sem.includes('higher_is_stronger') || sem.includes('higher_is_more_liquid')) {
      return d > 0 ? 'cool' : d < 0 ? 'hot' : 'neutral';
    }
  }
  return 'anchor';
}

export function buildObjectiveTag(s) {
  if (!isSeriesAvailable(s)) {
    return { text: getUnavailableHint(s), tone: 'neutral' };
  }
  const val = toNum(s.latest.value);
  if (Array.isArray(s.thresholds) && s.thresholds.length > 0 && isNum(s.thresholds[0].value)) {
    const th = s.thresholds[0];
    const tv = toNum(th.value);
    const dec = inferDecimals(s);
    const diff = normalizeZero(val - tv, dec);
    const unit = s.unit === '%' ? 'pp' : (s.unit || '');
    const cmp = diff > 0 ? '高于' : diff < 0 ? '低于' : '持平';
    const label = th.label || formatValue(tv, s.unit, dec);
    const text = `${cmp} ${label} (${formatSignedDelta(diff, unit, dec)})`;
    return { text, tone: inferSeriesTone(s) };
  }
  if (isNum(s.latest.percentile_20y)) {
    const p = Math.round(toNum(s.latest.percentile_20y));
    return { text: `20Y 跨周期 ${p}% 分位`, tone: p >= 80 ? 'hot' : p <= 20 ? 'cool' : 'anchor' };
  }
  if (isNum(s.latest.percentile_5y)) {
    const p = Math.round(toNum(s.latest.percentile_5y));
    return { text: `近 5 年 ${p}% 分位`, tone: p >= 80 ? 'hot' : p <= 20 ? 'cool' : 'anchor' };
  }
  if (isNum(s.latest.percentile_3y)) {
    const p = Math.round(toNum(s.latest.percentile_3y));
    const isFredCap = String(s.source || '').toUpperCase() === 'FRED' && (s.id === 'BAMLH0A0HYM2' || s.id === 'BAMLC0A0CM' || s.latest.regime_basis === '20y_structural');
    return {
      text: isFredCap ? `近 3 年分位 ${p}%（FRED 3Y 样本上限）` : `近 3 年 ${p}% 分位`,
      tone: isFredCap ? 'anchor' : (p >= 80 ? 'hot' : p <= 20 ? 'cool' : 'anchor')
    };
  }
  return { text: s.latest.date ? `截至 ${s.latest.date}` : '已更新', tone: 'anchor' };
}

export function renderProvenanceBadge(seriesOrMeta) {
  if (!seriesOrMeta || typeof seriesOrMeta !== 'object') return '';
  const fresh = String(seriesOrMeta.freshness || '').toLowerCase();
  // Normal fresh live series render NOTHING to keep broadsheet cards 100% clean
  if (!fresh || fresh === 'live') return '';

  const rawDate =
    (seriesOrMeta.latest && seriesOrMeta.latest.date) ||
    seriesOrMeta.as_of_date ||
    seriesOrMeta.latest_date ||
    seriesOrMeta.updated_date ||
    '';
  const mmdd = /^\d{4}-\d{2}-\d{2}/.test(String(rawDate)) ? String(rawDate).slice(5, 10) : '';
  const note = String(seriesOrMeta.freshness_note || '');

  let label = '';
  let cls = 'is-cached';
  if (fresh === 'fallback') {
    label = 'Fallback';
    cls = 'is-fallback';
  } else if (fresh === 'cached') {
    label = mmdd ? `Cached ${mmdd}` : 'Cached';
    cls = 'is-cached';
  } else if (fresh === 'stale') {
    label = mmdd ? `Stale ${mmdd}` : 'Stale';
    cls = 'is-stale';
  } else {
    return '';
  }

  const titleText = note || `${label}${rawDate ? ` (${rawDate})` : ''}`;
  return (
    '<span class="prov-badge ' + cls + '" data-freshness="' + escapeHtml(fresh) + '" title="' + escapeHtml(titleText) + '">' +
    escapeHtml(label) +
    '</span>'
  );
}

export function readingGuideHTML(text) {
  return (
    '<p class="reading-guide">' +
    '<span class="reading-guide-tag">读法</span>' +
    escapeHtml(text) +
    '</p>'
  );
}

export function renderSourceCard(rawName, statusRaw, noteRaw) {
  const displayName = SOURCE_DISPLAY_NAMES[rawName] || String(rawName || 'Source').replace(/_/g, ' ');
  const showCode = Boolean(SOURCE_DISPLAY_NAMES[rawName] && SOURCE_DISPLAY_NAMES[rawName] !== rawName);
  const stLower = String(statusRaw || '').toLowerCase();
  const noteStr = String(noteRaw || statusRaw || '');
  const isBad = stLower === 'unavailable' || stLower === 'error' || stLower === 'failed';
  const isPartial = !isBad && (
    stLower === 'partial' ||
    /partial note|http error 404|404|未配置|降级|fallback/i.test(noteStr)
  );
  const badgeCls = isBad ? 'is-bad' : isPartial ? 'is-warn' : 'is-ok';
  const badgeTxt = isBad ? '不可用' : isPartial ? '部分降级' : '正常';
  return (
    '<div class="cov-source-item">' +
    '<div class="cov-source-head">' +
    '<div class="cov-source-title-wrap">' +
    '<span class="cov-source-name">' + escapeHtml(displayName) + '</span>' +
    (showCode ? '<span class="cov-source-code">' + escapeHtml(rawName) + '</span>' : '') +
    '</div>' +
    '<span class="cov-source-badge ' + badgeCls + '">' + badgeTxt + '</span>' +
    '</div>' +
    '<p class="cov-source-status">' + escapeHtml(noteStr || (isBad ? '数据源暂不可用' : '官方直连正常')) + '</p>' +
    '</div>'
  );
}

export function compactEventReading(text) {
  if (!text) return '';
  const s = String(text).trim();
  const parts = s.split(' · ');
  return parts.length > 1 ? parts[0] : s;
}

export function kpiRibbonItem(label, valHtml, subText, tone) {
  return (
    '<div class="kpi-ribbon-item">' +
    '<span class="kpi-ribbon-label">' + escapeHtml(label) + '</span>' +
    '<span class="kpi-ribbon-val tabular">' + valHtml + '</span>' +
    (subText ? '<span class="kpi-ribbon-sub tabular tone-' + (tone || 'neutral') + '">' + escapeHtml(subText) + '</span>' : '') +
    '</div>'
  );
}

export function renderHeatCell(val, unit, hotTh, coolTh, decimals = 1) {
  if (!isNum(val)) return '<span class="heat-cell is-na">N/A</span>';
  const dec = Number.isInteger(decimals) && decimals >= 0 ? decimals : 1;
  const n = normalizeZero(val, dec);
  const cls = n >= hotTh ? 'is-hot' : n <= coolTh ? 'is-cool' : 'is-neutral';
  const sign = n > 0 ? '+' : '';
  return '<span class="heat-cell ' + cls + '">' + sign + n.toFixed(dec) + (unit || '') + '</span>';
}

export function renderUpcomingAuctionsTableHTML(upcoming) {
  if (!Array.isArray(upcoming) || upcoming.length === 0) {
    return '<div class="chart-empty"><div class="chart-empty-title">暂无即将到来的国债发债排期</div><div class="chart-empty-sub">财政部 TreasuryDirect 尚未公布下一周期拍卖计划。</div></div>';
  }
  const rows = upcoming.map((a) => {
    const term = a.security_term || a.original_term || '—';
    const type = a.security_type || '';
    const annD = a.announcement_date || '—';
    const aucD = a.auction_date || '—';
    const issD = a.issue_date || '—';
    const offerHtml = isNum(a.offering_b_usd)
      ? '<strong>' + escapeHtml(formatValue(a.offering_b_usd, '$B', 1)) + '</strong>'
      : '<span class="tba-muted">待公告 TBA</span>';
    return (
      '<tr>' +
      '<td class="tabular">' + escapeHtml(annD) + '</td>' +
      '<td class="tabular"><strong>' + escapeHtml(aucD) + '</strong></td>' +
      '<td class="tabular"><span class="drain-date-pill" title="结算日 = 资金从市场划入 TGA 的抽水日">' + escapeHtml(issD) + '</span></td>' +
      '<td><strong>' + escapeHtml(term) + '</strong>' + (type ? ' <span class="metric-label-sub">' + escapeHtml(type) + (a.reopening ? ' 续发' : '') + '</span>' : '') + '</td>' +
      '<td class="is-num tabular">' + offerHtml + '</td>' +
      '</tr>'
    );
  }).join('');

  return (
    '<div class="table-scroll">' +
    '<table class="ledger-table">' +
    '<thead><tr>' +
    '<th>公告日</th>' +
    '<th>拍卖日</th>' +
    '<th>结算抽水日</th>' +
    '<th>品种与期限</th>' +
    '<th class="is-num">计划规模</th>' +
    '</tr></thead>' +
    '<tbody>' + rows + '</tbody>' +
    '</table>' +
    '</div>'
  );
}

function parseEventTier(rawTier) {
  const s = String(rawTier || '').toLowerCase();
  if (Number(rawTier) === 1 || s === 'tier1') return 1;
  if (Number(rawTier) === 3 || s === 'tier3') return 3;
  return 2;
}

export function renderTierBadgeHTML(tier, opts) {
  const t = parseEventTier(tier);
  const compact = Boolean(opts && opts.compact);
  if (t === 1) {
    return '<span class="tier-tag is-tier1" data-tier="1">' + (compact ? 'Tier 1' : 'Tier 1 核弹级') + '</span>';
  }
  if (t === 3) {
    return '<span class="tier-tag is-tier3" data-tier="3">' + (compact ? 'Tier 3' : 'Tier 3 常规') + '</span>';
  }
  return '<span class="tier-tag is-tier2" data-tier="2">' + (compact ? 'Tier 2' : 'Tier 2 重要') + '</span>';
}

const INDICATOR_PRIORITY_RANK = {
  FOMC: 1,
  CPI: 2,
  NFP: 3,
  PCE: 4,
  GDP: 5,
  PPI: 6,
  ECI: 7,
  ICSA: 8
};

export function compareCalendarEvents(a, b, direction = 'asc') {
  const ma = getEventTimestampMs(a);
  const mb = getEventTimestampMs(b);
  const aFin = Number.isFinite(ma);
  const bFin = Number.isFinite(mb);
  if (aFin && bFin && ma !== mb) {
    return direction === 'desc' ? (mb - ma) : (ma - mb);
  }
  if (aFin !== bFin) return aFin ? -1 : 1;
  // Tie-breaker 1: higher importance tier first (tier1 < tier2 < tier3)
  const ta = parseEventTier(a && a.tier);
  const tb = parseEventTier(b && b.tier);
  if (ta !== tb) return ta - tb;
  // Tie-breaker 2: macro indicator weight (e.g. GDP before weekly ICSA on same timestamp)
  const ra = INDICATOR_PRIORITY_RANK[String((a && a.indicator) || '').toUpperCase()] || 50;
  const rb = INDICATOR_PRIORITY_RANK[String((b && b.indicator) || '').toUpperCase()] || 50;
  if (ra !== rb) return ra - rb;
  // Tie-breaker 3: stable event ID order
  return String((a && a.id) || '').localeCompare(String((b && b.id) || ''));
}

export function getGlobalSevenDayEvents(eventsInput, nowMs) {
  const all = Array.isArray(eventsInput) ? eventsInput : normalizeScheduleEvents();
  const now = Number.isFinite(nowMs) ? nowMs : Date.now();
  const horizon = now + 7 * 24 * 60 * 60 * 1000;

  const nonReleased = all
    .filter((ev) => ev && ev.status !== 'released' && Number.isFinite(getEventTimestampMs(ev)))
    .sort((a, b) => compareCalendarEvents(a, b, 'asc'));

  // Include all upcoming events within [now, now + 7d] PLUS any past-window event still pending official sync
  const inWindow = nonReleased.filter((ev) => getEventTimestampMs(ev) <= horizon);
  if (inWindow.length > 0) {
    return { events: inWindow, isFallback: false };
  }
  const nearest = nonReleased.find((ev) => getEventTimestampMs(ev) > now) || nonReleased[0] || null;
  return { events: nearest ? [nearest] : [], isFallback: true };
}

// --- Schedule Normalization (Supports both Schema v2 `events` and Legacy `rows`) ---
export function normalizeScheduleEvents() {
  const raw = state.data.schedule;
  if (!raw) return [];
  if (Array.isArray(raw.events)) {
    return raw.events
      .filter((ev) => String(ev.status || '').toLowerCase() !== 'no_release' && (ev.release_utc || ev.release_et || ev.release_bjt))
      .map((ev) => {
        const rawSt = String(ev.status || '').toLowerCase();
        const normStatus = (rawSt === 'scheduled' || rawSt === 'upcoming')
          ? 'upcoming'
          : (rawSt === 'released' ? 'released' : inferEventStatus(ev));
        return {
          id: ev.id || '',
          title: ev.title || ev.indicator || '宏观事件',
          indicator: ev.indicator || '',
          tier: parseEventTier(ev.tier),
          release_utc: ev.release_utc || null,
          release_et: ev.release_et || '',
          release_bjt: ev.release_bjt || '',
          period: ev.period || '',
          source: ev.source || '',
          previous: ev.previous !== undefined ? ev.previous : null,
          previous_source: ev.previous_source || null,
          consensus: ev.consensus !== undefined ? ev.consensus : null,
          consensus_source: ev.consensus_source || null,
          consensus_updated_at: ev.consensus_updated_at || null,
          nowcast: ev.nowcast !== undefined ? ev.nowcast : null,
          nowcast_source: ev.nowcast_source || null,
          nowcast_updated_at: ev.nowcast_updated_at || null,
          actual: ev.actual !== undefined ? ev.actual : null,
          surprise: ev.surprise !== undefined ? ev.surprise : null,
          surprise_tone: ev.surprise_tone || null,
          status: normStatus
        };
      });
  }
  // Legacy v1 schedule.json graceful fallback
  if (Array.isArray(raw.rows)) {
    const tier1Set = new Set(['FOMC', 'CPI', 'NFP', '非农', 'PCE']);
    return raw.rows.map((r) => {
      const ind = String(r.indicator || '');
      const isT1 = tier1Set.has(ind.toUpperCase()) || tier1Set.has(ind);
      const bjIso = r.scheduledBj && /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(r.scheduledBj)
        ? r.scheduledBj.replace(' ', 'T') + ':00+08:00'
        : null;
      const utc = bjIso && Number.isFinite(Date.parse(bjIso)) ? new Date(Date.parse(bjIso)).toISOString() : null;
      const code = String(r.statusCode || '');
      const status = code === '3' || code === '4' ? 'released' : 'upcoming';
      return {
        id: r.id || '',
        title: `${ind} (${r.month || ''})`,
        indicator: ind,
        tier: isT1 ? 1 : 2,
        release_utc: utc,
        release_et: r.scheduledEt || '',
        release_bjt: r.scheduledBj ? r.scheduledBj + ' BJT' : '',
        period: r.month || '',
        source: r.agency || '',
        previous: null,
        consensus: null,
        actual: status === 'released' ? (r.dataSummary || null) : null,
        status
      };
    });
  }
  return [];
}

export function inferEventStatus(ev) {
  if (ev.actual !== null && ev.actual !== undefined && ev.actual !== '') return 'released';
  if (ev.release_utc) {
    const ms = Date.parse(ev.release_utc);
    if (Number.isFinite(ms) && ms < Date.now() - 3600000) return 'released';
  }
  return 'upcoming';
}

export function getEventTimestampMs(ev) {
  if (ev.release_utc) {
    const ms = Date.parse(ev.release_utc);
    if (Number.isFinite(ms)) return ms;
  }
  if (ev.release_bjt) {
    const m = String(ev.release_bjt).match(/(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})/);
    if (m) {
      const ms = Date.parse(`${m[1]}T${m[2]}:00+08:00`);
      if (Number.isFinite(ms)) return ms;
    }
  }
  return NaN;
}

export function formatCountdown(targetMs, nowMs) {
  if (!Number.isFinite(targetMs)) return '待排期';
  const diff = targetMs - (Number.isFinite(nowMs) ? nowMs : Date.now());
  if (diff <= 0) return '发布窗待同步';
  const totalMin = Math.floor(diff / 60000);
  const days = Math.floor(totalMin / 1440);
  const hours = Math.floor((totalMin % 1440) / 60);
  const mins = totalMin % 60;
  if (days > 0) return `${days}天 ${String(hours).padStart(2, '0')}时 ${String(mins).padStart(2, '0')}分`;
  if (hours > 0) return `${hours}时 ${String(mins).padStart(2, '0')}分`;
  return `${mins}分`;
}

export function routeForIndicator(ind) {
  const u = String(ind || '').toUpperCase();
  if (u.includes('FOMC') || u.includes('FED') || u.includes('TGA') || u.includes('TREASURY') || u.includes('RATE')) return 'markets';
  if (u.includes('CPI') || u.includes('PPI') || u.includes('PCE')) return 'inflation';
  if (u.includes('NFP') || u.includes('非农') || u.includes('ECI') || u.includes('JOLTS') || u.includes('ICSA') || u.includes('UNRATE')) return 'labor';
  if (u.includes('GDP') || u.includes('INDPRO') || u.includes('PERMIT')) return 'growth';
  return 'pulse';
}

export function getUpcomingTier1Events() {
  const ov = state.data.overview;
  if (ov && Array.isArray(ov.next_tier1_events) && ov.next_tier1_events.length > 0) {
    return ov.next_tier1_events.map((ev) => ({
      ...ev,
      tier: 1,
      status: ev.status || 'upcoming'
    }));
  }
  const all = normalizeScheduleEvents();
  const now = Date.now();
  return all
    .filter((e) => e.tier === 1 && (e.status === 'upcoming' || getEventTimestampMs(e) > now))
    .sort((a, b) => (getEventTimestampMs(a) || Infinity) - (getEventTimestampMs(b) || Infinity));
}
