/* ==========================================================================
   US Macro Desk — ES Modules Entry Coordinator, Shell & Lazy Route Loader
   Pure Native ES Modules · Zero Build · Strict Factual Discipline
   ========================================================================== */

import { hideTooltip, isNum, toNum, escapeHtml } from './charts.js';
import {
  ROUTES,
  DEFAULT_ROUTE,
  ALLOWED_WINDOWS,
  ALLOWED_TZ,
  ROUTE_LABELS,
  ICONS,
  state,
  loadPrefs,
  savePrefs,
  dataLoader,
  renderSourceCard,
  compactEventReading,
  renderTierBadgeHTML,
  getEventTimestampMs,
  formatCountdown,
  getGlobalSevenDayEvents,
  routeForIndicator
} from './core.js';

const ASSET_QS = new URL(import.meta.url).search || '';
const CACHE_RELOAD_KEY = 'macro_desk_cache_reload';
const MODULE_SKEW_ERROR_RE =
  /Importing binding name|does not provide an export|import not found|Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed/i;

function isModuleSkewError(err) {
  const msg = err && err.message ? err.message : String(err || '');
  return MODULE_SKEW_ERROR_RE.test(msg);
}

const VIEW_LOADERS = {
  pulse: () => import(`./views/pulse.js${ASSET_QS}`).then((m) => m.renderPulseView),
  markets: () => import(`./views/markets.js${ASSET_QS}`).then((m) => m.renderMarketsView),
  desk: () => import(`./views/desk.js${ASSET_QS}`).then((m) => m.renderDeskView),
  inflation: () => import(`./views/inflation.js${ASSET_QS}`).then((m) => m.renderInflationView),
  labor: () => import(`./views/labor.js${ASSET_QS}`).then((m) => m.renderLaborView),
  growth: () => import(`./views/growth.js${ASSET_QS}`).then((m) => m.renderGrowthView),
  calendar: () => import(`./views/calendar.js${ASSET_QS}`).then((m) => m.renderCalendarView),
  speakers: () => import(`./views/speakers.js${ASSET_QS}`).then((m) => m.renderSpeakersView)
};

const viewCache = new Map();
const WINDOWED_ROUTES = new Set(['markets', 'desk', 'inflation', 'labor', 'growth']);
let renderSeq = 0;
let idlePrefetchScheduled = false;

async function loadViewRenderer(route) {
  const key = VIEW_LOADERS[route] ? route : DEFAULT_ROUTE;
  if (viewCache.has(key)) return viewCache.get(key);
  const fn = await VIEW_LOADERS[key]();
  viewCache.set(key, fn);
  return fn;
}

function prefetchRouteAssets(route) {
  const key = VIEW_LOADERS[route] ? route : DEFAULT_ROUTE;
  dataLoader.prefetchRoute(key);
  if (!viewCache.has(key)) {
    loadViewRenderer(key).catch(() => null);
  }
}

function scheduleIdlePrefetch() {
  if (idlePrefetchScheduled) return;
  idlePrefetchScheduled = true;
  const run = () => {
    // Silently warm core trader views after initial #pulse render without changing JSON schema
    prefetchRouteAssets('markets');
    prefetchRouteAssets('desk');
  };
  if (typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
    window.requestIdleCallback(run, { timeout: 1200 });
  } else {
    setTimeout(run, 400);
  }
}

// =========================================================================
// Persistent Shell Rendering (Masthead, Coverage Drawer, Event Risk Strip)
// =========================================================================

