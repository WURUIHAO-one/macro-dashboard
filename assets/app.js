/* ==========================================================================
   US Macro Desk — Frontend Router, Data Store, Fault Tolerance & 6 Views
   Pure Vanilla JS · Zero External CDN · Strict Factual Discipline
   ========================================================================== */

(function () {
  'use strict';

  const C = window.MacroCharts;
  const { isNum, toNum, normalizeZero, escapeHtml, formatValue, formatSignedDelta } = C;

  const ROUTES = ['pulse', 'markets', 'desk', 'inflation', 'labor', 'growth', 'calendar', 'speakers'];
  const DEFAULT_ROUTE = 'pulse';

  const state = {
    route: DEFAULT_ROUTE,
    timeWindow: '3Y',
    tz: 'BJT',
    // Interactive view states
    netLiqMode: 'total', // 'total' | 'components' | 'overlay'
    netLiqHidden: new Set(),
    fundingMode: 'spread', // 'spread' | 'rates'
    auctionTab: 'both', // 'both' | 'upcoming' | 'recent'
    ratesMode: 'levels', // 'levels' | 'spreads'
    showSp500Overlay: true,
    directiveFilter: 'all', // 'all' | 'policy' | 'regulation' | 'liquidity'
    speakerId: 'all',
    speakerStance: 'all', // 'all' | 'hawkish' | 'neutral' | 'dovish'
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
  const ICONS = {
    arrowRight: '<svg class="chain-arrow" viewBox="0 0 14 14" width="14" height="14" aria-hidden="true"><path d="M3 7h8M7.5 3.5L11 7l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    extLink: '<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M4.5 2.5H2.5v7h7v-2M6.5 2.5h3v3M9.5 2.5L5.5 6.5" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    caret: '<svg class="tree-caret" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    chevronDown: '<svg class="depth-chevron" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'
  };

  // =========================================================================
  // Data Fetching & Defensive Normalizers
  // =========================================================================

  async function fetchJsonSafe(key, path) {
    try {
      const res = await fetch(path, { cache: 'no-cache' });
      if (!res.ok) {
        state.loadStatus[key] = { ok: false, code: res.status };
        return null;
      }
      const json = await res.json();
      state.loadStatus[key] = { ok: true, code: 200 };
      return json;
    } catch (err) {
      state.loadStatus[key] = { ok: false, error: err && err.message ? err.message : 'fetch error' };
      return null;
    }
  }

  async function loadAllData() {
    const entries = [
      ['manifest', './data/manifest.json'],
      ['overview', './data/overview.json'],
      ['markets', './data/markets-liquidity.json'],
      ['desk', './data/desk-vol-positioning.json'],
      ['inflation', './data/inflation.json'],
      ['labor', './data/labor.json'],
      ['growth', './data/growth.json'],
      ['schedule', './data/schedule.json'],
      ['speakers', './data/fed-speakers.json']
    ];
    const results = await Promise.all(entries.map(([k, p]) => fetchJsonSafe(k, p)));
    entries.forEach(([k], idx) => {
      state.data[k] = results[idx];
    });
  }

  function isSeriesAvailable(s) {
    return Boolean(
      s &&
      s.status !== 'unavailable' &&
      s.latest &&
      isNum(s.latest.value)
    );
  }

  function getSeries(bucket, key) {
    const obj = state.data[bucket];
    if (!obj || !obj.series) return null;
    return obj.series[key] || null;
  }

  function getUnavailableHint(s) {
    if (s && s.status_note) return s.status_note;
    if (s && s.error) return s.error;
    if (s && s.source && /FRED/i.test(String(s.source))) {
      return '待配置 FRED_API_KEY 后自动补齐';
    }
    return '当前数据源暂未返回有效读数';
  }

  function renderSeriesValue(s, opts) {
    const o = opts || {};
    if (!isSeriesAvailable(s)) {
      return '<span class="tone-neutral">N/A</span>';
    }
    const unit = o.unit !== undefined ? o.unit : (s.unit || '');
    const dec = o.decimals !== undefined ? o.decimals : inferDecimals(s);
    return escapeHtml(formatValue(s.latest.value, unit, dec));
  }

  function inferDecimals(s) {
    if (!s) return 2;
    if (isNum(s.decimals)) return toNum(s.decimals);
    const u = String(s.unit || '');
    if (u === 'M USD' || u === '$M') return undefined;
    if (u === 'K' || u === '千人' || u === '$B' || u === 'B') return 0;
    if (u === 'B USD') return 1;
    if (u === 'index' || s.id === 'SP500' || s.id === 'ICSA' || s.id === 'CCSA' || s.id === 'NFP_PAYROLLS') return 0;
    if (u === '$T' || u === 'T' || u === 'T USD') return 2;
    if (u === 'USD/bbl' || u === 'JPY') return 2;
    if (u === 'ratio') {
      if (s.id === 'IWM_SPY_RATIO' || s.id === 'RSP_SPY_RATIO') return 4;
      return 3;
    }
    if (s.id === 'SOFR_IORB_SPREAD') return 1;
    if (s.id === 'DGS2_EFFR_SPREAD') return 0;
    if (s.id === 'CPI_YOY' || s.id === 'CPI_CORE_YOY' || s.id === 'PCE_YOY' || s.id === 'PCE_CORE_YOY' || s.id === 'PPI_YOY' || s.id === 'UNRATE') return 1;
    return 2;
  }

  function formatSeriesDelta(s) {
    if (!isSeriesAvailable(s) || !isNum(s.latest.delta)) return '';
    const dUnit = s.latest.delta_unit || (s.unit === '%' ? 'pp' : s.unit || '');
    const dec = (dUnit === 'bps' || dUnit === 'bp')
      ? (s.id === 'SOFR_IORB_SPREAD' ? 1 : 0)
      : (dUnit === 'M USD' || dUnit === 'B USD' ? undefined : inferDecimals(s));
    return formatSignedDelta(s.latest.delta, dUnit, dec);
  }

  function inferSeriesTone(s) {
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

  function buildObjectiveTag(s) {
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
    if (isNum(s.latest.percentile_5y)) {
      const p = Math.round(toNum(s.latest.percentile_5y));
      return { text: `近 5 年 ${p}% 分位`, tone: p >= 80 ? 'hot' : p <= 20 ? 'cool' : 'anchor' };
    }
    return { text: s.latest.date ? `截至 ${s.latest.date}` : '已更新', tone: 'anchor' };
  }

  function readingGuideHTML(text) {
    return (
      '<p class="reading-guide">' +
      '<span class="reading-guide-tag">读法</span>' +
      escapeHtml(text) +
      '</p>'
    );
  }

  // --- Schedule Normalization (Supports both Schema v2 `events` and Legacy `rows`) ---
  function normalizeScheduleEvents() {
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
            tier: (Number(ev.tier) === 1 || String(ev.tier).toLowerCase() === 'tier1') ? 1 : 2,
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

  function inferEventStatus(ev) {
    if (ev.actual !== null && ev.actual !== undefined && ev.actual !== '') return 'released';
    if (ev.release_utc) {
      const ms = Date.parse(ev.release_utc);
      if (Number.isFinite(ms) && ms < Date.now() - 3600000) return 'released';
    }
    return 'upcoming';
  }

  function getEventTimestampMs(ev) {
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

  function formatCountdown(targetMs) {
    if (!Number.isFinite(targetMs)) return '待排期';
    const diff = targetMs - Date.now();
    if (diff <= 0) return '已到发布窗口';
    const totalMin = Math.floor(diff / 60000);
    const days = Math.floor(totalMin / 1440);
    const hours = Math.floor((totalMin % 1440) / 60);
    const mins = totalMin % 60;
    if (days > 0) return `${days}天 ${String(hours).padStart(2, '0')}时 ${String(mins).padStart(2, '0')}分`;
    if (hours > 0) return `${hours}时 ${String(mins).padStart(2, '0')}分`;
    return `${mins}分`;
  }

  function routeForIndicator(ind) {
    const u = String(ind || '').toUpperCase();
    if (u.includes('FOMC') || u.includes('FED') || u.includes('TGA') || u.includes('TREASURY') || u.includes('RATE')) return 'markets';
    if (u.includes('CPI') || u.includes('PPI') || u.includes('PCE')) return 'inflation';
    if (u.includes('NFP') || u.includes('非农') || u.includes('ECI') || u.includes('JOLTS') || u.includes('ICSA') || u.includes('UNRATE')) return 'labor';
    if (u.includes('GDP') || u.includes('INDPRO') || u.includes('PERMIT')) return 'growth';
    return 'pulse';
  }

  function getUpcomingTier1Events() {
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

  // =========================================================================
  // Persistent Shell Rendering (Masthead, Coverage Drawer, Event Risk Strip)
  // =========================================================================

  function renderShellMeta() {
    const manifest = state.data.manifest;
    const asOfEl = document.getElementById('as-of-date');
    const covText = document.getElementById('coverage-summary-text');
    const covDot = document.getElementById('coverage-dot');
    const covBody = document.getElementById('coverage-drawer-content');
    const footerMeta = document.getElementById('footer-meta');
    const noticeBox = document.getElementById('schema-notice');
    const noticeContent = document.getElementById('schema-notice-content');

    const asOf = (manifest && (manifest.as_of_date || manifest.generated_at)) ||
      (state.data.schedule && state.data.schedule.updatedAt) || '待同步';
    if (asOfEl) asOfEl.textContent = String(asOf).slice(0, 10);

    const v2Keys = ['manifest', 'overview', 'markets', 'desk', 'inflation', 'labor', 'growth'];
    const loadedV2 = v2Keys.filter((k) => state.loadStatus[k] && state.loadStatus[k].ok);

    if (manifest && manifest.coverage_summary) {
      const cs = manifest.coverage_summary;
      const okCnt = isNum(cs.ok) ? toNum(cs.ok) : 0;
      const partialCnt = isNum(cs.partial) ? toNum(cs.partial) : 0;
      const avail = isNum(cs.available) ? toNum(cs.available) : (isNum(cs.ok) ? okCnt + partialCnt : null);
      const total = isNum(cs.total_series) ? toNum(cs.total_series) : (isNum(cs.total) ? toNum(cs.total) : null);
      const unavail = isNum(cs.unavailable) ? toNum(cs.unavailable) : (avail !== null && total !== null ? total - avail : 0);
      if (covText) {
        covText.textContent = avail !== null && total !== null
          ? `序列覆盖 ${avail}/${total}` + (partialCnt > 0 ? ` (${partialCnt} 部分` + (unavail > 0 ? ` · ${unavail} 缺省)` : ')') : (unavail > 0 ? ` (${unavail} 缺省)` : ''))
          : `Schema v${manifest.schema_version || '2'} 已就绪`;
      }
      if (covDot) {
        covDot.className = 'status-dot ' + (unavail === 0 ? 'is-ok' : avail > 0 ? 'is-warn' : 'is-bad');
      }
      if (footerMeta) {
        footerMeta.textContent = `Schema v${manifest.schema_version || '2'} · 生成于 ${String(manifest.generated_at || asOf).slice(0, 16).replace('T', ' ')}`;
      }
    } else {
      if (covText) covText.textContent = loadedV2.length > 0 ? `部分就绪 (${loadedV2.length}/6)` : '待合入 v2 数据包';
      if (covDot) covDot.className = 'status-dot is-warn';
    }

    // Populate coverage drawer (stacked 2-row cards, zero horizontal overflow)
    const SOURCE_DISPLAY_NAMES = {
      FRED: 'FRED 官方经济数据库',
      BLS: 'BLS 美国劳工统计局',
      Treasury_YieldCurve: '财政部美债收益率曲线',
      Treasury_FiscalData_TGA: '财政部 TGA 日频余额',
      Treasury_Auctions: '财政部国债拍卖结果',
      Treasury_UpcomingAuctions: '财政部即将发债排期',
      NYFed_RRP: '纽约联储隔夜逆回购 (ON RRP)',
      NYFed_SOFR: '纽约联储 SOFR 隔夜回购',
      NYFed_EFFR: '纽约联储 EFFR 有效基金利率',
      Fed_PRATES_IORB: '美联储 IORB 准备金利率',
      NYFed_ACM_TermPremia: '纽约联储 ACM 期限溢价',
      EIA_WTI_Crude: 'EIA WTI 原油现货',
      CBOE_VIX: 'CBOE VIX 波动率指数',
      CBOE_VolSurface: 'CBOE 波动率期限曲面',
      Yahoo_CrossAsset_MOVE: 'Yahoo 跨资产与 MOVE',
      CFTC_COT_TFF: 'CFTC COT 机构期货持仓',
      ChicagoFed_NFCI: '芝加哥联储 NFCI 金融条件',
      ClevelandFed_MedianCPI: '克利夫兰联储中位数 CPI',
      ClevelandFed_Nowcast: '克利夫兰联储通胀 Nowcast',
      ForexFactory_Calendar: 'ForexFactory 一致预期日历',
      DallasFed_TrimmedPCE: '达拉斯联储截尾均值 PCE',
      BEA_NIPA: 'BEA 国民账户 (GDP / PCE)',
      Fed_H41: '美联储 H.4.1 资产负债表',
      Fed_RSS: '美联储官方政策与监管公告',
      Fed_Speeches: '美联储官员官方讲话库'
    };

    function renderSourceCard(rawName, statusRaw, noteRaw) {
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

    if (covBody) {
      const sources = manifest && manifest.sources ? manifest.sources : null;
      if (sources && Array.isArray(sources) && sources.length > 0) {
        covBody.innerHTML = sources.map((src) => {
          const st = src.status || (src.ok === false ? 'unavailable' : 'ok');
          return renderSourceCard(src.name || src.id || 'Source', st, src.note || src.status || '');
        }).join('');
      } else if (sources && typeof sources === 'object') {
        covBody.innerHTML = Object.entries(sources).map(([name, info]) => {
          const st = typeof info === 'string' ? info : (info && info.status) || 'ok';
          const note = typeof info === 'string' ? info : (info && (info.note || info.status)) || 'ok';
          return renderSourceCard(name, st, note);
        }).join('');
      } else {
        covBody.innerHTML = ['manifest', 'overview', 'markets', 'inflation', 'labor', 'growth', 'schedule'].map((k) => {
          const st = state.loadStatus[k];
          const fname = 'data/' + (k === 'markets' ? 'markets-liquidity' : k) + '.json';
          return renderSourceCard(fname, st && st.ok ? 'ok' : 'partial', st && st.ok ? '已加载' : '待生成 / 未合入');
        }).join('');
      }
    }

    // Graceful degradation banner if v2 JSONs aren't merged yet
    if (noticeBox && noticeContent) {
      if (loadedV2.length < v2Keys.length) {
        const missing = v2Keys.filter((k) => !state.loadStatus[k] || !state.loadStatus[k].ok)
          .map((k) => (k === 'markets' ? 'markets-liquidity.json' : k === 'desk' ? 'desk-vol-positioning.json' : k + '.json'));
        noticeBox.hidden = false;
        noticeContent.innerHTML =
          '<div class="notice-row">' +
          '<div><span class="notice-badge">等待 Schema v2 数据管线</span>' +
          '当前工作区尚未合入完整 v2 数据包（缺失：<code>' + escapeHtml(missing.join(', ')) + '</code>）。页面已优雅降级展示框架与可用排期，合入真实数据包后将自动渲染全部时序图表与分位尺标。</div>' +
          '</div>';
      } else if (manifest && manifest.coverage_summary && toNum(manifest.coverage_summary.unavailable) > 0) {
        noticeBox.hidden = false;
        noticeContent.innerHTML =
          '<div class="notice-row">' +
          '<div><span class="notice-badge">部分序列暂缺</span>' +
          '共有 <strong>' + escapeHtml(manifest.coverage_summary.unavailable) + '</strong> 条序列当前不可用（常见原因：未配置 <code>FRED_API_KEY</code> 或官方接口限流），相关卡片已优雅标记为 <code>N/A</code>，其余官方直连序列正常运行。</div>' +
          '</div>';
      } else {
        noticeBox.hidden = true;
      }
    }
  }

  function compactEventReading(text) {
    if (!text) return '';
    const s = String(text).trim();
    const parts = s.split(' · ');
    return parts.length > 1 ? parts[0] : s;
  }

  function renderEventRiskStrip() {
    const host = document.getElementById('risk-strip-content');
    if (!host) return;
    const upcoming = getUpcomingTier1Events();
    if (upcoming.length === 0) {
      host.innerHTML =
        '<div class="risk-primary"><span class="tier-tag">Tier 1 事件带</span><span class="risk-times">当前窗口暂无待发布 Tier 1 核弹级事件</span></div>' +
        '<a href="#calendar" class="risk-cal-link">查看完整日历 ' + ICONS.arrowRight + '</a>';
      return;
    }

    const next = upcoming[0];
    const ms = getEventTimestampMs(next);
    const cd = formatCountdown(ms);
    const primaryTime = state.tz === 'ET'
      ? (next.release_et || next.release_bjt || '时间待定')
      : (next.release_bjt || next.release_et || '时间待定');
    const secondaryTime = state.tz === 'ET' ? next.release_bjt : next.release_et;

    const anchorChips = [];
    if (next.previous !== null && next.previous !== undefined && next.previous !== '') {
      anchorChips.push(
        '<span class="risk-anchor-chip is-prev tabular" title="官方前值：' + escapeHtml(next.previous) + '">' +
        '<span class="risk-anchor-k">前值</span> ' + escapeHtml(compactEventReading(next.previous)) +
        '</span>'
      );
    }
    if (next.consensus !== null && next.consensus !== undefined && next.consensus !== '') {
      anchorChips.push(
        '<span class="risk-anchor-chip is-cons tabular" title="一致预期：' + escapeHtml(next.consensus) + '">' +
        '<span class="risk-anchor-k">一致预期</span> ' + escapeHtml(compactEventReading(next.consensus)) +
        '</span>'
      );
    }
    if (next.nowcast !== null && next.nowcast !== undefined && next.nowcast !== '') {
      anchorChips.push(
        '<span class="risk-anchor-chip is-nowcast tabular" title="克利夫兰联储 Nowcast：' + escapeHtml(next.nowcast) + '">' +
        '<span class="risk-anchor-k">联储 Nowcast</span> ' + escapeHtml(compactEventReading(next.nowcast)) +
        '</span>'
      );
    }

    const queueHtml = upcoming.slice(1, 3).map((ev) => {
      const t = state.tz === 'ET' ? (ev.release_et || ev.release_bjt) : (ev.release_bjt || ev.release_et);
      const shortDate = String(t || '').slice(5, 16);
      return (
        '<a href="#calendar" class="risk-queue-item">' +
        '<span class="risk-queue-ind">' + escapeHtml(ev.indicator || ev.title) + '</span>' +
        '<span class="tabular">' + escapeHtml(shortDate) + '</span>' +
        '</a>'
      );
    }).join('');

    host.innerHTML =
      '<a href="#calendar" class="risk-primary">' +
      '<span class="tier-tag">Tier 1 核弹级</span>' +
      '<span class="risk-event-name">' + escapeHtml(next.title || next.indicator) + '</span>' +
      '<span class="risk-countdown tabular" id="risk-strip-cd">' + escapeHtml(cd) + '</span>' +
      '<span class="risk-times tabular">' + escapeHtml(primaryTime) +
      (secondaryTime ? ' · ' + escapeHtml(secondaryTime) : '') + '</span>' +
      (anchorChips.length > 0 ? '<span class="risk-anchors">' + anchorChips.join('') + '</span>' : '') +
      '</a>' +
      '<div class="risk-queue">' +
      queueHtml +
      '<a href="#calendar" class="risk-cal-link">完整排期 ' + ICONS.arrowRight + '</a>' +
      '</div>';
  }

  // =========================================================================
  // VIEW 1: Macro Pulse (#pulse)
  // =========================================================================

  function renderPulseView(root) {
    const ov = state.data.overview || {};
    const mkt = state.data.markets || {};
    const tgaDaily = mkt.treasury_plumbing && mkt.treasury_plumbing.tga_daily ? mkt.treasury_plumbing.tga_daily : null;

    // Build 4 Trader Thermometers (prefer overview.thermometers, gracefully enrich/fallback)
    const thermometers = buildThermometers(ov, mkt, tgaDaily);
    const regime = normalizeRegime(ov.regime);
    const chain = normalizeTransmissionChain(ov.transmission_chain);
    const catalysts = getUpcomingTier1Events().slice(0, 4);

    root.innerHTML =
      '<div class="view-header">' +
      '<div>' +
      '<h2 class="view-title">宏观主线总览</h2>' +
      '<p class="view-lead">15 秒速览增长 × 通胀象限、美联储政策锚、美元净流动性（含财政 TGA 抽放水）与风险定价水位。</p>' +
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

      // Section: Growth x Inflation 4-Quadrant Trajectory
      '<section class="editorial-section">' +
      '<div class="section-bar">' +
      '<h3 class="section-title">增长 × 通胀四象限迁移轨迹</h3>' +
      '<span class="section-meta">客观规则坐标 · 近 6 期路径</span>' +
      '</div>' +
      '<div class="split-asymmetric">' +
      '<div class="data-sheet">' +
      readingGuideHTML('横轴反映增长动量（扩张 vs 放缓），纵轴反映通胀压力（偏热 vs 回落）；箭头指向最新一期所处象限，用于识别宏观主线拐点而非主观预测。') +
      '<div class="chart-host is-quadrant" id="chart-pulse-quadrant"></div>' +
      '</div>' +
      renderRegimeBriefHTML(regime) +
      '</div>' +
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
  }

  function buildThermometers(ov, mkt, tgaDaily) {
    if (Array.isArray(ov.thermometers) && ov.thermometers.length >= 4) {
      return ov.thermometers.slice(0, 4).map((t, idx) => {
        const pm = t.primary_metric || null;
        const rawSubs = Array.isArray(t.secondary_metrics)
          ? t.secondary_metrics
          : (Array.isArray(t.sub_metrics || t.secondary || t.items) ? (t.sub_metrics || t.secondary || t.items) : []);
        const subs = rawSubs.map((m) => {
          let valDisp = m.value_display || (isNum(m.value) ? formatValue(m.value, m.unit, m.unit === 'ratio' ? 3 : undefined) : 'N/A');
          if (/VIX\s*\/\s*VIX3M/i.test(String(m.label || '')) && isNum(m.value)) {
            const regimeTag = toNum(m.value) >= 1.0 ? ' 倒挂' : ' 升水';
            valDisp += regimeTag;
          }
          return {
            label: m.label || m.name || '',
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
          { label: '萨姆规则指标', value: isSeriesAvailable(sahm) ? formatValue(sahm.latest.value, '%', 2) : 'N/A' }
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
    if (x >= 0 && y >= 0) return '再通胀 Reflation';
    if (x < 0 && y >= 0) return '滞胀 Stagflation';
    if (x >= 0 && y < 0) return '金发姑娘 Goldilocks';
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
      label: reg.quadrant_label || reg.current_quadrant || reg.label || reg.name || (last && last.quadrant) || '待定',
      growthScore: isNum(reg.growth_score) ? toNum(reg.growth_score) : (isNum(reg.x) ? toNum(reg.x) : (last ? last.x : null)),
      inflationScore: isNum(reg.inflation_score) ? toNum(reg.inflation_score) : (isNum(reg.y) ? toNum(reg.y) : (last ? last.y : null)),
      basisNote: reg.basis_note || reg.methodology || reg.summary || '基于官方实体增长动量与核心通胀相对 2% 目标偏离度合成。',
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

    return (
      '<div class="regime-brief">' +
      '<div class="regime-headline">' +
      '<h4 class="regime-name">' + escapeHtml(regime.label) + '</h4>' +
      '<span class="status-stamp is-anchor">客观象限归类</span>' +
      '</div>' +
      '<div class="regime-coords">' +
      '<div class="regime-axis-item">' +
      '<span class="kpi-ribbon-label">增长动量轴 (X)</span>' +
      '<span class="metric-value-md tabular">' + (isNum(regime.growthScore) ? formatSignedDelta(regime.growthScore, '', scoreDec) : 'N/A') + '</span>' +
      '</div>' +
      '<div class="regime-axis-item">' +
      '<span class="kpi-ribbon-label">通胀压力轴 (Y)</span>' +
      '<span class="metric-value-md tabular">' + (isNum(regime.inflationScore) ? formatSignedDelta(regime.inflationScore, '', scoreDec) : 'N/A') + '</span>' +
      '</div>' +
      '</div>' +
      '<p class="regime-basis"><strong>口径说明：</strong>' + escapeHtml(regime.basisNote) + '</p>' +
      (trailRows
        ? '<div><div class="kpi-ribbon-label" style="margin-bottom:6px">近 6 期迁移记录</div><div class="regime-trail-list">' + trailRows + '</div></div>'
        : '') +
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

  // =========================================================================
  // VIEW 2: Fed, Treasury, Rates & Liquidity (#markets) — Core Trader View
  // =========================================================================

  function renderMarketsView(root) {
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
    const effr = getSeries('markets', 'EFFR');
    const sofrIorb = getSeries('markets', 'SOFR_IORB_SPREAD');
    const wresbal = getSeries('markets', 'WRESBAL');
    const totbkcr = getSeries('markets', 'TOTBKCR');

    const dgs2 = getSeries('markets', 'DGS2');
    const dgs10 = getSeries('markets', 'DGS10');
    const t10y2y = getSeries('markets', 'T10Y2Y');
    const t10y3m = getSeries('markets', 'T10Y3M');
    const dfii10 = getSeries('markets', 'DFII10');
    const sp500 = getSeries('markets', 'SP500');
    const dgs2Effr = getSeries('markets', 'DGS2_EFFR_SPREAD');
    const acmTp10 = getSeries('markets', 'ACM_TP10');

    const condKeys = [
      { key: 'VIXCLS', title: 'VIX 波动率指数', color: C.COLORS.vermilion },
      { key: 'BAMLH0A0HYM2', title: '高收益信用利差 HY OAS', color: C.COLORS.ochre },
      { key: 'NFCI', title: '芝加哥联储金融条件 NFCI', color: C.COLORS.navy },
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

    // TGA facts
    const tgaValStr = tgaDaily && isNum(tgaDaily.balance_b_usd) ? formatValue(tgaDaily.balance_b_usd, '$B', 1) : 'N/A';
    const tgaD1w = tgaDaily && isNum(tgaDaily.delta_1w_b_usd) ? toNum(tgaDaily.delta_1w_b_usd) : null;
    const tgaD4w = tgaDaily && isNum(tgaDaily.delta_4w_b_usd) ? toNum(tgaDaily.delta_4w_b_usd) : null;
    const tgaDirectionBadge = tgaD4w !== null
      ? (tgaD4w > 0
          ? `<span class="status-stamp is-hot">近 4 周财政抽水 ${escapeHtml(formatSignedDelta(tgaD4w, '$B', 1))}</span>`
          : tgaD4w < 0
            ? `<span class="status-stamp is-cool">近 4 周财政放水 ${escapeHtml(formatSignedDelta(tgaD4w, '$B', 1))}</span>`
            : '<span class="status-stamp">近 4 周基本持平</span>')
      : '<span class="status-stamp">待同步 TGA 日频数据</span>';

    // Latest issuance bills share
    const latestIss = issuanceMix.length > 0 ? issuanceMix[issuanceMix.length - 1] : null;
    const billsShareStr = latestIss && isNum(latestIss.bills_share_pct)
      ? formatValue(latestIss.bills_share_pct, '%', 1)
      : 'N/A';

    // SOFR-IORB badge & WRESBAL badge
    const siVal = isSeriesAvailable(sofrIorb) ? toNum(sofrIorb.latest.value) : null;
    const siBadge = siVal === null
      ? '<span class="status-stamp">待同步 SOFR−IORB</span>'
      : siVal > 0
        ? `<span class="status-stamp is-hot">高于 0bp 紧绷红线 (${escapeHtml(formatSignedDelta(siVal, 'bp', 1))})</span>`
        : `<span class="status-stamp is-cool">回购充裕 (${escapeHtml(formatSignedDelta(siVal, 'bp', 1))})</span>`;

    const wrVal = isSeriesAvailable(wresbal) ? toNum(wresbal.latest.value) : null;
    const wrBadge = wrVal === null
      ? '<span class="status-stamp">待同步准备金序列</span>'
      : wrVal < 3.0
        ? `<span class="status-stamp is-warn">低于 $3.0T 参考带 (${escapeHtml(formatValue(wrVal, '$T', 2))})</span>`
        : `<span class="status-stamp is-cool">高于 $3.0T 充裕带 (${escapeHtml(formatValue(wrVal, '$T', 2))})</span>`;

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
      '<div>' +
      '<div class="kpi-ribbon-label" style="margin-bottom:4px">SEP 点阵图利率路径中位数</div>' +
      '<div class="chart-host is-dotplot" id="chart-fomc-dotplot"></div>' +
      '</div>' +
      renderPolicyToolsStripHTML(tools, targetRange) +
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
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('净流动性 NET_LIQUIDITY', renderSeriesValue(netLiq), formatSeriesDelta(netLiq), inferSeriesTone(netLiq)) +
      kpiRibbonItem('联储总资产 WALCL', renderSeriesValue(walcl), formatSeriesDelta(walcl), 'anchor') +
      kpiRibbonItem('财政部账户 TGA', renderSeriesValue(tgaSer), formatSeriesDelta(tgaSer), 'warn') +
      kpiRibbonItem('隔夜逆回购 ON RRP', renderSeriesValue(rrp), formatSeriesDelta(rrp), 'neutral') +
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
      '<div class="chart-host" id="chart-funding-spread"></div>' +
      '<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">' +
      siBadge +
      '<span class="metric-label-sub tabular">来源：NY Fed Markets API &amp; Fed PRATES</span>' +
      '</div>' +
      '</div>' +

      // Right: Commercial Bank Reserve Balances (WRESBAL)
      '<div class="data-sheet">' +
      '<div class="sheet-header">' +
      '<div class="sheet-title-group">' +
      '<h4 class="sheet-title">商业银行准备金余额（WRESBAL）</h4>' +
      '<p class="sheet-subtitle tabular">最新周频：' + escapeHtml((wresbal && wresbal.latest && wresbal.latest.date) || 'N/A') + ' · 周均值口径</p>' +
      '</div>' +
      wrBadge +
      '</div>' +
      readingGuideHTML('商业银行存放在美联储的准备金是金融体系的真实超额现金垫；净流动性回落叠加 TGA 抽水时，准备金跌向 $3.0T 下方往往伴随回购利率抬升。') +
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('商业银行准备金', renderSeriesValue(wresbal), formatSeriesDelta(wresbal), wrVal !== null && wrVal < 3.0 ? 'warn' : 'anchor') +
      kpiRibbonItem('近 5 年分位', wresbal && wresbal.latest && isNum(wresbal.latest.percentile_5y) ? escapeHtml(Math.round(toNum(wresbal.latest.percentile_5y)) + '%') : 'N/A', '周频历史水位', 'neutral') +
      kpiRibbonItem('ON RRP 缓冲垫', renderSeriesValue(rrp), formatSeriesDelta(rrp), 'neutral') +
      '</div>' +
      '<div class="chart-host" id="chart-wresbal"></div>' +
      C.renderPercentileBarHTML(wresbal && wresbal.latest ? wresbal.latest.percentile_5y : null, wresbal && wresbal.latest ? wresbal.latest.percentile_3y : null, wrVal !== null && wrVal < 3.0 ? 'warn' : 'anchor') +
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
      kpiRibbonItem('近 1 周净变动', tgaD1w !== null ? escapeHtml(formatSignedDelta(tgaD1w, '$B', 1)) : 'N/A', tgaD1w !== null ? (tgaD1w > 0 ? '抽水' : tgaD1w < 0 ? '放水' : '持平') : '', tgaD1w > 0 ? 'hot' : tgaD1w < 0 ? 'cool' : 'neutral') +
      kpiRibbonItem('近 4 周净变动', tgaD4w !== null ? escapeHtml(formatSignedDelta(tgaD4w, '$B', 1)) : 'N/A', tgaD4w !== null ? (tgaD4w > 0 ? '抽水' : tgaD4w < 0 ? '放水' : '持平') : '', tgaD4w > 0 ? 'hot' : tgaD4w < 0 ? 'cool' : 'neutral') +
      '</div>' +
      '<div class="chart-host" id="chart-tga-daily"></div>' +
      '</div>' +
      // Right: Monthly Issuance Mix Stacked Bar
      '<div class="data-sheet">' +
      '<div class="sheet-header">' +
      '<div class="sheet-title-group">' +
      '<h4 class="sheet-title">月度发债久期结构与短债占比</h4>' +
      '<p class="sheet-subtitle tabular">最新月份：' + escapeHtml((latestIss && latestIss.month) || 'N/A') + '</p>' +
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
      '</div>' +
      '<div class="segmented-control" id="rates-mode-ctrl">' +
      '<button type="button" class="seg-btn' + (state.ratesMode === 'levels' ? ' is-active' : '') + '" data-rates="levels">利率水平</button>' +
      '<button type="button" class="seg-btn' + (state.ratesMode === 'spreads' ? ' is-active' : '') + '" data-rates="spreads">期限利差</button>' +
      '</div>' +
      '</div>' +
      readingGuideHTML('2Y 美债锚定市场对未来政策路径定价，10Y 锚定长期名义折现率；利差跌破 0.00% 虚线即进入倒挂区间。') +
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('2Y 美债 DGS2', renderSeriesValue(dgs2), formatSeriesDelta(dgs2), 'anchor') +
      kpiRibbonItem('10Y 美债 DGS10', renderSeriesValue(dgs10), formatSeriesDelta(dgs10), 'anchor') +
      kpiRibbonItem('10Y-2Y 利差', renderSeriesValue(t10y2y), formatSeriesDelta(t10y2y), inferSeriesTone(t10y2y)) +
      kpiRibbonItem('10Y-3M 利差', renderSeriesValue(t10y3m), formatSeriesDelta(t10y3m), inferSeriesTone(t10y3m)) +
      '</div>' +
      '<div class="chart-host" id="chart-rates"></div>' +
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
      kpiRibbonItem('SEP 2027 中位数', sep2027 ? escapeHtml(formatValue(sep2027.median, '%', 2)) : 'N/A', 'FOMC 点阵图对照', 'warn') +
      '</div>' +
      '<div class="chart-host" id="chart-dgs2-effr"></div>' +
      '</div>' +

      '<div class="data-sheet">' +
      '<div class="sheet-header">' +
      '<div class="sheet-title-group">' +
      '<h4 class="sheet-title">纽约联储 ACM 10Y 美债期限溢价（ACM_TP10）</h4>' +
      '<p class="sheet-subtitle tabular">最新：' + escapeHtml((acmTp10 && acmTp10.latest && acmTp10.latest.date) || 'N/A') + ' · NY Fed 官方日频模型</p>' +
      '</div>' +
      '<span class="status-stamp is-' + acmTag.tone + '">' + escapeHtml(acmTag.text) + '</span>' +
      '</div>' +
      readingGuideHTML('将 10Y 名义收益率剥离政策路径预期后，剩余部分即期限溢价：持续走高反映市场对财政赤字发债与长久期波动要求更高风险补偿。') +
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('ACM 10Y 期限溢价', renderSeriesValue(acmTp10), formatSeriesDelta(acmTp10), acmTag.tone) +
      kpiRibbonItem('近 5 年分位', acmTp10 && acmTp10.latest && isNum(acmTp10.latest.percentile_5y) ? escapeHtml(Math.round(toNum(acmTp10.latest.percentile_5y)) + '%') : 'N/A', '历史溢价水位', 'neutral') +
      kpiRibbonItem('10Y 名义收益率', renderSeriesValue(dgs10), '', 'anchor') +
      '</div>' +
      '<div class="chart-host" id="chart-acm-tp10"></div>' +
      '</div>' +
      '</div>' +
      '</section>' +

      // 5. Financial Conditions & Risk Thermometer 4-Panel
      '<section class="editorial-section" id="sec-conditions">' +
      '<div class="section-bar">' +
      '<h3 class="section-title">金融条件与风险温度计</h3>' +
      '<span class="section-meta">3Y / 5Y 历史分位尺标 · 悬停读取明细</span>' +
      '</div>' +
      '<div class="conditions-grid">' +
      condKeys.map((cfg) => renderConditionCellHTML(cfg, getSeries('markets', cfg.key))).join('') +
      '</div>' +
      '</section>';

    // Bind events & Draw Charts
    bindMarketsInteractions(mkt, upcomingAuctions, auctions);
    drawMarketsCharts(mkt, fomc, tgaDaily, issuanceMix, condKeys);
  }

  // =========================================================================
  // VIEW 7: Fed Speakers & Official Directives (#speakers)
  // =========================================================================

  function renderSpeakersView(root) {
    const mkt = state.data.markets || {};
    const directives = mkt.fed_policy_directives || {};
    const speakersDoc = state.data.speakers || null;

    root.innerHTML =
      '<div class="view-header">' +
      '<div>' +
      '<h2 class="view-title">联储表态与法案</h2>' +
      '<p class="view-lead">直连美联储官方讲话库与公告源，量化核心票委鹰鸽立场轨迹，并集中汇总货币政策声明、银行监管与流动性工具指令动态。</p>' +
      '</div>' +
      '</div>' +

      // Quick in-page sub-anchor strip
      '<div class="sub-anchor-bar" id="speakers-anchor-bar" aria-label="板块快速定位">' +
      '<span class="sub-anchor-label">快速跳转</span>' +
      '<button type="button" class="sub-anchor-btn is-highlight" data-jump="section-fed-speakers">官员讲话与态度演变</button>' +
      '<button type="button" class="sub-anchor-btn" data-jump="sec-directives">官方指令与监管法案</button>' +
      '</div>' +

      // 1. Fed Speakers & Objective Attitude Shift Tracker
      '<section class="editorial-section" id="section-fed-speakers">' +
      renderFedSpeakersSectionHTML(speakersDoc) +
      '</section>' +

      // 2. Fed Official Directives / Regulatory & Legislation Feed
      '<section class="editorial-section" id="sec-directives">' +
      '<div class="section-bar">' +
      '<h3 class="section-title">联储官方指令与监管 / 法案动态</h3>' +
      '<div class="section-controls">' +
      '<div class="segmented-control" id="directive-filter-ctrl">' +
      renderDirectiveFilterButtons() +
      '</div>' +
      '</div>' +
      '</div>' +
      '<div class="data-sheet">' +
      readingGuideHTML('已自动过滤单体中小银行并购审批噪音，聚焦美联储货币政策声明、FOMC 纪要、银行资本与压力测试监管框架及流动性工具公告，附中文简述与官方原文链接。') +
      '<div id="directives-feed-host">' +
      renderDirectivesFeedHTML(directives.recent_releases) +
      '</div>' +
      '</div>' +
      '</section>';

    bindSpeakersInteractions(speakersDoc, directives);
  }

  function bindSpeakersInteractions(speakersDoc, directives) {
    const anchorBar = document.getElementById('speakers-anchor-bar');
    if (anchorBar) {
      anchorBar.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-jump]');
        if (!btn) return;
        const target = document.getElementById(btn.dataset.jump);
        if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }

    const speakersSec = document.getElementById('section-fed-speakers');
    if (speakersSec && speakersDoc) {
      const refreshSpeakers = () => {
        speakersSec.innerHTML = renderFedSpeakersSectionHTML(speakersDoc);
      };
      speakersSec.addEventListener('click', (e) => {
        const card = e.target.closest('[data-speaker-id]');
        if (card) {
          const oid = card.dataset.speakerId;
          state.speakerId = state.speakerId === oid ? 'all' : oid;
          state.speakerShowAll = false;
          refreshSpeakers();
          return;
        }
        const stanceBtn = e.target.closest('[data-sp-stance]');
        if (stanceBtn) {
          state.speakerStance = stanceBtn.dataset.spStance;
          state.speakerShowAll = false;
          refreshSpeakers();
          return;
        }
        if (e.target.closest('#btn-speaker-policy-only')) {
          state.speakerPolicyOnly = !state.speakerPolicyOnly;
          state.speakerShowAll = false;
          refreshSpeakers();
          return;
        }
        if (e.target.closest('#btn-speaker-reset')) {
          state.speakerId = 'all';
          state.speakerShowAll = false;
          refreshSpeakers();
          return;
        }
        if (e.target.closest('#btn-speakers-show-all')) {
          state.speakerShowAll = true;
          refreshSpeakers();
        }
      });
    }

    const dirCtrl = document.getElementById('directive-filter-ctrl');
    if (dirCtrl) {
      dirCtrl.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-dir-filter]');
        if (!btn) return;
        state.directiveFilter = btn.dataset.dirFilter;
        dirCtrl.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('is-active', b === btn));
        const host = document.getElementById('directives-feed-host');
        if (host) host.innerHTML = renderDirectivesFeedHTML(directives.recent_releases);
      });
    }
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

  function renderUpcomingAuctionsTableHTML(upcoming) {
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
      return (
        '<tr>' +
        '<td class="tabular"><strong>' + escapeHtml(aucDate) + '</strong><span class="cal-sub-time">结算 ' + escapeHtml(issDate) + '</span></td>' +
        '<td><strong>' + escapeHtml(term) + '</strong>' + (a.security_type ? ' <span class="metric-label-sub">' + escapeHtml(a.security_type) + '</span>' : '') + '</td>' +
        '<td class="is-num tabular">' + escapeHtml(sizeStr) + '</td>' +
        '<td class="is-num tabular"><span class="heat-cell ' + btcTone + '">' + (btc !== null ? btc.toFixed(2) + 'x' : 'N/A') + '</span></td>' +
        '<td class="is-num tabular"><strong>' + escapeHtml(hy) + '</strong></td>' +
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
      '</tr></thead>' +
      '<tbody>' + rows + '</tbody>' +
      '</table>' +
      '</div>'
    );
  }

  // --- Fed Speakers Matrix & Historical Stance Shift Timeline (v2.1) ---
  function stanceTone(code) {
    if (code === 'hawkish') return 'hot';
    if (code === 'leaning_hawkish') return 'warn';
    if (code === 'dovish') return 'cool';
    if (code === 'leaning_dovish') return 'anchor';
    return 'neutral';
  }

  function shiftTone(shift) {
    if (shift === 'more_hawkish') return 'hot';
    if (shift === 'more_dovish') return 'cool';
    return 'neutral';
  }

  function stanceMatchesFilter(code, filter) {
    if (filter === 'all') return true;
    if (filter === 'hawkish') return code === 'hawkish' || code === 'leaning_hawkish';
    if (filter === 'dovish') return code === 'dovish' || code === 'leaning_dovish';
    return code === 'neutral';
  }

  function renderFedSpeakersSectionHTML(doc) {
    const sum = (doc && doc.summary) || {};
    const officials = (doc && Array.isArray(doc.officials)) ? doc.officials : [];
    const speeches = (doc && Array.isArray(doc.speeches)) ? doc.speeches : [];
    const selectedOff = officials.find((o) => o.id === state.speakerId) || null;
    const avgScore = isNum(sum.avg_stance_score) ? normalizeZero(sum.avg_stance_score, 2) : null;

    return (
      '<div class="section-bar">' +
      '<h3 class="section-title">美联储官员讲话与态度演变</h3>' +
      '<div class="section-controls">' +
      '<div class="segmented-control" id="speaker-stance-ctrl">' +
      '<button type="button" class="seg-btn' + (state.speakerStance === 'all' ? ' is-active' : '') + '" data-sp-stance="all">全部立场</button>' +
      '<button type="button" class="seg-btn' + (state.speakerStance === 'hawkish' ? ' is-active' : '') + '" data-sp-stance="hawkish">偏鹰</button>' +
      '<button type="button" class="seg-btn' + (state.speakerStance === 'neutral' ? ' is-active' : '') + '" data-sp-stance="neutral">中性</button>' +
      '<button type="button" class="seg-btn' + (state.speakerStance === 'dovish' ? ' is-active' : '') + '" data-sp-stance="dovish">偏鸽</button>' +
      '</div>' +
      '<button type="button" class="btn-outline" id="btn-speaker-policy-only">' +
      (state.speakerPolicyOnly ? '显示全部讲话（含监管）' : '仅看货币政策讲话') +
      '</button>' +
      (selectedOff
        ? '<button type="button" class="btn-outline" id="btn-speaker-reset">清除官员筛选：' + escapeHtml(selectedOff.name_zh) + ' ×</button>'
        : '') +
      '</div>' +
      '</div>' +
      '<div class="data-sheet">' +
      readingGuideHTML('直连 Federal Reserve 与 NY Fed 官方讲话库，按透明政策关键词规则量化每场讲话立场（-2.0 偏鸽至 +2.0 偏鹰）及相对前期态度转变；点击下方任意官员卡片筛选其完整历史轨迹。') +
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('覆盖核心票委', escapeHtml(String(sum.officials_count || officials.length)) + ' 位', '理事会 + 纽约联储', 'anchor') +
      kpiRibbonItem('近 18 月官方讲话', escapeHtml(String(sum.total_speeches || speeches.length)) + ' 篇', '含政策主题 ' + (sum.policy_speeches || 0) + ' 篇', 'neutral') +
      kpiRibbonItem('鹰 / 中 / 鸽 分布', escapeHtml(`${sum.hawkish_officials || 0} 鹰 · ${sum.neutral_officials || 0} 中 · ${sum.dovish_officials || 0} 鸽`), '按最新政策讲话统计', (sum.hawkish_officials || 0) > (sum.dovish_officials || 0) ? 'hot' : 'cool') +
      kpiRibbonItem('委员会立场均值', avgScore !== null ? escapeHtml((avgScore > 0 ? '+' : '') + avgScore.toFixed(2)) : 'N/A', avgScore !== null ? (avgScore >= 0.25 ? '整体偏鹰' : avgScore <= -0.25 ? '整体偏鸽' : '整体中性') : '', avgScore !== null && avgScore >= 0.25 ? 'hot' : avgScore !== null && avgScore <= -0.25 ? 'cool' : 'neutral') +
      '</div>' +
      '<div id="speakers-matrix-host">' +
      renderSpeakersMatrixHTML(officials) +
      '</div>' +
      '<div id="speeches-stream-host" style="margin-top:6px">' +
      renderSpeechesStreamHTML(speeches) +
      '</div>' +
      '<p class="sheet-footnote">口径说明：立场与转变基于官方演讲文本关键词规则自动统计，附原话与原文链接供核验。' +
      (doc && doc.meta && doc.meta.as_of_date ? ' · 最新收录讲话日期：' + escapeHtml(doc.meta.as_of_date) : '') + '</p>' +
      '</div>'
    );
  }

  function renderSpeakersMatrixHTML(officials) {
    if (!Array.isArray(officials) || officials.length === 0) {
      return '<div class="chart-empty"><div class="chart-empty-title">暂无美联储官员讲话数据</div><div class="chart-empty-sub">运行 scripts/fetch_macro.py 生成 data/fed-speakers.json 后自动呈现核心票委立场矩阵。</div></div>';
    }
    return (
      '<div class="speakers-matrix">' +
      officials.map((o) => {
        const isSel = state.speakerId === o.id;
        const stTone = stanceTone(o.latest_stance_code);
        const shTone = shiftTone(o.stance_shift);
        const scoreNorm = isNum(o.latest_score) ? normalizeZero(o.latest_score, 2) : null;
        const scoreStr = scoreNorm !== null ? ((scoreNorm > 0 ? '+' : '') + scoreNorm.toFixed(2)) : 'N/A';
        return (
          '<button type="button" class="speaker-card' + (isSel ? ' is-selected' : '') + '" data-speaker-id="' + escapeHtml(o.id) + '" aria-pressed="' + (isSel ? 'true' : 'false') + '" title="点击筛选 ' + escapeHtml(o.name_zh) + ' 全部历史讲话">' +
          '<div class="speaker-card-head">' +
          '<span class="speaker-name">' + escapeHtml(o.name_zh) + '</span>' +
          '<span class="speaker-voter">' + escapeHtml(o.voter_status || '') + '</span>' +
          '</div>' +
          '<div class="speaker-role">' + escapeHtml(o.role_zh || o.role_en || '') + '</div>' +
          '<div class="speaker-badges">' +
          '<span class="status-stamp is-' + stTone + '">' + escapeHtml(o.latest_stance_label || '中性') + '</span>' +
          '<span class="status-stamp is-' + shTone + '">' + escapeHtml(o.stance_shift_label || '维持 →') + '</span>' +
          '</div>' +
          '<div class="speaker-spark-row">' +
          C.renderMiniStanceSVG(o.trajectory) +
          '<span class="speaker-score-num tabular tone-' + stTone + '">' + escapeHtml(scoreStr) + '</span>' +
          '</div>' +
          '<div class="speaker-card-foot tabular">' +
          '<span>最新 ' + escapeHtml(o.latest_date || '—') + '</span>' +
          '<span>' + escapeHtml(String(o.speech_count || 0)) + ' 篇</span>' +
          '</div>' +
          '</button>'
        );
      }).join('') +
      '</div>'
    );
  }

  function renderSpeechesStreamHTML(speeches) {
    if (!Array.isArray(speeches) || speeches.length === 0) {
      return '';
    }
    const filtered = speeches.filter((sp) => {
      if (state.speakerId !== 'all' && sp.official_id !== state.speakerId) return false;
      if (state.speakerPolicyOnly && !sp.policy_relevant) return false;
      if (!stanceMatchesFilter(sp.stance_code, state.speakerStance)) return false;
      return true;
    });
    if (filtered.length === 0) {
      return '<div class="chart-empty"><div class="chart-empty-title">当前筛选条件下暂无匹配讲话</div><div class="chart-empty-sub">可切换立场筛选或点击「显示全部讲话（含监管）」查看该官员所有历史记录。</div></div>';
    }
    const visible = state.speakerShowAll ? filtered : filtered.slice(0, 12);
    const itemsHtml = visible.map((sp) => {
      const stTone = stanceTone(sp.stance_code);
      const shTone = shiftTone(sp.stance_shift);
      const scNorm = isNum(sp.stance_score) ? normalizeZero(sp.stance_score, 2) : 0;
      const sc = (scNorm > 0 ? '+' : '') + scNorm.toFixed(2);
      const safeUrl = sp.url && /^https?:\/\//i.test(sp.url) ? sp.url : null;
      const quotesHtml = Array.isArray(sp.quotes) && sp.quotes.length > 0
        ? '<blockquote class="speech-quote">' + sp.quotes.slice(0, 2).map((q) => '“' + escapeHtml(q) + '”').join(' ') + '</blockquote>'
        : '';
      const hawkChips = (sp.hawkish_hits || []).slice(0, 3).map((t) => '<span class="signal-chip is-hawk">鹰 · ' + escapeHtml(t) + '</span>').join('');
      const doveChips = (sp.dovish_hits || []).slice(0, 3).map((t) => '<span class="signal-chip is-dove">鸽 · ' + escapeHtml(t) + '</span>').join('');
      const chipsHtml = (hawkChips || doveChips)
        ? '<div class="speech-signals">' + hawkChips + doveChips + '</div>'
        : (!sp.policy_relevant ? '<div class="speech-signals"><span class="signal-chip">监管 / 开幕致辞类</span></div>' : '');

      return (
        '<article class="speech-item">' +
        '<span class="directive-date tabular">' + escapeHtml(sp.date || '—') + '</span>' +
        '<div class="speech-who">' +
        '<span class="speech-who-name">' + escapeHtml(sp.speaker_zh || sp.speaker_en || '') + '</span>' +
        '<span class="speech-who-role">' + escapeHtml(sp.role_zh || '') + '</span>' +
        '</div>' +
        '<div class="speech-content">' +
        '<div class="speech-title-row">' +
        '<h5 class="speech-title">' +
        (safeUrl
          ? '<a href="' + escapeHtml(safeUrl) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(sp.title || 'Official Remarks') + '</a>'
          : escapeHtml(sp.title || 'Official Remarks')) +
        '</h5>' +
        '<span class="status-stamp is-' + stTone + ' tabular">' + escapeHtml(sp.stance_label || '中性') + ' ' + escapeHtml(sc) + '</span>' +
        '<span class="status-stamp is-' + shTone + '">' + escapeHtml(sp.stance_shift_label || '维持 →') + '</span>' +
        '</div>' +
        quotesHtml +
        chipsHtml +
        '</div>' +
        (safeUrl
          ? '<a class="directive-ext" href="' + escapeHtml(safeUrl) + '" target="_blank" rel="noopener noreferrer">原文 ' + ICONS.extLink + '</a>'
          : '<span class="metric-label-sub">—</span>') +
        '</article>'
      );
    }).join('');

    const moreBtn = filtered.length > visible.length
      ? '<div style="padding-top:10px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">' +
        '<span class="metric-label-sub tabular">当前显示 ' + visible.length + ' / ' + filtered.length + ' 篇官方讲话</span>' +
        '<button type="button" class="btn-outline" id="btn-speakers-show-all">展开全部 ' + filtered.length + ' 篇历史讲话</button>' +
        '</div>'
      : '<div style="padding-top:8px" class="metric-label-sub tabular">共显示 ' + filtered.length + ' 篇匹配官方讲话</div>';

    return '<div class="speeches-stream">' + itemsHtml + '</div>' + moreBtn;
  }

  function renderConditionCellHTML(cfg, s) {
    const tag = buildObjectiveTag(s);
    const valStr = isSeriesAvailable(s) ? formatValue(s.latest.value, s.unit || '', inferDecimals(s)) : 'N/A';
    const dStr = formatSeriesDelta(s);
    return (
      '<article class="condition-cell">' +
      '<div class="broadsheet-col-head">' +
      '<h4 class="broadsheet-col-title">' + escapeHtml(cfg.title) + '</h4>' +
      '<span class="series-code">' + escapeHtml(cfg.key) + '</span>' +
      '</div>' +
      '<div class="metric-primary-row">' +
      '<span class="metric-value-md tabular">' + escapeHtml(valStr) + '</span>' +
      (dStr ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(dStr) + '</span>' : '') +
      '</div>' +
      '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
      '<div class="chart-host is-compact" id="spark-' + escapeHtml(cfg.key) + '"></div>' +
      C.renderPercentileBarHTML(s && s.latest ? s.latest.percentile_5y : null, s && s.latest ? s.latest.percentile_3y : null, tag.tone) +
      '</article>'
    );
  }

  function renderDirectiveFilterButtons() {
    const opts = [
      { id: 'all', label: '全部' },
      { id: 'policy', label: '货币政策' },
      { id: 'regulation', label: '监管与法案' },
      { id: 'liquidity', label: '流动性' }
    ];
    return opts.map((o) =>
      '<button type="button" class="seg-btn' + (state.directiveFilter === o.id ? ' is-active' : '') + '" data-dir-filter="' + o.id + '">' + o.label + '</button>'
    ).join('');
  }

  function mapDirectiveCategory(cat) {
    const s = String(cat || '').toLowerCase();
    if (s.includes('监管') || s.includes('法案') || s.includes('reg') || s.includes('legislat') || s.includes('supervis') || s.includes('rule') || s.includes('law')) {
      return { key: 'regulation', label: s.includes('legislat') ? '法案动态' : '监管与法案', tone: 'warn' };
    }
    if (s.includes('流动') || s.includes('liquid') || s.includes('repo') || s.includes('btfp') || s.includes('facility') || s.includes('balance')) {
      return { key: 'liquidity', label: '流动性', tone: 'cool' };
    }
    if (s.includes('monetary') || s.includes('policy') || s.includes('货币')) {
      return { key: 'policy', label: '货币政策', tone: 'anchor' };
    }
    return { key: 'policy', label: cat || '货币政策', tone: 'anchor' };
  }

  function renderDirectivesFeedHTML(releases) {
    if (!Array.isArray(releases) || releases.length === 0) {
      return '<div class="chart-empty"><div class="chart-empty-title">暂无联储官方指令动态</div><div class="chart-empty-sub">合入 Federal Reserve 官方 RSS / 指令管线后将自动按分类呈现最新政策与监管原文。</div></div>';
    }
    const filtered = releases.filter((r) => {
      if (state.directiveFilter === 'all') return true;
      return mapDirectiveCategory(r.category).key === state.directiveFilter;
    });
    if (filtered.length === 0) {
      return '<div class="chart-empty"><div class="chart-empty-title">当前分类下暂无条目</div><div class="chart-empty-sub">请切换至「全部」查看其它分类动态。</div></div>';
    }
    return (
      '<div class="directives-list">' +
      filtered.map((item) => {
        const cat = mapDirectiveCategory(item.category);
        const safeUrl = item.url && /^https?:\/\//i.test(item.url) ? item.url : null;
        const primaryTitle = item.title_zh || item.title || '官方公告';
        const hasZhTitle = Boolean(item.title_zh && item.title && item.title_zh !== item.title);
        const digest = item.summary_zh || item.summary || '';
        return (
          '<article class="directive-item">' +
          '<span class="directive-date tabular">' + escapeHtml(item.date || '—') + '</span>' +
          '<span class="status-stamp is-' + cat.tone + '">' + escapeHtml(cat.label) + '</span>' +
          '<div class="directive-body">' +
          '<h5 class="directive-title">' +
          (safeUrl
            ? '<a href="' + escapeHtml(safeUrl) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(primaryTitle) + '</a>'
            : escapeHtml(primaryTitle)) +
          '</h5>' +
          (hasZhTitle ? '<p class="directive-title-en">' + escapeHtml(item.title) + '</p>' : '') +
          (digest ? '<p class="directive-summary">' + escapeHtml(digest) + '</p>' : '') +
          '</div>' +
          (safeUrl
            ? '<a class="directive-ext" href="' + escapeHtml(safeUrl) + '" target="_blank" rel="noopener noreferrer">原文 ' + ICONS.extLink + '</a>'
            : '<span class="metric-label-sub">—</span>') +
          '</article>'
        );
      }).join('') +
      '</div>'
    );
  }

  function bindMarketsInteractions(mkt, upcomingAuctions, recentAuctions) {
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
        renderCurrentRoute();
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

  function drawMarketsCharts(mkt, fomc, tgaDaily, issuanceMix, condKeys) {
    // FOMC Dot Plot
    const dotHost = document.getElementById('chart-fomc-dotplot');
    if (dotHost) {
      const sepPts = normalizeSepPoints(fomc);
      C.renderDotPlotChart(dotHost, { points: sepPts });
    }

    drawNetLiquidityChart();
    drawFundingSpreadChart();

    // WRESBAL Chart
    const wrHost = document.getElementById('chart-wresbal');
    if (wrHost) {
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

    // 4 Financial Condition Sparklines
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

  function kpiRibbonItem(label, valHtml, subText, tone) {
    return (
      '<div class="kpi-ribbon-item">' +
      '<span class="kpi-ribbon-label">' + escapeHtml(label) + '</span>' +
      '<span class="kpi-ribbon-val tabular">' + valHtml + '</span>' +
      (subText ? '<span class="kpi-ribbon-sub tabular tone-' + (tone || 'neutral') + '">' + escapeHtml(subText) + '</span>' : '') +
      '</div>'
    );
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

  // =========================================================================
  // VIEW 2B: Prop Desk — Vol Surface, CFTC COT Positioning & Cross-Asset Tape (#desk)
  // =========================================================================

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

  function renderDeskView(root) {
    const desk = state.data.desk || {};
    const vix = getSeries('markets', 'VIXCLS');
    const dgs10 = getSeries('markets', 'DGS10');
    const hyOas = getSeries('markets', 'BAMLH0A0HYM2');

    const vix9d = getSeries('desk', 'VIX9D');
    const vix3m = getSeries('desk', 'VIX3M');
    const vvix = getSeries('desk', 'VVIX');
    const skew = getSeries('desk', 'SKEW');
    const r3m = getSeries('desk', 'VIX_VIX3M_RATIO');
    const r9d = getSeries('desk', 'VIX9D_VIX_RATIO');
    const move = getSeries('desk', 'MOVE');
    const iwmSpy = getSeries('desk', 'IWM_SPY_RATIO');
    const rspSpy = getSeries('desk', 'RSP_SPY_RATIO');
    const cuAu = getSeries('desk', 'COPPER_GOLD_RATIO');
    const dexjpus = getSeries('desk', 'DEXJPUS');
    const igOas = getSeries('desk', 'BAMLC0A0CM');

    const volSnap = Array.isArray(desk.vol_curve_snapshot) ? desk.vol_curve_snapshot : [];
    const cotList = Array.isArray(desk.cot_positioning) ? desk.cot_positioning : [];

    // Term structure badge (Contango vs Backwardation)
    const r3mVal = isSeriesAvailable(r3m) ? toNum(r3m.latest.value) : null;
    const termBadge = r3mVal === null
      ? { text: '期限结构待同步', tone: 'neutral' }
      : r3mVal >= 1.0
        ? { text: '贴水倒挂 Backwardation (≥1.00)', tone: 'hot' }
        : { text: '正常升水 Contango (<1.00)', tone: 'cool' };

    const r9dVal = isSeriesAvailable(r9d) ? toNum(r9d.latest.value) : null;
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

    const spread9d30d = (isSeriesAvailable(vix9d) && isSeriesAvailable(vix))
      ? formatSignedDelta(toNum(vix9d.latest.value) - toNum(vix.latest.value), 'pts', 2)
      : 'N/A';

    const snapDate = (volSnap.find((p) => p && p.date) || {}).date || (r3m && r3m.latest && r3m.latest.date) || '—';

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
      // Card 1: VIX / VIX3M Term Structure
      '<article class="broadsheet-col">' +
      '<div class="broadsheet-col-head">' +
      '<h4 class="broadsheet-col-title">VIX / VIX3M 期限结构</h4>' +
      '<span class="series-code">30D / 3M</span>' +
      '</div>' +
      '<div class="metric-primary-row">' +
      '<span class="metric-value-lg tabular">' + renderSeriesValue(r3m, { decimals: 3 }) + '</span>' +
      (formatSeriesDelta(r3m) ? '<span class="metric-delta tabular tone-' + termBadge.tone + '">' + escapeHtml(formatSeriesDelta(r3m)) + '</span>' : '') +
      '</div>' +
      '<span class="status-stamp is-' + termBadge.tone + '">' + escapeHtml(termBadge.text) + '</span>' +
      C.renderPercentileBarHTML(r3m && r3m.latest ? r3m.latest.percentile_5y : null, r3m && r3m.latest ? r3m.latest.percentile_3y : null, termBadge.tone) +
      '<div class="sub-metrics">' +
      '<div class="sub-metric-row"><span class="sub-metric-k">VIX (30D)</span><span class="sub-metric-v tabular">' + renderSeriesValue(vix) + '</span></div>' +
      '<div class="sub-metric-row"><span class="sub-metric-k">VIX3M (3M)</span><span class="sub-metric-v tabular">' + renderSeriesValue(vix3m) + '</span></div>' +
      '</div>' +
      '</article>' +

      // Card 2: VIX9D / VIX Event Premium
      '<article class="broadsheet-col">' +
      '<div class="broadsheet-col-head">' +
      '<h4 class="broadsheet-col-title">VIX9D / VIX 短期事件溢价</h4>' +
      '<span class="series-code">9D / 30D</span>' +
      '</div>' +
      '<div class="metric-primary-row">' +
      '<span class="metric-value-lg tabular">' + renderSeriesValue(r9d, { decimals: 3 }) + '</span>' +
      (formatSeriesDelta(r9d) ? '<span class="metric-delta tabular tone-' + eventBadge.tone + '">' + escapeHtml(formatSeriesDelta(r9d)) + '</span>' : '') +
      '</div>' +
      '<span class="status-stamp is-' + eventBadge.tone + '">' + escapeHtml(eventBadge.text) + '</span>' +
      C.renderPercentileBarHTML(r9d && r9d.latest ? r9d.latest.percentile_5y : null, r9d && r9d.latest ? r9d.latest.percentile_3y : null, eventBadge.tone) +
      '<div class="sub-metrics">' +
      '<div class="sub-metric-row"><span class="sub-metric-k">VIX9D (9日)</span><span class="sub-metric-v tabular">' + renderSeriesValue(vix9d) + '</span></div>' +
      '<div class="sub-metric-row"><span class="sub-metric-k">9D − 30D 利差</span><span class="sub-metric-v tabular">' + escapeHtml(spread9d30d) + '</span></div>' +
      '</div>' +
      '</article>' +

      // Card 3: VVIX & SKEW Tail Risk
      '<article class="broadsheet-col">' +
      '<div class="broadsheet-col-head">' +
      '<h4 class="broadsheet-col-title">VVIX / SKEW 尾险温度</h4>' +
      '<span class="series-code">CBOE TAIL</span>' +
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
      '<span class="series-code">BOND VOL</span>' +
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
      '<span class="status-stamp is-' + termBadge.tone + ' tabular">' + escapeHtml(snapDate) + ' · ' + (r3mVal !== null && r3mVal >= 1 ? '贴水倒挂' : '正常升水') + '</span>' +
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
      // Panel 4: Credit Stratification (IG OAS vs HY OAS) & USD/JPY Carry
      '<div class="data-sheet">' +
      '<div class="sheet-header">' +
      '<div class="sheet-title-group">' +
      '<h4 class="sheet-title" id="desk-credit-title">' + (state.deskCreditTab === 'oas' ? '信用利差分层（IG OAS vs HY OAS）' : '美日套息汇率（USD / JPY）') + '</h4>' +
      '<p class="sheet-subtitle tabular">' + (state.deskCreditTab === 'oas' ? '投资级 vs 高收益级风险定价分层' : '联动 CFTC 6J 日元期货头寸监测套息平仓') + '</p>' +
      '</div>' +
      '<div class="segmented-control" id="desk-credit-ctrl">' +
      '<button type="button" class="seg-btn' + (state.deskCreditTab === 'oas' ? ' is-active' : '') + '" data-desk-credit="oas">IG vs HY OAS</button>' +
      '<button type="button" class="seg-btn' + (state.deskCreditTab === 'usdjpy' ? ' is-active' : '') + '" data-desk-credit="usdjpy">USD / JPY</button>' +
      '</div>' +
      '</div>' +
      readingGuideHTML('高收益债利差（HY OAS）率先反映低评级企业违约风险，投资级利差（IG OAS）走阔则标志系统性信用收紧；切换 USD/JPY 可对照上方 6J 日元期货空头拥挤度。') +
      '<div class="kpi-ribbon">' +
      kpiRibbonItem('高收益 HY OAS', renderSeriesValue(hyOas), formatSeriesDelta(hyOas), inferSeriesTone(hyOas)) +
      kpiRibbonItem('投资级 IG OAS', renderSeriesValue(igOas), isSeriesAvailable(igOas) ? formatSeriesDelta(igOas) : '待 FRED Key', inferSeriesTone(igOas)) +
      kpiRibbonItem('USD / JPY 汇率', renderSeriesValue(dexjpus), isSeriesAvailable(dexjpus) ? formatSeriesDelta(dexjpus) : '待 FRED Key', 'anchor') +
      '</div>' +
      '<div class="chart-host" id="chart-desk-credit-fx"></div>' +
      '</div>' +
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
    const crowd = cotCrowdingBadge(cot.lev_percentile_3y, cot.lev_net);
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
      C.renderPercentileBarHTML(null, cot.lev_percentile_3y, crowd.tone) +
      '</div>' +
      '<div class="cot-metric-box">' +
      '<div class="cot-metric-head">' +
      '<span class="cot-metric-label"><span class="tt-dot" style="background:' + C.COLORS.navy + '"></span>资管机构净头寸</span>' +
      (am1w ? '<span class="cot-metric-delta tabular">' + escapeHtml(am1w) + '</span>' : '') +
      '</div>' +
      '<div class="cot-metric-val tabular tone-' + amTone + '">' + escapeHtml(amMain) + (isPct ? ' <small>OI</small>' : ' <small>手</small>') + '</div>' +
      C.renderPercentileBarHTML(null, cot.asset_mgr_percentile_3y, 'anchor') +
      '</div>' +
      '</div>' +
      '<div class="chart-host" id="chart-cot-' + escapeHtml(cot.code) + '"></div>' +
      '</article>'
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
      '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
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
        if (titleEl) {
          titleEl.textContent = state.deskCreditTab === 'oas'
            ? '信用利差分层（IG OAS vs HY OAS）'
            : '美日套息汇率（USD / JPY）';
        }
        drawDeskCreditFxChart();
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

  function drawDeskCreditFxChart() {
    const host = document.getElementById('chart-desk-credit-fx');
    if (!host) return;
    if (state.deskCreditTab === 'usdjpy') {
      const fx = getSeries('desk', 'DEXJPUS');
      C.renderLineChart(host, {
        windowKey: state.timeWindow,
        height: 215,
        leftDecimals: 1,
        thresholds: [{ value: 155, label: '155 日元干预关注区', tone: 'warn' }],
        series: [{
          key: 'DEXJPUS',
          name: 'USD / JPY 即期汇率',
          data: fx ? fx.history : [],
          color: C.COLORS.navy,
          area: true,
          unit: 'JPY',
          decimals: 2
        }],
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

    drawDeskCuAuChart();
    drawDeskCreditFxChart();
  }

  // =========================================================================
  // VIEW 3: Inflation Transmission Chain (#inflation)
  // =========================================================================

  function renderInflationView(root) {
    const inf = state.data.inflation || {};
    const ppi = getSeries('inflation', 'PPI_YOY');
    const cpi = getSeries('inflation', 'CPI_YOY');
    const coreCpi = getSeries('inflation', 'CPI_CORE_YOY');
    const corePce = getSeries('inflation', 'PCE_CORE_YOY');
    const t5y = getSeries('inflation', 'T5YIFR');
    const medCpi = getSeries('inflation', 'MEDIAN_CPI');
    const trimPce = getSeries('inflation', 'TRIMMED_PCE');
    const wti = getSeries('inflation', 'WTI_CRUDE');
    const wtiTag = buildObjectiveTag(wti);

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
      '<span class="status-stamp is-' + wtiTag.tone + '">' + escapeHtml(wtiTag.text) + '</span>' +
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
    drawInflationCharts(medCpi, trimPce);
    updateInflationBreakdown(inf);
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
      '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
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

  function drawInflationCharts(medCpi, trimPce) {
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

      const momCell = renderHeatCell(node.mom, '%', 0.3, 0.0);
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

  function renderHeatCell(val, unit, hotTh, coolTh) {
    if (!isNum(val)) return '<span class="heat-cell is-na">N/A</span>';
    const n = normalizeZero(val, 1);
    const cls = n >= hotTh ? 'is-hot' : n <= coolTh ? 'is-cool' : 'is-neutral';
    const sign = n > 0 ? '+' : '';
    return '<span class="heat-cell ' + cls + '">' + sign + n.toFixed(1) + (unit || '') + '</span>';
  }

  function bindInflationInteractions(inf) {
    const metricCtrl = document.getElementById('inf-metric-ctrl');
    if (metricCtrl) {
      metricCtrl.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-inf-metric]');
        if (!btn) return;
        state.inflationMetric = btn.dataset.infMetric;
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

  // =========================================================================
  // VIEW 4: Labor & Wages (#labor)
  // =========================================================================

  function renderLaborView(root) {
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
        ? '<span class="status-stamp is-hot">触及 0.50% 历史衰退预警线</span>'
        : `<span class="status-stamp is-cool">低于 0.50% 预警线 (${formatSignedDelta(sahmVal - 0.5, 'pp', 2)})</span>`;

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
      leftUnit: '%',
      leftDecimals: 2,
      includeZero: true,
      thresholds: [{ value: 0.50, label: '0.50% 萨姆衰退预警红线', tone: 'hot' }],
      series: [{ key: 'SAHMREALTIME', name: '萨姆规则指标', data: sahm ? sahm.history : [], color: C.COLORS.vermilion, area: true, unit: '%', decimals: 2 }]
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
      '<h4 class="broadsheet-col-title">' + escapeHtml(title) + '</h4>' +
      '<div class="metric-label-sub">' + escapeHtml(sub) + '</div>' +
      '<div class="metric-primary-row">' +
      '<span class="metric-value-lg tabular">' + escapeHtml(valStr) + '</span>' +
      (dStr ? '<span class="metric-delta tabular tone-' + tag.tone + '">' + escapeHtml(dStr) + '</span>' : '') +
      '</div>' +
      '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
      C.renderPercentileBarHTML(s && s.latest ? s.latest.percentile_5y : null, s && s.latest ? s.latest.percentile_3y : null, tag.tone) +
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

  // =========================================================================
  // VIEW 5: Economic Growth (#growth)
  // =========================================================================

  function renderGrowthView(root) {
    const gr = state.data.growth || {};
    const gdpNow = getSeries('growth', 'GDPNOW');
    const gdpReal = getSeries('growth', 'GDP_REAL_QOQ_SAAR');
    const indpro = getSeries('growth', 'INDPRO');
    const permit = getSeries('growth', 'PERMIT');
    const rrsfs = getSeries('growth', 'RRSFS');

    const rrsfsMomStr = (isSeriesAvailable(rrsfs) && isNum(rrsfs.latest.mom))
      ? '环比 MoM ' + formatSignedDelta(rrsfs.latest.mom, '%', 2)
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
      kpiRibbonItem('亚特兰大联储 GDPNow', renderSeriesValue(gdpNow), (gdpNow && gdpNow.latest && gdpNow.latest.date) ? '更新于 ' + gdpNow.latest.date : '', 'warn') +
      kpiRibbonItem('官方实际 GDP 折年率', renderSeriesValue(gdpReal), (gdpReal && gdpReal.latest && gdpReal.latest.date) ? '最新季度 ' + gdpReal.latest.date : '', 'anchor') +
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
      renderGrowthSignalSheet('工业产出指数（INDPRO）', 'chart-growth-indpro', indpro, '衡量美国制造业、采矿与公用事业实际产出，客观替代商业版权受限的 ISM 制造业调查指数。') +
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

  function renderGrowthSignalSheet(title, chartId, s, guide, extraSub) {
    const tag = buildObjectiveTag(s);
    const deltaStr = formatSeriesDelta(s);
    const subNote = [deltaStr, extraSub].filter(Boolean).join(' · ');
    return (
      '<div class="data-sheet">' +
      '<div class="sheet-header">' +
      '<h4 class="sheet-title">' + escapeHtml(title) + '</h4>' +
      '<span class="status-stamp is-' + tag.tone + '">' + escapeHtml(tag.text) + '</span>' +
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

  // =========================================================================
  // VIEW 6: Catalyst Calendar (#calendar)
  // =========================================================================

  function getCalendarConsensusDegradation() {
    const schedMeta = state.data.schedule && state.data.schedule.meta ? state.data.schedule.meta : null;
    const cfs = schedMeta && schedMeta.consensus_feed_status ? schedMeta.consensus_feed_status : null;
    if (cfs && typeof cfs === 'object') {
      const tw = String(cfs.thisweek_status || 'ok').toLowerCase();
      const nw = String(cfs.nextweek_status || 'ok').toLowerCase();
      const isDegraded = Boolean(cfs.degraded) || tw !== 'ok' || nw !== 'ok';
      if (isDegraded) {
        const defaultMsg = (nw === 'http_404' || nw === '404')
          ? 'ForexFactory 下周排期接口暂未放出（HTTP 404，通常于美东周日晚更新）；官方发布排期、前值与克利夫兰联储 Nowcast 模型锚均正常显示。'
          : '外部一致预期接口当前部分降级；官方发布排期、前值与克利夫兰联储 Nowcast 模型锚均正常显示。';
        return {
          show: true,
          badge: '外部一致预期提示',
          text: cfs.note || defaultMsg
        };
      }
      return { show: false };
    }

    // Fallback: inspect manifest.json -> sources.ForexFactory_Calendar
    const manifest = state.data.manifest;
    const ff = manifest && manifest.sources && manifest.sources.ForexFactory_Calendar ? manifest.sources.ForexFactory_Calendar : null;
    if (ff && typeof ff === 'object') {
      const noteStr = String(ff.note || '');
      const stLower = String(ff.status || '').toLowerCase();
      const nwSt = String(ff.nextweek_status || '').toLowerCase();
      const isNextweek404 = nwSt === 'http_404' || /nextweek.*404|404.*nextweek|ff_calendar_nextweek\.json.*404/i.test(noteStr);
      const isPartial = isNextweek404 || stLower !== 'ok' || /partial note|unavailable|http error/i.test(noteStr);
      if (isPartial) {
        return {
          show: true,
          badge: '外部一致预期提示',
          text: isNextweek404
            ? 'ForexFactory 下周排期接口暂未放出（HTTP 404，通常于美东周日晚更新）；官方发布排期、前值与克利夫兰联储 Nowcast 模型锚均正常显示。'
            : 'ForexFactory 一致预期接口当前部分降级；官方发布排期、前值与克利夫兰联储 Nowcast 模型锚均正常显示。'
        };
      }
    }
    return { show: false };
  }

  function renderCalendarView(root) {
    const allEvents = normalizeScheduleEvents();
    const calDegrade = getCalendarConsensusDegradation();

    const filtered = allEvents.filter((ev) => {
      if (state.calTier === '1' && ev.tier !== 1) return false;
      if (state.calTier === '2' && ev.tier !== 2) return false;
      if (state.calStatus === 'upcoming' && ev.status !== 'upcoming') return false;
      if (state.calStatus === 'released' && ev.status !== 'released') return false;
      return true;
    }).sort((a, b) => {
      const ma = getEventTimestampMs(a);
      const mb = getEventTimestampMs(b);
      if (Number.isFinite(ma) && Number.isFinite(mb)) return ma - mb;
      return String(a.release_et || a.period).localeCompare(String(b.release_et || b.period));
    });

    root.innerHTML =
      '<div class="view-header">' +
      '<div>' +
      '<h2 class="view-title">宏观催化事件日历</h2>' +
      '<p class="view-lead">按波动等级筛选 Tier 1 核弹级（FOMC · CPI · NFP · PCE）与常规发布排期，集成官方前值、华尔街一致预期、克利夫兰联储 Nowcast 模型锚与落地预期差。</p>' +
      '</div>' +
      '</div>' +

      (calDegrade.show
        ? '<div class="cal-degrade-notice" id="cal-degrade-notice" role="status">' +
          '<span class="cal-degrade-badge">' + escapeHtml(calDegrade.badge) + '</span>' +
          '<span class="cal-degrade-text">' + escapeHtml(calDegrade.text) + '</span>' +
          '</div>'
        : '') +

      '<div class="filter-bar">' +
      '<div class="filter-groups">' +
      '<div class="segmented-control" id="cal-tier-ctrl">' +
      '<button type="button" class="seg-btn' + (state.calTier === 'all' ? ' is-active' : '') + '" data-tier="all">全部级别</button>' +
      '<button type="button" class="seg-btn' + (state.calTier === '1' ? ' is-active' : '') + '" data-tier="1">Tier 1 核弹级</button>' +
      '<button type="button" class="seg-btn' + (state.calTier === '2' ? ' is-active' : '') + '" data-tier="2">Tier 2 常规级</button>' +
      '</div>' +
      '<div class="segmented-control" id="cal-status-ctrl">' +
      '<button type="button" class="seg-btn' + (state.calStatus === 'all' ? ' is-active' : '') + '" data-st="all">全部状态</button>' +
      '<button type="button" class="seg-btn' + (state.calStatus === 'upcoming' ? ' is-active' : '') + '" data-st="upcoming">即将发布</button>' +
      '<button type="button" class="seg-btn' + (state.calStatus === 'released' ? ' is-active' : '') + '" data-st="released">已发布</button>' +
      '</div>' +
      '</div>' +
      '<span class="filter-count tabular">共显示 <strong>' + filtered.length + '</strong> 条排期 · 主显时区：' + (state.tz === 'ET' ? '美东 ET' : '北京 BJT') + '</span>' +
      '</div>' +

      (filtered.length === 0
        ? '<div class="chart-empty"><div class="chart-empty-title">当前筛选条件下暂无事件</div><div class="chart-empty-sub">请放宽级别或状态筛选条件。</div></div>'
        : '<div class="table-scroll"><table class="ledger-table cal-ledger-table">' +
          '<thead><tr>' +
          '<th>级别</th>' +
          '<th>发布时间 (' + (state.tz === 'ET' ? 'ET 主显' : 'BJT 主显') + ')</th>' +
          '<th>指标与数据期</th>' +
          '<th>前值</th>' +
          '<th>一致预期 / 模型锚</th>' +
          '<th class="is-num">公布值 · 预期差 / 倒计时</th>' +
          '</tr></thead>' +
          '<tbody>' +
          filtered.map((ev) => renderCalendarRow(ev)).join('') +
          '</tbody></table></div>') +

      // Linked Upcoming Treasury Auctions & Settlement Drain Calendar (v2.1)
      renderCalendarTreasurySectionHTML();

    const tierCtrl = document.getElementById('cal-tier-ctrl');
    if (tierCtrl) {
      tierCtrl.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-tier]');
        if (!btn) return;
        state.calTier = btn.dataset.tier;
        renderCalendarView(root);
      });
    }

    const stCtrl = document.getElementById('cal-status-ctrl');
    if (stCtrl) {
      stCtrl.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-st]');
        if (!btn) return;
        state.calStatus = btn.dataset.st;
        renderCalendarView(root);
      });
    }
  }

  function renderCalendarRow(ev) {
    const primaryT = state.tz === 'ET' ? (ev.release_et || ev.release_bjt || '待定') : (ev.release_bjt || ev.release_et || '待定');
    const secondaryT = state.tz === 'ET' ? ev.release_bjt : ev.release_et;
    const targetRoute = routeForIndicator(ev.indicator || ev.title);
    const ms = getEventTimestampMs(ev);
    const isUpcoming = ev.status === 'upcoming';

    const hasPrev = ev.previous !== null && ev.previous !== undefined && ev.previous !== '';
    const hasCons = ev.consensus !== null && ev.consensus !== undefined && ev.consensus !== '';
    const hasNowcast = ev.nowcast !== null && ev.nowcast !== undefined && ev.nowcast !== '';
    const hasSurprise = ev.surprise !== null && ev.surprise !== undefined && ev.surprise !== '';

    const prevCell = hasPrev
      ? '<div class="cal-val-main tabular">' + escapeHtml(ev.previous) + '</div>' +
        (ev.previous_source ? '<span class="cal-sub-time">官方 · ' + escapeHtml(ev.previous_source) + '</span>' : '')
      : '<span class="cal-muted-hint">' + (isUpcoming ? '待前月公布' : '—') + '</span>';

    const anchorLines = [];
    if (hasCons) {
      anchorLines.push(
        '<div class="cal-anchor-line">' +
        '<span class="cal-anchor-tag is-cons">预期</span>' +
        '<span class="cal-val-main tabular">' + escapeHtml(ev.consensus) + '</span>' +
        (ev.consensus_source ? '<span class="cal-sub-inline">' + escapeHtml(ev.consensus_source) + '</span>' : '') +
        '</div>'
      );
    }
    if (hasNowcast) {
      anchorLines.push(
        '<div class="cal-anchor-line">' +
        '<span class="cal-anchor-tag is-nowcast">联储 Nowcast</span>' +
        '<span class="cal-val-main tabular">' + escapeHtml(ev.nowcast) + '</span>' +
        (ev.nowcast_updated_at ? '<span class="cal-sub-inline">' + escapeHtml(ev.nowcast_updated_at.slice(5)) + ' 更新</span>' : '') +
        '</div>'
      );
    }
    const anchorCell = anchorLines.length > 0
      ? '<div class="cal-anchor-stack">' + anchorLines.join('') + '</div>'
      : '<span class="cal-muted-hint">' + (isUpcoming ? 'T-7d 窗内自动拉取' : '无公开预期归档') + '</span>';

    let actualCell;
    if (isUpcoming) {
      actualCell = '<span class="status-stamp is-' + (ev.tier === 1 ? 'hot' : 'anchor') + ' tabular">' + escapeHtml(formatCountdown(ms)) + '</span>';
    } else {
      const surpTone = ev.surprise_tone === 'hot' ? 'hot' : (ev.surprise_tone === 'cool' ? 'cool' : 'inline');
      actualCell =
        '<div class="cal-actual-wrap">' +
        '<div class="cal-val-main tabular">' + escapeHtml(ev.actual !== null && ev.actual !== undefined && ev.actual !== '' ? ev.actual : '已发布') + '</div>' +
        (hasSurprise ? '<span class="surprise-pill is-' + surpTone + ' tabular">' + escapeHtml(ev.surprise) + '</span>' : '') +
        '</div>';
    }

    return (
      '<tr class="' + (isUpcoming ? 'cal-row-upcoming ' : '') + (ev.tier === 1 ? 'cal-row-tier1' : '') + '">' +
      '<td class="cal-col-tier"><span class="tier-tag' + (ev.tier === 2 ? ' is-tier2' : '') + '">Tier ' + ev.tier + '</span></td>' +
      '<td class="tabular cal-col-time"><strong>' + escapeHtml(primaryT) + '</strong>' + (secondaryT ? '<span class="cal-sub-time">' + escapeHtml(secondaryT) + '</span>' : '') + '</td>' +
      '<td class="cal-col-ind"><a class="cal-ind-link" href="#' + targetRoute + '">' + escapeHtml(ev.title || ev.indicator) + '</a>' +
      '<span class="cal-sub-time">' +
      (ev.period ? '统计期 ' + escapeHtml(ev.period) : '') +
      (ev.period && ev.source ? ' · ' : '') +
      (ev.source ? escapeHtml(ev.source) : '') +
      '</span></td>' +
      '<td class="cal-col-prev" data-label="前值">' + prevCell + '</td>' +
      '<td class="cal-col-anchor" data-label="预期 / 模型锚">' + anchorCell + '</td>' +
      '<td class="is-num cal-col-actual" data-label="' + (isUpcoming ? '倒计时' : '公布值 · 预期差') + '">' + actualCell + '</td>' +
      '</tr>'
    );
  }

  function renderCalendarTreasurySectionHTML() {
    const mkt = state.data.markets || {};
    const upcoming = (mkt.treasury_plumbing && Array.isArray(mkt.treasury_plumbing.upcoming_auctions))
      ? mkt.treasury_plumbing.upcoming_auctions
      : [];
    return (
      '<section class="editorial-section">' +
      '<div class="section-bar">' +
      '<h3 class="section-title">美债即将发债与结算抽水日（联动财政部管道）</h3>' +
      '<a href="#markets" class="col-link">前往联储·财政与流动性页 →</a>' +
      '</div>' +
      '<div class="data-sheet">' +
      readingGuideHTML('结算抽水日（Issue Date）是国债发行资金真正从银行准备金划入财政部 TGA 的日期，大额附息债与集中短债结算往往带来短期回购资金面扰动。') +
      renderUpcomingAuctionsTableHTML(upcoming) +
      '</div>' +
      '</section>'
    );
  }

  // =========================================================================
  // Router & Global Controls
  // =========================================================================

  function parseRouteFromHash() {
    const raw = (window.location.hash || '').replace(/^#\/?/, '').trim().toLowerCase();
    if (raw === 'markets/speakers') {
      state.pendingAnchor = 'section-fed-speakers';
      if (window.history && typeof window.history.replaceState === 'function') {
        try {
          window.history.replaceState(null, '', '#speakers');
        } catch (_) {}
      }
      return 'speakers';
    }
    if (raw === 'speakers') {
      state.pendingAnchor = null;
      return 'speakers';
    }
    if (raw.includes('/')) {
      const [base, anchor] = raw.split('/');
      if (ROUTES.includes(base)) {
        state.pendingAnchor = anchor || null;
        return base;
      }
    }
    state.pendingAnchor = null;
    return ROUTES.includes(raw) ? raw : DEFAULT_ROUTE;
  }

  function syncNavTabs() {
    document.querySelectorAll('.nav-tab[data-route]').forEach((el) => {
      const active = el.dataset.route === state.route;
      el.classList.toggle('is-active', active);
      el.setAttribute('aria-selected', active ? 'true' : 'false');
    });
  }

  function renderCurrentRoute() {
    C.hideTooltip();
    syncNavTabs();
    const root = document.getElementById('view-root');
    if (!root) return;

    try {
      switch (state.route) {
        case 'markets':
          renderMarketsView(root);
          break;
        case 'desk':
          renderDeskView(root);
          break;
        case 'inflation':
          renderInflationView(root);
          break;
        case 'labor':
          renderLaborView(root);
          break;
        case 'growth':
          renderGrowthView(root);
          break;
        case 'calendar':
          renderCalendarView(root);
          break;
        case 'speakers':
          renderSpeakersView(root);
          break;
        case 'pulse':
        default:
          renderPulseView(root);
          break;
      }
      if (state.pendingAnchor) {
        const anchorId = state.pendingAnchor;
        state.pendingAnchor = null;
        requestAnimationFrame(() => {
          const el = document.getElementById(anchorId);
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
      }
    } catch (err) {
      root.innerHTML =
        '<div class="chart-empty">' +
        '<div class="chart-empty-title">视图渲染遇到异常</div>' +
        '<div class="chart-empty-sub">' + escapeHtml(err && err.message ? err.message : String(err)) + '</div>' +
        '</div>';
    }
  }

  function bindGlobalControls() {
    // Hash routing (also handles same-route sub-anchor jumps like #markets/speakers)
    window.addEventListener('hashchange', () => {
      const next = parseRouteFromHash();
      if (next !== state.route) {
        state.route = next;
        renderCurrentRoute();
        if (!state.pendingAnchor) {
          window.scrollTo({ top: 0, behavior: 'auto' });
        }
      } else if (state.pendingAnchor) {
        const el = document.getElementById(state.pendingAnchor);
        state.pendingAnchor = null;
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });

    // Global time window (3M | 1Y | 3Y | 5Y | MAX)
    const ALLOWED_WINDOWS = ['3M', '1Y', '3Y', '5Y', 'MAX'];
    const winCtrl = document.getElementById('global-window-control');
    if (winCtrl) {
      winCtrl.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-window]');
        if (!btn) return;
        const nextWin = btn.dataset.window;
        if (!ALLOWED_WINDOWS.includes(nextWin)) return;
        state.timeWindow = nextWin;
        winCtrl.querySelectorAll('.seg-btn').forEach((b) => {
          const active = b === btn;
          b.classList.toggle('is-active', active);
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        renderCurrentRoute();
      });
    }

    // Timezone switch
    document.querySelectorAll('.tz-btn[data-tz]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.tz = btn.dataset.tz;
        document.querySelectorAll('.tz-btn[data-tz]').forEach((b) => {
          const active = b === btn;
          b.classList.toggle('is-active', active);
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        renderEventRiskStrip();
        if (state.route === 'calendar' || state.route === 'pulse') {
          renderCurrentRoute();
        }
      });
    });

    // Inline Coverage Drawer toggle
    const covBtn = document.getElementById('btn-toggle-coverage');
    const covDrawer = document.getElementById('coverage-drawer');
    if (covBtn && covDrawer) {
      covBtn.addEventListener('click', () => {
        const nextOpen = covDrawer.hidden;
        covDrawer.hidden = !nextOpen;
        covBtn.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
      });
    }
  }

  async function init() {
    state.route = parseRouteFromHash();
    bindGlobalControls();
    await loadAllData();
    renderShellMeta();
    renderEventRiskStrip();
    renderCurrentRoute();

    // Update Tier 1 countdown every 60s
    if (state.countdownTimer) clearInterval(state.countdownTimer);
    state.countdownTimer = setInterval(renderEventRiskStrip, 60000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
