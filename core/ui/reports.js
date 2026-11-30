/* ui/reports.js — ranný súhrn (6. 11. 2026; 19. 11. 2026 zoznam sekcií zo servera – všeobecné + z nastavení inštalácie):
   - stránka 🌅 Hlásenia (#hlasenia): sekcie s posledným stavom (stav, čas, riadky), náhľad správy, história z reports_log (30 dní)
   - Nastavenia › karta 🔔 Upozornenia: blok „🌅 Ranný súhrn" (report.enabled, report.time, report.weekly_day, Náhľad, Poslať teraz)
   - Nastavenia › karta 🧩 Moduly (správca): riadok „Hlásenie: vyp / denne / týždenne" pre každú sekciu (data-set=report.<modul>)
   Hooky v app.js (4 riadky): hash #hlasenia, Reports.navItem() v renderRail, Reports.view()/mount() v renderCenter,
   Reports.mountSettings() v settings vetve, Reports.mountModules() na konci loadAdminModules. Uloženie = existujúce „✓ Uložiť" (POST /api/settings).
   Globály z app.js: esc, toast. Server: src/api/routes_reports.py.
   25. 11. 2026: Hlásenia len pre správcu – kto je správca, zistí /api/auth/me (rovnako ako ui/stroj.js); nesprávcovi sa položka menu,
   pohľad ani blok v Nastaveniach nezobrazia a /api/reports/* sa nevolá (služba by mu odpovedala 403). */