function datasetFilename(k) {
  if (k === 'markets') return 'markets-liquidity.json';
  if (k === 'desk') return 'desk-vol-positioning.json';
  if (k === 'speakers') return 'fed-speakers.json';
  return k + '.json';
}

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

  if (manifest && manifest.coverage_summary) {
    const cs = manifest.coverage_summary;
    const okCnt = isNum(cs.ok) ? toNum(cs.ok) : 0;
    const partialCnt = isNum(cs.partial) ? toNum(cs.partial) : 0;
    const avail = isNum(cs.available) ? toNum(cs.available) : (isNum(cs.ok) ? okCnt + partialCnt : null);
    const total = isNum(cs.total_series) ? toNum(cs.total_series) : (isNum(cs.total) ? toNum(cs.total) : null);
    const unavail = isNum(cs.unavailable) ? toNum(cs.unavailable) : (avail !== null && total !== null ? total - avail : 0);
    const suffix = partialCnt > 0
      ? ` (${partialCnt} 部分` + (unavail > 0 ? ` · ${unavail} 缺省)` : ')')
      : (unavail > 0 ? ` (${unavail} 缺省)` : '');
    if (covText) covText.textContent = avail !== null && total !== null ? `序列覆盖 ${avail}/${total}${suffix}` : `Schema v${manifest.schema_version || '2'} 已就绪`;
    if (covDot) covDot.className = 'status-dot ' + (unavail === 0 ? 'is-ok' : avail > 0 ? 'is-warn' : 'is-bad');
    if (footerMeta) footerMeta.textContent = `Schema v${manifest.schema_version || '2'} · 生成于 ${String(manifest.generated_at || asOf).slice(0, 16).replace('T', ' ')}`;
  } else {
    const okLoaded = Object.values(state.loadStatus).filter((s) => s && s.ok).length;
    if (covText) covText.textContent = okLoaded > 0 ? `已就绪 (${okLoaded} 份数据包)` : '待合入 v2 数据包';
    if (covDot) covDot.className = 'status-dot is-warn';
  }

  if (covBody) {
    const sources = manifest && manifest.sources ? manifest.sources : null;
    if (Array.isArray(sources) && sources.length > 0) {
      covBody.innerHTML = sources.map((src) =>
        renderSourceCard(src.name || src.id || 'Source', src.status || (src.ok === false ? 'unavailable' : 'ok'), src.note || src.status || '')
      ).join('');
    } else if (sources && typeof sources === 'object') {
      covBody.innerHTML = Object.entries(sources).map(([name, info]) => {
        const st = typeof info === 'string' ? info : (info && info.status) || 'ok';
        const note = typeof info === 'string' ? info : (info && (info.note || info.status)) || 'ok';
        return renderSourceCard(name, st, note);
      }).join('');
    } else {
      covBody.innerHTML = ['manifest', 'overview', 'markets', 'desk', 'inflation', 'labor', 'growth', 'schedule'].map((k) => {
        const st = state.loadStatus[k];
        return renderSourceCard('data/' + datasetFilename(k), !st || st.ok ? 'ok' : 'partial', !st ? '按需懒加载' : (st.ok ? '已加载' : '加载失败 / 待生成'));
      }).join('');
    }
  }

  if (noticeBox && noticeContent) {
    const failedKeys = Object.entries(state.loadStatus).filter(([, st]) => st && !st.ok).map(([k]) => datasetFilename(k));
    if (failedKeys.length > 0) {
      noticeBox.hidden = false;
      noticeContent.innerHTML =
        '<div class="notice-row"><div><span class="notice-badge">数据包加载异常</span>' +
        '部分数据包未能成功读取（<code>' + escapeHtml(failedKeys.join(', ')) + '</code>）。页面已优雅降级展示可用内容，请稍后刷新重试。</div></div>';
    } else if (manifest && manifest.coverage_summary && toNum(manifest.coverage_summary.unavailable) > 0) {
      noticeBox.hidden = false;
      noticeContent.innerHTML =
        '<div class="notice-row"><div><span class="notice-badge">部分序列暂缺</span>' +
        '共有 <strong>' + escapeHtml(manifest.coverage_summary.unavailable) + '</strong> 条序列当前不可用（常见原因：未配置 <code>FRED_API_KEY</code> 或官方接口限流），相关卡片已优雅标记为 <code>N/A</code>，其余官方直连序列正常运行。</div></div>';
    } else {
      noticeBox.hidden = true;
    }
  }
}

function renderEventAnchorChipsHTML(ev) {
  const chips = [
    ['previous', 'is-prev', '官方前值：', '前值'],
    ['consensus', 'is-cons', '一致预期：', '预期'],
    ['nowcast', 'is-nowcast', '克利夫兰联储 Nowcast：', 'Nowcast']
  ]
    .filter(([field]) => ev[field] !== null && ev[field] !== undefined && ev[field] !== '')
    .map(([field, cls, titlePrefix, label]) =>
      '<span class="risk-anchor-chip ' + cls + ' tabular" title="' + titlePrefix + escapeHtml(ev[field]) + '">' +
      '<span class="risk-anchor-k">' + label + '</span> ' + escapeHtml(compactEventReading(ev[field])) + '</span>'
    );
  return chips.length > 0 ? '<div class="risk-anchors">' + chips.join('') + '</div>' : '';
}

