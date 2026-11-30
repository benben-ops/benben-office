// Record browser — Alpine app for /imprints page.
function browserApp() {
  const L = window.LIDA;

  return {
    rows: [],
    loading: true,
    showFilters: false,
    showColumns: false,
    allColumns: [],
    defaultVisible: [],
    visibleColumns: [],

    opts: { ctx: [], forma: [], zamer: [], ai_model: [] },

    filters: {
      q: '', ctx: '', forma: '', zamer: '', ai_model: '',
      pred_hit: '', error_status: '',
      istota_min: '', istota_max: '',
      include_archived: false,
      per_page: 50,
    },

    sort: { col: 'id', dir: 'desc' },
    pagination: { page: 1, per_page: 50, total: 0, total_pages: 0 },

    async init() {
      const opts = await L.fetchJSON('/api/filter-options');
      this.opts = opts;

      const saved = JSON.parse(localStorage.getItem('lida-cols') || 'null');
      this.loadInitialUrl();
      await this.reload(false);
      if (saved) this.visibleColumns = saved;

      // keyboard navigation between rows
      document.addEventListener('lida-refresh', () => this.reload(false));
    },

    loadInitialUrl() {
      const p = new URLSearchParams(location.search);
      for (const k of Object.keys(this.filters)) {
        if (p.has(k)) this.filters[k] = p.get(k);
      }
      if (p.has('sort')) this.sort.col = p.get('sort');
      if (p.has('dir')) this.sort.dir = p.get('dir');
      if (p.has('page')) this.pagination.page = parseInt(p.get('page')) || 1;
    },

    syncUrl() {
      const p = new URLSearchParams();
      for (const [k, v] of Object.entries(this.filters)) {
        if (v !== '' && v !== false) p.set(k, v);
      }
      if (this.sort.col !== 'id' || this.sort.dir !== 'desc') {
        p.set('sort', this.sort.col); p.set('dir', this.sort.dir);
      }
      if (this.pagination.page > 1) p.set('page', this.pagination.page);
      const qs = p.toString();
      history.replaceState({}, '', '/imprints' + (qs ? '?' + qs : ''));
    },

    queryString() {
      const p = new URLSearchParams();
      p.set('page', this.pagination.page);
      p.set('per_page', this.filters.per_page);
      p.set('sort', this.sort.col);
      p.set('dir', this.sort.dir);
      for (const [k, v] of Object.entries(this.filters)) {
        if (k === 'per_page') continue;
        if (v === '' || v === false) continue;
        p.set(k, v);
      }
      return p.toString();
    },

    async reload(resetPage) {
      if (resetPage) this.pagination.page = 1;
      this.loading = true;
      this.syncUrl();
      try {
        const res = await L.fetchJSON('/api/imprints?' + this.queryString());
        this.rows = res.data;
        this.pagination = { ...res.pagination };
        if (!this.allColumns.length) {
          this.allColumns = res.columns;
          this.defaultVisible = res.default_visible;
          if (!this.visibleColumns.length) {
            const saved = JSON.parse(localStorage.getItem('lida-cols') || 'null');
            this.visibleColumns = saved || [...this.defaultVisible];
          }
        }
      } catch (e) {
        console.error(e);
        this.rows = [];
      } finally {
        this.loading = false;
      }
    },

    sortBy(col) {
      if (!this.sortable(col)) return;
      if (this.sort.col === col) {
        this.sort.dir = this.sort.dir === 'asc' ? 'desc' : 'asc';
      } else {
        this.sort.col = col;
        this.sort.dir = 'desc';
      }
      this.reload(false);
    },

    sortable(col) {
      return ['id', 'ts_utc', 'ctx', 'istota', 'pred_hit', 'forma', 'zamer'].includes(col);
    },

    goPage(n) {
      if (n < 1 || n > this.pagination.total_pages) return;
      this.pagination.page = n;
      this.reload(false);
    },

    resetFilters() {
      this.filters = {
        q: '', ctx: '', forma: '', zamer: '', ai_model: '',
        pred_hit: '', error_status: '',
        istota_min: '', istota_max: '',
        include_archived: false,
        per_page: 50,
      };
      this.sort = { col: 'id', dir: 'desc' };
      this.reload(true);
    },

    get activeFilterCount() {
      let n = 0;
      for (const [k, v] of Object.entries(this.filters)) {
        if (k === 'per_page') continue;
        if (v !== '' && v !== false) n++;
      }
      return n;
    },

    toggleColumn(col) {
      const i = this.visibleColumns.indexOf(col);
      if (i >= 0) this.visibleColumns.splice(i, 1);
      else this.visibleColumns.push(col);
      this.saveCols();
    },

    saveCols() {
      localStorage.setItem('lida-cols', JSON.stringify(this.visibleColumns));
    },

    rowClass(row) {
      if (row.error_status === 'CRITICAL' || row.error_status === 'ERROR') return 'error-row';
      if (row.error_status === 'WARN') return 'warn-row';
      if (row.kontext_zmeny === 1) return 'cs-row';
      return '';
    },

    renderCell(row, col) {
      const v = row[col];

      if (col === 'id') return `<span class="cell-id">#${v}</span>`;
      if (col === 'ts_utc' || col === 'ts' || col === 'error_logged_at') {
        if (!v) return '<span class="dim">—</span>';
        return `<span class="text-xs muted tnum" title="${L.escapeHtml(v)}">${L.fmt(v, 'rel')}</span>`;
      }
      if (col === 'ctx') return L.ctxPill(v);
      if (col === 'forma' || col === 'zamer' || col === 'ai_model') {
        return v ? `<span class="text-xs">${L.escapeHtml(v)}</span>` : '<span class="dim">—</span>';
      }
      if (col === 'istota') return L.istotaBar(v);
      if (col === 'pred_hit') return L.predHitBadge(v);
      if (col === 'error_status') {
        if (!v || v === 'OK') return `<span class="badge b-success">OK</span>`;
        const variant = v === 'WARN' ? 'warning' : v === 'ERROR' ? 'danger' : v === 'CRITICAL' ? 'danger' : 'neutral';
        return `<span class="badge b-${variant}">${L.escapeHtml(v)}</span>`;
      }
      if (col === 'kontext_zmeny') {
        return v == 1 ? `<span class="badge b-info" title="kontext_zmeny=1">⇄</span>` : '<span class="dim">0</span>';
      }
      if (col === 'lida_session_id' || col === 'cc_session_id'
          || col === 'cc_user_event_uuid' || col === 'cc_assistant_event_uuid'
          || col === 'legacy_imprint_id') {
        if (!v) return '<span class="dim">—</span>';
        const short = String(v).slice(0, 8);
        return `<code class="text-xs muted" title="${L.escapeHtml(v)}">${L.escapeHtml(short)}…</code>`;
      }
      if (col === 'device_id') return v ? `<span class="badge b-neutral">${L.escapeHtml(v)}</span>` : '<span class="dim">—</span>';
      if (col === 'cwd') {
        if (!v) return '<span class="dim">—</span>';
        const short = String(v).split('/').slice(-2).join('/');
        return `<code class="text-xs muted" title="${L.escapeHtml(v)}">…/${L.escapeHtml(short)}</code>`;
      }
      if (col === 'turn_number') return v != null ? `<span class="text-xs tnum">${v}</span>` : '<span class="dim">—</span>';

      // Long text fields — truncate
      if (['kontext', 'nove', 'pred', 'user_input', 'agent_summary', 'error_detail',
           'error_codes', 'error_action', 'notes'].includes(col)) {
        return L.truncate(v, 80);
      }
      return L.escapeHtml(v == null ? '' : String(v));
    },

    exportUrl(format) {
      const p = new URLSearchParams();
      for (const [k, v] of Object.entries(this.filters)) {
        if (v === '' || v === false || k === 'per_page') continue;
        p.set(k, v);
      }
      p.set('sort', this.sort.col);
      p.set('dir', this.sort.dir);
      return `/api/export/${format}?` + p.toString();
    },

    async openDetail(id) {
      L.openPanel('<div class="loading"><div class="spinner"></div></div>');
      try {
        const res = await L.fetchJSON('/api/imprints/' + id);
        L.openPanel(buildDetailHtml(res));
      } catch (e) {
        L.openPanel('<div class="empty">Chyba: ' + L.escapeHtml(e.message) + '</div>');
      }
    },
  };
}

