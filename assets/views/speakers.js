/* ==========================================================================
   VIEW 7: Fed Speakers & Official Directives (#speakers)
   ========================================================================== */

import * as C from '../charts.js';
import {
  state,
  ICONS,
  readingGuideHTML,
  kpiRibbonItem
} from '../core.js';

const { isNum, normalizeZero, escapeHtml } = C;

export function renderSpeakersView(root) {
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
  const weightedScore = isNum(sum.weighted_stance_score) ? normalizeZero(sum.weighted_stance_score, 2) : avgScore;
  const trioScore = isNum(sum.core_trio_score) ? normalizeZero(sum.core_trio_score, 2) : null;
  const activeCnt = isNum(sum.active_officials_count) ? sum.active_officials_count : officials.filter((o) => o.is_active_member !== false).length;

  const fmtSigned2 = (v) => (v !== null ? ((v > 0 ? '+' : '') + v.toFixed(2)) : 'N/A');
  const scoreTone = (v) => (v === null ? 'neutral' : (v >= 0.25 ? 'hot' : v <= -0.25 ? 'cool' : 'anchor'));
  const scoreDesc = (v) => (v === null ? '' : (v >= 0.75 ? '偏鹰' : v >= 0.25 ? '中性偏鹰' : v <= -0.75 ? '偏鸽' : v <= -0.25 ? '中性偏鸽' : '整体中性'));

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
    readingGuideHTML('直连 Federal Reserve 与 NY Fed 官方讲话库，采用分句级让步降权（0.35×）与 4 词否定窗口过滤量化每场讲话（-2.0 偏鸽至 +2.0 偏鹰）；汇总按公开政策权重加权（主席 3.0× / 副主席与 NY Fed 2.0× / 现任理事 1.5×，前任卸任官员 0.5× 且不污染现任委员会加权分）。') +
    '<div class="kpi-ribbon">' +
    kpiRibbonItem(
      'FOMC 政策加权立场分',
      escapeHtml(fmtSigned2(weightedScore)),
      (weightedScore !== null ? scoreDesc(weightedScore) + ' · ' : '') +
      `现任 ${activeCnt} 位加权` + (avgScore !== null ? ` (等权 ${fmtSigned2(avgScore)})` : ''),
      scoreTone(weightedScore)
    ) +
    kpiRibbonItem(
      '核心三巨头立场',
      escapeHtml(fmtSigned2(trioScore)),
      (trioScore !== null ? scoreDesc(trioScore) + ' · ' : '') + '主席 + 副主席 + NY Fed',
      scoreTone(trioScore)
    ) +
    kpiRibbonItem('鹰 / 中 / 鸽 分布', escapeHtml(`${sum.hawkish_officials || 0} 鹰 · ${sum.neutral_officials || 0} 中 · ${sum.dovish_officials || 0} 鸽`), '按最新政策讲话统计', (sum.hawkish_officials || 0) > (sum.dovish_officials || 0) ? 'hot' : 'cool') +
    kpiRibbonItem('近 18 月官方讲话', escapeHtml(String(sum.total_speeches || speeches.length)) + ' 篇', `覆盖 ${sum.officials_count || officials.length} 位 · 政策主题 ${sum.policy_speeches || 0} 篇`, 'neutral') +
    '</div>' +
    '<div id="speakers-matrix-host">' +
    renderSpeakersMatrixHTML(officials) +
    '</div>' +
    '<div id="speeches-stream-host" style="margin-top:6px">' +
    renderSpeechesStreamHTML(speeches) +
    '</div>' +
    '<p class="sheet-footnote">口径说明：' + escapeHtml((doc && doc.methodology) || '立场与转变基于官方演讲文本分句级否定/转折过滤与政策加权规则自动统计。') +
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
      const weightNum = isNum(o.policy_weight) ? Number(o.policy_weight) : 1.0;
      const isFormer = o.is_active_member === false || weightNum < 1.0;
      const weightCls = isFormer ? 'is-former' : (weightNum >= 2.5 ? 'is-chair' : weightNum >= 2.0 ? 'is-trio' : '');
      const weightLabel = isFormer ? `历史降权 ${weightNum.toFixed(1)}×` : `权重 ${weightNum.toFixed(1)}×`;
      return (
        '<button type="button" class="speaker-card' + (isSel ? ' is-selected' : '') + (isFormer ? ' is-former' : '') + '" data-speaker-id="' + escapeHtml(o.id) + '" aria-pressed="' + (isSel ? 'true' : 'false') + '" title="点击筛选 ' + escapeHtml(o.name_zh) + ' 全部历史讲话">' +
        '<div class="speaker-card-head">' +
        '<span class="speaker-name">' + escapeHtml(o.name_zh) + '</span>' +
        '<span class="speaker-weight-pill ' + weightCls + ' tabular">' + escapeHtml(weightLabel) + '</span>' +
        '</div>' +
        '<div class="speaker-role">' + escapeHtml(o.role_zh || o.role_en || '') + (o.is_core_trio ? ' · 核心三巨头' : '') + '</div>' +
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