function renderEventRiskStrip() {
  const host = document.getElementById('risk-strip-content');
  if (!host) return;
  const { events, isFallback } = getGlobalSevenDayEvents();
  if (events.length === 0) {
    host.innerHTML =
      '<div class="risk-strip-bar">' +
      '<div class="risk-bar-main">' +
      '<span class="risk-window-label">未来 7 天事件</span>' +
      '<span class="risk-times">当前暂无待发布排期</span>' +
      '</div>' +
      '<a href="#calendar" class="risk-cal-link">查看完整日历 ' + ICONS.arrowRight + '</a>' +
      '</div>';
    return;
  }

  const next = events[0];
  const nextMs = getEventTimestampMs(next);
  const nextPending = Number.isFinite(nextMs) && nextMs <= Date.now();
  const expanded = Boolean(state.bannerExpanded);

  const countLabel = isFallback
    ? '<span class="risk-window-label is-fallback">未来 7 天无排期 · 下个核心事件</span>'
    : '<span class="risk-window-label">未来 7 天事件</span>' +
      '<span class="risk-count-badge tabular">' + events.length + ' 项</span>';

  const rowsHtml = events.map((ev) => {
    const ms = getEventTimestampMs(ev);
    const isPending = Number.isFinite(ms) && ms <= Date.now();
    const primaryTime = state.tz === 'ET'
      ? (ev.release_et || ev.release_bjt || '时间待定')
      : (ev.release_bjt || ev.release_et || '时间待定');
    const secondaryTime = state.tz === 'ET' ? ev.release_bjt : ev.release_et;
    const targetRoute = routeForIndicator(ev.indicator || ev.title);
    return (
      '<div class="risk-panel-row' + (ev.tier === 1 ? ' is-tier1' : '') + '" data-banner-event-id="' + escapeHtml(ev.id || '') + '" data-tier="' + escapeHtml(String(ev.tier || 2)) + '">' +
      '<div class="risk-panel-head">' +
      renderTierBadgeHTML(ev.tier) +
      '<a href="#' + escapeHtml(targetRoute) + '" class="risk-panel-title">' + escapeHtml(ev.title || ev.indicator) + '</a>' +
      '<span class="risk-countdown' + (isPending ? ' is-pending' : (ev.tier === 1 ? '' : ' is-tier2')) + ' tabular">' + escapeHtml(formatCountdown(ms)) + '</span>' +
      '</div>' +
      '<div class="risk-panel-meta">' +
      '<span class="risk-times tabular">' + escapeHtml(primaryTime) + (secondaryTime ? '<span class="risk-time-sec"> · ' + escapeHtml(secondaryTime) + '</span>' : '') + '</span>' +
      renderEventAnchorChipsHTML(ev) +
      '</div>' +
      '</div>'
    );
  }).join('');

  host.innerHTML =
    '<div class="risk-strip-bar">' +
    '<div class="risk-bar-main">' +
    '<div class="risk-bar-lead">' + countLabel + '</div>' +
    '<a href="#calendar" class="risk-preview">' +
    renderTierBadgeHTML(next.tier) +
    '<span class="risk-event-name">' + escapeHtml(next.title || next.indicator) + '</span>' +
    '<span class="risk-countdown' + (nextPending ? ' is-pending' : (next.tier === 1 ? '' : ' is-tier2')) + ' tabular" id="risk-strip-cd">' + escapeHtml(formatCountdown(nextMs)) + '</span>' +
    '</a>' +
    '</div>' +
    '<div class="risk-bar-actions">' +
    '<button type="button" class="risk-toggle-btn" id="btn-toggle-risk-banner" aria-expanded="' + (expanded ? 'true' : 'false') + '" aria-controls="risk-banner-panel">' +
    (expanded ? '收起 ▴' : '展开 ▾') +
    '</button>' +
    '</div>' +
    '</div>' +
    '<div class="risk-panel" id="risk-banner-panel"' + (expanded ? '' : ' hidden') + '>' +
    '<div class="risk-panel-list">' + rowsHtml + '</div>' +
    '<div class="risk-panel-foot">' +
    '<span class="risk-panel-note">覆盖未来 7 天全部重要度事件 · 主显时区：' + (state.tz === 'ET' ? '美东 ET' : '北京 BJT') + '</span>' +
    '<a href="#calendar" class="risk-cal-link">查看完整日历 ' + ICONS.arrowRight + '</a>' +
    '</div>' +
    '</div>';
}

