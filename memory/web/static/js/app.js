// LIDA Web Console — global helpers + theme + side panel + keyboard shortcuts.
window.LIDA = (function () {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));

  function fmt(value, type) {
    if (value === null || value === undefined || value === '') return '<span class="dim">—</span>';
    if (type === 'date') {
      try {
        const d = new Date(value);
        return d.toLocaleString('sk-SK', { hour12: false });
      } catch { return value; }
    }
    if (type === 'rel') return relTime(value);
    return escapeHtml(String(value));
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function relTime(iso) {
    if (!iso) return '';
    const t = new Date(iso).getTime();
    if (isNaN(t)) return iso;
    const diff = (Date.now() - t) / 1000;
    if (diff < 60) return 'práve';
    if (diff < 3600) return Math.floor(diff / 60) + ' min';
    if (diff < 86400) return Math.floor(diff / 3600) + ' h';
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + ' d';
    return new Date(iso).toLocaleDateString('sk-SK');
  }

  function ctxHue(ctx) {
    if (!ctx) return 220;
    let h = 0;
    for (let i = 0; i < ctx.length; i++) h = (h * 31 + ctx.charCodeAt(i)) >>> 0;
    return h % 360;
  }

  function ctxPill(ctx) {
    if (!ctx) return '<span class="dim">—</span>';
    return `<span class="ctx-pill" style="--ctx-h:${ctxHue(ctx)}" title="${escapeHtml(ctx)}">${escapeHtml(ctx)}</span>`;
  }

  function predHitBadge(ph) {
    if (!ph) return '<span class="dim">—</span>';
    const icon = { hit: '✓', partial: '~', miss: '✗', context_switch: '⇄' }[ph] || '?';
    return `<span class="ph-${ph}" title="${ph}">${icon}</span>`;
  }

  function istotaBar(v) {
    if (v == null) return '';
    const pct = Math.round(v * 100);
    const cls = v >= 0.7 ? '' : (v >= 0.5 ? 'istota-mid' : 'istota-low');
    return `<span class="istota ${cls}"><span class="istota-bar"><span class="istota-fill" style="width:${pct}%"></span></span><span class="tnum text-xs">${v.toFixed(2)}</span></span>`;
  }

  function badge(text, variant = 'neutral') {
    return `<span class="badge b-${variant}">${escapeHtml(text)}</span>`;
  }

  function truncate(s, n = 80) {
    if (!s) return '';
    if (s.length <= n) return escapeHtml(s);
    return escapeHtml(s.slice(0, n)) + '<span class="dim">…</span>';
  }

  async function fetchJSON(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    return r.json();
  }

  function toggleTheme() {
    const cur = document.documentElement.getAttribute('data-theme');
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('lida-theme', next);
    const lbl = $('#theme-label');
    if (lbl) lbl.textContent = next === 'dark' ? 'Light theme' : 'Dark theme';
    document.dispatchEvent(new Event('theme-change'));
  }

  function refresh() {
    document.dispatchEvent(new Event('lida-refresh'));
  }

  function openPanel(html) {
    $('#side-panel').innerHTML = html;
    $('#side-panel').classList.add('open');
    $('#panel-overlay').classList.add('open');
    document.body.style.overflow = 'hidden';
  }

  function closePanel() {
    $('#side-panel').classList.remove('open');
    $('#panel-overlay').classList.remove('open');
    document.body.style.overflow = '';
  }

  document.addEventListener('keydown', (e) => {
    if (e.target.matches('input, textarea, select')) return;
    if (e.key === 'Escape') closePanel();
    if (e.key === 't' || e.key === 'T') toggleTheme();
    if (e.key === 'r' || e.key === 'R') { e.preventDefault(); refresh(); }
    if (e.key === '/') {
      const s = $('.search input');
      if (s) { e.preventDefault(); s.focus(); }
    }
  });

  // Init theme label
  document.addEventListener('DOMContentLoaded', () => {
    const cur = document.documentElement.getAttribute('data-theme');
    const lbl = $('#theme-label');
    if (lbl) lbl.textContent = cur === 'dark' ? 'Light theme' : 'Dark theme';
  });

  return {
    $, $$, fmt, escapeHtml, relTime,
    ctxHue, ctxPill, predHitBadge, istotaBar, badge, truncate,
    fetchJSON, toggleTheme, refresh, openPanel, closePanel,
  };
})();
