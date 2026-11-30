/* ui/automatizacia.js — A1 dlaždica 🤖 AUTOMATIZÁCIA (9. 11. 2026, plán plans/plan-automatizacia-v1-2026-11-09.md §3, §5 A1):
   - view `mod:automatizacia` (nav položku dodáva /api/modules z manifestu src/mods/automatizacia/manifest.py; hooky v app.js: viewModule + renderCenter)
   - Prehľad: karty zoskupené podľa zdroja (✉️ pošta · ⏰ čas · 📡 signály/rutiny · 🧠 centrála/agenti · 🗓 timery/cron · 🧩 iné):
     bodka stavu posledného behu, čas (relatívne + ISO v title), počty 7 dní (behy / chyby), režim, prepínač zapnutá (len admin → POST prepnut, audit robí server)
   - Detail (klik na kartu) = modal s 3 záložkami: Tok (udalosť → kroky → výsledok, stav krokov z posledného behu), História (tabuľka behov,
     filter „len chyby", klik na riadok rozbalí kroky, odkazy na mail / prípad / skupinu / hlásenia), Info (register)
   - Pravidlá pošty: len čítanie `mail_rules` (engine = fáza A2) · Denné kontroly (A3): stav + časy (admin upraví, Uložiť → kontroly_nastav),
     posledný beh ráno/poobede, náhľad textov (kontroly), „Poslať teraz“ s potvrdením v stránke (kontroly_poslat, len admin)
   Server (A0): POST /api/mod/automatizacia/<prehlad|zoznam|tok|historia|pravidla|prepnut|obnov_adaptery> — tvary polí presne podľa src/modules/automatizacia.py.
   Bez knižníc. Globály z app.js: esc, toast, state, openMail (odkaz #mail/<id>); z groups.js: Groups.openGroup (odkaz #skupina/<id>).
   Farby stavov cez CSS premenné (--p-info ok, --p-high warn, --p-crit error, --p-noise nikdy/skipped, --ai beží). */