// =========================================================================
// Router, Lazy View Loader & Global Controls
// =========================================================================

function parseRouteFromHash() {
  const raw = (window.location.hash || '').replace(/^#\/?/, '').trim().toLowerCase();
  if (raw === 'markets/speakers') {
    state.pendingAnchor = 'section-fed-speakers';
    try { window.history && window.history.replaceState && window.history.replaceState(null, '', '#speakers'); } catch (_) {}
    return 'speakers';
  }
  if (raw === 'speakers') { state.pendingAnchor = null; return 'speakers'; }
  if (raw.includes('/')) {
    const [base, anchor] = raw.split('/');
    if (ROUTES.includes(base)) { state.pendingAnchor = anchor || null; return base; }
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
  const showWindow = WINDOWED_ROUTES.has(state.route);
  const navControls = document.getElementById('nav-window-controls');
  if (navControls) {
    navControls.hidden = !showWindow;
  }
  const winCtrl = document.getElementById('global-window-control');
  if (winCtrl) {
    winCtrl.hidden = !showWindow;
  }
  if (document.body) {
    document.body.dataset.windowedRoute = showWindow ? '1' : '0';
  }
}

function syncNavTabsScrollFade() {
  const wrap = document.getElementById('nav-tabs-wrap');
  const scroller = document.getElementById('nav-tabs');
  if (!wrap || !scroller) return;
  const hasOverflow = scroller.scrollWidth - scroller.clientWidth > 6;
  const atEnd = !hasOverflow || (scroller.scrollLeft + scroller.clientWidth >= scroller.scrollWidth - 4);
  wrap.classList.toggle('has-overflow', hasOverflow);
  wrap.classList.toggle('is-scrolled-end', atEnd);
}

function syncGlobalControlsUI() {
  const winCtrl = document.getElementById('global-window-control');
  if (winCtrl) {
    winCtrl.querySelectorAll('.seg-btn[data-window]').forEach((b) => {
      const active = b.dataset.window === state.timeWindow;
      b.classList.toggle('is-active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }
  document.querySelectorAll('.tz-btn[data-tz]').forEach((b) => {
    const active = b.dataset.tz === state.tz;
    b.classList.toggle('is-active', active);
    b.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

function renderRouteLoadingState(root, route) {
  const label = ROUTE_LABELS[route] || '视图';
  root.innerHTML =
    '<div class="route-loading-state" role="status" aria-live="polite" aria-busy="true">' +
    '<div class="route-loading-head">' +
    '<span class="route-loading-tag">LOADING</span>' +
    '<span>正在按需加载「' + escapeHtml(label) + '」数据包与图表模块…</span>' +
    '</div>' +
    '<div class="loading-skeleton">' +
    '<div class="skel-bar skel-title"></div>' +
    '<div class="skel-grid"><div class="skel-block"></div><div class="skel-block"></div><div class="skel-block"></div><div class="skel-block"></div></div>' +
    '</div></div>';
}

async function renderCurrentRoute() {
  const seq = ++renderSeq;
  const route = state.route;
  hideTooltip();
  syncNavTabs();
  const root = document.getElementById('view-root');
  if (!root) return;

  if (!dataLoader.isRouteReady(route) || !viewCache.has(route)) {
    renderRouteLoadingState(root, route);
  }

  try {
    const [, renderFn] = await Promise.all([
      dataLoader.loadRouteData(route),
      loadViewRenderer(route)
    ]);
    if (seq !== renderSeq) return;

    renderShellMeta();
    renderEventRiskStrip();
    renderFn(root);
    try {
      window.sessionStorage && window.sessionStorage.removeItem(CACHE_RELOAD_KEY);
    } catch (_) {}
    syncNavTabsScrollFade();
    if (route === 'pulse') {
      scheduleIdlePrefetch();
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
    if (seq !== renderSeq) return;
    const errMsg = err && err.message ? err.message : String(err);
    root.innerHTML =
      '<div class="chart-empty">' +
      '<div class="chart-empty-title">视图渲染遇到异常</div>' +
      '<div class="chart-empty-sub">' + escapeHtml(errMsg) + '</div>' +
      '<button type="button" class="btn-outline" id="btn-reload-latest">刷新加载最新版</button>' +
      '</div>';
    const reloadBtn = document.getElementById('btn-reload-latest');
    if (reloadBtn) {
      reloadBtn.addEventListener('click', () => {
        try {
          window.sessionStorage && window.sessionStorage.removeItem(CACHE_RELOAD_KEY);
        } catch (_) {}
        window.location.reload();
      });
    }
    if (isModuleSkewError(err)) {
      let alreadyReloaded = false;
      try {
        alreadyReloaded = Boolean(
          window.sessionStorage && window.sessionStorage.getItem(CACHE_RELOAD_KEY) === '1'
        );
      } catch (_) {}
      if (!alreadyReloaded) {
        try {
          window.sessionStorage && window.sessionStorage.setItem(CACHE_RELOAD_KEY, '1');
        } catch (_) {}
        window.location.reload();
      }
    }
  }
}

function bindGlobalControls() {
  window.addEventListener('hashchange', () => {
    const next = parseRouteFromHash();
    if (next !== state.route) {
      state.route = next;
      renderCurrentRoute();
      if (!state.pendingAnchor) window.scrollTo({ top: 0, behavior: 'auto' });
    } else if (state.pendingAnchor) {
      const el = document.getElementById(state.pendingAnchor);
      state.pendingAnchor = null;
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  });

  const winCtrl = document.getElementById('global-window-control');
  if (winCtrl) {
    winCtrl.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-window]');
      if (!btn || !ALLOWED_WINDOWS.includes(btn.dataset.window)) return;
      state.timeWindow = btn.dataset.window;
      syncGlobalControlsUI();
      savePrefs();
      renderCurrentRoute();
    });
  }

  document.querySelectorAll('.tz-btn[data-tz]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (!ALLOWED_TZ.includes(btn.dataset.tz)) return;
      state.tz = btn.dataset.tz;
      syncGlobalControlsUI();
      savePrefs();
      renderEventRiskStrip();
      if (state.route === 'calendar' || state.route === 'pulse') renderCurrentRoute();
    });
  });

  const covBtn = document.getElementById('btn-toggle-coverage');
  const covDrawer = document.getElementById('coverage-drawer');
  if (covBtn && covDrawer) {
    covBtn.addEventListener('click', () => {
      const nextOpen = covDrawer.hidden;
      covDrawer.hidden = !nextOpen;
      covBtn.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
    });
  }

  const riskStrip = document.getElementById('event-risk-strip');
  if (riskStrip) {
    riskStrip.addEventListener('click', (e) => {
      const toggleBtn = e.target.closest('#btn-toggle-risk-banner');
      if (!toggleBtn) return;
      state.bannerExpanded = !state.bannerExpanded;
      savePrefs();
      renderEventRiskStrip();
    });
  }

  // Hover & keyboard focus prefetch for instant route switching
  document.querySelectorAll('.nav-tab[data-route]').forEach((tab) => {
    const r = tab.dataset.route;
    if (!r) return;
    tab.addEventListener('pointerenter', () => prefetchRouteAssets(r), { passive: true });
    tab.addEventListener('focus', () => prefetchRouteAssets(r), { passive: true });
  });

  // Mobile nav-tabs right-edge fade mask sync
  const navTabs = document.getElementById('nav-tabs');
  if (navTabs) {
    navTabs.addEventListener('scroll', syncNavTabsScrollFade, { passive: true });
  }
  window.addEventListener('resize', syncNavTabsScrollFade, { passive: true });
}

async function init() {
  loadPrefs();
  syncGlobalControlsUI();
  state.route = parseRouteFromHash();
  bindGlobalControls();
  syncNavTabs();

  await dataLoader.loadManifest();
  renderShellMeta();
  await renderCurrentRoute();

  if (state.countdownTimer) clearInterval(state.countdownTimer);
  state.countdownTimer = setInterval(renderEventRiskStrip, 60000);
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
else init();