(function(){
  const R = { ov: null, hist: null, busy: false, admin: null };   // admin: null = ešte nezistené
  const INP = 'box-sizing:border-box;padding:7px 9px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  const PRE = 'white-space:pre-wrap;word-break:break-word;background:var(--surface-2);border:1px solid var(--line);border-radius:8px;padding:10px 12px;font:inherit;font-size:13px;line-height:1.5;margin:8px 0 0';
  const MODE_LABEL = { off: Tx('vyp'), daily: Tx('denne'), weekly: Tx('týždenne') };
  const ICON = { ok: '🟢', warn: '🟠', alarm: '🔴' };
  const get = p => fetch(p).then(r => r.json()).catch(() => null);
  const post = (p, b) => fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) })
    .then(async r => { const j = await r.json().catch(() => ({})); j._status = r.status; return j; }).catch(() => null);
  const pad = n => String(n).padStart(2, '0');
  function fmtDate(d){ return `${I18N.den(d)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; }
  function fmt(iso){ if (!iso) return '—'; const d = new Date(iso); return isNaN(d) ? esc(String(iso)) : fmtDate(d); }
  function fmtTs(ts){ return ts ? fmtDate(new Date(ts * 1000)) : '—'; }

  async function load(force){ if (R.ov && !force) return R.ov; R.ov = await get('/api/reports/overview'); return R.ov; }
  function navItem(){ return R.admin ? { id: 'hlasenia', ic: '🌅', label: Tx('Hlásenia'), count: '' } : null; }
  async function whoami(){
    const d = await get('/api/auth/me');
    R.admin = !!(d && d.user && d.user.role === 'admin');
    if (R.admin && typeof renderRail === 'function') { try { renderRail(); } catch (x) { /* menu sa doplní pri najbližšom prekreslení */ } }
  }
  function view(){ return `<div id="reportsRoot"><div class="view-head"><div><h1>${Tx('🌅 Hlásenia')}</h1><div class="sub">${Tx('Načítavam…')}</div></div></div></div>`; }

  function modeSelect(m){
    return `<select data-set="report.${esc(m.modul)}" style="${INP};width:auto">${Object.keys(MODE_LABEL).map(k => `<option value="${k}" ${m.mode === k ? 'selected' : ''}>${MODE_LABEL[k]}</option>`).join('')}</select>`;
  }
  function stateText(m){
    if (m.pending) return `<span style="color:var(--ink-3)">${Tx('čaká na údaje – zatiaľ ich nič nedodalo')}</span>`;
    if (!m.ts) return `<span style="color:var(--ink-3)">${m.internal ? Tx('zatiaľ bez behu (vznikne pri náhľade alebo odoslaní)') : Tx('bez údajov')}</span>`;
    if (m.unchecked) return `<span style="color:var(--ink-3)">${Tx('⚪ nekontroluje sa · ${fmt(m.ts)}', {'fmt(m.ts)': fmt(m.ts)})}</span>`;
    return `${ICON[m.status] || ''} ${esc(m.status)} · ${fmt(m.ts)}${m.fresh ? '' : ` <span style="color:var(--p-crit)">${Tx('(staré — bude „bez hlásenia")')}</span>`}`;
  }
  function previewBox(id){
    return `<div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
      <button class="btn btn-sm" data-rep-act="preview">${Tx('👁 Náhľad')}</button>
      <button class="btn btn-sm" data-rep-act="preview-weekly">${Tx('👁 Náhľad (týždenný)')}</button>
      <button class="btn btn-sm" data-rep-act="send">${Tx('📨 Poslať teraz')}</button>
      <span data-rep-info style="font-size:12px;color:var(--ink-3)"></span></div>
      <pre data-rep-pre id="${id}" style="${PRE};display:none"></pre>`;
  }

  /* ---------- stránka Hlásenia ---------- */
  function renderPage(){
    const root = document.getElementById('reportsRoot'); if (!root) return;
    const ov = R.ov;
    if (!ov || !ov.ok) { root.innerHTML = `<div class="view-head"><div><h1>${Tx('🌅 Hlásenia')}</h1><div class="sub" style="color:var(--p-crit)">${Tx('nepodarilo sa načítať (/api/reports/overview)')}</div></div></div>`; return; }
    const s = ov.settings || {};
    const mods = (ov.modules || []).filter(m => !m.merged_into);
    const rows = mods.map(m => `<tr>
        <td style="white-space:nowrap"><b>${m.emoji} ${esc(m.name)}</b><br><small style="color:var(--ink-3)">${esc(m.modul)}${m.internal ? Tx(' · zapisuje služba') : ''}</small></td>
        <td style="white-space:nowrap">${MODE_LABEL[m.mode] || esc(m.mode)}${m.period === 'weekly' ? ` <small style="color:var(--ink-3)">${Tx('(údaje týždenné)')}</small>` : ''}</td>
        <td style="white-space:nowrap">${stateText(m)}</td>
        <td>${m.title ? `<b>${esc(m.title)}</b><br>` : ''}${(m.lines || []).map(l => esc(l)).join('<br>')}${m.detail_url ? `<br><a href="${esc(m.detail_url)}" target="_blank" rel="noopener">detail</a>` : ''}</td>
      </tr>`).join('');
    const skup = (ov.modules || []).find(m => m.merged_into);
    const errs = (ov.errors || []).length ? `<div class="c-sub" style="margin-bottom:8px;color:var(--p-crit)">${Tx('⚠️ Nastavenie sekcií má chybu:<br>${1}', {1: ov.errors.map(e => esc(e)).join('<br>')})}</div>` : '';
    const hist = ((R.hist && R.hist.rows) || []).map(r => `<details style="border-top:1px solid var(--line);padding:6px 0">
        <summary style="cursor:pointer">${Tx('${esc(r.day)} · ${1} · ${2} · ${fmtTs(r.ts)} · ${3} zn.', {'esc(r.day)': esc(r.day), 1: r.kind === 'weekly' ? Tx('týždenný') : Tx('denný'), 2: r.sent_ok ? Tx('✅ odoslané') : Tx('⚠️ neodoslané'), 'fmtTs(r.ts)': fmtTs(r.ts), 3: (r.text || '').length})}</summary>
        <pre style="${PRE}">${r.text || ''}</pre></details>`).join('') || `<div style="color:var(--ink-3);font-size:13px;padding:8px 0">${Tx('Zatiaľ žiadne odoslané hlásenie.')}</div>`;
    root.innerHTML = `
      <div class="view-head">
        <div><h1>${Tx('🌅 Hlásenia')}</h1><div class="sub">${Tx('Jedna ranná Telegram správa zo stavov sekcií · ${1}${2} · posledné odoslanie: ${3}', {1: s.enabled ? Tx('zapnuté, čas ${esc(s.time)}, týždenné sekcie v deň ${1}', {'esc(s.time)': esc(s.time), 1: (ov.days || [])[s.weekly_day - 1] || s.weekly_day}) : Tx('<b>vypnuté</b> (Nastavenia › 🔔 Upozornenia › 🌅 Ranný súhrn)'), 2: s.enabled && !s.notify_enabled ? ` · <span style="color:var(--p-crit)">${Tx('Telegram upozornenia sú vypnuté → nič sa nepošle')}</span>` : '', 3: esc(s.last_day || '—')})}</div></div>
        <div class="right"><button class="btn" data-view="settings">${Tx('⚙️ Nastavenia')}</button></div>
      </div>
      <div class="case-card" style="margin-bottom:16px">
        <div class="c-title" style="margin-bottom:4px">${Tx('🧩 Sekcie a posledný stav')}</div>
        <div class="c-sub" style="margin-bottom:8px">${Tx('Každá sekcia má stavový súbor <code>${1}/&lt;sekcia&gt;.json</code>; zapisuje ho služba alebo skript, ktorý údaje sekcie dodáva. Chýbajúci alebo starší než 26 h (týždenný 8 dní) = riadok „⚠️ bez hlásenia". Či je sekcia v súhrne, sa mení v Nastaveniach › 🧩 Moduly (správca).${2}', {1: esc(ov.dir || ''), 2: ov.page_url ? '' : Tx(' Adresa aplikácie nie je nastavená, preto sa odkaz na túto stránku do správy nepridáva.')})}</div>
        ${errs}
        <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Sekcia')}</th><th>${Tx('Hlásenie')}</th><th>${Tx('Stav')}</th><th>${Tx('Posledné riadky')}</th></tr></thead><tbody>${rows}</tbody></table></div>
        ${skup ? `<div class="c-sub" style="margin-top:8px">${Tx('🤖 Automatika skupín: ${stateText(skup)} — zlučuje sa do sekcie 📬 Pošta a prípady.', {'stateText(skup)': stateText(skup)})}</div>` : ''}
        ${previewBox('reportsPrePage')}
      </div>
      <div class="case-card">
        <div class="c-title" style="margin-bottom:4px">${Tx('🕘 História (30 dní)')}</div>
        <div class="c-sub" style="margin-bottom:6px">${Tx('Každá správa odoslaná v nastavenom čase alebo tlačidlom „Poslať teraz".')}</div>
        ${hist}
      </div>`;
  }
  async function mount(){
    if (R.admin === null) await whoami();
    if (!R.admin) { const root = document.getElementById('reportsRoot'); if (root) root.innerHTML = `<div class="view-head"><div><h1>${Tx('🌅 Hlásenia')}</h1><div class="sub">${Tx('Túto časť vidí len správca.')}</div></div></div>`; return; }
    await load(true);
    R.hist = await get('/api/reports/history?days=30');
    renderPage();
  }

  /* ---------- Nastavenia › 🔔 Upozornenia: blok Ranný súhrn ---------- */
  function cardByTitle(prefix){
    const t = Array.from(document.querySelectorAll('.c-title')).find(e => (e.textContent || '').trim().startsWith(prefix));
    return t ? t.closest('.case-card') : null;
  }
  function mountSettings(){
    if (R.admin === null) { whoami().then(() => { if (R.admin) mountSettings(); }); return; }
    if (!R.admin) return;
    if (document.getElementById('reportsSettingsBox')) return;
    const card = cardByTitle('🔔'); if (!card) return;
    card.insertAdjacentHTML('beforeend', `<div id="reportsSettingsBox" style="border-top:1px solid var(--line);margin-top:12px;padding-top:10px;color:var(--ink-3);font-size:13px">${Tx('🌅 Ranný súhrn — načítavam…')}</div>`);
    load().then(renderSettings);
  }
  function renderSettings(){
    const box = document.getElementById('reportsSettingsBox'); if (!box || !R.ov || !R.ov.ok) return;
    const s = R.ov.settings || {}, days = R.ov.days || [];
    const vSuhrne = (R.ov.modules || []).filter(m => !m.merged_into && m.mode !== 'off').map(m => `${m.emoji} ${esc(m.name)}`);
    box.style.color = ''; box.style.fontSize = '';
    box.innerHTML = `
      <div class="c-title" style="margin-bottom:4px">${Tx('🌅 Ranný súhrn')}</div>
      <div class="c-sub" style="margin-bottom:8px">${Tx('Jedna Telegram správa denne so stavom sekcií. Teraz v súhrne: ${1}. Posiela sa len pri zapnutých Telegram upozorneniach. Ktoré sekcie: karta 🧩 Moduly (správca). Uloží sa tlačidlom „✓ Uložiť" hore.', {1: vSuhrne.length ? vSuhrne.join(', ') : Tx('žiadna sekcia')})}</div>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
        <input type="checkbox" data-set="report.enabled" ${s.enabled ? 'checked' : ''}>
        <span>${Tx('Ranný súhrn zapnutý <small style="color:var(--ink-3)">(predvolene vypnutý; kým nezapneš, nič sa neposiela)</small>')}</span>
      </label>
      <div style="display:flex;gap:16px;flex-wrap:wrap">
        <label style="flex:1;min-width:160px;font-size:12px;color:var(--ink-3)">${Tx('Čas odoslania (lokálny)')}
          <input type="time" data-set="report.time" value="${esc(s.time || '07:00')}" style="width:100%;${INP};margin-top:4px"></label>
        <label style="flex:1;min-width:200px;font-size:12px;color:var(--ink-3)">${Tx('Týždenné sekcie v deň')}
          <select data-set="report.weekly_day" style="width:100%;${INP};margin-top:4px">${days.map((d, i) => `<option value="${i + 1}" ${Number(s.weekly_day) === i + 1 ? 'selected' : ''}>${d}</option>`).join('')}</select></label>
      </div>
      <div class="c-sub" style="margin-top:8px">${Tx('Posledné odoslanie: ${1} ·', {1: esc(s.last_day || '—')})} <button class="btn btn-sm" data-view="hlasenia">${Tx('🌅 stránka Hlásenia')}</button></div>
      ${previewBox('reportsPreSettings')}`;
  }

  /* ---------- Nastavenia › 🧩 Moduly (správca): riadky Hlásenie pre každú sekciu ---------- */
  function mountModules(){
    if (document.getElementById('reportsModulesBox')) return;
    const MODULY = Tx('🧩 Moduly'), nadpis = Array.from(document.querySelectorAll('.c-title')).find(e => (e.textContent || '').trim().startsWith('🧩 Moduly'));   // nadpis karty kreslí ui/app_nastavenia.js – nájde sa preložený aj nepreložený
    const card = document.querySelector('.case-card[data-karta="moduly"]') || cardByTitle(MODULY) || (nadpis ? nadpis.closest('.case-card') : null); if (!card) return;   // spojenie 2c+2d: karta sa hľadá podľa atribútu (nezávisle od jazyka), podľa nadpisu len pri staršej obrazovke Nastavení
    card.insertAdjacentHTML('beforeend', `<div id="reportsModulesBox" style="border-top:1px solid var(--line);margin-top:10px;padding-top:10px;color:var(--ink-3);font-size:13px">${Tx('🌅 Hlásenia v rannom súhrne — načítavam…')}</div>`);
    load().then(renderModules);
  }
  function renderModules(){
    const box = document.getElementById('reportsModulesBox'); if (!box || !R.ov || !R.ov.ok) return;
    const mods = (R.ov.modules || []).filter(m => !m.merged_into);
    box.style.color = ''; box.style.fontSize = '';
    box.innerHTML = `
      <div style="font-weight:700;margin-bottom:2px">${Tx('🌅 Hlásenie v rannom súhrne (podľa sekcií)')}</div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('vyp = sekcia sa v súhrne nezobrazí (jej stav sa zapisuje ďalej) · denne · týždenne = len v deň týždenných sekcií. Uloží sa tlačidlom „✓ Uložiť" hore.')}</div>
      ${mods.map(m => `<div style="display:flex;align-items:center;gap:10px;padding:5px 0;border-top:1px solid var(--line);flex-wrap:wrap">
        <span style="flex:1;min-width:160px"><b>${m.emoji} ${esc(m.name)}</b> <small style="color:var(--ink-3)">${esc(m.modul)}</small></span>
        <span style="font-size:12px;min-width:180px">${stateText(m)}</span>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Hlásenie: ${modeSelect(m)}', {'modeSelect(m)': modeSelect(m)})}</label>
      </div>`).join('')}`;
  }

  /* ---------- náhľad + poslať teraz ---------- */
  function showPreview(text, info){
    document.querySelectorAll('[data-rep-pre]').forEach(p => { p.style.display = ''; p.innerHTML = text; });
    document.querySelectorAll('[data-rep-info]').forEach(i => { i.textContent = info; });
  }
  async function doPreview(weekly){
    if (R.busy) return; R.busy = true;
    showPreview(Tx('Zostavujem… (kontroly môžu trvať do 10 s)'), '');
    const r = await get('/api/reports/preview?weekly=' + (weekly ? 1 : 0));
    R.busy = false;
    if (!r || !r.ok) { showPreview('', Tx('⚠️ náhľad zlyhal') + (r && r.error ? ': ' + r.error : '')); return; }
    showPreview(r.text, Tx('${1} · ${r.length}/${r.limit} zn.', {1: r.kind === 'weekly' ? Tx('týždenný') : Tx('denný'), 'r.length': r.length, 'r.limit': r.limit}));
    if (R.ov) load(true).then(() => { if (document.getElementById('reportsModulesBox')) renderModules(); });
  }
  async function doSend(){
    if (R.busy) return;
    if (!confirm(Tx('Poslať ranný súhrn na Telegram teraz?'))) return;
    R.busy = true; showPreview(Tx('Posielam…'), '');
    const r = await post('/api/reports/send', {});
    R.busy = false;
    if (!r) { showPreview('', Tx('⚠️ odoslanie zlyhalo')); return; }
    if (r._status === 403) { showPreview('', Tx('⚠️ len správca')); toast(Tx('⚠️ Poslať teraz môže len správca'), 5); return; }
    showPreview(r.text || '', r.sent ? Tx('✅ odoslané na Telegram') : Tx('⚠️ neodoslané: ') + (r.reason || r.error || ''));
    toast(r.sent ? Tx('✅ Ranný súhrn odoslaný') : Tx('⚠️ Neodoslané: ') + (r.reason || r.error || ''), 6);
    if (document.getElementById('reportsRoot')) { R.hist = await get('/api/reports/history?days=30'); await load(true); renderPage(); showPreview(r.text || '', r.sent ? Tx('✅ odoslané na Telegram') : Tx('⚠️ neodoslané: ') + (r.reason || '')); }
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-rep-act]'); if (!b) return;
    e.stopPropagation(); e.preventDefault();
    const a = b.dataset.repAct;
    if (a === 'preview') doPreview(false);
    else if (a === 'preview-weekly') doPreview(true);
    else if (a === 'send') doSend();
  }, true);

  window.Reports = { navItem, view, mount, mountSettings, mountModules, load, state: R };
  if (typeof document !== 'undefined' && typeof fetch === 'function') whoami();
})();
