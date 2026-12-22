/* ==========================================================================
   VIEW 7: Pure-Fact Fed Official Speech Archive, SEP Trajectory & Directives (#speakers)
   Zero bag-of-words pseudo-quant stance scoring · Strict active-only aggregation
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  ICONS,
  readingGuideHTML,
  kpiRibbonItem,
  formatSepRate
} from '../core.js';

const { isNum, toNum, escapeHtml, formatValue } = C;

const TOPIC_FILTERS = [
  { id: 'all', label: '全部议题' },
  { id: '货币政策', label: '货币政策' },
  { id: '通胀', label: '通胀' },
  { id: '就业', label: '就业' },
  { id: '流动性', label: '流动性' },
  { id: '监管', label: '监管' }
];

export function renderSpeakersView(root) {
  const mkt = state.data.markets || {};
  const fomc = mkt.fomc || {};
  const directives = mkt.fed_policy_directives || {};
  const speakersDoc = state.data.speakers || null;

  root.innerHTML =
    '<div class="view-header">' +
    '<div>' +
    '<h2 class="view-title">联储表态与法案</h2>' +
    '<p class="view-lead">纯事实官方讲话档案与 FOMC 点阵图轨迹：直连美联储理事会与纽约联储原文，仅展示官员席位、发言时效、议题标签与原句摘录（已废止词袋伪量化打分），并汇总货币政策与监管法案指令。</p>' +
    '</div>' +
    '</div>' +

    // Quick in-page sub-anchor strip
    '<div class="sub-anchor-bar" id="speakers-anchor-bar" aria-label="板块快速定位">' +
    '<span class="sub-anchor-label">快速跳转</span>' +
    '<button type="button" class="sub-anchor-btn is-highlight" data-jump="section-fed-speakers">官方讲话档案与 SEP 轨迹</button>' +
    '<button type="button" class="sub-anchor-btn" data-jump="sec-directives">官方指令与监管法案</button>' +
    '</div>' +

    // 1. Pure-Fact Official Speech Archive + SEP Trajectory
    '<section class="editorial-section" id="section-fed-speakers">' +
    renderFedSpeakersSectionHTML(speakersDoc, fomc) +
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

  bindSpeakersInteractions(speakersDoc, fomc, directives);
}

function bindSpeakersInteractions(speakersDoc, fomc, directives) {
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
      speakersSec.innerHTML = renderFedSpeakersSectionHTML(speakersDoc, fomc);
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
      const topicBtn = e.target.closest('[data-sp-topic]');
      if (topicBtn) {
        state.speakerTopic = topicBtn.dataset.spTopic;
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

function renderSepTrajectoryStripHTML(fomc) {
  const sepRaw = Array.isArray(fomc && fomc.sep_median) ? fomc.sep_median : [];
  const keyYears = ['2026', '2027', '2028'];
  const pts = keyYears
    .map((yr) => sepRaw.find((p) => String(p.year || p.horizon) === yr))
    .filter(Boolean);
  const vote = fomc && fomc.vote && isNum(fomc.vote.for)
    ? `${fomc.vote.for}–${fomc.vote.against || 0}`
    : null;
  const rangeTxt = (fomc && (fomc.range_text || fomc.target_range)) || null;
  if (pts.length === 0 && !vote) return '';

  const sepCells = pts.map((p) => {
    const val = isNum(p.precise) ? toNum(p.precise) : (isNum(p.median) ? toNum(p.median) : toNum(p.display));
    return (
      '<span class="sep-traj-chip tabular">' +
      '<span class="sep-traj-yr">SEP ' + escapeHtml(String(p.year || p.horizon)) + '</span>' +
      '<strong>' + (isNum(val) ? escapeHtml(formatSepRate(val)) : 'N/A') + '</strong>' +
      '</span>'
    );
  }).join('');

  return (
    '<div class="sep-trajectory-strip">' +
    '<div class="sep-traj-head">' +
    '<span class="kpi-ribbon-label">FOMC 官方硬政策锚（SEP 点阵中位数与最新投票）</span>' +
    (rangeTxt ? '<span class="status-stamp is-anchor tabular">目标区间 ' + escapeHtml(rangeTxt) + '</span>' : '') +
    (vote ? '<span class="status-stamp is-cool tabular">最新决议投票 ' + escapeHtml(vote) + '</span>' : '') +
    '</div>' +
    '<div class="sep-traj-row">' +
    sepCells +
    (fomc && fomc.vote && fomc.vote.note ? '<span class="sep-traj-note">' + escapeHtml(fomc.vote.note) + '</span>' : '') +
    '</div>' +
    '</div>'
  );
}

function renderFedSpeakersSectionHTML(doc, fomc) {
  const sum = (doc && doc.summary) || {};
  const officials = (doc && Array.isArray(doc.officials)) ? doc.officials : [];
  const speeches = (doc && Array.isArray(doc.speeches)) ? doc.speeches : [];
  const activeOfficials = officials.filter((o) => o.is_active_member === true);
  const formerOfficials = officials.filter((o) => o.is_active_member !== true);
  const selectedOff = officials.find((o) => o.id === state.speakerId) || null;

  const activeCnt = isNum(sum.active_officials_count) ? toNum(sum.active_officials_count) : activeOfficials.length;
  const formerCnt = isNum(sum.former_officials_count) ? toNum(sum.former_officials_count) : formerOfficials.length;
  const policy90d = isNum(sum.active_policy_speeches_last_90d) ? toNum(sum.active_policy_speeches_last_90d) : 0;
  const all90d = isNum(sum.active_speeches_last_90d) ? toNum(sum.active_speeches_last_90d) : 0;
  const latestActiveDate = sum.latest_active_speech_date || (doc && doc.meta && doc.meta.as_of_date) || 'N/A';

  return (
    '<div class="section-bar">' +
    '<h3 class="section-title">美联储官员官方讲话档案（纯事实模式）</h3>' +
    '<div class="section-controls">' +
    '<div class="segmented-control" id="speaker-topic-ctrl">' +
    TOPIC_FILTERS.map((f) =>
      '<button type="button" class="seg-btn' + (state.speakerTopic === f.id ? ' is-active' : '') + '" data-sp-topic="' + escapeHtml(f.id) + '">' + escapeHtml(f.label) + '</button>'
    ).join('') +
    '</div>' +
    '<button type="button" class="btn-outline" id="btn-speaker-policy-only">' +
    (state.speakerPolicyOnly ? '显示全部讲话（含非政策）' : '仅看货币政策讲话') +
    '</button>' +
    (selectedOff
      ? '<button type="button" class="btn-outline" id="btn-speaker-reset">清除官员筛选：' + escapeHtml(selectedOff.name_zh) + ' ×</button>'
      : '') +
    '</div>' +
    '</div>' +
    '<div class="data-sheet">' +
    readingGuideHTML('直连 Federal Reserve 与 NY Fed 官方演讲原文。本栏严格采用纯事实档案模式（零词袋鹰鸽打分）：核验每位在任 FOMC 核心/理事的最新政策讲话时效（>90 天标示陈旧）、议题标签与官方原句；卸任官员独立分栏归档，绝不混入在任统计。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem('在任 FOMC 核心/理事', escapeHtml(`${activeCnt} 人`), '严格仅计入在任永久票委', 'anchor') +
    kpiRibbonItem('近 90 天政策讲话', escapeHtml(`${policy90d} 篇`), `在任官员近 90 天共发声 ${all90d} 篇`, 'cool') +
    kpiRibbonItem('最新公开发言日', escapeHtml(latestActiveDate), `在任累计归档 ${sum.active_total_speeches || 0} 篇`, 'anchor') +
    kpiRibbonItem('卸任存档', escapeHtml(`${formerCnt} 人`), '独立分栏，不计入在任统计', 'neutral') +
    '</div>' +
    renderSepTrajectoryStripHTML(fomc) +
    '<div class="speakers-group-head"><span>在任 FOMC 核心与理事（' + activeOfficials.length + ' 人）</span><span class="metric-label-sub">点击任意官员卡片筛选其历史原文</span></div>' +
    '<div id="speakers-matrix-active">' +
    renderSpeakersMatrixHTML(activeOfficials, false) +
    '</div>' +
    (formerOfficials.length > 0
      ? '<div class="speakers-group-head is-former-head"><span>卸任官员历史存档（' + formerOfficials.length + ' 人）</span><span class="metric-label-sub">独立历史参考，不计入上方在任统计</span></div>' +
        '<div id="speakers-matrix-former">' +
        renderSpeakersMatrixHTML(formerOfficials, true) +
        '</div>'
      : '') +
    '<div id="speeches-stream-host" style="margin-top:10px">' +
    renderSpeechesStreamHTML(speeches) +
    '</div>' +
    '<p class="sheet-footnote">口径说明：' + escapeHtml((doc && doc.methodology) || '纯事实官方演讲归档，不生成主观鹰鸽数值打分。') +
    (doc && doc.meta && doc.meta.as_of_date ? ' · 最新收录讲话日期：' + escapeHtml(doc.meta.as_of_date) : '') + '</p>' +
    '</div>'
  );
}

function renderSpeakersMatrixHTML(officials, isFormerSection) {
  if (!Array.isArray(officials) || officials.length === 0) {
    return '<div class="chart-empty"><div class="chart-empty-title">暂无美联储官员讲话数据</div><div class="chart-empty-sub">运行 scripts/fetch_macro.py 生成 data/fed-speakers.json 后自动呈现官方讲话档案。</div></div>';
  }
  return (
    '<div class="speakers-matrix' + (isFormerSection ? ' is-former-grid' : '') + '">' +
    officials.map((o) => {
      const isSel = state.speakerId === o.id;
      const isFormer = isFormerSection || o.is_active_member === false;
      const days = isNum(o.days_since_latest_policy) ? toNum(o.days_since_latest_policy) : null;
      const isStale = !isFormer && Boolean(o.is_stale_speech || (days !== null && days > 90));
      const polDate = o.latest_policy_date || o.latest_date || '—';
      const tagsHtml = (Array.isArray(o.topic_tags) ? o.topic_tags : []).slice(0, 3).map((t) =>
        '<span class="signal-chip">' + escapeHtml(t) + '</span>'
      ).join('');
      const quoteSnippet = o.latest_quote
        ? '<p class="speaker-quote-preview">“' + escapeHtml(String(o.latest_quote).slice(0, 125)) + (String(o.latest_quote).length > 125 ? '…' : '') + '”</p>'
        : '';

      return (
        '<button type="button" class="speaker-card' + (isSel ? ' is-selected' : '') + (isFormer ? ' is-former' : '') + '" data-speaker-id="' + escapeHtml(o.id) + '" aria-pressed="' + (isSel ? 'true' : 'false') + '" title="点击筛选 ' + escapeHtml(o.name_zh) + ' 全部官方讲话">' +
        '<div class="speaker-card-head">' +
        '<span class="speaker-name">' + escapeHtml(o.name_zh) + '</span>' +
        (isFormer
          ? '<span class="speaker-weight-pill is-former">卸任存档</span>'
          : (o.is_core_trio
              ? '<span class="speaker-weight-pill is-chair">核心席位</span>'
              : '<span class="speaker-weight-pill">永久票委</span>')) +
        '</div>' +
        '<div class="speaker-role">' + escapeHtml(o.role_zh || o.role_en || '') + '</div>' +
        '<div class="speaker-badges">' +
        '<span class="status-stamp is-anchor tabular">最新政策讲话 ' + escapeHtml(polDate) + '</span>' +
        (isFormer
          ? '<span class="status-stamp is-neutral">已卸任 · 历史存档</span>'
          : (days !== null
              ? (isStale
                  ? '<span class="status-stamp is-warn tabular">&gt;90天陈旧 · 距今 ' + days + ' 天</span>'
                  : '<span class="status-stamp is-cool tabular">距今 ' + days + ' 天</span>')
              : '<span class="status-stamp is-neutral">暂无政策讲话</span>')) +
        '</div>' +
        (tagsHtml ? '<div class="speech-signals">' + tagsHtml + '</div>' : '') +
        quoteSnippet +
        '<div class="speaker-card-foot tabular">' +
        '<span>近 90 天 ' + escapeHtml(String(o.speeches_last_90d_count || 0)) + ' 篇</span>' +
        '<span>累计 ' + escapeHtml(String(o.speech_count || 0)) + ' 篇 (政策 ' + escapeHtml(String(o.policy_speech_count || 0)) + ')</span>' +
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
    const isPol = sp.is_policy_relevant !== undefined ? Boolean(sp.is_policy_relevant) : Boolean(sp.policy_relevant);
    if (state.speakerPolicyOnly && !isPol) return false;
    if (state.speakerTopic !== 'all') {
      const tags = Array.isArray(sp.topic_tags) ? sp.topic_tags : [];
      if (!tags.includes(state.speakerTopic)) return false;
    }
    return true;
  });
  if (filtered.length === 0) {
    return '<div class="chart-empty"><div class="chart-empty-title">当前筛选条件下暂无匹配讲话</div><div class="chart-empty-sub">可切换议题标签或点击「显示全部讲话（含非政策）」查看该官员所有官方归档。</div></div>';
  }
  const visible = state.speakerShowAll ? filtered : filtered.slice(0, 12);
  const itemsHtml = visible.map((sp) => {
    const isPol = sp.is_policy_relevant !== undefined ? Boolean(sp.is_policy_relevant) : Boolean(sp.policy_relevant);
    const safeUrl = sp.url && /^https?:\/\//i.test(sp.url) ? sp.url : null;
    const quotesHtml = Array.isArray(sp.quotes) && sp.quotes.length > 0
      ? '<blockquote class="speech-quote">' + sp.quotes.slice(0, 2).map((q) => '“' + escapeHtml(q) + '”').join(' ') + '</blockquote>'
      : '';
    const tags = Array.isArray(sp.topic_tags) ? sp.topic_tags : [];
    const chipsHtml = tags.length > 0
      ? '<div class="speech-signals">' +
        tags.map((t) => '<span class="signal-chip">' + escapeHtml(t) + '</span>').join('') +
        '</div>'
      : '';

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
      '<span class="status-stamp is-' + (isPol ? 'anchor' : 'neutral') + '">' + (isPol ? '货币政策相关' : '监管 / 专题') + '</span>' +
      (sp.is_active_member === false ? '<span class="status-stamp is-neutral">卸任存档</span>' : '') +
      '</div>' +
      (sp.digest_zh ? '<p class="directive-summary">' + escapeHtml(sp.digest_zh) + '</p>' : '') +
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
