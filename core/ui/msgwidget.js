/* ============================================================
   V6 F8 E4 (5. 10. 2026) — plávajúce okno Správ pre každú stránku a modul office.local (plan-chat-office-v3.md).
   Samostatný skript bez globálov aplikácie: vkladá ho nginx (sub_filter) do každého gated portu; volá /msgw/api/*
   (same-origin alias na /api/msg/*, rovnaká session `sid`). Bez modulu msg alebo bez prihlásenia (401/403) sa nič nezobrazí.
   Štýly len z /msgw/widget.css (CSP style-src 'self' v iných moduloch) — žiadne inline style atribúty.
   ============================================================ */
(function(){
  if (window.__msgWidget) return; window.__msgWidget = true;
  const API = '/msgw/api/';
  /* Jazyková vrstva (krok 2a, 22. 11. 2026): okno vkladá nginx aj do stránok, ktoré vrstvu (/assets/i18n.js) alebo slovník oblasti ui_kostra nenačítali
     (iné moduly, staršia stránka). Vtedy ostáva slovenské – presne ako pred prevodom; preklad sa použije len na stránke, ktorá slovník okna má. */
  const maSlovnik = () => { const s = window.Tx && window.I18N && document.querySelector('script[data-oblasti]'); return !!s && /(^|,)ui_kostra(,|$)/.test(s.getAttribute('data-oblasti') || ''); };
  const Tx = (text, hodnoty, kontext) => maSlovnik() ? window.Tx(text, hodnoty, kontext) : (hodnoty ? String(text).replace(/\$\{([^{}]+)\}/g, (m, k) => (k in hodnoty ? hodnoty[k] : m)) : text);
  const LOC = () => maSlovnik() ? window.I18N.loc : 'sk-SK';
  const S = { open:false, view:'list', threads:[], cur:null, thread:null, msgs:[], lastId:0, pending:[], unread:0, users:[], me:null, t1:null, t2:null };
  /* Záznam e-mailu je v údajoch slovenský (hlavička Od / Komu / Predmet, popis Prílohy) – popisy sa prekladajú až pri výpise; v slovenčine text bez zmeny. */
  const mailTelo = b => String(b || '').replace(/^✉️[^\n]*\n/, '').replace(/^Od: /, () => Tx('Od: ')).replace(/^Komu: /m, () => Tx('Komu: ')).replace(/^Predmet: /m, () => Tx('Predmet: ')).replace(/\n\nPrílohy: (?=[^\n]*$)/, () => '\n\n' + Tx('Prílohy: '));
  /* Záznam Telegramu (krok 9 angličtiny, 24. 11. 2026) je v údajoch tiež slovenský: prvý riadok „📱 Telegram (prijatá|odoslaná) · čas“, druhý „Od: / Komu: meno“,
     značky prepisu a prílohy a stavu doručenia – prekladajú sa pri výpise rovnako ako v plnej verzii (ui/messages.js tgTelo, tgSys); v slovenčine text bez zmeny. */
  const tgTelo = b => String(b || '').replace(/^📱 Telegram \(prijatá\)/, () => Tx('📱 Telegram (prijatá)')).replace(/^📱 Telegram \(odoslaná\)/, () => Tx('📱 Telegram (odoslaná)'))
    .replace(/^(📱[^\n]*\n)Od: /, (m, r) => r + Tx('Od: ')).replace(/^(📱[^\n]*\n)Komu: /, (m, r) => r + Tx('Komu: '))
    .replace(/^🎤 \[hlasová správa – prepis\]/m, () => Tx('🎤 [hlasová správa – prepis]')).replace(/^📎 \[príloha: ([^\]\n]*) – obsah\]/m, (m, typ) => Tx('📎 [príloha: ${typ} – obsah]', {typ: typ}))
    .replace(/^⏳ čaká na doručenie mostom/m, () => Tx('⏳ čaká na doručenie mostom')).replace(/^⚠️ nedoručené –/m, () => Tx('⚠️ nedoručené –')).replace(/^🚫 zrušené/m, () => Tx('🚫 zrušené'));
  /* Značka stavu doručenia na konci záznamu Telegramu – v zozname vlákien na vlastnom riadku a bez dôvodu, aby ju neorezal okraj (24. 11. 2026). */
  const ZNACKA = /\n\n(⏳|⚠️ nedoručené|🚫 zrušené|✖ nedoručené)[^\n]*$/;
  const znacka = t => { const p = String(t.last_preview || ''), m = p.startsWith('📱') && ZNACKA.exec(p); return m ? tgTelo(m[0].slice(2)).split(' – ')[0] : ''; };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = iso => { try { return new Date(iso).toLocaleString(LOC(), {day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit'}); } catch(e){ return iso||''; } };
  const kb = n => n > 1048576 ? (n/1048576).toFixed(1)+' MB' : Math.max(1, Math.round(n/1024))+' kB';
  const get = p => fetch(API+p, {credentials:'same-origin'}).then(r => r.status===401||r.status===403 ? {ok:false, denied:true} : r.json()).catch(() => null);
  const post = (p, b) => fetch(API+p, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body: JSON.stringify(b||{})}).then(r => r.json()).catch(() => null);
  const mem = (k, v) => { try { if (v === undefined) return localStorage.getItem('msgw.'+k); localStorage.setItem('msgw.'+k, v); } catch(e){ return null; } };
  let root, btn, badgeEl, panel;

  function css(){
    if (document.getElementById('msgwCss')) return;
    const l = document.createElement('link'); l.id = 'msgwCss'; l.rel = 'stylesheet'; l.href = '/msgw/widget.css'; document.head.appendChild(l);
  }
  function build(){
    root = document.createElement('div'); root.id = 'msgw'; root.className = 'msgw';
    root.innerHTML = `<button type="button" class="msgw-btn" id="msgwBtn" title="${Tx('Správy')}" aria-label="${Tx('Správy')}">💬<span class="msgw-badge" id="msgwBadge" hidden></span></button>
      <div class="msgw-panel" id="msgwPanel" hidden>
        <div class="msgw-head"><button type="button" class="msgw-ico" id="msgwBack" title="${Tx('Späť')}" hidden>‹</button><b id="msgwTitle">${Tx('💬 Správy')}</b>
          <a class="msgw-ico msgw-full" href="https://${location.hostname}:8443/#messages" title="${Tx('Otvoriť celý modul Správy')}" target="_blank" rel="noopener">⤢</a>
          <button type="button" class="msgw-ico" id="msgwClose" title="${Tx('Zavrieť')}">×</button></div>
        <div class="msgw-body" id="msgwBody"></div>
      </div>`;
    document.body.appendChild(root);
    btn = root.querySelector('#msgwBtn'); badgeEl = root.querySelector('#msgwBadge'); panel = root.querySelector('#msgwPanel');
    btn.addEventListener('click', toggle);
    root.querySelector('#msgwClose').addEventListener('click', () => toggle(false));
    root.querySelector('#msgwBack').addEventListener('click', () => { S.cur = null; S.view = 'list'; render(); loadThreads(); });
    root.querySelector('#msgwBody').addEventListener('click', onClick);
    root.querySelector('#msgwBody').addEventListener('change', onChange);
  }
  function badge(){
    if (!badgeEl) return;
    badgeEl.textContent = S.unread > 99 ? '99+' : String(S.unread || ''); badgeEl.hidden = !S.unread;
    btn.classList.toggle('msgw-has', !!S.unread);
  }
  function toggle(force){
    S.open = typeof force === 'boolean' ? force : !S.open;
    panel.hidden = !S.open; panel.classList.toggle('msgw-open', S.open); mem('open', S.open ? '1' : '0');
    if (S.open) { render(); loadThreads(); if (S.cur) openThread(S.cur); }
  }
  async function loadThreads(){
    const r = await get('threads'); if (!r) return;
    if (r.denied) { root.hidden = true; return; }
    if (!r.ok) return;
    S.threads = r.items || []; S.unread = r.unread || 0; badge();
    if (S.open && S.view === 'list') render();
  }
  async function loadUsers(){ const r = await get('users'); if (r && r.ok) { S.users = r.items || []; S.me = r.me; } }
  async function openThread(id){
    S.cur = id; S.view = 'thread'; S.msgs = []; S.lastId = 0; S.pending = [];
    const r = await get('thread?id='+id); if (!r || !r.ok) { S.view = 'list'; render(); return; }
    S.thread = r; S.msgs = r.messages || []; S.lastId = S.msgs.length ? S.msgs[S.msgs.length-1].id : 0;
    render(); markRead();
  }
  async function markRead(){ if (!S.cur || !S.lastId) return; const r = await post('read', {thread_id:S.cur, last_id:S.lastId}); if (r && r.ok) { S.unread = r.unread || 0; badge(); } }
  async function pollThread(){
    if (!S.open || !S.cur) return;
    const r = await get('thread?id='+S.cur+'&after='+S.lastId);
    if (r && r.ok && (r.messages||[]).length) { S.msgs = S.msgs.concat(r.messages); S.lastId = r.messages[r.messages.length-1].id; render(true); markRead(); }
  }
  function render(append){
    const body = root.querySelector('#msgwBody'), back = root.querySelector('#msgwBack'), title = root.querySelector('#msgwTitle');
    if (S.view === 'new') {
      back.hidden = false; title.textContent = Tx('Nové vlákno');
      body.innerHTML = `<div class="msgw-new"><div class="msgw-muted">${Tx('Komu')}</div><div class="msgw-users">${S.users.length ? S.users.map(u => `<label><input type="checkbox" data-uid="${u.id}"> ${esc(u.name)}</label>`).join('') : `<span class="msgw-muted">${Tx('Nikto ďalší nemá modul Správy.')}</span>`}</div>
        <input class="msgw-inp" id="msgwSubject" placeholder="${Tx('Predmet (voliteľné)')}"><textarea class="msgw-inp" id="msgwFirst" rows="3" placeholder="${Tx('Prvá správa…')}"></textarea>
        <div class="msgw-row"><button type="button" class="msgw-b msgw-primary" id="msgwCreate">${Tx('Vytvoriť a odoslať')}</button></div></div>`;
      return;
    }
    if (S.view === 'list' || !S.cur) {
      back.hidden = true; title.textContent = Tx('💬 Správy');
      body.innerHTML = `<div class="msgw-row"><button type="button" class="msgw-b" id="msgwNew">${Tx('＋ Nové vlákno')}</button></div>` +
        (S.threads.length ? S.threads.map(t => `<div class="msgw-item" data-thread="${t.id}"><div class="msgw-item-top"><b>${t.kind==='case'?'🗂️ ':''}${esc(t.title)}</b>${t.unread?`<span class="msgw-cnt">${t.unread}</span>`:''}</div>
          <div class="msgw-muted msgw-ell">${esc(String(t.last_preview||'').startsWith('📱') ? tgTelo(t.last_preview).replace(ZNACKA, '') : (t.last_preview||''))}</div>${znacka(t) ? `<div class="msgw-muted msgw-small">${esc(znacka(t))}</div>` : ''}<div class="msgw-muted msgw-small">${fmt(t.last_msg_at)}${t.status!=='open'?Tx(' · uzavreté'):''}</div></div>`).join('')
        : `<div class="msgw-muted msgw-pad">${Tx('Zatiaľ žiadne vlákna.')}</div>`);
      return;
    }
    const t = S.thread || {}; back.hidden = false;
    title.textContent = (t.kind==='case' ? '🗂️ ' : '') + (t.subject || (t.members||[]).filter(x => x.id !== S.me).map(x => x.name).join(', ') || Tx('Vlákno'));
    let noteShown = false;
    const list = S.msgs.map(m => {
      const mine = m.sender_id === S.me;
      const att = (m.attachments||[]).map(a => `<div><a href="${API}attachment/${a.id}" target="_blank" rel="noopener">📎 ${esc(a.filename)}</a> <span class="msgw-muted">(${kb(a.size_bytes||0)})</span></div>`).join('');
      if (m.kind === 'email') {
        const meta = m.meta || {}; const out = m.direction === 'out';
        let note = ''; if (!meta.can_open && !noteShown) { noteShown = true; note = `<div class="msgw-muted msgw-small">${Tx('Celý obsah e-mailu uvidíte po pripojení svojej e-mailovej schránky (Nastavenia → Účty).')}</div>`; }
        const atts = (meta.attachments||[]).length ? `<div class="msgw-muted msgw-small">📎 ${meta.attachments.map(esc).join(', ')}</div>` : '';
        return `<div class="msgw-m ${out?'msgw-out':'msgw-in'}"><div class="msgw-bub msgw-mail"><div class="msgw-muted msgw-small">${Tx('✉️ E-mail ${1} · ${esc(m.sender)} · ${fmt(m.created_at)}', {1: out?Tx('odoslaný'):Tx('prijatý'), 'esc(m.sender)': esc(m.sender), 'fmt(m.created_at)': fmt(m.created_at)})}</div><div class="msgw-txt">${esc(mailTelo(m.body))}</div>${atts}${note}</div></div>`;
      }
      return `<div class="msgw-m ${mine?'msgw-out':'msgw-in'}"><div class="msgw-bub ${mine?'msgw-mine':''}"><div class="msgw-muted msgw-small">💬 ${esc(m.sender)} · ${fmt(m.created_at)}</div><div class="msgw-txt">${m.deleted?`<i>${Tx('správa zmazaná')}</i>`:esc(m.kind==='telegram'?tgTelo(m.body):m.body)}</div>${att}</div></div>`;
    }).join('');
    if (append) { const log = root.querySelector('#msgwLog'); if (log) { log.innerHTML = list; log.scrollTop = 1e9; return; } }
    const composer = t.status === 'closed' ? `<div class="msgw-muted msgw-pad">${Tx('Vlákno je uzavreté.')}</div>` : `<div class="msgw-comp">
      <textarea class="msgw-inp" id="msgwText" rows="2" placeholder="${Tx('Napíš správu… (Ctrl+Enter odošle)')}"></textarea><div class="msgw-small" id="msgwPending"></div>
      <div class="msgw-row"><button type="button" class="msgw-b msgw-primary" id="msgwSend">${Tx('Odoslať')}</button><label class="msgw-b">📎<input type="file" id="msgwFile" multiple hidden accept=".pdf,.png,.jpg,.jpeg,.gif,.csv,.txt,.xlsx,.xls,.docx,.doc,.odt,.ods"></label></div></div>`;
    body.innerHTML = `<div class="msgw-log" id="msgwLog">${list || `<div class="msgw-muted msgw-pad">${Tx('Zatiaľ žiadne správy.')}</div>`}</div>${composer}`;
    const log = root.querySelector('#msgwLog'); if (log) log.scrollTop = 1e9;
    const ta = root.querySelector('#msgwText'); if (ta) ta.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); } });
  }
  function renderPending(){ const b = root.querySelector('#msgwPending'); if (b) b.innerHTML = S.pending.map(a => `📎 ${esc(a.filename)} (${kb(a.size_bytes)})`).join(' · '); }
  async function send(){
    const ta = root.querySelector('#msgwText'); if (!ta) return; const text = ta.value.trim();
    if (!text && !S.pending.length) return;
    const r = await post('send', {thread_id:S.cur, body:text, attachments:S.pending.map(a => a.id)});
    if (!r || !r.ok) { alertBox((r && r.error) || Tx('odoslanie zlyhalo')); return; }
    ta.value = ''; S.pending = []; renderPending(); await pollThread();
  }
  async function upload(files){
    for (const f of files) {
      if (f.size > 10*1048576) { alertBox(f.name+Tx(': väčší ako 10 MB')); continue; }
      const r = await fetch(API+'upload?thread_id='+S.cur+'&filename='+encodeURIComponent(f.name), {method:'PUT', credentials:'same-origin', headers:{'Content-Type':'application/octet-stream'}, body:f}).then(x => x.json()).catch(() => null);
      if (!r || !r.ok) { alertBox(f.name+': '+((r && r.error) || Tx('upload zlyhal'))); continue; }
      S.pending.push(r); renderPending();
    }
  }
  function alertBox(msg){ const b = root.querySelector('#msgwPending') || root.querySelector('#msgwBody'); if (b) { const d = document.createElement('div'); d.className = 'msgw-err'; d.textContent = '⚠️ ' + msg; b.prepend(d); setTimeout(() => d.remove(), 4000); } }
  async function onClick(e){
    const it = e.target.closest('[data-thread]'); if (it) { openThread(parseInt(it.dataset.thread, 10)); return; }
    if (e.target.id === 'msgwNew') { await loadUsers(); S.view = 'new'; render(); return; }
    if (e.target.id === 'msgwSend') { send(); return; }
    if (e.target.id === 'msgwCreate') {
      const ids = [...root.querySelectorAll('#msgwBody input[data-uid]:checked')].map(x => parseInt(x.dataset.uid, 10));
      const first = (root.querySelector('#msgwFirst') || {}).value || ''; const subj = (root.querySelector('#msgwSubject') || {}).value || '';
      if (!ids.length) { alertBox(Tx('vyber aspoň jedného príjemcu')); return; }
      const r = await post('thread', {members:ids, subject:subj}); if (!r || !r.ok) { alertBox((r && r.error) || Tx('vlákno sa nepodarilo vytvoriť')); return; }
      if (first.trim()) await post('send', {thread_id:r.thread_id, body:first.trim(), attachments:[]});
      openThread(r.thread_id);
    }
  }
  function onChange(e){ if (e.target.id === 'msgwFile' && e.target.files) upload([...e.target.files]); }

  async function init(){
    const r = await get('unread'); if (!r || !r.ok) return;   // bez prihlásenia / bez modulu → nič sa nezobrazí
    css(); build(); S.unread = r.unread || 0; badge();
    if (mem('open') === '1') toggle(true);
    S.t1 = setInterval(loadThreads, 30000); S.t2 = setInterval(pollThread, 10000);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
