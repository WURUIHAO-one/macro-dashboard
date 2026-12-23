/* ==========================================================================
   US Macro Desk — Pure Native Responsive SVG Chart Engine (Zero CDN)
   Supports: Line/Area, Dual-Axis, Stacked Bar + Share Line, Bar, Quadrant,
   FOMC Dot Plot, Sparkline, Crosshair Tooltips, Thresholds & Time Windows
   ========================================================================== */

const SVG_NS = 'http://www.w3.org/2000/svg';

  const COLORS = {
    navy: '#1B365D',
    vermilion: '#B83B28',
    pine: '#1F6F54',
    ochre: '#8C6239',
    slate: '#6E675F',
    ink: '#171614',
    ink2: '#4A463F',
    muted: '#665F56',
    rule: '#DCD3C4',
    grid: '#EAE3D7',
    paper: '#FAF7F2',
    surface: '#FFFFFF'
  };

  const TONE_COLOR = {
    hot: COLORS.vermilion,
    danger: COLORS.vermilion,
    alert: COLORS.vermilion,
    cool: COLORS.pine,
    ok: COLORS.pine,
    anchor: COLORS.navy,
    info: COLORS.navy,
    warn: COLORS.ochre,
    neutral: COLORS.slate
  };

  // --- Helpers ---
  function isNum(v) {
    return v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  }

  function toNum(v) {
    return Number(v);
  }

  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function parseDateMs(str) {
    if (!str) return NaN;
    const s = String(str).trim();
    // Support YYYY-MM-DD, YYYY-MM, YYYY-Q1..Q4
    const qMatch = s.match(/^(\d{4})-?Q([1-4])$/i);
    if (qMatch) {
      const yr = Number(qMatch[1]);
      const mo = (Number(qMatch[2]) - 1) * 3 + 2; // end month of quarter
      return Date.UTC(yr, mo, 15);
    }
    if (/^\d{4}-\d{2}$/.test(s)) {
      const [y, m] = s.split('-').map(Number);
      return Date.UTC(y, m - 1, 15);
    }
    const ms = Date.parse(s.length === 10 ? s + 'T00:00:00Z' : s);
    return Number.isFinite(ms) ? ms : NaN;
  }

  function formatShortDate(str, spanYears) {
    if (!str) return '';
    const s = String(str);
    if (/^\d{4}-?Q[1-4]$/i.test(s)) return s;
    const parts = s.split('-');
    if (parts.length >= 2) {
      if (spanYears && spanYears >= 3.5) {
        return parts[0] + '-' + parts[1];
      }
      return parts[0].slice(2) + '/' + parts[1] + (parts[2] && spanYears < 0.7 ? '/' + parts[2].slice(0, 2) : '');
    }
    return s;
  }

  function normalizeZero(val, decimals) {
    const n = toNum(val);
    if (!Number.isFinite(n)) return 0;
    const d = decimals != null && Number.isFinite(Number(decimals))
      ? Math.max(0, Math.min(12, Math.floor(Number(decimals))))
      : 10;
    const factor = Math.pow(10, d);
    const rounded = (n < 0 ? -1 : 1) * Math.round((Math.abs(n) + 1e-12) * factor) / factor;
    if (Math.abs(rounded) < 1e-12 || Object.is(rounded, -0)) return 0;
    return rounded;
  }

  function formatSepRate(val) {
    if (!isNum(val)) return 'N/A';
    const n = normalizeZero(val, 3);
    const thou = Math.round(Math.abs(n) * 1000) % 10;
    const dec = thou !== 0 ? 3 : 2;
    return normalizeZero(n, dec).toFixed(dec) + '%';
  }

  function formatGapBp(val, suffix) {
    if (!isNum(val)) return 'N/A';
    const suf = suffix != null ? String(suffix) : 'bp';
    const n = normalizeZero(val, 1);
    if (n === 0) return '0' + suf;
    const sign = n > 0 ? '+' : '-';
    const absN = Math.abs(n);
    const tenths = Math.round(absN * 10) % 10;
    return sign + (tenths === 0 ? String(Math.round(absN)) : absN.toFixed(1)) + suf;
  }

  function prepareValue(val, unit, decimals) {
    let n = toNum(val);
    let u = unit || '';
    let dec = decimals;
    const isIndexUnit = u === 'index';
    if (u === 'M USD' || u === '$M') {
      if (Math.abs(n) >= 1000000) {
        n = n / 1000000;
        u = '$T';
      } else if (Math.abs(n) >= 1000) {
        n = n / 1000;
        u = '$B';
      } else {
        u = '$M';
      }
    } else if (u === 'T USD') {
      u = '$T';
    } else if (u === 'B USD') {
      u = '$B';
    } else if (u === 'bps') {
      u = 'bp';
    } else if (u === 'USD/bbl') {
      u = '$/bbl';
    } else if (u === 'ratio') {
      u = '';
      if (dec == null) dec = Math.abs(n) < 1 ? 4 : 3;
    } else if (u === 'pts' || u === 'index') {
      u = '';
    }
    const absRaw = Math.abs(n);
    const d = dec != null
      ? dec
      : isIndexUnit
        ? 2
        : (u === '$T' ? 2 : u === '$B' ? (absRaw >= 100 ? 1 : 2) : (u === 'bp' || u === 'K' || u === '千人' || u === '手') ? 0 : (absRaw >= 1000 ? 0 : absRaw >= 100 ? 1 : 2));
    const cleanN = normalizeZero(n, d);
    return { n: cleanN, u, d };
  }

  function formatPrepared(prep, signed) {
    const { n, u, d } = prep;
    const neg = n < 0;
    const absN = Math.abs(n);
    const formatted = absN.toLocaleString('en-US', {
      minimumFractionDigits: d,
      maximumFractionDigits: d
    });
    const signPrefix = neg ? '-' : (signed && n > 0 ? '+' : '');
    if (!u) return signPrefix + formatted;
    if (u === '%' || u === 'pp' || u === 'bp') return signPrefix + formatted + u;
    if (u === '$/bbl') return signPrefix + '$' + formatted + '/bbl';
    if (u === '$') return signPrefix + '$' + formatted;
    if (u === '$T' || u === 'T') return signPrefix + '$' + formatted + 'T';
    if (u === '$B' || u === 'B') return signPrefix + '$' + formatted + 'B';
    if (u === '$M') return signPrefix + '$' + formatted + 'M';
    if (u === 'K' || u === '千人') return signPrefix + formatted + u;
    return signPrefix + formatted + ' ' + u;
  }

  function formatValue(val, unit, decimals) {
    if (!isNum(val)) return 'N/A';
    if (unit === 'contracts_axis') {
      const nRaw = toNum(val);
      const absA = Math.abs(nRaw);
      if (absA >= 1000000) {
        const scaled = normalizeZero(nRaw / 1000000, 1);
        return (scaled < 0 ? '-' : '') + Math.abs(scaled).toFixed(1).replace(/\.0$/, '') + 'M';
      }
      if (absA >= 1000) {
        const scaled = normalizeZero(nRaw / 1000, 0);
        return (scaled < 0 ? '-' : '') + String(Math.abs(scaled)) + 'K';
      }
      const scaled = normalizeZero(nRaw, 0);
      return (scaled < 0 ? '-' : '') + String(Math.abs(scaled));
    }
    return formatPrepared(prepareValue(val, unit, decimals), false);
  }

  function formatSignedDelta(delta, unit, decimals) {
    if (!isNum(delta)) return '';
    const raw = toNum(delta);
    const u = String(unit || '');
    // Sub-$0.1T deltas in Trillions lose precision at 2dp (e.g. +0.015T -> +$0.01T); format cleanly in $B
    if ((u === 'T USD' || u === '$T' || u === 'T') && Math.abs(raw) > 1e-9 && Math.abs(raw) < 0.1) {
      return formatPrepared(prepareValue(raw * 1000, '$B', 1), true);
    }
    return formatPrepared(prepareValue(delta, unit, decimals), true);
  }

  function filterHistoryByWindow(history, windowKey) {
    if (!Array.isArray(history) || history.length === 0) return [];
    const cleaned = history
      .filter((pt) => pt && pt.date && isNum(pt.value))
      .map((pt) => ({
        date: String(pt.date),
        ms: parseDateMs(pt.date),
        value: toNum(pt.value)
      }))
      .filter((pt) => Number.isFinite(pt.ms))
      .sort((a, b) => a.ms - b.ms);

    if (cleaned.length === 0 || !windowKey || windowKey === 'MAX') return cleaned;
    const daysMap = { '3M': 90, '1Y': 365.25, '3Y': 3 * 365.25, '5Y': 5 * 365.25 };
    const days = daysMap[windowKey];
    if (!days) return cleaned;

    const latestMs = cleaned[cleaned.length - 1].ms;
    const cutoff = latestMs - days * 86400 * 1000;
    const sliced = cleaned.filter((pt) => pt.ms >= cutoff);
    const minPts = windowKey === '3M' ? 4 : 2;
    return sliced.length >= minPts ? sliced : cleaned.slice(-Math.min(cleaned.length, 6));
  }

  function niceTicks(minVal, maxVal, targetCount) {
    const count = targetCount || 5;
    if (!Number.isFinite(minVal) || !Number.isFinite(maxVal)) return { min: 0, max: 1, ticks: [0, 0.5, 1] };
    if (minVal === maxVal) {
      const pad = Math.abs(minVal) > 0 ? Math.abs(minVal) * 0.15 : 1;
      minVal -= pad;
      maxVal += pad;
    }
    const rawRange = maxVal - minVal;
    const roughStep = rawRange / Math.max(1, count - 1);
    const mag = Math.pow(10, Math.floor(Math.log10(roughStep)));
    const norm = roughStep / mag;
    let niceStep;
    if (norm <= 1.2) niceStep = 1 * mag;
    else if (norm <= 2.2) niceStep = 2 * mag;
    else if (norm <= 2.8) niceStep = 2.5 * mag;
    else if (norm <= 5.5) niceStep = 5 * mag;
    else niceStep = 10 * mag;

    const niceMin = Math.floor(minVal / niceStep) * niceStep;
    const niceMax = Math.ceil(maxVal / niceStep) * niceStep;
    const ticks = [];
    for (let v = niceMin; v <= niceMax + niceStep * 0.5; v += niceStep) {
      ticks.push(normalizeZero(v, 10));
      if (ticks.length > 12) break;
    }
    return { min: niceMin, max: niceMax, ticks };
  }

  function svgEl(tag, attrs, text) {
    const el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) el.setAttribute(k, String(v));
      }
    }
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function estimateLabelWidth(text) {
    let w = 0;
    for (const ch of String(text || '')) {
      w += ch.charCodeAt(0) > 255 ? 10.5 : 6.2;
    }
    return Math.max(24, w);
  }

  function estimateAxisTickWidth(text) {
    let w = 0;
    for (const ch of String(text || '')) {
      w += ch.charCodeAt(0) > 255 ? 11.0 : 7.0;
    }
    return w;
  }

  function rectIntersectsBox(rx, ry, rw, rh, bx1, by1, bx2, by2, pad) {
    const p = pad || 0;
    return rx < bx2 + p && rx + rw > bx1 - p && ry < by2 + p && ry + rh > by1 - p;
  }

  function segmentIntersectsRect(x1, y1, x2, y2, rx, ry, rw, rh, pad) {
    const p = pad || 0;
    const xmin = rx - p;
    const xmax = rx + rw + p;
    const ymin = ry - p;
    const ymax = ry + rh + p;
    let t0 = 0;
    let t1 = 1;
    const dx = x2 - x1;
    const dy = y2 - y1;
    const checks = [
      [-dx, x1 - xmin],
      [dx, xmax - x1],
      [-dy, y1 - ymin],
      [dy, ymax - y1]
    ];
    for (const [pk, qk] of checks) {
      if (Math.abs(pk) < 1e-9) {
        if (qk < 0) return false;
      } else {
        const r = qk / pk;
        if (pk < 0) {
          if (r > t1) return false;
          if (r > t0) t0 = r;
        } else {
          if (r < t0) return false;
          if (r < t1) t1 = r;
        }
      }
    }
    return t0 <= t1;
  }

  function countPillCollisions(px, py, pw, ph, obstacles, placedRects) {
    let hits = 0;
    if (obstacles && Array.isArray(obstacles.boxes)) {
      for (const b of obstacles.boxes) {
        if (rectIntersectsBox(px, py, pw, ph, b.x1, b.y1, b.x2, b.y2, 3)) {
          hits += 3;
        }
      }
    }
    if (obstacles && Array.isArray(obstacles.segments)) {
      for (const s of obstacles.segments) {
        // Fast AABB reject
        const sx1 = Math.min(s.x1, s.x2);
        const sx2 = Math.max(s.x1, s.x2);
        const sy1 = Math.min(s.y1, s.y2);
        const sy2 = Math.max(s.y1, s.y2);
        if (!rectIntersectsBox(px, py, pw, ph, sx1, sy1, sx2, sy2, 3.5)) continue;
        if (segmentIntersectsRect(s.x1, s.y1, s.x2, s.y2, px, py, pw, ph, 3.5)) {
          hits += 2;
        }
      }
    }
    for (const pr of placedRects || []) {
      if (rectIntersectsBox(px, py, pw, ph, pr.x, pr.y, pr.x + pr.w, pr.y + pr.h, 3)) {
        hits += 10;
      }
    }
    return hits;
  }

  function findBestPillPlacement(lineY, preferLeft, pillW, pillH, padLeft, padTop, plotW, plotH, obstacles, placedRects) {
    const minX = padLeft + 3;
    const maxX = Math.max(minX, padLeft + plotW - pillW - 3);
    const minY = padTop + 2;
    const maxY = Math.max(minY, padTop + plotH - pillH - 2);

    const clampX = (x) => Math.max(minX, Math.min(maxX, x));
    const clampY = (y) => Math.max(minY, Math.min(maxY, y));

    const xRight = maxX;
    const xLeft = minX;
    const primaryXs = preferLeft ? [xLeft, xRight] : [xRight, xLeft];
    const sweepXs = [];
    const steps = 10;
    for (let i = 0; i <= steps; i++) {
      const frac = preferLeft ? (i / steps) : (1 - i / steps);
      sweepXs.push(clampX(minX + frac * (maxX - minX)));
    }

    const yAbove = lineY - pillH - 4;
    const yBelow = lineY + 4;
    const baseYs = [];
    if (yAbove >= minY && yAbove <= maxY) baseYs.push(yAbove);
    if (yBelow >= minY && yBelow <= maxY) baseYs.push(yBelow);
    if (baseYs.length === 0) baseYs.push(clampY(lineY - pillH / 2));

    // Build ordered candidate list: closest to threshold line first, then gentle vertical dodges
    const candidates = [];
    for (const y of baseYs) {
      for (const x of primaryXs) candidates.push({ x, y });
    }
    for (const y of baseYs) {
      for (const x of sweepXs) candidates.push({ x, y });
    }
    const extraOffsets = [-20, 20, -34, 34, -50, 50, -68, 68, -90, 90];
    for (const dy of extraOffsets) {
      const y = clampY(lineY + dy - (dy < 0 ? pillH : 0));
      for (const x of sweepXs) candidates.push({ x, y });
    }
    // Always include top-edge and bottom-edge clear lanes
    for (const y of [minY, maxY]) {
      for (const x of sweepXs) candidates.push({ x, y });
    }

    let best = { x: primaryXs[0], y: baseYs[0], hits: Infinity };
    for (const cand of candidates) {
      const hits = countPillCollisions(cand.x, cand.y, pillW, pillH, obstacles, placedRects);
      if (hits === 0) {
        return { x: cand.x, y: cand.y };
      }
      if (hits < best.hits) {
        best = { x: cand.x, y: cand.y, hits };
      }
    }
    return { x: best.x, y: best.y };
  }

  function buildThresholdLabelsLayer(labels, padLeft, padTop, plotW, plotH, obstacles) {
    const group = svgEl('g', {
      class: 'threshold-labels-top',
      style: 'pointer-events:none'
    });
    if (!Array.isArray(labels) || labels.length === 0) return group;

    const placedRects = [];
    const pillPadX = 4.5;
    const pillH = 16;

    for (const tl of labels) {
      const lineY = tl.lineY != null ? tl.lineY : tl.y;
      const preferLeft = tl.anchor === 'start';
      const estW = estimateLabelWidth(tl.label);
      const pillW = estW + pillPadX * 2;
      const pos = findBestPillPlacement(
        lineY, preferLeft, pillW, pillH, padLeft, padTop, plotW, plotH, obstacles, placedRects
      );
      placedRects.push({ x: pos.x, y: pos.y, w: pillW, h: pillH });

      const textX = pos.x + pillPadX;
      const textY = pos.y + pillH - 4;

      const bgRect = svgEl('rect', {
        class: 'threshold-label-bg',
        x: pos.x.toFixed(1),
        y: pos.y.toFixed(1),
        width: pillW.toFixed(1),
        height: pillH.toFixed(1),
        rx: 2,
        ry: 2,
        fill: '#FAF7F2',
        'fill-opacity': '0.94',
        stroke: '#E5DEC9',
        'stroke-width': '0.6'
      });
      const textEl = svgEl('text', {
        x: textX.toFixed(1),
        y: textY.toFixed(1),
        'text-anchor': 'start',
        fill: tl.col,
        'font-size': 10.5,
        'font-weight': 600,
        class: 'chart-threshold-label',
        'data-line-y': lineY.toFixed(1),
        'data-prefer-left': preferLeft ? '1' : '0',
        'paint-order': 'stroke',
        stroke: '#FAF7F2',
        'stroke-width': '3px',
        'stroke-linejoin': 'round'
      }, tl.label);

      group.appendChild(bgRect);
      group.appendChild(textEl);
    }
    return group;
  }

  function fitThresholdLabelPills(svg, padLeft, padTop, plotW, plotH, obstacles) {
    const group = svg.querySelector('g.threshold-labels-top');
    if (!group) return;
    const texts = group.querySelectorAll('text.chart-threshold-label');
    const bgs = group.querySelectorAll('rect.threshold-label-bg');
    const padX = 4.5;
    const padY = 2;
    const placedRects = [];

    texts.forEach((textEl, idx) => {
      const bgRect = bgs[idx];
      if (!bgRect || typeof textEl.getBBox !== 'function') return;
      try {
        const bb = textEl.getBBox();
        if (!bb || !(bb.width > 0) || !(bb.height > 0)) return;
        const rw = bb.width + padX * 2;
        const rh = bb.height + padY * 2;
        const lineY = Number(textEl.getAttribute('data-line-y') || bb.y);
        const preferLeft = textEl.getAttribute('data-prefer-left') === '1';

        const pos = findBestPillPlacement(
          lineY, preferLeft, rw, rh, padLeft, padTop, plotW, plotH, obstacles, placedRects
        );
        placedRects.push({ x: pos.x, y: pos.y, w: rw, h: rh });

        const dx = (pos.x + padX) - bb.x;
        const dy = (pos.y + padY) - bb.y;
        textEl.setAttribute('x', (Number(textEl.getAttribute('x') || 0) + dx).toFixed(1));
        textEl.setAttribute('y', (Number(textEl.getAttribute('y') || 0) + dy).toFixed(1));

        bgRect.setAttribute('x', pos.x.toFixed(1));
        bgRect.setAttribute('y', pos.y.toFixed(1));
        bgRect.setAttribute('width', rw.toFixed(1));
        bgRect.setAttribute('height', rh.toFixed(1));
      } catch (_) {}
    });
  }

  // --- Fixed Global Tooltip & Touch/Scroll Hover Cleanup Manager ---
  let activeHoverDismiss = null;
  let globalDismissBound = false;

  function getTooltipEl() {
    return document.getElementById('global-chart-tooltip');
  }

  function showTooltip(clientX, clientY, html) {
    const tt = getTooltipEl();
    if (!tt) return;
    tt.innerHTML = html;
    tt.hidden = false;
    const rect = tt.getBoundingClientRect();
    const pad = 14;
    let left = clientX + pad;
    let top = clientY - rect.height / 2;
    if (left + rect.width > window.innerWidth - 10) {
      left = clientX - rect.width - pad;
    }
    if (left < 10) left = 10;
    if (top < 10) top = 10;
    if (top + rect.height > window.innerHeight - 10) {
      top = window.innerHeight - rect.height - 10;
    }
    tt.style.left = Math.round(left) + 'px';
    tt.style.top = Math.round(top) + 'px';
  }

  function hideTooltip() {
    const tt = getTooltipEl();
    if (tt) tt.hidden = true;
  }

  function dismissActiveHover() {
    const fn = activeHoverDismiss;
    activeHoverDismiss = null;
    if (typeof fn === 'function') {
      fn();
    } else {
      hideTooltip();
    }
  }

  function setActiveHoverDismiss(fn) {
    if (activeHoverDismiss && activeHoverDismiss !== fn) {
      const prev = activeHoverDismiss;
      activeHoverDismiss = null;
      prev();
    }
    activeHoverDismiss = fn;
    if (!globalDismissBound && typeof window !== 'undefined') {
      globalDismissBound = true;
      window.addEventListener('scroll', dismissActiveHover, { passive: true, capture: true });
      window.addEventListener('pointercancel', dismissActiveHover, { passive: true });
      window.addEventListener('blur', dismissActiveHover);
    }
  }

  function getEventPoint(ev) {
    if (!ev) return null;
    if (ev.touches && ev.touches.length > 0) {
      return { clientX: ev.touches[0].clientX, clientY: ev.touches[0].clientY };
    }
    if (ev.changedTouches && ev.changedTouches.length > 0) {
      return { clientX: ev.changedTouches[0].clientX, clientY: ev.changedTouches[0].clientY };
    }
    if (typeof ev.clientX === 'number' && typeof ev.clientY === 'number') {
      return { clientX: ev.clientX, clientY: ev.clientY };
    }
    return null;
  }

  function clearStraySelection() {
    if (typeof window === 'undefined' || !window.getSelection) return;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) {
      try { sel.removeAllRanges(); } catch (_) {}
    }
  }

  function guardSvgSelection(svg) {
    svg.addEventListener('selectstart', (e) => e.preventDefault());
    svg.addEventListener('dragstart', (e) => e.preventDefault());
    svg.addEventListener('touchstart', clearStraySelection, { passive: true });
  }

  // --- ResizeObserver Management ---
  const resizeMap = new WeakMap();

  function observeResponsive(container, drawFn) {
    if (resizeMap.has(container)) {
      resizeMap.get(container).disconnect();
    }
    let lastW = Math.round(container.clientWidth || 0);
    drawFn(lastW);
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver((entries) => {
        for (const entry of entries) {
          const w = Math.round(entry.contentRect.width);
          if (w > 40 && Math.abs(w - lastW) >= 4) {
            lastW = w;
            drawFn(w);
          }
        }
      });
      ro.observe(container);
      resizeMap.set(container, ro);
    }
  }

  function renderEmptyState(container, title, subtitle) {
    container.innerHTML =
      '<div class="chart-empty">' +
      '<div class="chart-empty-title">' + escapeHtml(title || '暂无可绘制序列') + '</div>' +
      (subtitle ? '<div class="chart-empty-sub">' + escapeHtml(subtitle) + '</div>' : '') +
      '</div>';
  }

  // =========================================================================
  // 1. Multi-Series / Dual-Axis Line & Area Chart
  // =========================================================================
  function renderLineChart(container, config) {
    const windowKey = config.windowKey || '3Y';
    const hiddenSet = config.hiddenKeys || new Set();
    const rawSeries = (config.series || []).map((s) => ({
      ...s,
      axis: s.axis || 'left',
      points: filterHistoryByWindow(s.data, windowKey)
    }));

    const activeSeries = rawSeries.filter((s) => !hiddenSet.has(s.key) && s.points.length > 0);
    if (activeSeries.length === 0) {
      renderEmptyState(
        container,
        config.emptyTitle || '当前序列暂不可用',
        config.emptySub || '数据源尚未返回历史序列，或全部曲线已隐藏。'
      );
      return;
    }

    const leftSeries = activeSeries.filter((s) => s.axis !== 'right');
    const rightSeries = activeSeries.filter((s) => s.axis === 'right');
    const hasRightAxis = rightSeries.length > 0;
    const thresholds = Array.isArray(config.thresholds) ? config.thresholds : [];

    // Compute X domain
    let xMin = Infinity;
    let xMax = -Infinity;
    for (const s of activeSeries) {
      if (s.points[0].ms < xMin) xMin = s.points[0].ms;
      if (s.points[s.points.length - 1].ms > xMax) xMax = s.points[s.points.length - 1].ms;
    }
    if (xMin === xMax) {
      xMin -= 86400000 * 30;
      xMax += 86400000 * 30;
    }
    const spanYears = (xMax - xMin) / (365.25 * 86400000);

    // Compute Y domains
    function calcAxisDomain(seriesList, axisName) {
      let lo = Infinity;
      let hi = -Infinity;
      for (const s of seriesList) {
        for (const p of s.points) {
          if (p.value < lo) lo = p.value;
          if (p.value > hi) hi = p.value;
        }
      }
      for (const th of thresholds) {
        if ((th.axis || 'left') === axisName && isNum(th.value)) {
          const tv = toNum(th.value);
          if (tv < lo) lo = tv;
          if (tv > hi) hi = tv;
        }
      }
      if (config.includeZero && axisName === 'left') {
        if (0 < lo) lo = 0;
        if (0 > hi) hi = 0;
      }
      const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.1 || 1;
      return niceTicks(lo - pad * 0.5, hi + pad * 0.5, 5);
    }

    const leftDomain = calcAxisDomain(leftSeries.length ? leftSeries : activeSeries, 'left');
    const rightDomain = hasRightAxis ? calcAxisDomain(rightSeries, 'right') : null;

    // Collect union sorted dates for crosshair snap
    const dateMap = new Map();
    for (const s of activeSeries) {
      for (const p of s.points) {
        if (!dateMap.has(p.ms)) dateMap.set(p.ms, p.date);
      }
    }
    const snapDates = Array.from(dateMap.entries())
      .map(([ms, date]) => ({ ms, date }))
      .sort((a, b) => a.ms - b.ms);

    const chartHeight = config.height || 260;

    observeResponsive(container, (measuredW) => {
      const width = Math.max(300, measuredW || 640);
      const height = chartHeight;
      const isNarrow = width < 440;
      const leftUnit = config.leftUnit != null ? config.leftUnit : (leftSeries[0] ? leftSeries[0].unit : '');
      const leftDec = config.leftDecimals != null ? config.leftDecimals : (leftSeries[0] ? leftSeries[0].decimals : undefined);
      const leftAxisUnit = (leftUnit === '$T' || leftUnit === '$B' || leftUnit === '%' || leftUnit === 'pp' || leftUnit === 'bp' || leftUnit === 'bps' || leftUnit === 'contracts_axis' || leftUnit === 'K')
        ? leftUnit
        : (leftUnit === 'USD/bbl' || leftUnit === '$/bbl' ? '$' : '');
      const maxLeftTickW = leftDomain.ticks.reduce(
        (mx, tk) => Math.max(mx, estimateAxisTickWidth(formatValue(tk, leftAxisUnit, leftDec))),
        0
      );
      const padLeft = Math.max(isNarrow ? 44 : 52, Math.min(72, Math.ceil(maxLeftTickW + 14)));
      const padRight = hasRightAxis ? (isNarrow ? 44 : 56) : 16;
      const padTop = 16;
      const padBottom = 28;
      const plotW = Math.max(80, width - padLeft - padRight);
      const plotH = Math.max(80, height - padTop - padBottom);

      const xScale = (ms) => padLeft + ((ms - xMin) / (xMax - xMin)) * plotW;
      const yScaleL = (v) => padTop + plotH - ((v - leftDomain.min) / (leftDomain.max - leftDomain.min)) * plotH;
      const yScaleR = rightDomain
        ? (config.invertRightAxis
            ? (v) => padTop + ((v - rightDomain.min) / (rightDomain.max - rightDomain.min)) * plotH
            : (v) => padTop + plotH - ((v - rightDomain.min) / (rightDomain.max - rightDomain.min)) * plotH)
        : yScaleL;

      const svg = svgEl('svg', {
        class: 'chart-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.ariaLabel || '宏观趋势折线图'
      });
      guardSvgSelection(svg);

      // Grid lines & Left Y labels
      for (const tick of leftDomain.ticks) {
        const y = yScaleL(tick);
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: tick === 0 ? COLORS.rule : COLORS.grid,
          'stroke-width': tick === 0 ? 1.2 : 1
        }));
        svg.appendChild(svgEl('text', {
          x: padLeft - 7,
          y: y + 3.5,
          'text-anchor': 'end',
          fill: COLORS.muted,
          'font-size': 11,
          class: 'tabular'
        }, formatValue(tick, leftAxisUnit, leftDec)));
      }

      // Right Y labels
      if (hasRightAxis && rightDomain) {
        const rightUnit = config.rightUnit != null ? config.rightUnit : (rightSeries[0] ? rightSeries[0].unit : '');
        const rightDec = config.rightDecimals != null ? config.rightDecimals : (rightSeries[0] ? rightSeries[0].decimals : undefined);
        const rColor = rightSeries[0].color || COLORS.ochre;
        for (const tick of rightDomain.ticks) {
          const y = yScaleR(tick);
          if (y < padTop - 2 || y > padTop + plotH + 2) continue;
          svg.appendChild(svgEl('text', {
            x: padLeft + plotW + 7,
            y: y + 3.5,
            'text-anchor': 'start',
            fill: rColor,
            'font-size': 11,
            class: 'tabular'
          }, formatValue(tick, rightUnit === '$T' || rightUnit === '$B' || rightUnit === '%' ? rightUnit : '', rightDec)));
        }
      }

      // X axis ticks (exact sample dates when sparse <= 4 points, else 5 desktop / 3 narrow)
      const tickCnt = isNarrow ? 3 : 5;
      const xTicks = snapDates.length <= 4
        ? snapDates.map((sd) => ({ ms: sd.ms, iso: sd.date }))
        : Array.from({ length: tickCnt }, (_, i) => {
            const frac = tickCnt === 1 ? 0.5 : i / (tickCnt - 1);
            const ms = xMin + frac * (xMax - xMin);
            return { ms, iso: new Date(ms).toISOString().slice(0, 10) };
          });

      xTicks.forEach((tk, i) => {
        const x = xScale(tk.ms);
        svg.appendChild(svgEl('line', {
          x1: x,
          x2: x,
          y1: padTop + plotH,
          y2: padTop + plotH + 4,
          stroke: COLORS.rule,
          'stroke-width': 1
        }));
        svg.appendChild(svgEl('text', {
          x,
          y: height - 7,
          'text-anchor': i === 0 ? 'start' : i === xTicks.length - 1 ? 'end' : 'middle',
          fill: COLORS.muted,
          'font-size': 11,
          class: 'tabular'
        }, formatShortDate(tk.iso, spanYears)));
      });

      // Optional negative shading below zero (yield curve inversion)
      if (config.shadeBelowZero && leftDomain.min < 0 && leftDomain.max > 0) {
        const y0 = yScaleL(0);
        const primary = leftSeries[0];
        if (primary && primary.points.length >= 2) {
          const clipId = 'clip-neg-' + Math.random().toString(36).slice(2, 8);
          const defs = svgEl('defs');
          const clip = svgEl('clipPath', { id: clipId });
          clip.appendChild(svgEl('rect', {
            x: padLeft,
            y: y0,
            width: plotW,
            height: Math.max(0, padTop + plotH - y0)
          }));
          defs.appendChild(clip);
          svg.appendChild(defs);

          let areaD = `M ${xScale(primary.points[0].ms)} ${y0}`;
          for (const p of primary.points) {
            areaD += ` L ${xScale(p.ms)} ${yScaleL(p.value)}`;
          }
          areaD += ` L ${xScale(primary.points[primary.points.length - 1].ms)} ${y0} Z`;
          svg.appendChild(svgEl('path', {
            d: areaD,
            fill: COLORS.vermilion,
            'fill-opacity': 0.13,
            'clip-path': `url(#${clipId})`
          }));
        }
      }

      // Threshold dashed lines (labels deferred after series paths so lines never cut across text)
      const deferredThresholdLabels = [];
      for (const th of thresholds) {
        if (!isNum(th.value)) continue;
        const axis = th.axis || 'left';
        const ys = axis === 'right' ? yScaleR : yScaleL;
        const y = ys(toNum(th.value));
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        const col = TONE_COLOR[th.tone] || COLORS.vermilion;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: col,
          'stroke-width': 1.25,
          'stroke-dasharray': '5 4'
        }));
        if (th.label) {
          const isLeft = th.align === 'left';
          deferredThresholdLabels.push({
            x: isLeft ? padLeft + 6 : padLeft + plotW - 6,
            lineY: y,
            anchor: isLeft ? 'start' : 'end',
            col,
            label: th.label
          });
        }
      }

      // Draw Series Paths & collect line segments/dots as obstacles for threshold pill collision avoidance
      const lineObstacles = { segments: [], boxes: [] };
      for (const s of activeSeries) {
        const ys = s.axis === 'right' ? yScaleR : yScaleL;
        const color = s.color || COLORS.navy;
        const pts = s.points;
        const coords = pts.map((p) => ({ x: xScale(p.ms), y: ys(p.value) }));
        for (let ci = 1; ci < coords.length; ci++) {
          lineObstacles.segments.push({
            x1: coords[ci - 1].x,
            y1: coords[ci - 1].y,
            x2: coords[ci].x,
            y2: coords[ci].y
          });
        }
        const lineD = coords.map((c, idx) => `${idx === 0 ? 'M' : 'L'} ${c.x.toFixed(2)} ${c.y.toFixed(2)}`).join(' ');

        if (s.area && pts.length >= 2) {
          const dom = (s.axis === 'right' && rightDomain) ? rightDomain : leftDomain;
          const baseY = ys(Math.max(dom.min, Math.min(dom.max, 0)));
          const areaD = lineD + ` L ${coords[coords.length - 1].x.toFixed(2)} ${baseY.toFixed(2)} L ${coords[0].x.toFixed(2)} ${baseY.toFixed(2)} Z`;
          const areaAttrs = {
            d: areaD,
            fill: color,
            'fill-opacity': 0.08
          };
          if (config.shadeBelowZero && s.axis !== 'right' && leftDomain.min < 0 && leftDomain.max > 0) {
            const posClipId = 'clip-pos-' + Math.random().toString(36).slice(2, 8);
            const defsPos = svgEl('defs');
            const clipPos = svgEl('clipPath', { id: posClipId });
            clipPos.appendChild(svgEl('rect', {
              x: padLeft,
              y: padTop,
              width: plotW,
              height: Math.max(0, yScaleL(0) - padTop)
            }));
            defsPos.appendChild(clipPos);
            svg.appendChild(defsPos);
            areaAttrs['clip-path'] = `url(#${posClipId})`;
          }
          svg.appendChild(svgEl('path', areaAttrs));
        }

        svg.appendChild(svgEl('path', {
          d: lineD,
          fill: 'none',
          stroke: color,
          'stroke-width': s.width || 2,
          'stroke-dasharray': s.dash || null,
          'stroke-linejoin': 'round',
          'stroke-linecap': 'round'
        }));

        // Draw all point dots when sparse (e.g. 2-point partial H.4.1 series), else latest endpoint dot
        if (pts.length <= 10) {
          for (const c of coords) {
            svg.appendChild(svgEl('circle', {
              cx: c.x,
              cy: c.y,
              r: 4,
              fill: color,
              stroke: COLORS.surface,
              'stroke-width': 1.8
            }));
            lineObstacles.boxes.push({ x1: c.x - 4, y1: c.y - 4, x2: c.x + 4, y2: c.y + 4 });
          }
        } else {
          const lastC = coords[coords.length - 1];
          svg.appendChild(svgEl('circle', {
            cx: lastC.x,
            cy: lastC.y,
            r: 3.2,
            fill: color,
            stroke: COLORS.surface,
            'stroke-width': 1.5
          }));
          lineObstacles.boxes.push({ x1: lastC.x - 4, y1: lastC.y - 4, x2: lastC.x + 4, y2: lastC.y + 4 });
        }
      }

      // Threshold text labels are rendered in a dedicated top-most layer after data paths & dots
      const thresholdTopGroup = deferredThresholdLabels.length > 0
        ? buildThresholdLabelsLayer(deferredThresholdLabels, padLeft, padTop, plotW, plotH, lineObstacles)
        : null;

      // Crosshair hover layer
      const hoverLayer = svgEl('g', { style: 'display:none' });
      const crosshairLine = svgEl('line', {
        x1: padLeft,
        x2: padLeft,
        y1: padTop,
        y2: padTop + plotH,
        stroke: COLORS.ink,
        'stroke-width': 1,
        'stroke-dasharray': '3 3',
        opacity: 0.65
      });
      hoverLayer.appendChild(crosshairLine);

      const dotNodes = activeSeries.map((s) => {
        const c = svgEl('circle', {
          r: 4.5,
          fill: s.color || COLORS.navy,
          stroke: COLORS.surface,
          'stroke-width': 2
        });
        hoverLayer.appendChild(c);
        return c;
      });
      svg.appendChild(hoverLayer);

      // Helper: non-lookahead LOCF — largest index with pts[idx].ms <= targetMs; null if before start
      function findNearest(pts, targetMs) {
        if (!pts || pts.length === 0 || targetMs < pts[0].ms) {
          return { pt: null, prev: null };
        }
        let lo = 0;
        let hi = pts.length - 1;
        while (lo < hi) {
          const mid = (lo + hi + 1) >> 1;
          if (pts[mid].ms <= targetMs) lo = mid;
          else hi = mid - 1;
        }
        return { pt: pts[lo], prev: lo > 0 ? pts[lo - 1] : null };
      }

      const overlay = svgEl('rect', {
        x: padLeft,
        y: padTop,
        width: plotW,
        height: plotH,
        fill: 'transparent',
        style: 'cursor:crosshair'
      });

      function onMove(ev) {
        const ptEv = getEventPoint(ev);
        if (!ptEv) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const clientX = ptEv.clientX;
        const clientY = ptEv.clientY;
        const relX = ((clientX - rect.left) / rect.width) * width;
        const clampedX = Math.max(padLeft, Math.min(padLeft + plotW, relX));
        const targetMs = xMin + ((clampedX - padLeft) / plotW) * (xMax - xMin);

        // Snap to nearest available date
        let snapIdx = 0;
        let bestDiff = Infinity;
        for (let i = 0; i < snapDates.length; i++) {
          const diff = Math.abs(snapDates[i].ms - targetMs);
          if (diff < bestDiff) {
            bestDiff = diff;
            snapIdx = i;
          }
        }
        const snapped = snapDates[snapIdx];
        const sx = xScale(snapped.ms);

        hoverLayer.style.display = '';
        crosshairLine.setAttribute('x1', sx);
        crosshairLine.setAttribute('x2', sx);

        let rowsHtml = '';
        let thresholdHtml = '';

        activeSeries.forEach((s, i) => {
          const { pt, prev } = findNearest(s.points, snapped.ms);
          const ys = s.axis === 'right' ? yScaleR : yScaleL;
          const dot = dotNodes[i];
          if (!pt) {
            dot.style.display = 'none';
            rowsHtml +=
              '<div class="tt-row">' +
              '<span class="tt-label"><span class="tt-dot" style="background:' + (s.color || COLORS.navy) + '"></span>' + escapeHtml(s.name) + '</span>' +
              '<span class="tt-val tabular">—</span>' +
              '</div>';
            return;
          }
          dot.style.display = '';
          dot.setAttribute('cx', xScale(pt.ms));
          dot.setAttribute('cy', ys(pt.value));

          const delta = prev ? pt.value - prev.value : null;
          const dStr = delta !== null ? formatSignedDelta(delta, s.deltaUnit || (s.unit === '%' ? 'pp' : s.unit), s.decimals) : '';
          const obsDateTag = (snapped && pt.date !== snapped.date)
            ? '<span class="tt-delta">(' + escapeHtml(pt.date.slice(0, 7)) + ')</span>'
            : '';
          rowsHtml +=
            '<div class="tt-row">' +
            '<span class="tt-label"><span class="tt-dot" style="background:' + (s.color || COLORS.navy) + '"></span>' + escapeHtml(s.name) + '</span>' +
            '<span class="tt-val tabular">' + escapeHtml(formatValue(pt.value, s.unit, s.decimals)) +
            (dStr ? '<span class="tt-delta">(' + escapeHtml(dStr) + ')</span>' : '') +
            obsDateTag +
            '</span>' +
            '</div>';

          const allowThDiff =
            thresholds.length > 0 &&
            isNum(thresholds[0].value) &&
            (activeSeries.length === 1 || (config.thresholdDiffKey && s.key === config.thresholdDiffKey));
          if (allowThDiff) {
            const diffTh = pt.value - toNum(thresholds[0].value);
            const thUnit = s.unit === '%' ? 'pp' : s.unit;
            thresholdHtml =
              '<div class="tt-threshold tabular">' +
              escapeHtml(thresholds[0].label || '阈值') + ' 偏离：' +
              escapeHtml(formatSignedDelta(diffTh, thUnit, s.decimals)) +
              '</div>';
          }
        });

        const html =
          '<div class="tt-date tabular"><span>' + escapeHtml(snapped.date) + '</span><span>' + escapeHtml(windowKey) + '</span></div>' +
          rowsHtml +
          thresholdHtml;
        setActiveHoverDismiss(onLeave);
        showTooltip(clientX, clientY, html);
      }

      function onLeave() {
        hoverLayer.style.display = 'none';
        if (activeHoverDismiss === onLeave) activeHoverDismiss = null;
        hideTooltip();
      }

      overlay.addEventListener('mousemove', onMove);
      overlay.addEventListener('mouseleave', onLeave);
      overlay.addEventListener('touchstart', onMove, { passive: true });
      overlay.addEventListener('touchmove', onMove, { passive: true });
      overlay.addEventListener('touchend', onLeave, { passive: true });
      overlay.addEventListener('touchcancel', onLeave, { passive: true });
      overlay.addEventListener('pointercancel', onLeave, { passive: true });
      svg.appendChild(overlay);
      if (thresholdTopGroup) {
        svg.appendChild(thresholdTopGroup);
      }

      container.innerHTML = '';
      container.appendChild(svg);
      if (thresholdTopGroup) {
        fitThresholdLabelPills(svg, padLeft, padTop, plotW, plotH, lineObstacles);
      }
    });
  }

  // =========================================================================
  // 2. Bar Chart (Positive/Negative + Optional Real-time Estimate Highlight Bar)
  // =========================================================================
  function renderBarChart(container, config) {
    const windowKey = config.windowKey || '3Y';
    let pts = filterHistoryByWindow(config.data || [], windowKey);
    if (config.highlightPoint && config.highlightPoint.date && isNum(config.highlightPoint.value)) {
      pts = pts.concat([{
        date: String(config.highlightPoint.date),
        ms: parseDateMs(config.highlightPoint.date),
        value: toNum(config.highlightPoint.value),
        isHighlight: true,
        label: config.highlightPoint.label || '实时估算'
      }]);
    }
    if (pts.length === 0) {
      renderEmptyState(container, config.emptyTitle || '暂无柱状序列', config.emptySub);
      return;
    }

    const thresholds = Array.isArray(config.thresholds) ? config.thresholds : [];
    let lo = 0;
    let hi = 0;
    for (const p of pts) {
      if (p.value < lo) lo = p.value;
      if (p.value > hi) hi = p.value;
    }
    for (const th of thresholds) {
      if (isNum(th.value)) {
        const v = toNum(th.value);
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    const pad = (hi - lo) * 0.1 || 1;
    const domain = niceTicks(lo < 0 ? lo - pad * 0.5 : 0, hi > 0 ? hi + pad * 0.5 : 0, 5);
    const chartHeight = config.height || 240;

    observeResponsive(container, (measuredW) => {
      const width = Math.max(300, measuredW || 600);
      const height = chartHeight;
      const isNarrow = width < 440;
      const barAxisUnit = config.unit === '%' ? '%' : '';
      const maxBarTickW = domain.ticks.reduce(
        (mx, tk) => Math.max(mx, estimateAxisTickWidth(formatValue(tk, barAxisUnit, config.decimals))),
        0
      );
      const padLeft = Math.max(isNarrow ? 44 : 52, Math.min(72, Math.ceil(maxBarTickW + 14)));
      const padRight = 14;
      const padTop = 22;
      const padBottom = 28;
      const plotW = Math.max(80, width - padLeft - padRight);
      const plotH = Math.max(80, height - padTop - padBottom);

      const yScale = (v) => padTop + plotH - ((v - domain.min) / (domain.max - domain.min)) * plotH;
      const y0 = yScale(0);
      const step = plotW / pts.length;
      const barW = Math.max(2, Math.min(28, step * 0.72));

      const svg = svgEl('svg', {
        class: 'chart-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.ariaLabel || '宏观柱状图'
      });
      guardSvgSelection(svg);

      for (const tick of domain.ticks) {
        const y = yScale(tick);
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: tick === 0 ? COLORS.ink2 : COLORS.grid,
          'stroke-width': tick === 0 ? 1.2 : 1
        }));
        svg.appendChild(svgEl('text', {
          x: padLeft - 7,
          y: y + 3.5,
          'text-anchor': 'end',
          fill: COLORS.muted,
          'font-size': 11,
          class: 'tabular'
        }, formatValue(tick, config.unit === '%' ? '%' : '', config.decimals)));
      }

      // Thresholds
      const barThresholdLabels = [];
      for (const th of thresholds) {
        if (!isNum(th.value)) continue;
        const y = yScale(toNum(th.value));
        const col = TONE_COLOR[th.tone] || COLORS.vermilion;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: col,
          'stroke-width': 1.25,
          'stroke-dasharray': '5 4'
        }));
        if (th.label) {
          const isLeft = th.align === 'left';
          barThresholdLabels.push({
            x: isLeft ? padLeft + 6 : padLeft + plotW - 6,
            lineY: y,
            anchor: isLeft ? 'start' : 'end',
            col,
            label: th.label
          });
        }
      }

      const barRects = [];
      const barObstacles = { segments: [], boxes: [] };
      pts.forEach((p, idx) => {
        const cx = padLeft + idx * step + step / 2;
        const x = cx - barW / 2;
        const yVal = yScale(p.value);
        const top = Math.min(y0, yVal);
        const h = Math.max(1.5, Math.abs(yVal - y0));
        let fill = p.value >= 0 ? (config.posColor || COLORS.navy) : (config.negColor || COLORS.vermilion);
        if (p.isHighlight) fill = COLORS.ochre;

        const rect = svgEl('rect', {
          x: x.toFixed(2),
          y: top.toFixed(2),
          width: barW.toFixed(2),
          height: h.toFixed(2),
          fill,
          opacity: p.isHighlight ? 0.95 : 0.85,
          rx: 1
        });
        svg.appendChild(rect);
        barRects.push(rect);
        barObstacles.boxes.push({ x1: x, y1: top, x2: x + barW, y2: top + h });

        if (p.isHighlight) {
          const hlLabel = p.label || 'GDPNow';
          const estHLW = estimateLabelWidth(hlLabel);
          const hlX = Math.max(padLeft + estHLW / 2 + 2, Math.min(padLeft + plotW - estHLW / 2 - 2, cx));
          let hlY = Math.max(padTop + 10, top - 7);
          // Avoid colliding with a taller adjacent bar (e.g. mobile Q3 4.3% bar next to Q4 GDPNow 1.47%)
          const hitsBar = (ty) => barObstacles.boxes.some((b) =>
            rectIntersectsBox(hlX - estHLW / 2 - 2, ty - 12, estHLW + 4, 14, b.x1, b.y1, b.x2, b.y2, 1)
          );
          if (hitsBar(hlY)) {
            const colliders = barObstacles.boxes.filter((b) =>
              hlX - estHLW / 2 - 2 < b.x2 + 1 && hlX + estHLW / 2 + 2 > b.x1 - 1
            );
            const minTop = colliders.reduce((mn, b) => Math.min(mn, b.y1), top);
            hlY = Math.max(padTop + 10, minTop - 7);
            svg.appendChild(svgEl('line', {
              x1: cx.toFixed(1),
              x2: cx.toFixed(1),
              y1: (hlY + 3).toFixed(1),
              y2: (top - 2).toFixed(1),
              stroke: COLORS.ochre,
              'stroke-width': 1,
              'stroke-dasharray': '2 2',
              opacity: 0.75
            }));
          }
          svg.appendChild(svgEl('text', {
            x: hlX.toFixed(1),
            y: hlY.toFixed(1),
            'text-anchor': 'middle',
            fill: COLORS.ochre,
            'font-size': 10,
            'font-weight': 700,
            'paint-order': 'stroke',
            stroke: '#FAF7F2',
            'stroke-width': '3px',
            'stroke-linejoin': 'round'
          }, hlLabel));
          barObstacles.boxes.push({
            x1: hlX - estHLW / 2 - 2,
            y1: hlY - 12,
            x2: hlX + estHLW / 2 + 2,
            y2: hlY + 2
          });
        }
      });

      const barThresholdTopGroup = barThresholdLabels.length > 0
        ? buildThresholdLabelsLayer(barThresholdLabels, padLeft, padTop, plotW, plotH, barObstacles)
        : null;

      // X axis labels
      function formatBarDateLabel(dateStr) {
        if (config.xFormat === 'quarter') {
          const s = String(dateStr || '').trim();
          const qm = s.match(/^(\d{4})-?Q([1-4])$/i);
          if (qm) return qm[1].slice(2) + 'Q' + qm[2];
          const dm = s.match(/^(\d{4})-(\d{2})/);
          if (dm) return dm[1].slice(2) + 'Q' + (Math.floor((Number(dm[2]) - 1) / 3) + 1);
        }
        return formatShortDate(dateStr, 2);
      }

      const labelStep = Math.max(1, Math.ceil(pts.length / (width < 440 ? 4 : 6)));
      for (let i = 0; i < pts.length; i += labelStep) {
        const cx = padLeft + i * step + step / 2;
        svg.appendChild(svgEl('text', {
          x: cx,
          y: height - 7,
          'text-anchor': 'middle',
          fill: COLORS.muted,
          'font-size': 10.5,
          class: 'tabular'
        }, formatBarDateLabel(pts[i].date)));
      }

      const hoverBand = svgEl('rect', {
        x: padLeft,
        y: padTop,
        width: step,
        height: plotH,
        fill: COLORS.ink,
        opacity: 0.06,
        style: 'display:none;pointer-events:none'
      });
      svg.appendChild(hoverBand);

      const overlay = svgEl('rect', {
        x: padLeft,
        y: padTop,
        width: plotW,
        height: plotH,
        fill: 'transparent',
        style: 'cursor:crosshair'
      });

      function onMove(ev) {
        const ptEv = getEventPoint(ev);
        if (!ptEv) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const clientX = ptEv.clientX;
        const clientY = ptEv.clientY;
        const relX = ((clientX - rect.left) / rect.width) * width;
        const idx = Math.max(0, Math.min(pts.length - 1, Math.floor((relX - padLeft) / step)));
        const p = pts[idx];
        const prev = idx > 0 ? pts[idx - 1] : null;
        hoverBand.style.display = '';
        hoverBand.setAttribute('x', padLeft + idx * step);

        const dStr = prev ? formatSignedDelta(p.value - prev.value, config.deltaUnit || config.unit, config.decimals) : '';
        const dateDisp = config.xFormat === 'quarter' ? formatBarDateLabel(p.date) + ' (' + p.date + ')' : p.date;
        const html =
          '<div class="tt-date tabular"><span>' + escapeHtml(dateDisp) + '</span>' +
          (p.isHighlight ? '<span>实时估算</span>' : '') + '</div>' +
          '<div class="tt-row">' +
          '<span class="tt-label">' + escapeHtml(p.isHighlight ? (p.label || 'GDPNow') : (config.seriesName || '读数')) + '</span>' +
          '<span class="tt-val tabular">' + escapeHtml(formatValue(p.value, config.unit, config.decimals)) +
          (dStr ? '<span class="tt-delta">(' + escapeHtml(dStr) + ')</span>' : '') +
          '</span></div>';
        setActiveHoverDismiss(onLeave);
        showTooltip(clientX, clientY, html);
      }

      function onLeave() {
        hoverBand.style.display = 'none';
        if (activeHoverDismiss === onLeave) activeHoverDismiss = null;
        hideTooltip();
      }

      overlay.addEventListener('mousemove', onMove);
      overlay.addEventListener('mouseleave', onLeave);
      overlay.addEventListener('touchstart', onMove, { passive: true });
      overlay.addEventListener('touchmove', onMove, { passive: true });
      overlay.addEventListener('touchend', onLeave, { passive: true });
      overlay.addEventListener('touchcancel', onLeave, { passive: true });
      overlay.addEventListener('pointercancel', onLeave, { passive: true });
      svg.appendChild(overlay);
      if (barThresholdTopGroup) {
        svg.appendChild(barThresholdTopGroup);
      }

      container.innerHTML = '';
      container.appendChild(svg);
      if (barThresholdTopGroup) {
        fitThresholdLabelPills(svg, padLeft, padTop, plotW, plotH, barObstacles);
      }
    });
  }

  // =========================================================================
  // 3. Stacked Bar + Share Line Chart (Treasury Monthly Issuance Mix)
  // =========================================================================
  function renderStackedBarChart(container, config) {
    const items = Array.isArray(config.data) ? config.data.filter((d) => d && d.month) : [];
    if (items.length === 0) {
      renderEmptyState(container, config.emptyTitle || '暂无财政发债结构数据', config.emptySub);
      return;
    }

    const normalized = items.map((d) => {
      const bills = isNum(d.bills_b_usd) ? toNum(d.bills_b_usd) : 0;
      const coupons = isNum(d.coupons_b_usd) ? toNum(d.coupons_b_usd) : 0;
      const tips = isNum(d.tips_frn_b_usd) ? toNum(d.tips_frn_b_usd) : 0;
      const total = isNum(d.total_b_usd) ? toNum(d.total_b_usd) : (bills + coupons + tips);
      const share = isNum(d.bills_share_pct)
        ? toNum(d.bills_share_pct)
        : (total > 0 ? (bills / total) * 100 : null);
      return {
        month: String(d.month),
        bills,
        coupons,
        tips,
        total,
        share,
        isMtd: Boolean(d.is_mtd),
        asOfDate: d.as_of_date ? String(d.as_of_date) : ''
      };
    });

    const maxTotal = Math.max(...normalized.map((d) => d.total), 10);
    const leftDomain = niceTicks(0, maxTotal * 1.12, 5);
    const rightDomain = { min: 0, max: 100, ticks: [0, 25, 50, 75, 100] };
    const chartHeight = config.height || 260;

    observeResponsive(container, (measuredW) => {
      const width = Math.max(300, measuredW || 620);
      const height = chartHeight;
      const isNarrow = width < 440;
      const padLeft = isNarrow ? 46 : 54;
      const padRight = isNarrow ? 38 : 44;
      const padTop = 16;
      const padBottom = 28;
      const plotW = Math.max(80, width - padLeft - padRight);
      const plotH = Math.max(80, height - padTop - padBottom);

      const yScaleL = (v) => padTop + plotH - ((v - leftDomain.min) / (leftDomain.max - leftDomain.min)) * plotH;
      const yScaleR = (v) => padTop + plotH - ((v - rightDomain.min) / (rightDomain.max - rightDomain.min)) * plotH;
      const step = plotW / normalized.length;
      const barW = Math.max(6, Math.min(34, step * 0.64));

      const svg = svgEl('svg', {
        class: 'chart-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.ariaLabel || '财政部月度发债结构堆叠图'
      });
      guardSvgSelection(svg);

      // Left axis grid + ticks ($B)
      for (const tick of leftDomain.ticks) {
        const y = yScaleL(tick);
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: tick === 0 ? COLORS.rule : COLORS.grid,
          'stroke-width': 1
        }));
        svg.appendChild(svgEl('text', {
          x: padLeft - 6,
          y: y + 3.5,
          'text-anchor': 'end',
          fill: COLORS.muted,
          'font-size': 10.5,
          class: 'tabular'
        }, '$' + Math.round(tick) + 'B'));
      }

      // Right axis ticks (Bills Share %)
      for (const tick of rightDomain.ticks) {
        const y = yScaleR(tick);
        svg.appendChild(svgEl('text', {
          x: padLeft + plotW + 6,
          y: y + 3.5,
          'text-anchor': 'start',
          fill: COLORS.vermilion,
          'font-size': 10.5,
          class: 'tabular'
        }, tick + '%'));
      }

      // Stacked bars
      const sharePts = [];
      normalized.forEach((d, idx) => {
        const cx = padLeft + idx * step + step / 2;
        const x = cx - barW / 2;
        let acc = 0;
        const segs = [
          { val: d.bills, color: COLORS.navy },
          { val: d.coupons, color: COLORS.ochre },
          { val: d.tips, color: COLORS.pine }
        ];
        for (const seg of segs) {
          if (seg.val <= 0) continue;
          const yBot = yScaleL(acc);
          const yTop = yScaleL(acc + seg.val);
          svg.appendChild(svgEl('rect', {
            x: x.toFixed(2),
            y: yTop.toFixed(2),
            width: barW.toFixed(2),
            height: Math.max(1, yBot - yTop).toFixed(2),
            fill: seg.color,
            opacity: d.isMtd ? 0.42 : 0.88
          }));
          acc += seg.val;
        }
        if (d.isMtd && acc > 0) {
          const yBotAll = yScaleL(0);
          const yTopAll = yScaleL(acc);
          svg.appendChild(svgEl('rect', {
            x: x.toFixed(2),
            y: yTopAll.toFixed(2),
            width: barW.toFixed(2),
            height: Math.max(1, yBotAll - yTopAll).toFixed(2),
            fill: 'none',
            stroke: COLORS.ink2,
            'stroke-width': 1.25,
            'stroke-dasharray': '3 2',
            class: 'mtd-bar-outline'
          }));
        }
        if (isNum(d.share)) {
          sharePts.push({ cx, y: yScaleR(d.share), share: d.share });
        }
      });

      // Overlay Bills Share % Line
      if (sharePts.length >= 2) {
        const dPath = sharePts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.cx.toFixed(2)} ${p.y.toFixed(2)}`).join(' ');
        svg.appendChild(svgEl('path', {
          d: dPath,
          fill: 'none',
          stroke: COLORS.vermilion,
          'stroke-width': 2,
          'stroke-linejoin': 'round'
        }));
        for (const p of sharePts) {
          svg.appendChild(svgEl('circle', {
            cx: p.cx,
            cy: p.y,
            r: 3,
            fill: COLORS.vermilion,
            stroke: COLORS.surface,
            'stroke-width': 1.4
          }));
        }
      }

      // X axis month labels (ensure MTD bar is explicitly tagged)
      const labelStep = Math.max(1, Math.ceil(normalized.length / (isNarrow ? 4 : 7)));
      const labelIndices = [];
      for (let i = 0; i < normalized.length; i += labelStep) {
        labelIndices.push(i);
      }
      const lastIdx = normalized.length - 1;
      if (normalized[lastIdx] && normalized[lastIdx].isMtd && !labelIndices.includes(lastIdx)) {
        if (labelIndices.length > 0 && lastIdx - labelIndices[labelIndices.length - 1] < Math.max(1.5, labelStep * 0.7)) {
          labelIndices[labelIndices.length - 1] = lastIdx;
        } else {
          labelIndices.push(lastIdx);
        }
      }
      for (const i of labelIndices) {
        const item = normalized[i];
        const cx = padLeft + i * step + step / 2;
        const isLastMtd = i === lastIdx && item.isMtd;
        const lbl = item.month.slice(2) + (item.isMtd ? ' (MTD)' : '');
        svg.appendChild(svgEl('text', {
          x: isLastMtd ? Math.min(padLeft + plotW + 12, cx + barW / 2) : cx,
          y: height - 7,
          'text-anchor': isLastMtd ? 'end' : 'middle',
          fill: item.isMtd ? COLORS.ink2 : COLORS.muted,
          'font-size': 10.5,
          'font-weight': item.isMtd ? 600 : null,
          class: 'tabular'
        }, lbl));
      }

      const hoverBand = svgEl('rect', {
        x: padLeft,
        y: padTop,
        width: step,
        height: plotH,
        fill: COLORS.ink,
        opacity: 0.06,
        style: 'display:none;pointer-events:none'
      });
      svg.appendChild(hoverBand);

      const overlay = svgEl('rect', {
        x: padLeft,
        y: padTop,
        width: plotW,
        height: plotH,
        fill: 'transparent',
        style: 'cursor:crosshair'
      });

      function onMove(ev) {
        const ptEv = getEventPoint(ev);
        if (!ptEv) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const clientX = ptEv.clientX;
        const clientY = ptEv.clientY;
        const relX = ((clientX - rect.left) / rect.width) * width;
        const idx = Math.max(0, Math.min(normalized.length - 1, Math.floor((relX - padLeft) / step)));
        const d = normalized[idx];
        hoverBand.style.display = '';
        hoverBand.setAttribute('x', padLeft + idx * step);

        const dateHead = d.isMtd
          ? d.month.slice(2) + ' (MTD' + (d.asOfDate ? ' · 截至 ' + d.asOfDate.slice(5) : '') + ')'
          : d.month;
        const totalLabel = d.isMtd ? '月内已结算 ' : '总发行 ';
        const html =
          '<div class="tt-date tabular"><span>' + escapeHtml(dateHead) + '</span><span>' + totalLabel + formatValue(d.total, '$B', 0) + '</span></div>' +
          '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + COLORS.navy + '"></span>短债 Bills</span><span class="tt-val tabular">' + formatValue(d.bills, '$B', 0) + '</span></div>' +
          '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + COLORS.ochre + '"></span>中长债 Notes/Bonds</span><span class="tt-val tabular">' + formatValue(d.coupons, '$B', 0) + '</span></div>' +
          '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + COLORS.pine + '"></span>TIPS / FRN</span><span class="tt-val tabular">' + formatValue(d.tips, '$B', 0) + '</span></div>' +
          (isNum(d.share)
            ? '<div class="tt-threshold tabular">短债占比 Bills Share：' + formatValue(d.share, '%', 1) + '</div>'
            : '');
        setActiveHoverDismiss(onLeave);
        showTooltip(clientX, clientY, html);
      }

      function onLeave() {
        hoverBand.style.display = 'none';
        if (activeHoverDismiss === onLeave) activeHoverDismiss = null;
        hideTooltip();
      }

      overlay.addEventListener('mousemove', onMove);
      overlay.addEventListener('mouseleave', onLeave);
      overlay.addEventListener('touchstart', onMove, { passive: true });
      overlay.addEventListener('touchmove', onMove, { passive: true });
      overlay.addEventListener('touchend', onLeave, { passive: true });
      overlay.addEventListener('touchcancel', onLeave, { passive: true });
      overlay.addEventListener('pointercancel', onLeave, { passive: true });
      svg.appendChild(overlay);

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  // =========================================================================
  // 4. Growth × Inflation 4-Quadrant Regime Trajectory SVG
  // =========================================================================
  function renderQuadrantChart(container, config) {
    const rawTrail = Array.isArray(config.trajectory) ? config.trajectory : [];
    const trail = rawTrail
      .filter((p) => p && isNum(p.x) && isNum(p.y))
      .map((p) => ({
        date: String(p.date || p.period || ''),
        x: toNum(p.x),
        y: toNum(p.y),
        quadrant: p.quadrant || p.label || ''
      }));

    if (trail.length === 0) {
      renderEmptyState(
        container,
        '四象限坐标轨迹待数据就绪',
        '合入 Schema v2 overview.json 后将自动绘制近 6 期增长 × 通胀迁移路径。'
      );
      return;
    }

    // Symmetric domain around 0 with Y horizontal cutoff aligned to backend inf_score >= 20 (2.40% core inflation)
    const yCut = isNum(config.yThreshold) ? toNum(config.yThreshold) : 20;
    let maxAbsX = 1.5;
    let maxAbsY = 1.5;
    for (const p of trail) {
      if (Math.abs(p.x) > maxAbsX) maxAbsX = Math.abs(p.x);
      if (Math.abs(p.y) > maxAbsY) maxAbsY = Math.abs(p.y);
    }
    const boundX = Math.ceil(maxAbsX * 1.35 * 2) / 2;
    const boundY = Math.max(Math.abs(yCut) + 30, Math.ceil(maxAbsY * 1.55 * 2) / 2);

    observeResponsive(container, (measuredW) => {
      const width = Math.max(290, measuredW || 520);
      const height = Math.min(340, Math.max(270, Math.round(width * 0.62)));
      const padL = 36;
      const padR = 24;
      const padT = 24;
      const padB = 32;
      const plotW = width - padL - padR;
      const plotH = height - padT - padB;

      const xScale = (v) => padL + ((v + boundX) / (2 * boundX)) * plotW;
      const yScale = (v) => padT + plotH - ((v + boundY) / (2 * boundY)) * plotH;
      const cx0 = xScale(0);
      const cy0 = yScale(yCut);

      const svg = svgEl('svg', {
        class: 'chart-svg quadrant-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': '美国宏观增长与通胀四象限迁移轨迹图'
      });
      guardSvgSelection(svg);

      // Subtle quadrant background fills
      const quads = [
        // Top-Left: Stagflation
        { x: padL, y: padT, w: cx0 - padL, h: cy0 - padT, fill: '#B83B28', op: 0.055, title: '滞胀 Stagflation', sub: '增长放缓 · 通胀偏热', tx: padL + 10, ty: padT + 18, anchor: 'start', col: COLORS.vermilion },
        // Top-Right: Reflation
        { x: cx0, y: padT, w: padL + plotW - cx0, h: cy0 - padT, fill: '#8C6239', op: 0.055, title: '再通胀 Reflation', sub: '增长扩张 · 通胀上行', tx: padL + plotW - 10, ty: padT + 18, anchor: 'end', col: COLORS.ochre },
        // Bottom-Right: Goldilocks
        { x: cx0, y: cy0, w: padL + plotW - cx0, h: padT + plotH - cy0, fill: '#1F6F54', op: 0.055, title: '金发姑娘 Goldilocks', sub: '增长扩张 · 通胀温和', tx: padL + plotW - 10, ty: padT + plotH - 22, anchor: 'end', col: COLORS.pine },
        // Bottom-Left: Contraction
        { x: padL, y: cy0, w: cx0 - padL, h: padT + plotH - cy0, fill: '#1B365D', op: 0.05, title: '收缩 Contraction', sub: '增长放缓 · 通胀回落', tx: padL + 10, ty: padT + plotH - 22, anchor: 'start', col: COLORS.navy }
      ];

      for (const q of quads) {
        svg.appendChild(svgEl('rect', {
          x: q.x, y: q.y, width: q.w, height: q.h,
          fill: q.fill, 'fill-opacity': q.op
        }));
        svg.appendChild(svgEl('text', {
          x: q.tx, y: q.ty, 'text-anchor': q.anchor,
          fill: q.col, 'font-size': 11.5, 'font-weight': 700
        }, q.title));
        svg.appendChild(svgEl('text', {
          x: q.tx, y: q.ty + 14, 'text-anchor': q.anchor,
          fill: COLORS.muted, 'font-size': 10
        }, q.sub));
      }

      // Outer border & Center crosshairs
      svg.appendChild(svgEl('rect', {
        x: padL, y: padT, width: plotW, height: plotH,
        fill: 'none', stroke: COLORS.rule, 'stroke-width': 1
      }));
      svg.appendChild(svgEl('line', {
        x1: padL, x2: padL + plotW, y1: cy0, y2: cy0,
        stroke: COLORS.ink2, 'stroke-width': 1, 'stroke-dasharray': '4 3', opacity: 0.65,
        'data-quadrant-ycut': String(yCut)
      }));
      svg.appendChild(svgEl('text', {
        x: padL + 6, y: cy0 - 4, 'text-anchor': 'start',
        fill: COLORS.muted, 'font-size': 9.5, class: 'tabular'
      }, `I = +${yCut} (2.4% 门槛)`));
      svg.appendChild(svgEl('line', {
        x1: cx0, x2: cx0, y1: padT, y2: padT + plotH,
        stroke: COLORS.ink2, 'stroke-width': 1, 'stroke-dasharray': '4 3', opacity: 0.65
      }));

      // Axis direction captions
      svg.appendChild(svgEl('text', {
        x: padL + plotW, y: height - 8, 'text-anchor': 'end',
        fill: COLORS.muted, 'font-size': 10.5
      }, '增长动量扩张 →'));
      svg.appendChild(svgEl('text', {
        x: padL, y: height - 8, 'text-anchor': 'start',
        fill: COLORS.muted, 'font-size': 10.5
      }, '← 增长放缓'));
      svg.appendChild(svgEl('text', {
        x: padL + 4, y: padT - 7, 'text-anchor': 'start',
        fill: COLORS.muted, 'font-size': 10.5
      }, '↑ 通胀压力偏热'));

      // Arrow marker definition
      const defs = svgEl('defs');
      const markerId = 'q-arrow-' + Math.random().toString(36).slice(2, 7);
      const marker = svgEl('marker', {
        id: markerId, viewBox: '0 0 10 10', refX: 8, refY: 5,
        markerWidth: 6, markerHeight: 6, orient: 'auto-start-reverse'
      });
      marker.appendChild(svgEl('path', { d: 'M 1 2 L 8 5 L 1 8 z', fill: COLORS.navy }));
      defs.appendChild(marker);
      svg.appendChild(defs);

      // Trajectory segments with progressive opacity
      for (let i = 0; i < trail.length - 1; i++) {
        const a = trail[i];
        const b = trail[i + 1];
        const isLast = i === trail.length - 2;
        const opacity = 0.28 + ((i + 1) / trail.length) * 0.68;
        svg.appendChild(svgEl('line', {
          x1: xScale(a.x),
          y1: yScale(a.y),
          x2: xScale(b.x),
          y2: yScale(b.y),
          stroke: COLORS.navy,
          'stroke-width': isLast ? 2.4 : 1.8,
          opacity: opacity.toFixed(2),
          'marker-end': isLast ? `url(#${markerId})` : null
        }));
      }

      // Trajectory nodes
      trail.forEach((p, idx) => {
        const isCurrent = idx === trail.length - 1;
        const px = xScale(p.x);
        const py = yScale(p.y);

        if (isCurrent) {
          svg.appendChild(svgEl('circle', {
            cx: px, cy: py, r: 10,
            fill: COLORS.navy, 'fill-opacity': 0.14
          }));
        }

        const node = svgEl('circle', {
          cx: px,
          cy: py,
          r: isCurrent ? 5.5 : 3.8,
          fill: isCurrent ? COLORS.navy : COLORS.surface,
          stroke: COLORS.navy,
          'stroke-width': isCurrent ? 2 : 1.6,
          style: 'cursor:pointer'
        });

        const onNodeHover = (ev) => {
          const ptEv = getEventPoint(ev);
          if (!ptEv) return;
          const html =
            '<div class="tt-date tabular"><span>' + escapeHtml(p.date || ('期数 ' + (idx + 1))) + '</span>' +
            (isCurrent ? '<span>当前坐标</span>' : '<span>历史轨迹</span>') + '</div>' +
            (p.quadrant ? '<div class="tt-row"><span class="tt-label">象限归类</span><span class="tt-val">' + escapeHtml(p.quadrant) + '</span></div>' : '') +
            '<div class="tt-row"><span class="tt-label">增长坐标 (X)</span><span class="tt-val tabular">' + formatSignedDelta(p.x, '', 2) + '</span></div>' +
            '<div class="tt-row"><span class="tt-label">通胀坐标 (Y)</span><span class="tt-val tabular">' + formatSignedDelta(p.y, '', 2) + '</span></div>';
          setActiveHoverDismiss(hideTooltip);
          showTooltip(ptEv.clientX, ptEv.clientY, html);
        };
        node.addEventListener('mousemove', onNodeHover);
        node.addEventListener('mouseleave', hideTooltip);
        node.addEventListener('touchstart', onNodeHover, { passive: true });
        node.addEventListener('touchend', hideTooltip, { passive: true });
        node.addEventListener('touchcancel', hideTooltip, { passive: true });
        node.addEventListener('pointercancel', hideTooltip, { passive: true });
        svg.appendChild(node);

        if (isCurrent || idx === 0) {
          const nearTopHeader = py < padT + 56;
          const nearBottomHeader = py > padT + plotH - 42;
          const lblY = nearTopHeader ? (py + 18) : (nearBottomHeader ? (py - 12) : (py - 9));
          const lblX = px + (px > cx0 ? -8 : 8);
          svg.appendChild(svgEl('text', {
            x: lblX.toFixed(1),
            y: lblY.toFixed(1),
            'text-anchor': px > cx0 ? 'end' : 'start',
            fill: isCurrent ? COLORS.ink : COLORS.muted,
            'font-size': isCurrent ? 11 : 10,
            'font-weight': isCurrent ? 700 : 500,
            class: 'tabular',
            'paint-order': 'stroke',
            stroke: '#FAF7F2',
            'stroke-width': '3.2px',
            'stroke-linejoin': 'round'
          }, isCurrent ? (p.date ? '当前 ' + p.date : '当前') : p.date));
        }
      });

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  // =========================================================================
  // 5. FOMC Policy Path / SEP Dot Plot SVG (+ v4.0 Market Implied Overlay)
  // =========================================================================
  function renderDotPlotChart(container, config) {
    const pts = Array.isArray(config.points)
      ? config.points.filter((p) => p && isNum(p.median))
      : [];
    if (pts.length === 0) {
      renderEmptyState(container, 'SEP 利率路径暂缺', '待 FOMC 经济预测摘要数据更新。');
      return;
    }

    const rawOverlay = Array.isArray(config.marketOverlay) ? config.marketOverlay : [];
    const overlayByHorizon = new Map();
    for (const o of rawOverlay) {
      if (o && o.horizon && isNum(o.rate)) {
        overlayByHorizon.set(String(o.horizon), {
          horizon: String(o.horizon),
          rate: toNum(o.rate),
          label: o.label || '市场隐含',
          contract: o.contract || '',
          instrumentType: o.instrument_type || '',
          fallback: Boolean(o.fallback)
        });
      }
    }

    const vals = [];
    for (const p of pts) {
      vals.push(toNum(p.median));
      if (isNum(p.prior_median)) vals.push(toNum(p.prior_median));
      const ov = overlayByHorizon.get(String(p.horizon));
      if (ov) vals.push(ov.rate);
    }
    const domain = niceTicks(Math.min(...vals) - 0.35, Math.max(...vals) + 0.4, 4);

    observeResponsive(container, (measuredW) => {
      const width = Math.max(260, measuredW || 460);
      const isNarrow = width < 400;
      const height = 176;
      const padL = 42;
      const padR = 22;
      const padT = 24;
      const padB = 26;
      const plotW = width - padL - padR;
      const plotH = height - padT - padB;
      const xInset = isNarrow ? 20 : 24;
      const innerW = Math.max(40, plotW - xInset * 2);

      const yScale = (v) => padT + plotH - ((v - domain.min) / (domain.max - domain.min)) * plotH;
      const step = pts.length > 1 ? innerW / (pts.length - 1) : 0;
      const xOf = (i) => (pts.length === 1 ? padL + plotW / 2 : padL + xInset + i * step);

      const svg = svgEl('svg', {
        class: 'chart-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': 'FOMC 点阵图利率路径中位数与市场隐含路径'
      });
      guardSvgSelection(svg);

      for (const tick of domain.ticks) {
        const y = yScale(tick);
        svg.appendChild(svgEl('line', {
          x1: padL, x2: padL + plotW, y1: y, y2: y,
          stroke: COLORS.grid, 'stroke-width': 1
        }));
        svg.appendChild(svgEl('text', {
          x: padL - 6, y: y + 3.5, 'text-anchor': 'end',
          fill: COLORS.muted, 'font-size': 10.5, class: 'tabular'
        }, formatValue(tick, '%', 1)));
      }

      // Prior SEP dashed line (if present)
      const priorPts = pts.map((p, i) => (isNum(p.prior_median) ? { x: xOf(i), y: yScale(toNum(p.prior_median)) } : null)).filter(Boolean);
      if (priorPts.length >= 2) {
        svg.appendChild(svgEl('path', {
          d: priorPts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' '),
          fill: 'none', stroke: COLORS.slate, 'stroke-width': 1.4, 'stroke-dasharray': '3 3', opacity: 0.75
        }));
      }

      // Current SEP line
      if (pts.length >= 2) {
        svg.appendChild(svgEl('path', {
          d: pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i)} ${yScale(toNum(p.median))}`).join(' '),
          fill: 'none', stroke: COLORS.navy, 'stroke-width': 2.2
        }));
      }

      // Market Implied Path dashed curve overlay (v4.0: ZQ Futures primary / Treasury Forward fallback)
      const mktPts = pts
        .map((p, i) => {
          const ov = overlayByHorizon.get(String(p.horizon));
          return ov ? { x: xOf(i), y: yScale(ov.rate), ...ov, sep: toNum(p.median) } : null;
        })
        .filter(Boolean);
      if (mktPts.length >= 2) {
        svg.appendChild(svgEl('path', {
          d: mktPts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' '),
          fill: 'none', stroke: COLORS.ochre, 'stroke-width': 2.1, 'stroke-dasharray': '5 3'
        }));
      }

      pts.forEach((p, i) => {
        const x = xOf(i);
        const y = yScale(toNum(p.median));
        const ov = overlayByHorizon.get(String(p.horizon)) || null;
        const mktY = ov ? yScale(ov.rate) : null;
        const gapBps = ov ? normalizeZero((ov.rate - toNum(p.median)) * 100, 1) : null;

        const onDotHover = (ev) => {
          const ptEv = getEventPoint(ev);
          if (!ptEv) return;
          const html =
            '<div class="tt-date"><span>FOMC SEP · ' + escapeHtml(p.horizon) + '</span></div>' +
            '<div class="tt-row"><span class="tt-label">点阵中位数</span><span class="tt-val tabular">' + escapeHtml(formatSepRate(p.median)) + '</span></div>' +
            (ov
              ? '<div class="tt-row"><span class="tt-label">' + escapeHtml(ov.label) + '</span><span class="tt-val tabular">' + escapeHtml(formatSepRate(ov.rate)) + '</span></div>' +
                (ov.contract ? '<div class="tt-row"><span class="tt-label">合约 / 工具</span><span class="tt-val tabular">' + escapeHtml(ov.contract) + (ov.fallback ? ' (兜底)' : '') + '</span></div>' : '') +
                '<div class="tt-row"><span class="tt-label">市场 − 点阵差</span><span class="tt-val tabular">' + escapeHtml(formatGapBp(gapBps, 'bp')) + '</span></div>'
              : '') +
            (isNum(p.prior_median)
              ? '<div class="tt-row"><span class="tt-label">上次 SEP</span><span class="tt-val tabular">' + escapeHtml(formatSepRate(p.prior_median)) + '</span></div>'
              : '');
          setActiveHoverDismiss(hideTooltip);
          showTooltip(ptEv.clientX, ptEv.clientY, html);
        };

        const dot = svgEl('circle', {
          cx: x, cy: y, r: p.isCurrent ? 5.2 : 4.3,
          fill: p.isCurrent ? COLORS.vermilion : COLORS.navy,
          stroke: COLORS.surface, 'stroke-width': 1.8,
          style: 'cursor:pointer'
        });
        dot.addEventListener('mousemove', onDotHover);
        dot.addEventListener('mouseleave', hideTooltip);
        dot.addEventListener('touchstart', onDotHover, { passive: true });
        dot.addEventListener('touchend', hideTooltip, { passive: true });
        dot.addEventListener('touchcancel', hideTooltip, { passive: true });
        dot.addEventListener('pointercancel', hideTooltip, { passive: true });
        svg.appendChild(dot);

        // Label placement: place SEP & market labels on opposite sides with clean halo clearance
        const hasOverlayLabel = ov && mktY !== null && (Math.abs(ov.rate - toNum(p.median)) >= 0.04 || i > 0);
        const sepAbove = !hasOverlayLabel ? true : (y <= mktY);
        const sepLabelY = sepAbove ? Math.max(12, y - 10) : Math.min(padT + plotH - 2, y + 16);
        svg.appendChild(svgEl('text', {
          x, y: sepLabelY, 'text-anchor': 'middle',
          fill: p.isCurrent ? COLORS.vermilion : COLORS.ink,
          'font-size': 10.2, 'font-weight': 700, class: 'tabular',
          'paint-order': 'stroke',
          stroke: '#FAF7F2',
          'stroke-width': '3.2px',
          'stroke-linejoin': 'round'
        }, formatSepRate(p.median)));

        if (ov && mktY !== null) {
          const mDot = svgEl('circle', {
            cx: x, cy: mktY, r: 4.0,
            fill: COLORS.surface,
            stroke: COLORS.ochre, 'stroke-width': 2.0,
            style: 'cursor:pointer'
          });
          mDot.addEventListener('mousemove', onDotHover);
          mDot.addEventListener('mouseleave', hideTooltip);
          mDot.addEventListener('touchstart', onDotHover, { passive: true });
          mDot.addEventListener('touchend', hideTooltip, { passive: true });
          svg.appendChild(mDot);

          if (hasOverlayLabel) {
            const mktLabelY = sepAbove
              ? Math.min(padT + plotH - 2, mktY + 15)
              : Math.max(12, mktY - 10);
            svg.appendChild(svgEl('text', {
              x, y: mktLabelY, 'text-anchor': 'middle',
              fill: COLORS.ochre,
              'font-size': 9.8, 'font-weight': 700, class: 'tabular',
              'paint-order': 'stroke',
              stroke: '#FAF7F2',
              'stroke-width': '3.2px',
              'stroke-linejoin': 'round'
            }, formatSepRate(ov.rate)));
          }
        }

        svg.appendChild(svgEl('text', {
          x, y: height - 6, 'text-anchor': 'middle',
          fill: COLORS.muted, 'font-size': 10.5
        }, p.horizon));
      });

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  // =========================================================================
  // 6. Compact Interactive Sparkline (Financial Conditions 4-Panel)
  // =========================================================================
  function renderSparkline(container, config) {
    const pts = filterHistoryByWindow(config.data || [], config.windowKey || '3Y');
    if (pts.length < 2) {
      renderEmptyState(container, config.emptyTitle || '暂无走势', config.emptySub || '');
      return;
    }

    const thresholds = Array.isArray(config.thresholds) ? config.thresholds : [];
    let lo = Infinity;
    let hi = -Infinity;
    for (const p of pts) {
      if (p.value < lo) lo = p.value;
      if (p.value > hi) hi = p.value;
    }
    for (const th of thresholds) {
      if (isNum(th.value)) {
        const v = toNum(th.value);
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    const pad = (hi - lo) * 0.12 || 0.5;
    lo -= pad;
    hi += pad;
    const xMin = pts[0].ms;
    const xMax = pts[pts.length - 1].ms || xMin + 1;

    observeResponsive(container, (measuredW) => {
      const width = Math.max(180, measuredW || 260);
      const height = config.height || 104;
      const padL = 6;
      const padR = 8;
      const padT = 10;
      const padB = 10;
      const plotW = width - padL - padR;
      const plotH = height - padT - padB;

      const xScale = (ms) => padL + ((ms - xMin) / (xMax - xMin || 1)) * plotW;
      const yScale = (v) => padT + plotH - ((v - lo) / (hi - lo || 1)) * plotH;
      const color = config.color || COLORS.navy;

      const svg = svgEl('svg', {
        class: 'chart-svg sparkline',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.name || '走势图'
      });
      guardSvgSelection(svg);

      for (const th of thresholds) {
        if (!isNum(th.value)) continue;
        const y = yScale(toNum(th.value));
        const col = TONE_COLOR[th.tone] || COLORS.vermilion;
        svg.appendChild(svgEl('line', {
          x1: padL, x2: padL + plotW, y1: y, y2: y,
          stroke: col, 'stroke-width': 1, 'stroke-dasharray': '4 3', opacity: 0.8
        }));
      }

      const dLine = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${xScale(p.ms).toFixed(2)} ${yScale(p.value).toFixed(2)}`).join(' ');
      const baseY = yScale(Math.max(lo, Math.min(hi, 0)));
      const dArea = dLine + ` L ${xScale(pts[pts.length - 1].ms).toFixed(2)} ${baseY.toFixed(2)} L ${xScale(pts[0].ms).toFixed(2)} ${baseY.toFixed(2)} Z`;
      svg.appendChild(svgEl('path', { d: dArea, fill: color, 'fill-opacity': 0.08 }));
      svg.appendChild(svgEl('path', { d: dLine, fill: 'none', stroke: color, 'stroke-width': 1.75 }));

      const last = pts[pts.length - 1];
      svg.appendChild(svgEl('circle', {
        cx: xScale(last.ms), cy: yScale(last.value), r: 3,
        fill: color, stroke: COLORS.surface, 'stroke-width': 1.4
      }));

      const hLine = svgEl('line', {
        y1: padT, y2: padT + plotH, stroke: COLORS.ink, 'stroke-width': 1,
        'stroke-dasharray': '2 2', opacity: 0.6, style: 'display:none'
      });
      const hDot = svgEl('circle', {
        r: 4, fill: color, stroke: COLORS.surface, 'stroke-width': 1.8, style: 'display:none'
      });
      svg.appendChild(hLine);
      svg.appendChild(hDot);

      const overlay = svgEl('rect', {
        x: padL, y: padT, width: plotW, height: plotH, fill: 'transparent', style: 'cursor:crosshair'
      });

      function onSparkMove(ev) {
        const ptEv = getEventPoint(ev);
        if (!ptEv) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const relX = ((ptEv.clientX - rect.left) / rect.width) * width;
        const targetMs = xMin + ((Math.max(padL, Math.min(padL + plotW, relX)) - padL) / plotW) * (xMax - xMin);
        let best = 0;
        let minD = Infinity;
        for (let i = 0; i < pts.length; i++) {
          const d = Math.abs(pts[i].ms - targetMs);
          if (d < minD) { minD = d; best = i; }
        }
        const p = pts[best];
        const prev = best > 0 ? pts[best - 1] : null;
        const x = xScale(p.ms);
        const y = yScale(p.value);
        hLine.style.display = '';
        hLine.setAttribute('x1', x);
        hLine.setAttribute('x2', x);
        hDot.style.display = '';
        hDot.setAttribute('cx', x);
        hDot.setAttribute('cy', y);

        const dStr = prev ? formatSignedDelta(p.value - prev.value, config.deltaUnit || config.unit, config.decimals) : '';
        const html =
          '<div class="tt-date tabular"><span>' + escapeHtml(p.date) + '</span></div>' +
          '<div class="tt-row"><span class="tt-label">' + escapeHtml(config.name || '') + '</span>' +
          '<span class="tt-val tabular">' + formatValue(p.value, config.unit, config.decimals) +
          (dStr ? '<span class="tt-delta">(' + escapeHtml(dStr) + ')</span>' : '') + '</span></div>';
        setActiveHoverDismiss(onSparkLeave);
        showTooltip(ptEv.clientX, ptEv.clientY, html);
      }

      function onSparkLeave() {
        hLine.style.display = 'none';
        hDot.style.display = 'none';
        if (activeHoverDismiss === onSparkLeave) activeHoverDismiss = null;
        hideTooltip();
      }

      overlay.addEventListener('mousemove', onSparkMove);
      overlay.addEventListener('mouseleave', onSparkLeave);
      overlay.addEventListener('touchstart', onSparkMove, { passive: true });
      overlay.addEventListener('touchmove', onSparkMove, { passive: true });
      overlay.addEventListener('touchend', onSparkLeave, { passive: true });
      overlay.addEventListener('touchcancel', onSparkLeave, { passive: true });
      overlay.addEventListener('pointercancel', onSparkLeave, { passive: true });
      svg.appendChild(overlay);

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  // =========================================================================
  // 7. Percentile Scale Bar HTML Helper (+ v4.0 20Y Cross-Cycle & Z-score)
  // =========================================================================
  function renderPercentileBarHTML(pct5y, pct3y, tone, opts) {
    const o = opts || {};
    const has20y = isNum(o.pct20y);
    const has5y = isNum(pct5y);
    const has3y = isNum(pct3y);
    const isTactical = o.regimeBasis === '3y_tactical';
    const isFred3yOnly = !has20y && !has5y && has3y && (Boolean(o.isFred3yCap) || o.regimeBasis === '20y_structural');

    const primary = has20y
      ? toNum(o.pct20y)
      : (has5y ? toNum(pct5y) : (has3y ? toNum(pct3y) : null));
    const labelPrimary = has20y
      ? '20Y 跨周期分位'
      : (isFred3yOnly
          ? '近 3 年分位'
          : (isTactical && has3y ? '3Y 战术分位' : (has5y ? '近 5 年分位' : (has3y ? '近 3 年分位' : '历史分位'))));
    const displayVal = (!has20y && isTactical && has3y) ? toNum(pct3y) : primary;
    const toneClass = tone ? ' is-' + tone : '';

    if (displayVal === null) {
      return (
        '<div class="pct-block">' +
        '<div class="pct-labels"><span>历史分位</span><span class="tabular">N/A</span></div>' +
        '<div class="pct-track"><div class="pct-ticks"></div></div>' +
        '</div>'
      );
    }

    const clamped = Math.max(0, Math.min(100, displayVal));
    let secondaryStr = '';
    if (has20y) {
      if (isNum(o.zscore20y)) {
        const z = normalizeZero(o.zscore20y, 2);
        secondaryStr = ' · Z ' + (z > 0 ? '+' : '') + z.toFixed(2);
      } else if (has5y) {
        secondaryStr = ' · 5Y ' + Math.round(toNum(pct5y)) + '%';
      }
    } else if (isFred3yOnly) {
      secondaryStr = '（FRED 3Y 样本上限）';
    } else if (isTactical && has5y) {
      secondaryStr = ' · 5Y ' + Math.round(toNum(pct5y)) + '%';
    } else if (has5y && has3y) {
      secondaryStr = ' · 3Y ' + Math.round(toNum(pct3y)) + '%';
    }

    const titleText = has20y
      ? `20Y 跨周期分位 ${Math.round(clamped)}%` + (isNum(o.zscore20y) ? ` (Z=${toNum(o.zscore20y).toFixed(2)})` : '') + (has5y ? ` · 5Y ${Math.round(toNum(pct5y))}%` : '')
      : (isFred3yOnly
          ? `近 3 年分位 ${Math.round(clamped)}%（FRED 3Y 样本上限）`
          : `${labelPrimary} ${Math.round(clamped)}%`);

    return (
      '<div class="pct-block">' +
      '<div class="pct-labels">' +
      '<span>' + escapeHtml(labelPrimary) + '</span>' +
      '<span class="tabular"><strong>' + Math.round(clamped) + '%</strong>' + escapeHtml(secondaryStr) + '</span>' +
      '</div>' +
      '<div class="pct-track" title="' + escapeHtml(titleText) + '">' +
      '<div class="pct-ticks"></div>' +
      '<div class="pct-fill' + toneClass + '" style="width:' + clamped.toFixed(1) + '%"></div>' +
      '<div class="pct-pin' + toneClass + '" style="left:' + clamped.toFixed(1) + '%"></div>' +
      '</div>' +
      '</div>'
    );
  }

  const BREAKDOWN_PALETTE = [
    '#1B365D', // Navy (Primary structural line)
    '#B83B28', // Vermilion (Core services / hot anchor)
    '#1F6F54', // Pine (Core goods / disinflation anchor)
    '#8C6239', // Ochre (Food / housing)
    '#5B4B8A', // Editorial Plum (5th overlay, e.g. energy)
    '#2E6F7E'  // Deep Slate Teal (6th overlay, e.g. used cars / gasoline)
  ];

  // =========================================================================
  // 8. Mini Historical Stance Trajectory Spark-Dot SVG (Fed Speakers Matrix)
  // =========================================================================
  function renderMiniStanceSVG(trajectory) {
    const pts = Array.isArray(trajectory) ? trajectory.filter((p) => p && isNum(p.score)) : [];
    const w = 136;
    const h = 34;
    const padX = 8;
    const padY = 6;
    const midY = h / 2;
    if (pts.length === 0) {
      return `<svg class="speaker-spark-svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><line x1="${padX}" x2="${w - padX}" y1="${midY}" y2="${midY}" stroke="${COLORS.rule}" stroke-dasharray="3 2" stroke-width="1"/></svg>`;
    }
    const yOf = (sc) => {
      const clamped = Math.max(-2, Math.min(2, toNum(sc)));
      return padY + ((2 - clamped) / 4) * (h - padY * 2);
    };
    const step = pts.length > 1 ? (w - padX * 2) / (pts.length - 1) : 0;
    const coords = pts.map((p, i) => ({
      x: pts.length === 1 ? w / 2 : padX + i * step,
      y: yOf(p.score),
      score: toNum(p.score),
      date: p.date || '',
      label: p.stance_label || ''
    }));
    const dotColor = (sc) => (sc >= 0.75 ? COLORS.vermilion : sc >= 0.25 ? COLORS.ochre : sc <= -0.75 ? COLORS.pine : sc <= -0.25 ? COLORS.navy : COLORS.slate);
    const poly = coords.length >= 2
      ? `<path d="${coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(' ')}" fill="none" stroke="${COLORS.ink2}" stroke-width="1.3" opacity="0.65"/>`
      : '';
    const circles = coords.map((c, i) => {
      const isLast = i === coords.length - 1;
      const sc = normalizeZero(c.score, 2);
      return `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${isLast ? 3.8 : 2.6}" fill="${dotColor(c.score)}" stroke="${COLORS.surface}" stroke-width="${isLast ? 1.4 : 1}"><title>${escapeHtml(c.date)} · ${escapeHtml(c.label)} (${sc > 0 ? '+' : ''}${sc.toFixed(2)})</title></circle>`;
    }).join('');
    return (
      `<svg class="speaker-spark-svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="历史立场分值走势">` +
      `<line x1="${padX}" x2="${w - padX}" y1="${midY}" y2="${midY}" stroke="${COLORS.rule}" stroke-dasharray="3 2" stroke-width="1"/>` +
      poly +
      circles +
      '</svg>'
    );
  }

  // =========================================================================
  // 9. Compact Inline Table Sparkline SVG (Inflation Breakdown 18M Trend)
  // =========================================================================
  function renderInlineSparklineSVG(data, options) {
    const opts = options || {};
    const months = opts.months || 18;
    const cleaned = Array.isArray(data)
      ? data
          .filter((pt) => pt && pt.date && isNum(pt.value))
          .map((pt) => ({ date: String(pt.date), ms: parseDateMs(pt.date), value: toNum(pt.value) }))
          .filter((pt) => Number.isFinite(pt.ms))
          .sort((a, b) => a.ms - b.ms)
      : [];

    let pts = cleaned;
    if (cleaned.length >= 2) {
      const lastMs = cleaned[cleaned.length - 1].ms;
      const cutoffMs = lastMs - Math.round((months / 18) * 535) * 86400000;
      pts = cleaned.filter((pt) => pt.ms >= cutoffMs);
      if (pts.length < 2) pts = cleaned.slice(-Math.min(cleaned.length, months));
    }
    if (pts.length < 2) {
      return '<span class="bd-spark-empty">暂无历史</span>';
    }

    const w = opts.width || 96;
    const h = opts.height || 26;
    const padX = 4;
    const padY = 4;
    const plotW = w - padX * 2;
    const plotH = h - padY * 2;

    let lo = Infinity;
    let hi = -Infinity;
    for (const p of pts) {
      if (p.value < lo) lo = p.value;
      if (p.value > hi) hi = p.value;
    }
    const hasRef = isNum(opts.refValue);
    const refVal = hasRef ? toNum(opts.refValue) : null;
    if (hasRef) {
      if (refVal < lo) lo = refVal;
      if (refVal > hi) hi = refVal;
    }
    if (lo === hi) {
      lo -= 0.5;
      hi += 0.5;
    } else {
      const pad = (hi - lo) * 0.1;
      lo -= pad;
      hi += pad;
    }

    const xMin = pts[0].ms;
    const xMax = pts[pts.length - 1].ms || xMin + 1;
    const xScale = (ms) => padX + ((ms - xMin) / (xMax - xMin || 1)) * plotW;
    const yScale = (v) => padY + plotH - ((v - lo) / (hi - lo || 1)) * plotH;

    const strokeColor = opts.color || COLORS.navy;
    const selected = Boolean(opts.selected);
    const dLine = pts
      .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xScale(p.ms).toFixed(1)} ${yScale(p.value).toFixed(1)}`)
      .join(' ');
    const baseY = hasRef ? yScale(refVal) : padY + plotH;
    const dArea = `${dLine} L ${xScale(pts[pts.length - 1].ms).toFixed(1)} ${baseY.toFixed(1)} L ${xScale(pts[0].ms).toFixed(1)} ${baseY.toFixed(1)} Z`;

    const refLine = hasRef
      ? `<line x1="${padX}" x2="${w - padX}" y1="${yScale(refVal).toFixed(1)}" y2="${yScale(refVal).toFixed(1)}" stroke="${COLORS.rule}" stroke-dasharray="2.5 2" stroke-width="1"/>`
      : '';

    const first = pts[0];
    const last = pts[pts.length - 1];
    const dec = opts.decimals != null ? opts.decimals : 1;
    const unit = opts.unit != null ? opts.unit : '%';
    const fmt = (v) => {
      const clean = normalizeZero(v, dec);
      return (clean > 0 ? '+' : '') + clean.toFixed(dec) + unit;
    };
    const titleText =
      (opts.label ? opts.label + ' · ' : '') +
      `${first.date.slice(0, 7)} ${fmt(first.value)} → ${last.date.slice(0, 7)} ${fmt(last.value)}`;

    return (
      `<svg class="bd-spark-svg${selected ? ' is-selected' : ''}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${escapeHtml(titleText)}">` +
      `<title>${escapeHtml(titleText)}</title>` +
      refLine +
      `<path d="${dArea}" fill="${strokeColor}" fill-opacity="${selected ? '0.11' : '0.05'}"/>` +
      `<path d="${dLine}" fill="none" stroke="${strokeColor}" stroke-width="${selected ? '1.85' : '1.45'}" stroke-linecap="round" stroke-linejoin="round"/>` +
      `<circle cx="${xScale(last.ms).toFixed(1)}" cy="${yScale(last.value).toFixed(1)}" r="${selected ? '2.6' : '2.1'}" fill="${strokeColor}" stroke="${COLORS.surface}" stroke-width="1"/>` +
      '</svg>'
    );
  }

  // =========================================================================
  // 10. Volatility Term Structure Snapshot Curve (9D -> 30D -> 3M)
  // =========================================================================
  function renderVolCurveChart(container, config) {
    const rawPts = Array.isArray(config.points) ? config.points : [];
    const pts = rawPts.filter((p) => p && isNum(p.value)).map((p) => ({
      tenor: String(p.tenor || ''),
      label: String(p.label || p.tenor || ''),
      date: String(p.date || ''),
      value: toNum(p.value)
    }));
    if (pts.length < 2) {
      renderEmptyState(container, config.emptyTitle || '波动率曲面快照暂不可用', config.emptySub || '待 CBOE 波动率序列同步完成。');
      return;
    }

    const v30 = pts.find((p) => p.tenor === '30D') || pts[1];
    const v3m = pts.find((p) => p.tenor === '3M') || pts[pts.length - 1];
    const isBackwardation = v30 && v3m && v30.value >= v3m.value;
    const strokeCol = isBackwardation ? COLORS.vermilion : COLORS.pine;
    const chartHeight = config.height || 136;

    let lo = Infinity;
    let hi = -Infinity;
    for (const p of pts) {
      if (p.value < lo) lo = p.value;
      if (p.value > hi) hi = p.value;
    }
    const span = Math.max(2.5, hi - lo);
    const domain = niceTicks(Math.max(0, lo - span * 0.35), hi + span * 0.4, 4);

    observeResponsive(container, (measuredW) => {
      const width = Math.max(260, measuredW || 480);
      const isNarrow = width < 400;
      const height = chartHeight;
      const padLeft = 44;
      const padRight = 32;
      const padTop = 24;
      const padBottom = 26;
      const plotW = Math.max(100, width - padLeft - padRight);
      const plotH = Math.max(50, height - padTop - padBottom);
      const xInset = isNarrow ? 20 : 26;
      const innerW = Math.max(40, plotW - xInset * 2);

      const xPos = (idx) => padLeft + (pts.length === 1 ? plotW / 2 : xInset + (idx / (pts.length - 1)) * innerW);
      const yScale = (v) => padTop + plotH - ((v - domain.min) / (domain.max - domain.min || 1)) * plotH;

      const svg = svgEl('svg', {
        class: 'chart-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.ariaLabel || '当日波动率期限结构曲线'
      });
      guardSvgSelection(svg);

      // Horizontal grid lines
      for (const tick of domain.ticks) {
        const y = yScale(tick);
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: COLORS.grid,
          'stroke-width': 1
        }));
        svg.appendChild(svgEl('text', {
          x: padLeft - 6,
          y: y + 3.5,
          'text-anchor': 'end',
          fill: COLORS.muted,
          'font-size': 10.5,
          class: 'tabular'
        }, tick.toFixed(0)));
      }

      const coords = pts.map((p, idx) => ({ ...p, x: xPos(idx), y: yScale(p.value) }));
      const lineD = coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(' ');
      const baseY = padTop + plotH;
      const areaD = `${lineD} L ${coords[coords.length - 1].x.toFixed(1)} ${baseY} L ${coords[0].x.toFixed(1)} ${baseY} Z`;

      svg.appendChild(svgEl('path', {
        d: areaD,
        fill: strokeCol,
        'fill-opacity': 0.08
      }));
      svg.appendChild(svgEl('path', {
        d: lineD,
        fill: 'none',
        stroke: strokeCol,
        'stroke-width': 2.2,
        'stroke-linecap': 'round',
        'stroke-linejoin': 'round'
      }));

      // Vertical tenor guides, nodes, value callouts, and interactive hit targets
      coords.forEach((c) => {
        svg.appendChild(svgEl('line', {
          x1: c.x,
          x2: c.x,
          y1: c.y,
          y2: baseY,
          stroke: COLORS.rule,
          'stroke-width': 1,
          'stroke-dasharray': '2.5 2.5'
        }));
        svg.appendChild(svgEl('circle', {
          cx: c.x,
          cy: c.y,
          r: 4.5,
          fill: strokeCol,
          stroke: COLORS.surface,
          'stroke-width': 2
        }));
        svg.appendChild(svgEl('text', {
          x: c.x,
          y: Math.max(12, c.y - 10),
          'text-anchor': 'middle',
          fill: COLORS.ink,
          'font-size': 11.5,
          'font-weight': 700,
          class: 'tabular',
          'paint-order': 'stroke',
          stroke: '#FAF7F2',
          'stroke-width': '3px',
          'stroke-linejoin': 'round'
        }, c.value.toFixed(2)));
        svg.appendChild(svgEl('text', {
          x: c.x,
          y: height - 7,
          'text-anchor': 'middle',
          fill: COLORS.ink2,
          'font-size': 11,
          'font-weight': 600
        }, c.label));

        const hit = svgEl('circle', {
          cx: c.x,
          cy: c.y,
          r: 18,
          fill: 'transparent',
          style: 'cursor:pointer'
        });
        const onEnter = (ev) => {
          const ptEv = getEventPoint(ev);
          if (!ptEv) return;
          const diff30 = v30 ? c.value - v30.value : null;
          const html =
            '<div class="tt-date tabular"><span>' + escapeHtml(c.label) + '</span><span>' + escapeHtml(c.date) + '</span></div>' +
            '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + strokeCol + '"></span>隐含波动率</span><span class="tt-val tabular">' + c.value.toFixed(2) + '</span></div>' +
            (diff30 !== null && c.tenor !== '30D'
              ? '<div class="tt-threshold tabular">较 30D VIX 利差：' + escapeHtml(formatSignedDelta(diff30, '', 2)) + ' pts</div>'
              : '');
          setActiveHoverDismiss(hideTooltip);
          showTooltip(ptEv.clientX, ptEv.clientY, html);
        };
        hit.addEventListener('mousemove', onEnter);
        hit.addEventListener('mouseleave', hideTooltip);
        hit.addEventListener('touchstart', onEnter, { passive: true });
        hit.addEventListener('touchend', hideTooltip, { passive: true });
        hit.addEventListener('touchcancel', hideTooltip, { passive: true });
        hit.addEventListener('pointercancel', hideTooltip, { passive: true });
        svg.appendChild(hit);
      });

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  // =========================================================================
  // 11. SPY 5Y Realized Volatility Cone vs Current Implied Vol (v4.1)
  // =========================================================================
  function renderVolConeChart(container, config) {
    const rawWins = Array.isArray(config.windows) ? config.windows : [];
    const wins = rawWins.filter((w) => w && isNum(w.min) && isNum(w.max) && isNum(w.current_rv));
    if (wins.length < 2) {
      renderEmptyState(container, config.emptyTitle || 'SPY 波动率锥暂不可用', config.emptySub || '待 Yahoo SPY 5 年日频收盘与 CBOE 波动率序列同步。');
      return;
    }

    let lo = Infinity;
    let hi = -Infinity;
    for (const w of wins) {
      const vals = [w.min, w.p25, w.median, w.p75, w.max, w.current_rv, isNum(w.iv) ? w.iv : null].filter(isNum).map(toNum);
      for (const v of vals) {
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    const span = Math.max(8, hi - lo);
    const domain = niceTicks(Math.max(0, lo - span * 0.08), hi + span * 0.12, 5);
    const chartHeight = config.height || 265;

    observeResponsive(container, (measuredW) => {
      const width = Math.max(300, measuredW || 680);
      const height = chartHeight;
      const isNarrow = width < 440;
      const padLeft = isNarrow ? 40 : 48;
      const padRight = isNarrow ? 26 : 38;
      const padTop = 26;
      const padBottom = 34;
      const plotW = Math.max(120, width - padLeft - padRight);
      const plotH = Math.max(100, height - padTop - padBottom);
      const xInset = isNarrow ? 20 : 24;
      const innerW = Math.max(60, plotW - xInset * 2);

      const xPos = (idx) => padLeft + (wins.length === 1 ? plotW / 2 : xInset + (idx / (wins.length - 1)) * innerW);
      const yScale = (v) => padTop + plotH - ((v - domain.min) / (domain.max - domain.min || 1)) * plotH;

      const svg = svgEl('svg', {
        class: 'chart-svg vol-cone-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.ariaLabel || 'SPY 5年实现波动率锥与当前隐含波动率定位图'
      });
      guardSvgSelection(svg);

      // Horizontal grid & Y ticks
      for (const tick of domain.ticks) {
        const y = yScale(tick);
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: COLORS.grid,
          'stroke-width': 1
        }));
        svg.appendChild(svgEl('text', {
          x: padLeft - 7,
          y: y + 3.5,
          'text-anchor': 'end',
          fill: COLORS.muted,
          'font-size': 11,
          class: 'tabular'
        }, tick.toFixed(0)));
      }

      const coords = wins.map((w, idx) => ({
        ...w,
        x: xPos(idx),
        yMin: yScale(toNum(w.min)),
        yP25: yScale(toNum(w.p25)),
        yMed: yScale(toNum(w.median)),
        yP75: yScale(toNum(w.p75)),
        yMax: yScale(toNum(w.max)),
        yRv: yScale(toNum(w.current_rv)),
        yIv: isNum(w.iv) ? yScale(toNum(w.iv)) : null
      }));

      // 1) Outer Min-Max envelope band (very light paper gray)
      const outerPath =
        coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yMax.toFixed(1)}`).join(' ') +
        ' ' +
        coords.slice().reverse().map((c) => `L ${c.x.toFixed(1)} ${c.yMin.toFixed(1)}`).join(' ') +
        ' Z';
      svg.appendChild(svgEl('path', {
        d: outerPath,
        fill: '#9C948A',
        'fill-opacity': 0.09
      }));
      // Subtle top/bottom Min-Max outline
      svg.appendChild(svgEl('path', {
        d: coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yMax.toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: COLORS.rule,
        'stroke-width': 1,
        'stroke-dasharray': '2 3'
      }));
      svg.appendChild(svgEl('path', {
        d: coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yMin.toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: COLORS.rule,
        'stroke-width': 1,
        'stroke-dasharray': '2 3'
      }));

      // 2) Core P25-P75 interquartile cone band (editorial gray)
      const iqrPath =
        coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yP75.toFixed(1)}`).join(' ') +
        ' ' +
        coords.slice().reverse().map((c) => `L ${c.x.toFixed(1)} ${c.yP25.toFixed(1)}`).join(' ') +
        ' Z';
      svg.appendChild(svgEl('path', {
        d: iqrPath,
        fill: '#7E776E',
        'fill-opacity': 0.2
      }));
      svg.appendChild(svgEl('path', {
        d: coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yP75.toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: '#A49B90',
        'stroke-width': 1.1
      }));
      svg.appendChild(svgEl('path', {
        d: coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yP25.toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: '#A49B90',
        'stroke-width': 1.1
      }));

      // 3) 5Y Median dashed line
      svg.appendChild(svgEl('path', {
        d: coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yMed.toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: COLORS.slate,
        'stroke-width': 1.5,
        'stroke-dasharray': '5 4'
      }));

      // 4) Vertical guides & X-axis labels
      for (const c of coords) {
        svg.appendChild(svgEl('line', {
          x1: c.x,
          x2: c.x,
          y1: c.yMax,
          y2: padTop + plotH,
          stroke: COLORS.rule,
          'stroke-width': 1,
          'stroke-dasharray': '2 3',
          opacity: 0.7
        }));
        svg.appendChild(svgEl('text', {
          x: c.x,
          y: height - 10,
          'text-anchor': 'middle',
          fill: COLORS.ink,
          'font-size': 11.5,
          'font-weight': 700,
          class: 'tabular'
        }, c.window));
      }

      // 5) Current Realized Vol (RV) solid navy polyline
      svg.appendChild(svgEl('path', {
        d: coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yRv.toFixed(1)}`).join(' '),
        fill: 'none',
        stroke: COLORS.navy,
        'stroke-width': 2.5,
        'stroke-linejoin': 'round',
        'stroke-linecap': 'round'
      }));

      // 6) Current Implied Vol (IV) dashed vermilion connector across tenors with IV
      const ivCoords = coords.filter((c) => c.yIv !== null);
      if (ivCoords.length >= 2) {
        svg.appendChild(svgEl('path', {
          d: ivCoords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.yIv.toFixed(1)}`).join(' '),
          fill: 'none',
          stroke: COLORS.vermilion,
          'stroke-width': 2,
          'stroke-dasharray': '4 3',
          'stroke-linejoin': 'round'
        }));
      }

      // 7) Nodes, top-layer pill labels & interactive hit targets
      const vcLabelsGroup = svgEl('g', {
        class: 'vol-cone-labels-top',
        style: 'pointer-events:none'
      });

      function appendVolConePillLabel(cx, cy, text, color) {
        const estW = estimateLabelWidth(text);
        const pillW = estW + 8;
        const pillH = 15;
        const clampedX = Math.max(padLeft + pillW / 2 + 2, Math.min(padLeft + plotW - pillW / 2 - 2, cx));
        const clampedY = Math.max(padTop + pillH / 2, Math.min(padTop + plotH - pillH / 2 - 2, cy));
        vcLabelsGroup.appendChild(svgEl('rect', {
          x: (clampedX - pillW / 2).toFixed(1),
          y: (clampedY - pillH / 2).toFixed(1),
          width: pillW.toFixed(1),
          height: pillH.toFixed(1),
          rx: 2.5,
          fill: '#FAF7F2',
          'fill-opacity': '0.94',
          stroke: '#E5DEC9',
          'stroke-width': '0.6'
        }));
        vcLabelsGroup.appendChild(svgEl('text', {
          x: clampedX.toFixed(1),
          y: (clampedY + 3.6).toFixed(1),
          'text-anchor': 'middle',
          fill: color,
          'font-size': 10.2,
          'font-weight': 700,
          class: 'tabular'
        }, text));
      }

      coords.forEach((c) => {
        // RV node (Navy circle)
        svg.appendChild(svgEl('circle', {
          cx: c.x,
          cy: c.yRv,
          r: 4.8,
          fill: COLORS.navy,
          stroke: COLORS.surface,
          'stroke-width': 2
        }));

        // Smart label placement with clean vertical separation and warm-paper pills
        const ivExists = c.yIv !== null;
        const rvAbove = !ivExists || c.yRv <= c.yIv;
        const minGap = 18;
        let rvCenterY = rvAbove ? (c.yRv - 14) : (c.yRv + 16);
        let ivCenterY = ivExists ? (rvAbove ? (c.yIv + 16) : (c.yIv - 14)) : null;
        if (ivExists && Math.abs(rvCenterY - ivCenterY) < minGap) {
          const mid = (c.yRv + c.yIv) / 2;
          if (rvAbove) {
            rvCenterY = mid - minGap / 2 - 4;
            ivCenterY = mid + minGap / 2 + 4;
          } else {
            ivCenterY = mid - minGap / 2 - 4;
            rvCenterY = mid + minGap / 2 + 4;
          }
        }
        appendVolConePillLabel(c.x, rvCenterY, `RV ${toNum(c.current_rv).toFixed(1)}`, COLORS.navy);

        if (ivExists) {
          // IV node (Vermilion diamond / dot)
          const r = 5.4;
          svg.appendChild(svgEl('polygon', {
            points: `${c.x},${c.yIv - r} ${c.x + r},${c.yIv} ${c.x},${c.yIv + r} ${c.x - r},${c.yIv}`,
            fill: COLORS.vermilion,
            stroke: COLORS.surface,
            'stroke-width': 1.6
          }));
          appendVolConePillLabel(c.x, ivCenterY, `IV ${toNum(c.iv).toFixed(1)}`, COLORS.vermilion);
        }

        // Interactive vertical strip hit target
        const hitW = plotW / Math.max(1, coords.length);
        const hit = svgEl('rect', {
          x: Math.max(padLeft, c.x - hitW / 2),
          y: padTop,
          width: hitW,
          height: plotH,
          fill: 'transparent',
          style: 'cursor:crosshair'
        });
        const onEnter = (ev) => {
          const ptEv = getEventPoint(ev);
          if (!ptEv) return;
          const vrpStr = isNum(c.iv_minus_rv)
            ? formatSignedDelta(c.iv_minus_rv, ' pts', 2) + (toNum(c.iv_minus_rv) >= 0 ? ' (IV偏贵)' : ' (IV偏便宜)')
            : 'N/A';
          const html =
            '<div class="tt-date tabular"><span>SPY ' + escapeHtml(c.window) + ' 波动率锥</span><span>5Y 分位 ' + Math.round(toNum(c.current_rv_pct)) + '%</span></div>' +
            '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + COLORS.navy + '"></span>当前实现波动 RV</span><span class="tt-val tabular">' + toNum(c.current_rv).toFixed(2) + '</span></div>' +
            (isNum(c.iv)
              ? '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + COLORS.vermilion + '"></span>当前隐含波动 (' + escapeHtml(c.iv_source || 'IV') + ')</span><span class="tt-val tabular">' + toNum(c.iv).toFixed(2) + '</span></div>'
              : '') +
            '<div class="tt-row"><span class="tt-label">5Y P25 / 中位 / P75</span><span class="tt-val tabular">' + toNum(c.p25).toFixed(1) + ' / ' + toNum(c.median).toFixed(1) + ' / ' + toNum(c.p75).toFixed(1) + '</span></div>' +
            '<div class="tt-row"><span class="tt-label">5Y Min – Max</span><span class="tt-val tabular">' + toNum(c.min).toFixed(1) + ' – ' + toNum(c.max).toFixed(1) + '</span></div>' +
            (isNum(c.iv_minus_rv)
              ? '<div class="tt-threshold tabular">波动率风险溢价 (IV − RV)：' + escapeHtml(vrpStr) + '</div>'
              : '');
          setActiveHoverDismiss(hideTooltip);
          showTooltip(ptEv.clientX, ptEv.clientY, html);
        };
        hit.addEventListener('mousemove', onEnter);
        hit.addEventListener('mouseleave', hideTooltip);
        hit.addEventListener('touchstart', onEnter, { passive: true });
        hit.addEventListener('touchend', hideTooltip, { passive: true });
        hit.addEventListener('touchcancel', hideTooltip, { passive: true });
        hit.addEventListener('pointercancel', hideTooltip, { passive: true });
        svg.appendChild(hit);
      });

      svg.appendChild(vcLabelsGroup);

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  // =========================================================================
  // 12. 5Y Seasonal Envelope Band Chart (EIA Weekly Crude / Gasoline Stocks)
  // =========================================================================
  function renderSeasonalBandChart(container, config) {
    const raw = Array.isArray(config.data) ? config.data : [];
    const pts = raw
      .filter((p) => p && p.date && isNum(p.value))
      .map((p) => ({
        date: String(p.date),
        week: p.week,
        value: toNum(p.value),
        min5: isNum(p.min_5y) ? toNum(p.min_5y) : null,
        avg5: isNum(p.avg_5y) ? toNum(p.avg_5y) : null,
        max5: isNum(p.max_5y) ? toNum(p.max_5y) : null
      }));
    if (pts.length < 4) {
      renderEmptyState(container, config.emptyTitle || 'EIA 季节性库存暂不可用', config.emptySub || '待 EIA 官方周度库存直链同步。');
      return;
    }

    let lo = Infinity;
    let hi = -Infinity;
    for (const p of pts) {
      for (const v of [p.value, p.min5, p.avg5, p.max5]) {
        if (v !== null) {
          if (v < lo) lo = v;
          if (v > hi) hi = v;
        }
      }
    }
    const span = Math.max(5, hi - lo);
    const domain = niceTicks(lo - span * 0.08, hi + span * 0.08, 5);
    const lineCol = config.color || COLORS.navy;
    const unit = config.unit || 'M bbl';
    const chartHeight = config.height || 230;

    observeResponsive(container, (measuredW) => {
      const width = Math.max(290, measuredW || 560);
      const height = chartHeight;
      const isNarrow = width < 420;
      const padLeft = isNarrow ? 44 : 52;
      const padRight = 14;
      const padTop = 16;
      const padBottom = 28;
      const plotW = Math.max(100, width - padLeft - padRight);
      const plotH = Math.max(80, height - padTop - padBottom);

      const xPos = (idx) => padLeft + (pts.length === 1 ? plotW / 2 : (idx / (pts.length - 1)) * plotW);
      const yScale = (v) => padTop + plotH - ((v - domain.min) / (domain.max - domain.min || 1)) * plotH;

      const svg = svgEl('svg', {
        class: 'chart-svg',
        viewBox: `0 0 ${width} ${height}`,
        width,
        height,
        role: 'img',
        'aria-label': config.ariaLabel || 'EIA 5年季节性库存通道图'
      });
      guardSvgSelection(svg);

      // Grid + Y ticks
      for (const tick of domain.ticks) {
        const y = yScale(tick);
        if (y < padTop - 2 || y > padTop + plotH + 2) continue;
        svg.appendChild(svgEl('line', {
          x1: padLeft,
          x2: padLeft + plotW,
          y1: y,
          y2: y,
          stroke: COLORS.grid,
          'stroke-width': 1
        }));
        svg.appendChild(svgEl('text', {
          x: padLeft - 6,
          y: y + 3.5,
          'text-anchor': 'end',
          fill: COLORS.muted,
          'font-size': 10.5,
          class: 'tabular'
        }, Math.round(tick) + 'M'));
      }

      // 5Y Min-Max Shaded Band
      const bandPts = pts.map((p, i) => ({ x: xPos(i), min5: p.min5, max5: p.max5 })).filter((p) => p.min5 !== null && p.max5 !== null);
      if (bandPts.length >= 2) {
        const bandD =
          bandPts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${yScale(p.max5).toFixed(1)}`).join(' ') +
          ' ' +
          bandPts.slice().reverse().map((p) => `L ${p.x.toFixed(1)} ${yScale(p.min5).toFixed(1)}`).join(' ') +
          ' Z';
        svg.appendChild(svgEl('path', {
          d: bandD,
          fill: '#8E867C',
          'fill-opacity': 0.18
        }));
      }

      // 5Y Avg Dashed Line
      const avgPts = pts.map((p, i) => ({ x: xPos(i), avg5: p.avg5 })).filter((p) => p.avg5 !== null);
      if (avgPts.length >= 2) {
        svg.appendChild(svgEl('path', {
          d: avgPts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${yScale(p.avg5).toFixed(1)}`).join(' '),
          fill: 'none',
          stroke: COLORS.slate,
          'stroke-width': 1.4,
          'stroke-dasharray': '4 3'
        }));
      }

      // Actual Inventory Solid Line
      const actD = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${xPos(i).toFixed(1)} ${yScale(p.value).toFixed(1)}`).join(' ');
      svg.appendChild(svgEl('path', {
        d: actD,
        fill: 'none',
        stroke: lineCol,
        'stroke-width': 2.2,
        'stroke-linejoin': 'round',
        'stroke-linecap': 'round'
      }));
      const lastIdx = pts.length - 1;
      svg.appendChild(svgEl('circle', {
        cx: xPos(lastIdx),
        cy: yScale(pts[lastIdx].value),
        r: 3.6,
        fill: lineCol,
        stroke: COLORS.surface,
        'stroke-width': 1.6
      }));

      // X axis labels
      const tickCount = isNarrow ? 4 : 5;
      for (let ti = 0; ti < tickCount; ti++) {
        const idx = Math.round((ti / (tickCount - 1)) * (pts.length - 1));
        const x = xPos(idx);
        svg.appendChild(svgEl('text', {
          x,
          y: height - 7,
          'text-anchor': ti === 0 ? 'start' : ti === tickCount - 1 ? 'end' : 'middle',
          fill: COLORS.muted,
          'font-size': 10.5,
          class: 'tabular'
        }, pts[idx].date.slice(2, 7)));
      }

      // Hover crosshair + tooltip
      const hoverLayer = svgEl('g', { style: 'display:none' });
      const chLine = svgEl('line', {
        x1: padLeft,
        x2: padLeft,
        y1: padTop,
        y2: padTop + plotH,
        stroke: COLORS.ink,
        'stroke-width': 1,
        'stroke-dasharray': '3 3',
        opacity: 0.6
      });
      const chDot = svgEl('circle', { r: 4.5, fill: lineCol, stroke: COLORS.surface, 'stroke-width': 2 });
      hoverLayer.appendChild(chLine);
      hoverLayer.appendChild(chDot);
      svg.appendChild(hoverLayer);

      const overlay = svgEl('rect', {
        x: padLeft,
        y: padTop,
        width: plotW,
        height: plotH,
        fill: 'transparent',
        style: 'cursor:crosshair'
      });
      function onMove(ev) {
        const ptEv = getEventPoint(ev);
        if (!ptEv) return;
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const relX = ((ptEv.clientX - rect.left) / rect.width) * width;
        const frac = Math.max(0, Math.min(1, (relX - padLeft) / plotW));
        const idx = Math.round(frac * (pts.length - 1));
        const p = pts[idx];
        const cx = xPos(idx);
        hoverLayer.style.display = '';
        chLine.setAttribute('x1', cx);
        chLine.setAttribute('x2', cx);
        chDot.setAttribute('cx', cx);
        chDot.setAttribute('cy', yScale(p.value));

        const diffM = p.avg5 !== null ? p.value - p.avg5 : null;
        const diffPct = (p.avg5 !== null && p.avg5 > 0) ? ((p.value / p.avg5 - 1) * 100) : null;
        const html =
          '<div class="tt-date tabular"><span>' + escapeHtml(p.date) + '</span><span>第 ' + escapeHtml(p.week) + ' 周</span></div>' +
          '<div class="tt-row"><span class="tt-label"><span class="tt-dot" style="background:' + lineCol + '"></span>实际库存</span><span class="tt-val tabular">' + p.value.toFixed(2) + ' ' + escapeHtml(unit) + '</span></div>' +
          (p.avg5 !== null ? '<div class="tt-row"><span class="tt-label">5Y 同期均值</span><span class="tt-val tabular">' + p.avg5.toFixed(2) + ' ' + escapeHtml(unit) + '</span></div>' : '') +
          (p.min5 !== null && p.max5 !== null ? '<div class="tt-row"><span class="tt-label">5Y 同期区间</span><span class="tt-val tabular">' + p.min5.toFixed(1) + ' – ' + p.max5.toFixed(1) + 'M</span></div>' : '') +
          (diffM !== null ? '<div class="tt-threshold tabular">偏离 5Y 均值：' + escapeHtml(formatSignedDelta(diffM, 'M', 2)) + ' (' + escapeHtml(formatSignedDelta(diffPct, '%', 2)) + ')</div>' : '');
        setActiveHoverDismiss(onLeave);
        showTooltip(ptEv.clientX, ptEv.clientY, html);
      }
      function onLeave() {
        hoverLayer.style.display = 'none';
        if (activeHoverDismiss === onLeave) activeHoverDismiss = null;
        hideTooltip();
      }
      overlay.addEventListener('mousemove', onMove);
      overlay.addEventListener('mouseleave', onLeave);
      overlay.addEventListener('touchstart', onMove, { passive: true });
      overlay.addEventListener('touchmove', onMove, { passive: true });
      overlay.addEventListener('touchend', onLeave, { passive: true });
      overlay.addEventListener('touchcancel', onLeave, { passive: true });
      overlay.addEventListener('pointercancel', onLeave, { passive: true });
      svg.appendChild(overlay);

      container.innerHTML = '';
      container.appendChild(svg);
    });
  }

  export {
    COLORS,
    BREAKDOWN_PALETTE,
    isNum,
    toNum,
    normalizeZero,
    escapeHtml,
    formatValue,
    formatSignedDelta,
    formatSepRate,
    formatGapBp,
    filterHistoryByWindow,
    renderLineChart,
    renderBarChart,
    renderStackedBarChart,
    renderQuadrantChart,
    renderDotPlotChart,
    renderSparkline,
    renderPercentileBarHTML,
    renderMiniStanceSVG,
    renderInlineSparklineSVG,
    renderVolCurveChart,
    renderVolConeChart,
    renderSeasonalBandChart,
    hideTooltip
  };

  const MacroCharts = {
    COLORS,
    BREAKDOWN_PALETTE,
    isNum,
    toNum,
    normalizeZero,
    escapeHtml,
    formatValue,
    formatSignedDelta,
    formatSepRate,
    formatGapBp,
    filterHistoryByWindow,
    renderLineChart,
    renderBarChart,
    renderStackedBarChart,
    renderQuadrantChart,
    renderDotPlotChart,
    renderSparkline,
    renderPercentileBarHTML,
    renderMiniStanceSVG,
    renderInlineSparklineSVG,
    renderVolCurveChart,
    renderVolConeChart,
    renderSeasonalBandChart,
    hideTooltip
  };

  export default MacroCharts;