(function(){
  const A = { ov: null, reg: null, prav: null, test: null, admin: false, lenChyby: false, group: true, open: null, tab: 'tok', tok: null, hist: null, histChyby: false, busy: false, loaded: false,
              kon: null, konBusy: false, konConfirm: null };   // A3: denné kontroly (stav z API kontroly, potvrdenie „Poslať teraz“ v stránke)
  try { A.lenChyby = localStorage.getItem('v6.auto.lenChyby') === '1'; A.group = localStorage.getItem('v6.auto.group') !== '0'; } catch (e) {}

  const API = (action, payload) => fetch('/api/mod/automatizacia/' + encodeURIComponent(action), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload || {}) })
    .then(async r => { const j = await r.json().catch(() => ({ ok: false, error: Tx('odpoveď nie je JSON') })); if (!j.ok && !j.error) j.error = 'HTTP ' + r.status; return j; })
    .catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
  const att = s => esc(s).replace(/"/g, '&quot;');   // esc z app.js nerieši úvodzovky → pre atribúty
  const pad = n => String(n).padStart(2, '0');

  /* zoskupenie podľa zdroja (plán §3: 4 skupiny + cron + iné); signal+rutina a centrala+agent spolu */
  const GROUPS = [
    { id: 'mail',     ic: '✉️', label: Tx('Pošta'),                        zdroje: ['mail'] },
    { id: 'cas',      ic: '⏰', label: Tx('Čas (plánovač v6)'),            zdroje: ['cas'] },
    { id: 'signal',   ic: '📡', label: Tx('Signály a rutiny projektov'),   zdroje: ['signal', 'rutina'] },
    { id: 'centrala', ic: '🧠', label: Tx('Centrála a agenti'),            zdroje: ['centrala', 'agent'] },
    { id: 'cron',     ic: '🗓', label: Tx('Timery a cron'),                zdroje: ['cron'] },
    { id: 'ine',      ic: '🧩', label: Tx('Iné'),                          zdroje: ['ine'] },
  ];
  const groupOf = z => GROUPS.find(g => g.zdroje.includes(z)) || GROUPS[GROUPS.length - 1];
  const ZDROJ_LABEL = { mail: Tx('pošta'), cas: Tx('čas'), signal: Tx('signál'), rutina: Tx('rutina'), cron: 'timer / cron', centrala: Tx('centrála'), agent: 'agent', ine: Tx('iné') };
  const STAV = {
    ok:      { c: 'var(--p-info)',  t: 'ok',          d: '●' },
    warn:    { c: 'var(--p-high)',  t: Tx('varovanie'),   d: '●' },
    error:   { c: 'var(--p-crit)',  t: Tx('chyba'),       d: '●' },
    skipped: { c: 'var(--p-noise)', t: Tx('preskočené'),  d: '◐' },
    running: { c: 'var(--ai)',      t: Tx('beží'),        d: '◉' },
    none:    { c: 'var(--p-noise)', t: Tx('nikdy nebežalo'), d: '○' },
  };
  const stav = s => STAV[s] || STAV.none;
  const REZIM = { navrh: Tx('návrh', null, 'ui_projekty_dokumenty_automatizacia'), auto: 'auto', info: 'info' };
  const rezimChip = r => `<span class="auto-chip auto-rezim-${att(r)}" title="${Tx('režim: návrh = len navrhuje · auto = vykonáva · info = len evidencia behov')}">${esc(REZIM[r] || r || '—')}</span>`;

  /* ---------- čas ---------- */
  function rel(iso){
    if (!iso) return '—';
    const d = new Date(iso); if (isNaN(d)) return esc(String(iso));
    const s = Math.round((Date.now() - d.getTime()) / 1000);
    if (s < -60) return Tx('o ') + Math.round(-s / 60) + ' min';
    if (s < 60) return Tx('práve teraz');
    if (s < 3600) return Tx('pred ${n} min', {n: Math.round(s / 60)});
    if (s < 86400) return Tx('pred ${n} h', {n: Math.round(s / 3600)});
    if (s < 86400 * 30) return Tx('pred ${n} d', {n: Math.round(s / 86400)});
    return I18N.den(d, true);
  }
  function fmt(iso){ if (!iso) return '—'; const d = new Date(iso); return isNaN(d) ? esc(String(iso)) : `${I18N.den(d)} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; }
  function fmtMs(ms){ if (ms == null || ms === '') return '—'; ms = Number(ms); if (isNaN(ms)) return esc(String(ms)); if (ms < 1000) return ms + ' ms'; if (ms < 60000) return (ms / 1000).toFixed(1) + ' s'; return Math.round(ms / 60000) + ' min'; }
  const timeSpan = iso => `<span title="${att(iso || '')}">${rel(iso)}</span>`;

  /* ---------- odkazy (odkaz = URL | #case/<id> | #mail/<rowid> | #skupina/<id> | /#hlasenia | cesta) ---------- */
  function linkHTML(odkaz, label){
    if (!odkaz) return '';
    const o = String(odkaz), l = label || null;
    let m;
    if (/^https?:\/\//i.test(o)) return `<a href="${att(o)}" target="_blank" rel="noopener" title="${att(o)}">${esc(l || Tx('otvoriť ↗'))}</a>`;
    if ((m = o.match(/^#case\/(.+)$/))) return `<a href="#case/${att(m[1])}" data-auto-act="close" title="${Tx('otvoriť prípad')}">${esc(l || Tx('🗂️ prípad'))}</a>`;
    if ((m = o.match(/^#mail\/(\d+)$/))) return `<button class="auto-link" data-auto-mail="${att(m[1])}" title="${Tx('otvoriť e-mail')}">${esc(l || Tx('✉️ mail #') + m[1])}</button>`;
    if ((m = o.match(/^#skupina\/(.+)$/))) return `<button class="auto-link" data-auto-group="${att(m[1])}" title="${Tx('otvoriť skupinu')}">${esc(l || Tx('🧩 skupina'))}</button>`;
    if (/^\/?#hlasenia$/.test(o)) return `<button class="auto-link" data-view="hlasenia" title="${Tx('stránka Hlásenia')}">${esc(l || Tx('🌅 hlásenia'))}</button>`;
    if (/^\/?#mod:[a-z0-9_-]+$/.test(o)) return `<button class="auto-link" data-view="${att(o.replace(/^\/?#/, ''))}">${esc(l || o)}</button>`;
    return `<code title="${att(o)}" style="font-size:11px;word-break:break-all">${esc(l || (o.length > 48 ? '…' + o.slice(-46) : o))}</code>`;
  }
  const auditHTML = ids => ids ? `<small style="color:var(--ink-3)" title="${Tx('riadky audit_log (Nastavenia › Audit)')}">audit #${esc(ids)}</small>` : '';

  /* ---------- CSS (len pre túto stránku; media queries sa inline nedajú) ---------- */
  const CSS = `
  .auto-bar { display:flex; gap:10px; flex-wrap:wrap; align-items:center; margin: 0 0 14px; font-size:13px; color:var(--ink-2); }
  .auto-bar label { display:inline-flex; align-items:center; gap:6px; cursor:pointer; }
  .auto-sum { display:flex; gap:14px; flex-wrap:wrap; font-size:12px; color:var(--ink-3); }
  .auto-sum b { color:var(--ink); }
  .auto-sect { margin: 18px 0 8px; display:flex; align-items:baseline; gap:8px; }
  .auto-sect h2 { font-size:15px; font-weight:800; letter-spacing:-.2px; }
  .auto-sect small { color:var(--ink-3); font-size:12px; }
  .auto-grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(min(260px, 100%), 1fr)); gap:10px; }
  /* 9. 11. 2026 (TG, mobil): grid položky majú implicitne min-width:auto → dlhý nowrap text (výsledok, chyba, chip) roztiahol karty za okraj obrazovky */
  #autoRoot { min-width:0; max-width:100%; overflow-x:hidden; }
  .auto-card, .auto-card .m, .auto-card .err, .auto-card .t .n, .auto-card .foot { min-width:0; max-width:100%; }
  .auto-card .m > span, .auto-card .foot > span { min-width:0; overflow-wrap:anywhere; }
  .auto-chip, .auto-card .m code { max-width:100%; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; display:inline-block; vertical-align:bottom; }
  .auto-tbl { max-width:100%; overflow-x:auto; }
  @media (max-width: 560px){ .auto-modal .modal { max-width:100%; width:100%; } .auto-flow .box { min-width:120px; } }
  .auto-card { background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:12px 14px; box-shadow:var(--sh-1); cursor:pointer; display:flex; flex-direction:column; gap:6px; transition: box-shadow .15s, transform .08s; }
  .auto-card:hover { box-shadow:var(--sh-2); transform: translateY(-1px); }
  .auto-card.off { opacity:.62; }
  .auto-card .t { display:flex; align-items:flex-start; gap:8px; }
  .auto-card .t .dot { font-size:14px; line-height:1.3; flex-shrink:0; }
  .auto-card .t .n { font-weight:700; font-size:13.5px; line-height:1.3; flex:1; }
  .auto-card .m { display:flex; gap:8px; flex-wrap:wrap; align-items:center; font-size:12px; color:var(--ink-3); }
  .auto-card .m b { color:var(--ink-2); font-weight:700; }
  .auto-card .err { font-size:12px; color:var(--p-crit); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .auto-card .foot { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-top:2px; }
  .auto-chip { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; background:var(--surface-2); color:var(--ink-2); border:1px solid var(--line); }
  .auto-rezim-auto { background:var(--ai-soft); color:var(--ai); border-color:transparent; }
  .auto-rezim-navrh { background:#FFF4D6; color:#8A5A00; border-color:transparent; }
  .auto-sw { display:inline-flex; align-items:center; gap:6px; font-size:12px; color:var(--ink-3); cursor:pointer; }
  .auto-sw input { width:16px; height:16px; cursor:pointer; }
  .auto-sw input:disabled { cursor:not-allowed; }
  .auto-link { background:none; border:none; padding:0; color:var(--ai); font:inherit; font-size:inherit; cursor:pointer; text-decoration:underline; }
  .auto-modal .modal { max-width: 980px; }
  .auto-head { padding:18px 22px 0; }
  .auto-head .ttl { font-size:18px; font-weight:800; letter-spacing:-.3px; padding-right:40px; display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .auto-head .sub { color:var(--ink-3); font-size:12.5px; margin-top:4px; display:flex; gap:10px; flex-wrap:wrap; }
  .auto-tabs { display:flex; gap:4px; padding:12px 22px 0; border-bottom:1px solid var(--line); }
  .auto-tabs button { background:none; border:none; border-bottom:2px solid transparent; padding:8px 12px; font:inherit; font-size:13px; font-weight:700; color:var(--ink-3); cursor:pointer; }
  .auto-tabs button.on { color:var(--ink); border-bottom-color:var(--ai); }
  .auto-body { padding:16px 22px 22px; font-size:13px; }
  .auto-flow { display:flex; align-items:stretch; gap:6px; overflow-x:auto; padding:6px 2px 10px; }
  .auto-flow .box { flex: 0 0 auto; min-width:150px; max-width:230px; border:1px solid var(--line); border-radius:var(--r-md); padding:10px 12px; background:var(--surface-2); display:flex; flex-direction:column; gap:4px; }
  .auto-flow .box.ev { background:var(--ai-soft); border-color:transparent; }
  .auto-flow .box.res { background:var(--surface); border-style:dashed; }
  .auto-flow .box .k { font-size:11px; font-weight:800; text-transform:uppercase; letter-spacing:.5px; color:var(--ink-3); }
  .auto-flow .box .n { font-weight:700; font-size:13px; line-height:1.3; word-break:break-word; }
  .auto-flow .box .s { font-size:11.5px; color:var(--ink-3); }
  .auto-flow .box .d { font-size:11.5px; color:var(--ink-2); word-break:break-word; }
  .auto-flow .arr { align-self:center; color:var(--ink-3); font-size:18px; flex-shrink:0; }
  .auto-tbl { overflow:auto; border:1px solid var(--line); border-radius:var(--r-md); }
  .auto-tbl table { width:100%; border-collapse:collapse; font-size:12.5px; min-width:640px; }
  .auto-tbl th, .auto-tbl td { text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  .auto-tbl th { color:var(--ink-3); font-weight:600; background:var(--surface-2); position:sticky; top:0; }
  .auto-tbl tr.row { cursor:pointer; }
  .auto-tbl tr.row:hover td { background:var(--surface-3); }
  .auto-tbl tr.sub td { background:var(--surface-2); font-size:12px; }
  .auto-steps { display:flex; flex-direction:column; gap:3px; }
  .auto-steps div { display:flex; gap:8px; align-items:baseline; }
  .auto-kv { display:grid; grid-template-columns: 150px 1fr; gap:6px 14px; font-size:13px; }
  .auto-kv dt { color:var(--ink-3); }
  .auto-kv dd { word-break:break-word; }
  .auto-empty { color:var(--ink-3); font-size:13px; padding:10px 0; }
  .auto-err { color:var(--p-crit); font-size:13px; padding:8px 0; }
  /* A3 denné kontroly: karty ráno / poobede (mobil: min-width:0, bez nowrap, pre zalamuje) */
  .auto-kon { min-width:0; max-width:100%; }
  .auto-kon-grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr)); gap:10px; margin-top:8px; }
  .auto-kon-card { min-width:0; max-width:100%; border:1px solid var(--line); border-radius:var(--r-md); padding:10px 12px; background:var(--surface-2); display:flex; flex-direction:column; gap:5px; font-size:12.5px; color:var(--ink-3); }
  .auto-kon-card .t { display:flex; align-items:baseline; gap:8px; flex-wrap:wrap; min-width:0; }
  .auto-kon-card .t .n { font-weight:800; font-size:13.5px; color:var(--ink); }
  .auto-kon-card .m { display:flex; gap:6px; flex-wrap:wrap; align-items:center; min-width:0; }
  .auto-kon-card .m > span { min-width:0; overflow-wrap:anywhere; }
  .auto-kon-card .m b { color:var(--ink-2); }
  .auto-pre { margin:4px 0; padding:8px 10px; background:var(--surface); border:1px solid var(--line); border-radius:var(--r-md); font: 12px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color:var(--ink); white-space:pre-wrap; overflow-wrap:anywhere; max-height:240px; overflow:auto; min-width:0; max-width:100%; }
  .auto-kon-set input[type=time] { font:inherit; padding:3px 6px; border:1px solid var(--line); border-radius:6px; background:var(--surface); color:var(--ink); }
  .auto-kon-conf { background:var(--ai-soft); border-radius:var(--r-md); padding:8px 10px; margin:0; }
  @media (max-width: 700px) {
    .auto-grid { grid-template-columns: 1fr; }
    .auto-flow { flex-direction:column; align-items:stretch; overflow:visible; }
    .auto-flow .box { max-width:none; }
    .auto-flow .arr { align-self:center; transform: rotate(90deg); }
    .auto-kv { grid-template-columns: 1fr; gap:2px 0; }
    .auto-kv dt { margin-top:6px; }
    .auto-head, .auto-body { padding-left:14px; padding-right:14px; }
    .auto-tabs { padding-left:14px; padding-right:14px; }
  }`;
  function ensureCss(){ if (document.getElementById('autoStyles')) return; const s = document.createElement('style'); s.id = 'autoStyles'; s.textContent = CSS; document.head.appendChild(s); }

  /* ---------- načítanie ---------- */
  function view(m){
    return `<div id="autoRoot">
      <div class="view-head"><div><h1>🤖 ${esc((m && m.nav && m.nav.label) || Tx('AUTOMATIZÁCIA'))}</h1><div class="sub">${Tx('Načítavam register a behy…')}</div></div></div></div>`;
  }
  async function mount(){
    ensureCss();
    const [me, ov, reg, prav, kon] = await Promise.all([
      fetch('/api/auth/me').then(r => r.json()).catch(() => null),
      API('prehlad'), API('zoznam'), API('pravidla'), API('kontroly')]);
    A.admin = !!(me && me.user && me.user.role === 'admin');
    A.ov = ov; A.reg = reg; A.prav = prav; A.kon = kon; A.loaded = true;
    render();
  }
  async function reload(){ A.ov = await API('prehlad'); render(); }

  /* ---------- stránka ---------- */
  function cardHTML(p){
    const lb = p.posledny, st = stav(lb ? lb.status : 'none');
    const chybne = p.chyby_7d > 0 || (lb && (lb.status === 'error' || lb.status === 'warn'));
    return `<div class="auto-card ${p.zapnuta ? '' : 'off'}" data-auto-open="${att(p.key)}" title="${Tx('${att(p.key)} · klik = tok, história, info', {'att(p.key)': att(p.key)})}">
      <div class="t"><span class="dot" style="color:${st.c}" title="${att(st.t)}${lb ? ' · ' + att(lb.started || '') : ''}">${st.d}</span><span class="n">${esc(p.nazov)}</span></div>
      <div class="m"><span title="${Tx('posledný beh${1}', {1: lb && lb.started ? ': ' + att(lb.started) : ''})}">${lb ? `${esc(st.t)} · ${timeSpan(lb.started)}` : Tx('nikdy nebežalo')}</span>${lb && lb.ms != null && lb.ms > 0 ? `<span>· ${fmtMs(lb.ms)}</span>` : ''}</div>
      <div class="m"><span title="${Tx('behy za ${A.ov.dni} dní', {'A.ov.dni': A.ov.dni})}">${Tx('7 dní: <b>${p.behy_7d}</b> behov', {'p.behy_7d': p.behy_7d})}</span><span title="${Tx('chyby za ${A.ov.dni} dní', {'A.ov.dni': A.ov.dni})}" style="${p.chyby_7d ? 'color:var(--p-crit)' : ''}">· ${Tx('<b>${p.chyby_7d}</b> chýb', {'p.chyby_7d': p.chyby_7d})}</span>${p.varovania_7d ? `<span style="color:var(--p-high)">${Tx('· ${p.varovania_7d} var.', {'p.varovania_7d': p.varovania_7d})}</span>` : ''}</div>
      ${lb && lb.chyba && chybne ? `<div class="err" title="${att(lb.chyba)}">⚠️ ${esc(lb.chyba)}</div>` : (lb && lb.vysledok ? `<div class="m" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${att(lb.vysledok)}">${esc(lb.vysledok)}</div>` : '')}
      <div class="foot">
        <span>${rezimChip(p.rezim)} ${p.vlastnik ? `<span class="auto-chip" title="${Tx('vlastník (projekt / modul)')}">${esc(p.vlastnik)}</span>` : ''}</span>
        <label class="auto-sw" title="${A.admin ? Tx('zapnúť / vypnúť (zapíše sa do auditu)') : Tx('prepínať môže len admin')}"><input type="checkbox" data-auto-toggle="${att(p.key)}" ${p.zapnuta ? 'checked' : ''} ${A.admin ? '' : 'disabled'}>${p.zapnuta ? Tx('zapnutá') : Tx('vypnutá')}</label>
      </div></div>`;
  }
  function filtered(){
    const all = (A.ov && A.ov.polozky) || [];
    return A.lenChyby ? all.filter(p => p.chyby_7d > 0 || (p.posledny && (p.posledny.status === 'error' || p.posledny.status === 'warn'))) : all;
  }
  function render(){
    const root = document.getElementById('autoRoot'); if (!root) return;
    const head = `<div class="view-head"><div><h1>${Tx('🤖 AUTOMATIZÁCIA')}</h1><div class="sub">${Tx('Register automatizácií a evidencia behov: udalosť → kroky → výsledok · posledný beh, história, chyby. Riadenie projektov a autonómia = dlaždica Projekty.')}</div></div>
      <div class="right"><button class="btn btn-ghost btn-sm" data-auto-act="reload" title="${Tx('znovu načítať prehľad')}">${Tx('↻ Obnoviť')}</button><button class="btn btn-ghost btn-sm" data-auto-act="obnov" title="${Tx('načíta nové behy z existujúcich zdrojov (automatika skupín, recenzie, hlásenia, ekonomika, agenti, logy)')}">${Tx('🔄 Obnoviť adaptéry')}</button></div></div>`;
    if (!A.ov || !A.ov.ok) {
      root.innerHTML = head + `<div class="auto-err">${Tx('⚠️ Prehľad sa nepodarilo načítať: ${1}', {1: esc((A.ov && A.ov.error) || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia'))})}</div>`;
      return;
    }
    const all = A.ov.polozky || [], list = filtered();
    const nErr = all.filter(p => p.posledny && p.posledny.status === 'error').length;
    const nWarn = all.filter(p => p.posledny && p.posledny.status === 'warn').length;
    const nNever = all.filter(p => !p.posledny).length;
    const nAuto = all.filter(p => p.rezim === 'auto').length;
    const behy = all.reduce((s, p) => s + (p.behy_7d || 0), 0), chyby = all.reduce((s, p) => s + (p.chyby_7d || 0), 0);
    const bar = `<div class="auto-bar">
        <label title="${Tx('len automatizácie s chybou alebo varovaním (posledný beh alebo za ${A.ov.dni} dní)', {'A.ov.dni': A.ov.dni})}"><input type="checkbox" data-auto-act="lenChyby" ${A.lenChyby ? 'checked' : ''}> ${Tx('len s chybou')}</label>
        <label title="${Tx('zoskupiť karty podľa zdroja udalosti')}"><input type="checkbox" data-auto-act="group" ${A.group ? 'checked' : ''}> ${Tx('zoskupiť podľa zdroja')}</label>
        <span class="auto-sum"><span>${Tx('<b>${all.length}</b> automatizácií', {'all.length': all.length})}</span><span>${Tx('<b style="color:var(--p-crit)">${nErr}</b> s chybou', {nErr: nErr})}</span><span>${Tx('<b style="color:var(--p-high)">${nWarn}</b> s varovaním', {nWarn: nWarn})}</span><span>${Tx('<b>${nNever}</b> bez behu', {nNever: nNever})}</span><span>${Tx('<b>${nAuto}</b> v režime auto', {nAuto: nAuto})}</span><span>${Tx('${A.ov.dni} dní: <b>${behy}</b> behov / <b>${chyby}</b> chýb', {'A.ov.dni': A.ov.dni, behy: behy, chyby: chyby})}</span></span>
      </div>`;
    let body = '';
    if (!list.length) body = `<div class="auto-empty">${A.lenChyby ? Tx('Žiadna automatizácia nemá chybu ani varovanie. 👍') : Tx('Register je prázdny.')}</div>`;
    else if (A.group) {
      body = GROUPS.map(g => {
        const items = list.filter(p => g.zdroje.includes(p.zdroj));
        if (!items.length) return '';
        const ge = items.filter(p => p.posledny && p.posledny.status === 'error').length;
        return `<div class="auto-sect"><h2>${g.ic} ${esc(g.label)}</h2><small>${items.length}${ge ? ` · <span style="color:var(--p-crit)">${Tx('${ge} s chybou', {ge: ge})}</span>` : ''}</small></div><div class="auto-grid">${items.map(cardHTML).join('')}</div>`;
      }).join('');
      const known = GROUPS.flatMap(g => g.zdroje), rest = list.filter(p => !known.includes(p.zdroj));
      if (rest.length) body += `<div class="auto-sect"><h2>${Tx('🧩 Ostatné zdroje')}</h2><small>${rest.length}</small></div><div class="auto-grid">${rest.map(cardHTML).join('')}</div>`;
    } else body = `<div class="auto-grid" style="margin-top:4px">${list.map(cardHTML).join('')}</div>`;

    /* Pravidlá pošty (A0 = len schéma, engine A2) */
    const pr = (A.prav && A.prav.ok) ? (A.prav.pravidla || []) : null;
    const prRows = pr && pr.length ? `<div class="auto-tbl"><table><thead><tr><th>${Tx('Názov', null, 'ui_projekty_dokumenty_automatizacia')}</th><th>${Tx('Podmienky')}</th><th>Handler</th><th>${Tx('Režim')}</th><th>${Tx('Zapnuté')}</th><th>${Tx('Posledný beh')}</th></tr></thead><tbody>${pr.map(r => `<tr>
        <td><b>${esc(r.nazov)}</b></td><td>${Object.entries(r.podmienky || {}).filter(([, v]) => v != null && v !== '').map(([k, v]) => `<code>${esc(k)}</code> = ${esc(Array.isArray(v) ? v.join(', ') : v)}`).join('<br>') || '—'}</td>
        <td><code>${esc(r.handler)}</code></td><td>${rezimChip(r.rezim)}</td><td>${r.zapnute ? '✅' : '⛔'}</td><td>${r.posledny_beh ? timeSpan(r.posledny_beh) : '—'}</td></tr>`).join('')}</tbody></table></div>`
      : (pr ? `<div class="auto-empty">${Tx('Zatiaľ žiadne pravidlá.')}</div>` : `<div class="auto-err">${Tx('⚠️ Pravidlá sa nepodarilo načítať: ${1}', {1: esc((A.prav && A.prav.error) || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia'))})}</div>`);
    const t = A.test;   // A2 (9. 11. 2026): výsledok dry-run pravidiel
    const testRows = !t ? '' : (!t.ok ? `<span class="auto-err">⚠️ ${esc(t.error || Tx('test zlyhal'))}</span>`
      : `<span class="auto-sum">${(t.pravidla || []).map(r => `<span title="${Tx('${att(r.nazov)}: ${r.zhoda} mailov za ${r.okno_dni} dní sedí na podmienky, z toho ${r.uz_spracovane} už má beh', {'att(r.nazov)': att(r.nazov), 'r.zhoda': r.zhoda, 'r.okno_dni': r.okno_dni, 'r.uz_spracovane': r.uz_spracovane})}"><b>${esc(r.nazov)}</b> ${r.zhoda}${r.uz_spracovane ? Tx(' (${r.uz_spracovane} už spracovaných)', {'r.uz_spracovane': r.uz_spracovane}) : ''}</span>`).join('')}</span>`);
    const pravidla = `<div class="auto-sect" style="margin-top:26px"><h2>${Tx('📨 Pravidlá pošty')}</h2><small>${Tx('podmienka → handler → režim')}</small></div>
      <div class="case-card">${prRows}
        <div class="auto-bar" style="margin-top:10px"><button class="btn btn-ghost btn-sm" data-auto-act="test" title="${Tx('dry-run: koľko mailov z posledných 30 dní by sedelo na každé pravidlo – bez akcie a bez zápisu behov')}" ${A.busy ? 'disabled' : ''}>${Tx('🧪 Otestovať na posledných 30 dňoch')}</button>${testRows}</div>
        <div class="c-sub" style="margin-top:8px">${Tx('Pravidlá beží engine A2 v pipeline pošty po každom stiahnutí (recenzie → návrh odpovede, objednávky → štatistika webshopu, Search Console a Ads → signál agentovi). Režim <b>návrh</b> len pripraví, <b>auto</b> vykoná. Zapnutie/režim sa zatiaľ mení v DB (tabuľka mail_rules).')}</div></div>`;
    root.innerHTML = head + bar + body + pravidla + kontrolyHTML();
  }

  /* ---------- Denné kontroly (A3, 9. 11. 2026): manifest kontroly / kontroly_poslat {kedy} / kontroly_nastav {enabled, rano, poobede} ---------- */
  const KEDY = [['rano', Tx('🌅 Ráno'), Tx('úlohy dnes + po termíne, kalendár dnes')], ['poobede', Tx('🌇 Poobede'), Tx('úlohy na zajtra, kalendár zajtra')]];
  function kontrolyHTML(){
    const k = A.kon;
    const head = `<div class="auto-sect" style="margin-top:22px"><h2>${Tx('🗓 Denné kontroly')}</h2><small>${Tx('úlohy dnes · po termíne · zajtra · kalendár → Telegram s tlačidlami „✅ Hotovo“')}</small></div>`;
    if (k === null || k === undefined) return head + `<div class="case-card"><div class="auto-empty">${Tx('Načítavam…')}</div></div>`;
    if (!k.ok) return head + `<div class="case-card"><div class="auto-err">${Tx('⚠️ Denné kontroly sa nepodarilo načítať: ${1}', {1: esc(k.error || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia'))})}</div></div>`;
    const adm = A.admin;
    const stavTxt = k.enabled ? `<b style="color:var(--p-info)">${Tx('✅ zapnuté')}</b>` : `<b style="color:var(--p-crit)">${Tx('⛔ vypnuté')}</b>`;
    const upoz = [];
    if (!k.notify_enabled) upoz.push(Tx('notify.enabled = 0 – Telegram upozornenia v6 sú vypnuté, kontroly sa nepošlú'));
    if (!k.notify_env) upoz.push(Tx('OFFICE_AI_NOTIFY=0 – služba beží bez odosielania'));
    const nastav = adm
      ? `<div class="auto-bar auto-kon-set"><label title="${Tx('zapnúť / vypnúť obe denné kontroly (zapíše sa do auditu)')}"><input type="checkbox" data-auto-kon="enabled" ${k.enabled ? 'checked' : ''}> ${Tx('zapnuté')}</label>
          <label>${Tx('ráno')} <input type="time" data-auto-kon="rano" value="${att(k.rano)}"></label><label>${Tx('poobede')} <input type="time" data-auto-kon="poobede" value="${att(k.poobede)}"></label>
          <button class="btn btn-sm" data-auto-act="konUlozit" ${A.konBusy ? 'disabled' : ''}>${Tx('💾 Uložiť')}</button><span style="color:var(--ink-3)">${Tx('okno odoslania ${k.okno_min} min po čase', {'k.okno_min': k.okno_min})}</span></div>`
      : `<div class="auto-bar"><span>${stavTxt}</span><span>${Tx('· ráno <b>${esc(k.rano)}</b> · poobede <b>${esc(k.poobede)}</b>', {'esc(k.rano)': esc(k.rano), 'esc(k.poobede)': esc(k.poobede)})}</span><span style="color:var(--ink-3)">${Tx('· nastavenia mení len admin')}</span></div>`;
    const cards = KEDY.map(([kedy, label, popis]) => {
      const b = (k.behy || {})[kedy], st = stav(b ? b.status : 'none');
      const p = (k.pocty || {})[kedy] || {};
      const pocty = kedy === 'rano' ? Tx('${p.dnes || 0} dnes · ${p.po_termine || 0} po termíne', {'p.dnes || 0': p.dnes || 0, 'p.po_termine || 0': p.po_termine || 0}) : Tx('${p.zajtra || 0} zajtra', {'p.zajtra || 0': p.zajtra || 0});
      const conf = A.konConfirm === kedy;
      const akcia = !adm ? '' : conf
        ? `<div class="auto-bar auto-kon-conf"><span>${Tx('Poslať <b>${1}</b> teraz na Telegram (mimo plánu, zapíše sa beh)?', {1: esc(label.replace(/^\S+\s/, ''))})}</span><button class="btn btn-sm" data-auto-act="konPotvrd" data-kedy="${kedy}" ${A.konBusy ? 'disabled' : ''}>${Tx('✅ Áno, poslať')}</button><button class="btn btn-ghost btn-sm" data-auto-act="konZrus">${Tx('Zrušiť')}</button></div>`
        : `<div class="auto-bar"><button class="btn btn-ghost btn-sm" data-auto-act="konPoslat" data-kedy="${kedy}" ${A.konBusy ? 'disabled' : ''} title="${Tx('skutočné odoslanie na Telegram + beh v registri; dnešná plánovaná kontrola sa tým neruší')}">${Tx('📨 Poslať teraz ${1}', {1: esc(label.replace(/^\S+\s/, ''))})}</button></div>`;
      return `<div class="auto-kon-card">
        <div class="t"><span class="n">${label}</span><small>${esc(popis)}</small></div>
        <div class="m"><span>${Tx('plán <b>${esc(k[kedy])}</b>', {'esc(k[kedy])': esc(k[kedy])})}</span><span>· ${(k.dnes_poslane || {})[kedy] ? Tx('dnes odoslané') : Tx('dnes ešte neposlané')}</span>${(k.zapnuta_v_registri || {})[kedy] === false ? `<span class="auto-chip" title="${Tx('vypnutá prepínačom na karte v prehľade')}">${Tx('vypnutá v registri')}</span>` : ''}</div>
        <div class="m" title="${att(b && b.started || '')}"><span style="color:${st.c}">${st.d}</span><span>${Tx('posledný beh: ${1}', {1: b ? `${esc(st.t)} · ${timeSpan(b.started)}` : Tx('nikdy')})}</span>${b && b.vysledok ? `<span>· ${esc(b.vysledok)}</span>` : ''}${b && b.chyba ? `<span style="color:var(--p-crit)">· ⚠️ ${esc(b.chyba)}</span>` : ''}</div>
        <div class="m"><span>${Tx('náhľad pre dnešok: <b>${pocty}</b>${1}', {pocty: pocty, 1: p.udalosti ? Tx(' · ${p.udalosti} udalostí', {'p.udalosti': p.udalosti}) : ''})}</span></div>
        <pre class="auto-pre">${esc((k.nahlad || {})[kedy] || '')}</pre>
        ${akcia}</div>`;
    }).join('');
    return head + `<div class="case-card auto-kon">
        ${upoz.length ? `<div class="auto-err">⚠️ ${upoz.map(esc).join(' · ')}</div>` : ''}
        ${adm ? `<div class="auto-bar"><span>${stavTxt}</span></div>` : ''}${nastav}
        <div class="auto-kon-grid">${cards}</div>
        <div class="c-sub" style="margin-top:10px">${Tx('Správa prichádza na Telegram s tlačidlami <b>✅ Hotovo: &lt;úloha&gt;</b> (max 4) a <b>📋 Všetky otvorené prípady</b>; stlačenie pošle text centrále, ktorá úlohu označí ako hotovú. Ráno ide aj riadok „Úlohy: N dnes · M po termíne“ do ranného súhrnu. Behy: karty <b>Denná kontrola ráno / poobede</b> v sekcii ⏰ Čas (vznikajú pri prvom odoslaní).')}</div></div>`;
  }
  async function konReload(){ A.kon = await API('kontroly'); render(); }
  async function konUlozit(){
    if (A.konBusy) return;
    const root = document.getElementById('autoRoot'); if (!root) return;
    const q = n => root.querySelector(`[data-auto-kon="${n}"]`);
    const en = q('enabled'), ra = q('rano'), po = q('poobede');
    const payload = { enabled: !!(en && en.checked), rano: (ra && ra.value) || '', poobede: (po && po.value) || '' };
    if (!/^\d{1,2}:\d{2}$/.test(payload.rano) || !/^\d{1,2}:\d{2}$/.test(payload.poobede)) { toast(Tx('⚠️ Čas musí byť HH:MM'), 5); return; }
    A.konBusy = true; render();
    const r = await API('kontroly_nastav', payload);
    A.konBusy = false;
    if (!r || !r.ok) { toast(Tx('⚠️ Uloženie zlyhalo: ') + ((r && r.error) || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia')), 6); render(); return; }
    A.kon = r; toast(Tx('✅ Denné kontroly: ${1} · ráno ${r.rano} · poobede ${r.poobede} (zapísané do auditu)', {1: r.enabled ? Tx('zapnuté') : Tx('vypnuté'), 'r.rano': r.rano, 'r.poobede': r.poobede}), 5); render();
  }
  async function konPoslat(kedy){
    if (A.konBusy) return;
    A.konBusy = true; A.konConfirm = null; render();
    toast(Tx('📨 Posielam na Telegram…'), 6);
    const r = await API('kontroly_poslat', { kedy });
    A.konBusy = false;
    if (!r || !r.ok) toast(Tx('⚠️ Odoslanie zlyhalo: ') + ((r && r.error) || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia')) + (r && r.run_id ? Tx(' (beh #${r.run_id})', {'r.run_id': r.run_id}) : ''), 8);
    else toast(Tx('✅ Odoslané (beh #${r.run_id})', {'r.run_id': r.run_id}), 5);
    await Promise.all([konReload(), reload()]);
  }

  /* ---------- detail (modal) ---------- */
  function closeModal(){ const m = document.getElementById('autoModal'); if (m) m.remove(); A.open = null; A.tok = null; A.hist = null; }
  async function openDetail(key){
    const p = ((A.ov && A.ov.polozky) || []).find(x => x.key === key); if (!p) return;
    A.open = key; A.tab = 'tok'; A.tok = null; A.hist = null; A.histChyby = false;
    let m = document.getElementById('autoModal');
    if (!m) { m = document.createElement('div'); m.id = 'autoModal'; m.className = 'modal-overlay auto-modal'; document.body.appendChild(m); }
    renderModal();
    const [t, h] = await Promise.all([API('tok', { key }), API('historia', { key, limit: 100, len_chyby: false })]);
    if (A.open !== key) return;
    A.tok = t; A.hist = h; renderModal();
  }
  async function loadHist(){
    const key = A.open; if (!key) return;
    A.hist = null; renderModal();
    const h = await API('historia', { key, limit: 100, len_chyby: A.histChyby });
    if (A.open === key) { A.hist = h; renderModal(); }
  }
  function renderModal(){
    const m = document.getElementById('autoModal'); if (!m || !A.open) return;
    const p = ((A.ov && A.ov.polozky) || []).find(x => x.key === A.open) || {};
    const lb = p.posledny, st = stav(lb ? lb.status : 'none'), g = groupOf(p.zdroj);
    const tabs = [['tok', Tx('🔀 Tok')], ['hist', Tx('🕘 História')], ['info', 'ℹ️ Info']];
    m.innerHTML = `<div class="modal" role="dialog" aria-label="${att(p.nazov || '')}">
      <div class="auto-head">
        <div class="ttl"><span style="color:${st.c}" title="${att(st.t)}">${st.d}</span><span>${esc(p.nazov || A.open)}</span>${rezimChip(p.rezim)}${p.zapnuta ? '' : `<span class="auto-chip">${Tx('vypnutá')}</span>`}</div>
        <div class="sub"><span>${g.ic} ${esc(ZDROJ_LABEL[p.zdroj] || p.zdroj || '')}</span>${p.spustac ? `<span>${Tx('· spúšťač: ${esc(p.spustac)}', {'esc(p.spustac)': esc(p.spustac)})}</span>` : ''}<span>${Tx('· posledný beh: ${1}', {1: lb ? `${esc(st.t)} ${timeSpan(lb.started)}` : Tx('nikdy')})}</span><span>${Tx('· ${A.ov.dni} dní: ${p.behy_7d || 0} behov / ${p.chyby_7d || 0} chýb', {'A.ov.dni': A.ov.dni, 'p.behy_7d || 0': p.behy_7d || 0, 'p.chyby_7d || 0': p.chyby_7d || 0})}</span><code style="color:var(--ink-3)">${esc(A.open)}</code></div>
        <button class="m-close" data-auto-act="close" title="${Tx('Zavrieť (Esc)')}">✕</button>
      </div>
      <div class="auto-tabs">${tabs.map(([id, l]) => `<button class="${A.tab === id ? 'on' : ''}" data-auto-tab="${id}">${l}</button>`).join('')}</div>
      <div class="auto-body">${A.tab === 'tok' ? tokHTML(p) : A.tab === 'hist' ? histHTML() : infoHTML(p)}</div></div>`;
  }
  function stepBox(k, extra){
    const s = k.stav ? stav(k.stav) : null;
    return `<div class="box" title="${att(k.detail || '')}">
      <div class="k">${extra ? Tx('krok navyše') : Tx('krok ') + (k.i || '')}</div>
      <div class="n">${esc(k.nazov)}</div>
      <div class="s">${s ? `<span style="color:${s.c}">${s.d}</span> ${esc(s.t)}` : `<span style="color:var(--p-noise)">○</span> ${Tx('bez údaja z posledného behu')}`}${k.ms != null && k.ms !== '' ? ` · ${fmtMs(k.ms)}` : ''}</div>
      ${k.detail ? `<div class="d">${esc(k.detail)}</div>` : ''}</div>`;
  }
  function tokHTML(p){
    const t = A.tok;
    if (t === null) return `<div class="auto-empty">${Tx('Načítavam tok…')}</div>`;
    if (!t || !t.ok) return `<div class="auto-err">⚠️ ${esc((t && t.error) || Tx('tok sa nepodarilo načítať'))}</div>`;
    const lb = t.posledny, st = stav(lb ? lb.status : 'none'), g = groupOf(t.zdroj);
    const kroky = (t.kroky || []), navyse = (t.kroky_navyse || []);
    const arr = '<div class="arr">→</div>';
    const ev = `<div class="box ev"><div class="k">${Tx('udalosť')}</div><div class="n">${g.ic} ${esc(t.spustac || ZDROJ_LABEL[t.zdroj] || t.zdroj || Tx('udalosť'))}</div><div class="s">${esc(ZDROJ_LABEL[t.zdroj] || t.zdroj || '')}${lb && lb.trigger_ref ? ` · <span title="${att(lb.trigger_ref)}">ref</span>` : ''}</div>${lb ? `<div class="d">${Tx('posledný: ${timeSpan(lb.started)}', {'timeSpan(lb.started)': timeSpan(lb.started)})}</div>` : ''}</div>`;
    const res = `<div class="box res"><div class="k">${Tx('výsledok')}</div><div class="n">${esc(t.vystup || Tx('očakávaný výsledok nie je v registri'))}</div>
      <div class="s"><span style="color:${st.c}">${st.d}</span> ${esc(st.t)}${lb && lb.ms != null ? ` · ${fmtMs(lb.ms)}` : ''}</div>
      ${lb && lb.vysledok ? `<div class="d">${esc(lb.vysledok)}</div>` : ''}${lb && lb.chyba ? `<div class="d" style="color:var(--p-crit)">⚠️ ${esc(lb.chyba)}</div>` : ''}${lb && lb.odkaz ? `<div class="d">${linkHTML(lb.odkaz)}</div>` : ''}</div>`;
    const steps = kroky.length || navyse.length
      ? kroky.map(k => stepBox(k)).concat(navyse.map(k => stepBox(k, true))).map(b => b + arr).join('')
      : `<div class="box"><div class="k">${Tx('kroky')}</div><div class="n" style="color:var(--ink-3);font-weight:500">${Tx('V registri nie sú kroky${1}.', {1: lb ? Tx(' a posledný beh ich nezapísal') : ''})}</div><div class="s">${Tx('doplnia sa zápisom cez beh.py / API')}</div></div>${arr}`;
    return `<div class="auto-flow">${ev}${arr}${steps}${res}</div>
      <div class="c-sub" style="margin-top:6px">${Tx('Stav krokov je z posledného behu (${1}). ${2}${3}.', {1: lb ? fmt(lb.started) : Tx('žiadny beh'), 2: kroky.length ? Tx('${kroky.length} krokov v registri', {'kroky.length': kroky.length}) : '', 3: navyse.length ? Tx(' · ${navyse.length} krokov navyše zapísal beh', {'navyse.length': navyse.length}) : ''})}</div>`;
  }
  function histHTML(){
    const h = A.hist;
    const filt = `<div class="auto-bar" style="margin-bottom:10px"><label><input type="checkbox" data-auto-act="histChyby" ${A.histChyby ? 'checked' : ''}> ${Tx('len chyby a varovania')}</label><span class="auto-sum">${h && h.ok ? `<span>${Tx('<b>${(h.behy || []).length}</b> behov (max 100)', {'(h.behy || []).length': (h.behy || []).length})}</span>` : ''}</span></div>`;
    if (h === null) return filt + `<div class="auto-empty">${Tx('Načítavam históriu…')}</div>`;
    if (!h || !h.ok) return filt + `<div class="auto-err">⚠️ ${esc((h && h.error) || Tx('históriu sa nepodarilo načítať'))}</div>`;
    const behy = h.behy || [];
    if (!behy.length) return filt + `<div class="auto-empty">${A.histChyby ? Tx('Žiadne chyby ani varovania.') : Tx('Zatiaľ žiadny beh.')}</div>`;
    const rows = behy.map(b => {
      const s = stav(b.status), kroky = Array.isArray(b.kroky) ? b.kroky : [];
      const trig = b.trigger_ref || '', actor = b.actor || '';
      return `<tr class="row" data-auto-row="${b.id}" title="${Tx('klik = kroky behu')}">
          <td style="white-space:nowrap" title="${att(b.started || '')}">${fmt(b.started)}</td>
          <td title="${att(trig)}"><span style="color:var(--ink-2)">${esc(actor)}</span>${trig ? `<br><small style="color:var(--ink-3)">${esc(trig.length > 40 ? trig.slice(0, 38) + '…' : trig)}</small>` : ''}</td>
          <td style="white-space:nowrap;color:${s.c}">${s.d} ${esc(s.t)}</td>
          <td style="white-space:nowrap">${fmtMs(b.ms)}</td>
          <td>${b.vysledok ? esc(b.vysledok) : ''}${b.odkaz ? `${b.vysledok ? '<br>' : ''}${linkHTML(b.odkaz)}` : ''}${b.audit_ids ? `<br>${auditHTML(b.audit_ids)}` : ''}</td>
          <td style="color:var(--p-crit)">${esc(b.chyba || '')}</td></tr>
        <tr class="sub" data-auto-sub="${b.id}" style="display:none"><td colspan="6">
          ${kroky.length ? `<div class="auto-steps">${kroky.map((k, i) => { const ks = stav(k.stav); return `<div><span style="color:${ks.c}">${ks.d}</span><b>${i + 1}. ${esc(k.nazov)}</b><span style="color:var(--ink-3)">${esc(ks.t)}${k.ms != null ? ' · ' + fmtMs(k.ms) : ''}${k.ts ? ' · ' + fmt(k.ts) : ''}</span>${k.detail ? `<span>— ${esc(k.detail)}</span>` : ''}</div>`; }).join('')}</div>` : `<span style="color:var(--ink-3)">${Tx('Beh nezapísal kroky.')}</span>`}
          <div style="margin-top:6px;color:var(--ink-3);font-size:11.5px">${Tx('beh #${b.id} · začiatok ${fmt(b.started)} · koniec ${1} · používateľ ${esc(b.user_id)}${2}', {'b.id': b.id, 'fmt(b.started)': fmt(b.started), 1: b.finished ? fmt(b.finished) : '—', 'esc(b.user_id)': esc(b.user_id), 2: trig ? ` · ref <code>${esc(trig)}</code>` : ''})}</div>
        </td></tr>`;
    }).join('');
    return filt + `<div class="auto-tbl"><table><thead><tr><th>${Tx('Začiatok')}</th><th>${Tx('Spúšťač')}</th><th>${Tx('Stav')}</th><th>${Tx('Trvanie')}</th><th>${Tx('Výsledok / odkaz')}</th><th>${Tx('Chyba')}</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  function infoHTML(p){
    const r = ((A.reg && A.reg.ok && A.reg.polozky) || []).find(x => x.key === p.key) || null;
    if (!r) return `<div class="auto-err">${Tx('⚠️ Register sa nepodarilo načítať${1}.', {1: A.reg && A.reg.error ? ': ' + esc(A.reg.error) : ''})}</div>`;
    const g = groupOf(r.zdroj);
    const row = (k, v) => `<dt>${k}</dt><dd>${v == null || v === '' ? '<span style="color:var(--ink-3)">—</span>' : v}</dd>`;
    return `<dl class="auto-kv">
      ${row(Tx('Kľúč'), `<code>${esc(r.key)}</code>`)}
      ${row(Tx('Zdroj udalosti'), `${g.ic} ${esc(ZDROJ_LABEL[r.zdroj] || r.zdroj)}`)}
      ${row(Tx('Spúšťač'), esc(r.spustac))}
      ${row(Tx('Kde beží'), esc(r.kde))}
      ${row(Tx('Kroky (register)'), (r.kroky || []).length ? (r.kroky || []).map((k, i) => `${i + 1}. ${esc(k)}`).join('<br>') : null)}
      ${row(Tx('Očakávaný výstup'), esc(r.vystup))}
      ${row(Tx('Vlastník'), esc(r.vlastnik))}
      ${['rutina', 'agent', 'signal', 'centrala'].includes(r.zdroj) ? row(Tx('Riadenie (projekt)'), `<a href="https://${att(location.hostname || 'office.local')}:3443/" target="_blank" rel="noopener" title="${Tx('dlaždica Projekty: register, autonómia, agenti, rutiny, signály')}">${Tx('🧭 dlaždica Projekty${1}', {1: r.vlastnik ? ' · ' + esc(r.vlastnik) : ''})}</a>`) : ''}
      ${row(Tx('Režim'), rezimChip(r.rezim))}
      ${row(Tx('Zapnutá'), r.zapnuta ? Tx('áno') : Tx('nie'))}
      ${row(Tx('Log / stav dnes'), esc(r.log_zdroj))}
      ${row(Tx('Adaptér'), r.adapter ? `<code>${esc(r.adapter)}</code> <small style="color:var(--ink-3)">${Tx('(behy sa načítavajú z existujúceho zdroja)')}</small>` : `<span style="color:var(--ink-3)">${Tx('— (priamy zápis cez beh.py / API / akcia automation_run)')}</span>`)}
      ${row(Tx('Poradie v inventári'), r.poradie)}
      ${row(Tx('V registri od'), r.created_at ? `<span title="${att(r.created_at)}">${fmt(r.created_at)}</span>` : null)}
      ${row(Tx('Zmenené'), r.updated_at ? `<span title="${att(r.updated_at)}">${fmt(r.updated_at)}</span>` : null)}
    </dl>`;
  }

  /* ---------- akcie ---------- */
  async function toggle(key, on, input){
    if (A.busy) { if (input) input.checked = !on; return; }
    A.busy = true;
    const r = await API('prepnut', { key, zapnuta: !!on });
    A.busy = false;
    if (!r || !r.ok) { if (input) input.checked = !on; toast(Tx('⚠️ Prepnutie zlyhalo: ') + ((r && r.error) || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia')), 6); return; }
    const p = ((A.ov && A.ov.polozky) || []).find(x => x.key === key); if (p) p.zapnuta = Number(r.zapnuta);
    toast(Tx('${1}: ${(p && p.nazov) || key} (zapísané do auditu)', {1: r.zapnuta ? Tx('✅ Zapnutá') : Tx('⛔ Vypnutá'), '(p && p.nazov) || key': (p && p.nazov) || key}), 4);
    render(); if (A.open) renderModal();
  }
  async function obnov(){
    if (A.busy) return; A.busy = true;
    toast(Tx('🔄 Načítavam behy z existujúcich zdrojov…'), 8);
    const r = await API('obnov_adaptery');
    A.busy = false;
    if (!r || !r.ok) { toast(Tx('⚠️ Obnova adaptérov zlyhala: ') + ((r && r.error) || Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia')), 6); return; }
    const ad = r.adaptery || {}, errs = Object.entries(ad).filter(([, v]) => typeof v === 'string'), n = Object.values(ad).reduce((s, v) => s + (typeof v === 'number' ? v : 0), 0);
    toast(Tx('✅ Adaptéry: ${n} nových behov (${Object.keys(ad).length} zdrojov)${1}', {n: n, 'Object.keys(ad).length': Object.keys(ad).length, 1: errs.length ? ` · ⚠️ ${errs.map(([k, v]) => k + ': ' + v).join('; ')}` : ''}), errs.length ? 10 : 5);
    await reload();
  }

  async function testPravidla(){   // A2 (9. 11. 2026): dry-run pravidiel pošty (manifest pravidla_test) – bez akcie, bez behov
    if (A.busy) return; A.busy = true; render();
    const r = await API('pravidla_test', { dni: 30 });
    A.busy = false; A.test = r || { ok: false, error: Tx('bez odpovede', null, 'ui_projekty_dokumenty_automatizacia') };
    render();
  }

  document.addEventListener('change', e => {
    const t = e.target.closest('[data-auto-toggle]');
    if (t) { toggle(t.dataset.autoToggle, t.checked, t); return; }
    const a = e.target.closest('[data-auto-act]'); if (!a || a.tagName !== 'INPUT') return;
    if (a.dataset.autoAct === 'lenChyby') { A.lenChyby = a.checked; try { localStorage.setItem('v6.auto.lenChyby', A.lenChyby ? '1' : '0'); } catch (x) {} render(); }
    else if (a.dataset.autoAct === 'group') { A.group = a.checked; try { localStorage.setItem('v6.auto.group', A.group ? '1' : '0'); } catch (x) {} render(); }
    else if (a.dataset.autoAct === 'histChyby') { A.histChyby = a.checked; loadHist(); }
  }, true);
  document.addEventListener('click', e => {
    const modal = document.getElementById('autoModal');
    if (modal && e.target === modal) { closeModal(); return; }   // klik mimo okna
    if (modal && modal.contains(e.target) && e.target.closest('[data-view]')) { closeModal(); return; }   // navigácia z odkazu → app.js spracuje data-view
    const ml = e.target.closest('[data-auto-mail]');
    if (ml) { e.preventDefault(); e.stopPropagation(); closeModal(); if (typeof openMail === 'function') openMail(ml.dataset.autoMail); else toast(Tx('⚠️ Otváranie mailu nie je dostupné')); return; }
    const gl = e.target.closest('[data-auto-group]');
    if (gl) { e.preventDefault(); e.stopPropagation(); closeModal(); if (window.Groups && Groups.openGroup) Groups.openGroup(gl.dataset.autoGroup); else toast(Tx('⚠️ Skupiny nie sú dostupné')); return; }
    const tab = e.target.closest('[data-auto-tab]');
    if (tab) { e.stopPropagation(); A.tab = tab.dataset.autoTab; renderModal(); return; }
    const row = e.target.closest('[data-auto-row]');
    if (row && !e.target.closest('a,button')) { const sub = row.parentElement.querySelector(`[data-auto-sub="${row.dataset.autoRow}"]`); if (sub) sub.style.display = sub.style.display === 'none' ? '' : 'none'; return; }
    const sw = e.target.closest('.auto-sw'); if (sw) { e.stopPropagation(); return; }   // prepínač na karte neotvára detail
    const b = e.target.closest('[data-auto-act]');
    if (b && b.tagName !== 'INPUT') {
      e.stopPropagation(); if (b.tagName !== 'A') e.preventDefault();
      const a = b.dataset.autoAct;
      if (a === 'close') closeModal();
      else if (a === 'reload') { toast(Tx('↻ Načítavam…'), 2); reload(); }
      else if (a === 'obnov') obnov();
      else if (a === 'test') testPravidla();
      else if (a === 'konUlozit') konUlozit();                                               // A3 denné kontroly
      else if (a === 'konPoslat') { A.konConfirm = b.dataset.kedy; render(); }               // potvrdenie v stránke (nie confirm())
      else if (a === 'konZrus') { A.konConfirm = null; render(); }
      else if (a === 'konPotvrd') konPoslat(b.dataset.kedy);
      return;
    }
    const card = e.target.closest('[data-auto-open]');
    if (card) { e.stopPropagation(); openDetail(card.dataset.autoOpen); }
  }, true);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && document.getElementById('autoModal')) closeModal(); });

  window.Automatizacia = { view, mount, reload, openDetail, closeModal, state: A };
})();
