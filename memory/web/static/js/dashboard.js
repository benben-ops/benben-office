// Dashboard logic — KPI, charts, MCP widget, recent imprints, heatmap.
(function () {
  const { $, fetchJSON, ctxPill, predHitBadge, istotaBar, escapeHtml, truncate, fmt } = window.LIDA;

  function chartTheme() {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    return {
      grid: isDark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)',
      text: isDark ? '#94a3b8' : '#475569',
      accent: isDark ? '#22d3ee' : '#0891b2',
      palette: ['#22d3ee', '#a855f7', '#10b981', '#f59e0b', '#ef4444', '#6366f1', '#ec4899', '#0891b2', '#84cc16', '#f43f5e'],
    };
  }

  let charts = {};

  async function loadDashboard() {
    const data = await fetchJSON('/api/stats/dashboard');

    // KPI cards
    const kpi = $('#kpi-cards');
    const accStr = data.accuracy != null ? `${data.accuracy.toFixed(1)} %` : '—';
    const accSub = data.verified ? `${data.verified} overených · hit ${data.hit} · partial ${data.partial} · miss ${data.miss}` : 'žiadne overenia';
    const deltaArrow = data.today_delta > 0 ? '↑' : data.today_delta < 0 ? '↓' : '→';
    const deltaCls = data.today_delta > 0 ? 'kpi-delta-up' : data.today_delta < 0 ? 'kpi-delta-down' : '';

    kpi.innerHTML = `
      <div class="kpi">
        <div class="kpi-label">Celkom záznamov</div>
        <div class="kpi-value tnum">${data.total.toLocaleString('sk-SK')}</div>
        <div class="kpi-sub">v3: ${data.total_v3} · legacy: ${data.total_legacy_only}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Posledných 24h</div>
        <div class="kpi-value tnum">${data.today}</div>
        <div class="kpi-sub ${deltaCls}">${deltaArrow} ${Math.abs(data.today_delta)} vs predošlý deň</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Presnosť globálna</div>
        <div class="kpi-value tnum">${accStr}</div>
        <div class="kpi-sub">${accSub}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">DB veľkosť</div>
        <div class="kpi-value tnum">${data.db_size_mb} MB</div>
        <div class="kpi-sub">${data.sessions} sessions · ${data.patterns} vzorov</div>
      </div>
    `;

    // MCP widget
    const mcp = data.mcp;
    const dotCls = mcp.running ? 'ok' : 'err';
    const errBadge = mcp.errors_unresolved > 0
      ? `<span class="badge b-danger">${mcp.errors_unresolved} unresolved</span>` : `<span class="badge b-success">OK</span>`;
    $('#mcp-widget').innerHTML = `
      <div class="card-h">🔌 MCP Status</div>
      <dl class="kv">
        <dt>Status</dt><dd><span class="status-dot ${dotCls}"></span>${mcp.running ? 'Running' : 'Stopped'}</dd>
        <dt>Inštancie</dt><dd class="tnum">${mcp.instance_count}${mcp.instance_count > 1 ? ' <span class="dim">(multi-window)</span>' : ''}</dd>
        <dt>Verzia</dt><dd>v${mcp.server_version} · schema v${mcp.schema_version}</dd>
        <dt>DB</dt><dd class="tnum">${mcp.db_size_mb} MB</dd>
        <dt>Posledný call</dt><dd>${mcp.last_imprint ? fmt(mcp.last_imprint.ts_utc, 'rel') + ' · <code>' + escapeHtml(mcp.last_imprint.ctx) + '</code>' : '<span class="dim">žiadny</span>'}</dd>
        <dt>Errors</dt><dd>${errBadge}</dd>
      </dl>
      <div class="mt-2"><a href="/mcp" class="btn btn-icon" style="width:100%; justify-content:center;">Otvoriť MCP Console →</a></div>
    `;
  }

  async function loadActivity() {
    const data = await fetchJSON('/api/stats/activity?days=30');
    const t = chartTheme();
    const ctx = $('#chart-activity').getContext('2d');
    if (charts.activity) charts.activity.destroy();
    charts.activity = new Chart(ctx, {
      type: 'line',
      data: {
        labels: data.map(r => r.day.slice(5)),
        datasets: [{
          label: 'Imprints',
          data: data.map(r => r.count),
          borderColor: t.accent,
          backgroundColor: t.accent + '33',
          fill: true,
          tension: 0.3,
          pointRadius: 0,
          pointHoverRadius: 4,
        }],
      },
      options: chartOptions(t, { yBeginZero: true }),
    });
  }

  async function loadDistributions() {
    const [forma, zamer, dash] = await Promise.all([
      fetchJSON('/api/stats/forma'),
      fetchJSON('/api/stats/zamer'),
      fetchJSON('/api/stats/dashboard'),
    ]);
    const t = chartTheme();

    if (charts.forma) charts.forma.destroy();
    charts.forma = new Chart($('#chart-forma'), {
      type: 'doughnut',
      data: {
        labels: forma.map(r => r.forma),
        datasets: [{ data: forma.map(r => r.count), backgroundColor: t.palette, borderWidth: 0 }],
      },
      options: doughnutOptions(t),
    });

    if (charts.zamer) charts.zamer.destroy();
    charts.zamer = new Chart($('#chart-zamer'), {
      type: 'doughnut',
      data: {
        labels: zamer.map(r => r.zamer),
        datasets: [{ data: zamer.map(r => r.count), backgroundColor: t.palette, borderWidth: 0 }],
      },
      options: doughnutOptions(t),
    });

    if (charts.predhit) charts.predhit.destroy();
    charts.predhit = new Chart($('#chart-predhit'), {
      type: 'doughnut',
      data: {
        labels: ['hit', 'partial', 'miss', 'context_switch'],
        datasets: [{
          data: [dash.hit, dash.partial, dash.miss, dash.context_switch],
          backgroundColor: ['#10b981', '#f59e0b', '#ef4444', '#6366f1'],
          borderWidth: 0,
        }],
      },
      options: doughnutOptions(t),
    });
  }

  function chartOptions(t, { yBeginZero = false } = {}) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: t.text, font: { size: 10 } }, grid: { color: t.grid } },
        y: { beginAtZero: yBeginZero, ticks: { color: t.text, font: { size: 10 } }, grid: { color: t.grid } },
      },
    };
  }

  function doughnutOptions(t) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'bottom',
          labels: { color: t.text, font: { size: 11 }, padding: 8, boxWidth: 10 },
        },
      },
      cutout: '60%',
    };
  }

  async function loadTopContexts() {
    const rows = await fetchJSON('/api/stats/contexts?limit=10');
    const max = Math.max(1, ...rows.map(r => r.count));
    $('#top-contexts').innerHTML = `
      <div style="display:flex; flex-direction:column; gap:0.5rem;">
        ${rows.map(r => {
          const pct = (r.count / max) * 100;
          const accStr = r.accuracy != null ? `${r.accuracy}% (${r.verified})` : '<span class="dim">—</span>';
          return `
            <div>
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.2rem;">
                <span style="font-size:0.8125rem;">${ctxPill(r.ctx)}</span>
                <span class="text-xs muted tnum">${r.count} · ${accStr}</span>
              </div>
              <div style="height:4px; background:var(--surface-2); border-radius:2px; overflow:hidden;">
                <div style="width:${pct}%; height:100%; background:var(--accent); border-radius:2px;"></div>
              </div>
            </div>
          `;
        }).join('')}
      </div>
    `;
  }

  async function loadHeatmap() {
    const data = await fetchJSON('/api/stats/heatmap');
    const grid = Array(7).fill(0).map(() => Array(24).fill(0));
    let maxCount = 0;
    data.forEach(r => {
      const dow = r.dow === 0 ? 6 : r.dow - 1;
      grid[dow][r.hour] = r.count;
      if (r.count > maxCount) maxCount = r.count;
    });
    const days = ['Po', 'Ut', 'St', 'Št', 'Pi', 'So', 'Ne'];

    let html = '<div></div>';
    for (let h = 0; h < 24; h++) {
      html += `<div style="text-align:center; font-size:0.5625rem;">${h}</div>`;
    }
    for (let d = 0; d < 7; d++) {
      html += `<div style="font-size:0.625rem; text-align:right; padding-right:4px;">${days[d]}</div>`;
      for (let h = 0; h < 24; h++) {
        const count = grid[d][h];
        const intensity = maxCount > 0 ? count / maxCount : 0;
        const bg = intensity === 0 ? 'var(--surface-2)'
                   : `color-mix(in srgb, var(--accent) ${Math.round(intensity * 80) + 10}%, var(--surface-2))`;
        html += `<div class="hm-cell" style="background:${bg}" title="${days[d]} ${h}:00 → ${count}"></div>`;
      }
    }
    $('#heatmap').innerHTML = html;
  }

  async function loadRecent() {
    const rows = await fetchJSON('/api/stats/recent?limit=15');
    if (!rows.length) {
      $('#recent-imprints').innerHTML = '<div class="empty"><div class="empty-icon">📭</div>Žiadne záznamy</div>';
      return;
    }
    $('#recent-imprints').innerHTML = `
      <div class="table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th class="no-sort">#</th>
            <th class="no-sort">Čas</th>
            <th class="no-sort">Kontext</th>
            <th class="no-sort">Forma</th>
            <th class="no-sort">Zámer</th>
            <th class="no-sort">Kontext text</th>
            <th class="no-sort">Istota</th>
            <th class="no-sort">Pred</th>
          </tr>
        </thead>
        <tbody>
          ${rows.map(r => `
            <tr onclick="location.href='/imprints/${r.id}'">
              <td class="cell-id">#${r.id}</td>
              <td class="text-xs muted tnum" title="${escapeHtml(r.ts_utc || '')}">${fmt(r.ts_utc, 'rel')}</td>
              <td>${ctxPill(r.ctx)}</td>
              <td class="text-xs">${escapeHtml(r.forma || '')}</td>
              <td class="text-xs">${escapeHtml(r.zamer || '')}</td>
              <td class="cell-truncate text-xs">${truncate(r.kontext, 60)}</td>
              <td>${istotaBar(r.istota)}</td>
              <td>${predHitBadge(r.pred_hit)}</td>
            </tr>
          `).join('')}
        </tbody>
      </table>
      </div>
    `;
  }

  async function loadAll() {
    try {
      await Promise.all([
        loadDashboard(),
        loadActivity(),
        loadDistributions(),
        loadTopContexts(),
        loadHeatmap(),
        loadRecent(),
      ]);
    } catch (e) {
      console.error('Dashboard load failed:', e);
    }
  }

  document.addEventListener('lida-refresh', loadAll);
  document.addEventListener('theme-change', () => {
    loadActivity();
    loadDistributions();
    loadHeatmap();
  });
  loadAll();
})();
