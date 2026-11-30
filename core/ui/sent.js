/* ============================================================
   V6 — Odoslaná pošta (23. 10. 2026): samostatný modul UI (app.js má 3 hooky: položka v Ponukách, renderCenter, hľadanie).
   Zdroj: GET /api/sent (tabuľka sent_emails = IMAP Sent každého účtu + záznamy aplikácie), detail GET /api/sent/<id>.
   Filter účtu = existujúci state.account (klik na účet v ľavom paneli), hľadanie = existujúce pole #searchInput.
   Globály z app.js: $, esc, toast, state, renderRail, renderMD, attachmentsHTML, openMail, openCaseDetail, caseTitle, acctLabel.
   ============================================================ */
(function(){
  const S = { items: [], counts: null, window: 90, states: {}, q: '', loading: false, truncated: false };
  const get = p => fetch(p).then(r => r.json()).catch(() => null);
  const post = (p, b) => fetch(p, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(b||{})}).then(r => r.json()).catch(() => null);
  const ORIGIN = { app: ['🤖', Tx('odoslal Claude / aplikácia')], client: ['🖥️', Tx('odoslané z poštového klienta')] };

  function count(){ return S.counts ? S.counts.total : ''; }

  async function refreshCounts(){
    const r = await get('/api/sent?limit=0');
    if (r && r.ok) { S.counts = r.counts; S.window = r.window_days; S.states = r.states || {}; if (typeof renderRail === 'function') renderRail(); }
  }

  function card(m){
    const o = ORIGIN[m.origin] || ORIGIN.client;
    const multi = (typeof ACCOUNTS !== 'undefined' && ACCOUNTS.length > 1);
    return `
  <div class="card prio-info read" data-sent="${esc(m.id)}">
    <div class="pstrip" style="background:${esc(m.acct_color||'#9A93A8')}"></div>
    <div class="left"><div class="pin" style="background:${esc(m.acct_color||'#9A93A8')}">📤</div></div>
    <div class="mid">
      <div class="row1">${multi?`<span class="acct-dot" style="background:${esc(m.acct_color)}" title="${Tx('Z účtu: ${esc(acctLabel(m.acct)||m.acct)}', {'esc(acctLabel(m.acct)||m.acct)': esc(acctLabel(m.acct)||m.acct)})}"></span>`:''}<span class="from">${Tx('Komu: ${1}', {1: esc(m.to||'?')})}</span>${m.cc?`<span class="dom" title="${Tx('Kópia')}">cc ${esc(m.cc)}</span>`:''}</div>
      <div class="subj">${esc(m.subj)}</div>
      <div class="snip">${esc(m.snip||'')}</div>
      <div class="verdict">
        <span class="vchip conf" title="${esc(o[1])}">${o[0]} ${m.origin==='app'?Tx('Claude / aplikácia'):Tx('klient')}</span>
        ${!m.in_imap?`<span class="vchip wait" title="${Tx('Server mail do priečinka Sent neuložil (SMTP bez IMAP APPEND) — len záznam aplikácie, bez tela')}">${Tx('⚠️ nie je v IMAP Sent')}</span>`:''}
        ${m.case?`<span class="vchip case" title="${Tx('Adresát patrí do sledovaného prípadu ${esc(m.case)}', {'esc(m.case)': esc(m.case)})}">🗂️ ${esc(caseTitle(m.case))}</span>`:''}
        ${m.has_attachment?`<span class="vchip att" title="${Tx('Obsahuje prílohu')}">📎</span>`:''}
      </div>
    </div>
    <div class="right2"><span class="time">${esc(m.time)}</span></div>
  </div>`;
  }

  function render(){
    const root = $('#sentRoot'); if (!root) return;
    const acc = state.account ? Tx(' · účet ${1}', {1: esc(acctLabel(state.account)||state.account)}) : '';
    const total = S.counts ? S.counts.total : '…';
    const bad = Object.entries(S.states||{}).filter(([,s]) => s && s.last_error).map(([a,s]) => `${esc(acctLabel(a)||a)}: ${esc(s.last_error)}`);
    const sub = S.q
      ? Tx('Hľadanie „${esc(S.q)}" — <b>${S.items.length}</b> odoslaných${acc}', {'esc(S.q)': esc(S.q), 'S.items.length': S.items.length, acc: acc})
      : Tx('${S.items.length}${1} z ${total} odoslaných za ${S.window} dní${acc} · všetky účty · zdroj IMAP Sent + záznamy aplikácie', {'S.items.length': S.items.length, 1: S.truncated?Tx(' (zobrazených prvých ')+S.items.length+')':'', total: total, 'S.window': S.window, acc: acc});
    root.innerHTML = `
      <div class="view-head"><div><h1>${Tx('📤 Odoslaná pošta')}</h1><div class="sub">${sub}</div></div>
        <div class="right"><button class="btn btn-ghost btn-sm" data-sent-sync title="${Tx('Načítať priečinky Odoslané všetkých účtov z poštového servera (len čítanie)')}">${Tx('🔄 Načítať odoslanú poštu')}</button></div></div>
      ${bad.length?`<div class="task-empty" style="color:var(--p-high)">⚠️ ${bad.join(' · ')}</div>`:''}
      ${S.loading?`<div class="task-empty">${Tx('Načítavam…')}</div>`:(S.items.length? S.items.map(card).join('') : `<div class="task-empty">${Tx('Žiadne odoslané maily v okne')}`+(S.q?Tx(' pre toto hľadanie'):'')+'.</div>')}`;
  }

  async function load(){
    S.loading = true; render();
    const p = '/api/sent?account=' + encodeURIComponent(state.account||'') + '&q=' + encodeURIComponent(S.q||'');
    const r = await get(p);
    S.loading = false;
    if (!r || !r.ok) { S.items = []; render(); toast(Tx('⚠️ Odoslaná pošta: ') + ((r && r.error) || Tx('načítanie zlyhalo'))); return; }
    S.items = r.items || []; S.counts = r.counts; S.window = r.window_days; S.states = r.states || {}; S.truncated = !!r.truncated;
    render(); if (typeof renderRail === 'function') renderRail();
  }

  function mount(){ S.q = state.search || ''; load(); }
  function search(q){ S.q = q || ''; load(); }

  async function open(id){
    const modal = $('#mailModal'); if (!modal) return;
    const m = await get('/api/sent/' + encodeURIComponent(id));
    if (!m || m.error) { toast(Tx('⚠️ Správa sa nenašla')); return; }
    const o = ORIGIN[m.origin] || ORIGIN.client;
    modal.innerHTML = `
      <div class="modal">
        <div class="modal-head">
          <div class="m-strip" style="background:${esc(m.acct_color||'#9A93A8')}"></div>
          <button class="m-close" data-dclose title="${Tx('Zavrieť (Esc)')}">×</button>
          <div class="m-top">
            <span class="m-from">📤 ${esc(m.from_addr)}</span>
            <span class="m-addr">→ ${esc(m.to||'?')}${m.cc?' · cc '+esc(m.cc):''}</span>
            <span class="vchip conf" title="${esc(o[1])}">${o[0]} ${m.origin==='app'?Tx('Claude / aplikácia'):Tx('klient')}</span>
            ${!m.in_imap?`<span class="vchip wait">${Tx('⚠️ nie je v IMAP Sent')}</span>`:''}
          </div>
          <div class="m-subj">${esc(m.subj)}</div>
          <div class="m-date">${Tx('${esc(m.date)} · účet ${esc(acctLabel(m.acct)||m.acct)}${1}', {'esc(m.date)': esc(m.date), 'esc(acctLabel(m.acct)||m.acct)': esc(acctLabel(m.acct)||m.acct), 1: m.folder?' · '+esc(m.folder):''})}</div>
        </div>
        <div class="modal-body md">${renderMD(m.body||'', true)}</div>
        ${attachmentsHTML(m)}
        <div class="modal-actions">
          ${m.inbox_rowid?`<button class="btn btn-ghost" data-sent-inbox="${esc(m.inbox_rowid)}" title="${Tx('Tento mail prišiel aj do jednej z tvojich schránok (kópia) — otvoriť prijatý záznam s vláknom')}">${Tx('📥 Prijatá kópia')}</button>`:''}
          ${m.case?`<button class="btn btn-ghost" data-sent-case="${esc(m.case)}" title="${Tx('Otvoriť sledovaný prípad ${esc(m.case)}', {'esc(m.case)': esc(m.case)})}">🗂️ ${esc(caseTitle(m.case))}</button>`:''}
          <button class="btn btn-ghost" data-dclose>${Tx('Zavrieť')}</button>
        </div>
      </div>`;
    modal.classList.remove('hidden');
  }

  document.addEventListener('click', async e => {
    const c = e.target.closest('[data-sent]'); if (c) { open(c.dataset.sent); return; }
    const ib = e.target.closest('[data-sent-inbox]'); if (ib) { e.stopPropagation(); const m=$('#mailModal'); if(m){ m.classList.add('hidden'); m.innerHTML=''; } openMail(ib.dataset.sentInbox); return; }
    const cs = e.target.closest('[data-sent-case]'); if (cs) { e.stopPropagation(); const m=$('#mailModal'); if(m){ m.classList.add('hidden'); m.innerHTML=''; } if (typeof openCaseDetail==='function') openCaseDetail(cs.dataset.sentCase); return; }
    const sy = e.target.closest('[data-sent-sync]');
    if (sy) { e.stopPropagation(); sy.disabled = true; toast(Tx('🔄 Načítavam priečinky Sent…'), 3);
      const r = await post('/api/sent/sync'); sy.disabled = false;
      if (r && r.ok) { const n = Object.values(r.result||{}).reduce((a,x)=>a+((x&&x.new)||0),0); toast(Tx('✓ Sent sync hotový · nové: ${n}', {n: n}), 4); load(); }
      else toast(Tx('⚠️ Sync zlyhal: ') + ((r && r.error) || Tx('chyba'))); return; }
  });

  window.Sent = { mount, count, search, open, load, refreshCounts };
  refreshCounts();
})();
