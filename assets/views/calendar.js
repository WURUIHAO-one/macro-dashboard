/* ==========================================================================
   VIEW 6: Catalyst Calendar (#calendar)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  readingGuideHTML,
  renderUpcomingAuctionsTableHTML,
  normalizeScheduleEvents,
  getEventTimestampMs,
  formatCountdown,
  routeForIndicator
} from '../core.js';

const { escapeHtml } = C;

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

export function renderCalendarView(root) {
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