function buildDetailHtml(res) {
  const L = window.LIDA;
  const r = res.data;

  const groups = [
    {
      title: 'Identifikácia',
      fields: ['id', 'ts_utc', 'ts', 'turn_number', 'lida_session_id', 'cc_session_id',
               'cc_user_event_uuid', 'cc_assistant_event_uuid', 'legacy_imprint_id',
               'device_id', 'cwd', 'ai_model']
    },
    {
      title: 'Klasifikácia',
      fields: ['ctx', 'forma', 'zamer', 'kontext', 'kontext_zmeny']
    },
    {
      title: 'Obsah (čo užívateľ a AI komunikovali)',
      fields: ['user_input', 'agent_summary', 'nove']
    },
    {
      title: 'Predikcia + overenie',
      fields: ['pred', 'istota', 'pred_hit']
    },
    {
      title: 'Errors / audit',
      fields: ['error_status', 'error_codes', 'error_detail', 'error_action', 'error_logged_at', 'notes']
    },
  ];

  function renderField(col, val) {
    if (val === null || val === undefined || val === '') return '<dd class="empty">—</dd>';
    if (col === 'ctx') return `<dd>${L.ctxPill(val)}</dd>`;
    if (col === 'pred_hit') return `<dd>${L.predHitBadge(val)} <span class="text-xs muted">${L.escapeHtml(val)}</span></dd>`;
    if (col === 'istota') return `<dd>${L.istotaBar(val)}</dd>`;
    if (col === 'ts_utc' || col === 'ts' || col === 'error_logged_at') {
      return `<dd class="mono"><span title="${L.fmt(val, 'rel')}">${L.escapeHtml(val)}</span></dd>`;
    }
    if (col === 'cwd' || col.endsWith('_id') || col.endsWith('_uuid') || col === 'device_id' || col === 'ai_model') {
      return `<dd class="mono">${L.escapeHtml(val)}</dd>`;
    }
    if (['kontext', 'nove', 'pred', 'user_input', 'agent_summary',
         'error_detail', 'error_action', 'notes'].includes(col)) {
      return `<dd><pre>${L.escapeHtml(val)}</pre></dd>`;
    }
    if (col === 'kontext_zmeny') {
      return `<dd>${val == 1 ? '<span class="badge b-info">⇄ kontext switch</span>' : '<span class="dim">0</span>'}</dd>`;
    }
    if (col === 'error_status') {
      const variant = val === 'OK' ? 'success' : val === 'WARN' ? 'warning' : 'danger';
      return `<dd><span class="badge b-${variant}">${L.escapeHtml(val)}</span></dd>`;
    }
    return `<dd>${L.escapeHtml(String(val))}</dd>`;
  }

  let body = '';
  for (const g of groups) {
    body += `<section class="side-panel-section"><h3>${L.escapeHtml(g.title)}</h3><dl class="kv">`;
    for (const f of g.fields) {
      body += `<dt><code>${f}</code></dt>${renderField(f, r[f])}`;
    }
    body += `</dl></section>`;
  }

  body += `
    <section class="side-panel-section">
      <h3>[5. ACT] polia</h3>
      <dl class="kv">
        <dt><code>navrh_akcie</code></dt><dd>${r.navrh_akcie ? L.escapeHtml(r.navrh_akcie) : '<span class="empty">—</span>'}</dd>
        <dt><code>ciel</code></dt><dd>${r.ciel ? L.escapeHtml(r.ciel) : '<span class="empty">—</span>'}</dd>
      </dl>
    </section>`;

  const navHtml = `
    <button class="btn" ${res.prev_id ? `onclick="window.location='/imprints?focus=${res.prev_id}'"` : 'disabled'}>‹ Predošlý</button>
    <button class="btn" ${res.next_id ? `onclick="window.location='/imprints?focus=${res.next_id}'"` : 'disabled'}>Ďalší ›</button>
  `;

  return `
    <div class="side-panel-header">
      <h2>Imprint #${r.id}</h2>
      <span class="spacer"></span>
      <a class="btn" href="/imprints/${r.id}" target="_blank" title="Permalink">↗</a>
      <button class="btn btn-icon" onclick="window.LIDA.closePanel()" aria-label="Close">✕</button>
    </div>
    <div class="side-panel-body">
      ${body}
      <div style="display:flex; gap: 0.5rem; margin-top: 1rem;">${navHtml}</div>
    </div>
  `;
}
