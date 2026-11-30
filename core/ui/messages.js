/* ============================================================
   V6 F8 (30. 9. 2026) — Správy (chat-office): samostatný modul UI; app.js má 3 hooky (nav položka, renderCenter, renderCopilot).
   Správy v2 (12. 10. 2026, plán plans/plan-spravy-ui-v2-2026-10-12.md §C): tri stĺpce — zoznam vlákien (kanál, náhľad, nepriečítané,
   skupiny Dnes/Tento týždeň/Staršie, hľadanie, filter kanála, zoradenie, prvé vlákno sa vyberie samo) · vlákno ako chat (bubliny
   prijaté vľavo/odoslané vpravo, e-mail zbalený na 1 riadok, denné oddeľovače, systémové záznamy tenkým riadkom, composer dole
   s prepínačom kanála) · karta prípadu v pravom stĺpci (namiesto AI Copilota; pod 1 180 px ako zbaliteľný panel nad vláknom).
   Telegram – dve cesty (18. 11. 2026, plans/plan-telegram-vyber-cesty-odoslania-v2-2026-11-18.md): 👤 súkromný rozhovor (zámok 24 h vidno
   pred odoslaním) a 📣 oznam robota centrály (s pätičkou); nedoručená správa má tlačidlá na odoslanie inou cestou, čakajúca Zrušiť.
   Rovnaké API ako v1 (/api/msg/*, /api/case_action, /api/chat/action case_context) — žiadna zmena servera. Polling 10 s.
   Globály z app.js: $, esc, toast, state, renderRail, CASES, caseBadge, renderMD, openMail, openCaseDetail, reloadCases. CSP 'self'.
   ============================================================ */
(function(){
  const S = { threads: [], cur: null, thread: null, msgs: [], lastId: 0, users: [], me: null, timer: null, pending: [], unread: 0,
              q: '', chan: 'all', onlyOpen: false, sort: 'activity', mobileList: true, send: 'chat', open: {}, showCase: false, caseMode: false, ctx: {}, lockAsk: false };
  const esc2 = s => (typeof esc === 'function' ? esc(String(s ?? '')) : String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])));
  const kb = n => n > 1048576 ? (n/1048576).toFixed(1)+' MB' : Math.max(1, Math.round(n/1024))+' kB';
  const get = p => fetch(p).then(r => r.json()).catch(() => null);
  const post = (p, b) => fetch(p, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(b||{})}).then(r => r.json()).catch(() => null);
  const dayKey = iso => { try { const d = new Date(iso); return d.getFullYear()+'-'+(d.getMonth()+1)+'-'+d.getDate(); } catch(e){ return ''; } };
  const today = () => dayKey(new Date().toISOString());
  function fmt(iso, long){   // dnes = hodina, inak dátum (long = dátum + čas)
    try { const d = new Date(iso); if (isNaN(d)) return iso||'';
      const t = d.toLocaleTimeString(I18N.loc, {hour:'2-digit', minute:'2-digit'});
      if (long) return d.toLocaleDateString(I18N.loc, {day:'numeric', month:'numeric', year:'numeric'})+' '+t;
      if (dayKey(iso) === today()) return t;
      return d.toLocaleDateString(I18N.loc, {day:'numeric', month:'numeric'}) + (d.getFullYear()!==new Date().getFullYear() ? ' '+d.getFullYear() : '');
    } catch(e){ return iso||''; }
  }
  function dayLabel(iso){ const d = new Date(iso); const k = dayKey(iso); if (k === today()) return Tx('Dnes');
    const y = new Date(); y.setDate(y.getDate()-1); if (k === dayKey(y.toISOString())) return Tx('Včera');
    return d.toLocaleDateString(I18N.loc, {weekday:'short', day:'numeric', month:'numeric', year: d.getFullYear()!==new Date().getFullYear() ? 'numeric' : undefined}); }
  const hue = s => { let h = 0; for (const c of String(s||'')) h = (h*31 + c.charCodeAt(0)) % 360; return h; };
  const initials = s => String(s||'?').replace(/^[^\p{L}\p{N}]+/u, '').split(/[\s@._-]+/).filter(Boolean).slice(0,2).map(x=>x[0].toUpperCase()).join('') || '?';
  const avatar = t => `<div class="msg2-av" style="background:hsl(${hue(t.case_id||t.title)} 55% 48%)">${esc2(initials(t.title))}<span class="ch">${chanOf(t)}</span></div>`;
  function chanOf(t){ const p = t.last_preview||''; return p.startsWith('✉️') ? '✉️' : p.startsWith('📱') ? '📱' : '💬'; }
  function preview(t){   // 1-riadkový náhľad poslednej správy: e-mail → predmet, Telegram → text, chat → prvý riadok
    const p = t.last_preview||'';
    if (p.startsWith('✉️')) { const m = /Predmet: ([^\n]*)/.exec(p); return (m ? m[1] : Tx('e-mail')); }
    if (p.startsWith('📱')) { const i = p.indexOf('\n\n'); return i > 0 ? tgTelo(p.slice(i+2)).replace(/\n\n([^\n]*)$/, (m, s) => '\n\n' + tgSys(s)).replace(/\s+/g,' ') : 'Telegram'; }   // značky Telegramu: preklad len pri výpise (v slovenčine bez zmeny)
    return p.replace(/\s+/g,' ');
  }
  /* Značka stavu doručenia poslednej správy Telegramu (⏳ / ⚠️ nedoručené / 🚫 zrušené) – v zozname na vlastnom riadku a bez dôvodu,
     aby ju neorezal okraj riadku náhľadu (24. 11. 2026); text náhľadu je potom bez nej. Dôvod je vo vlákne. → {text, z} */
  function previewParts(t){
    const p = t.last_preview||'', c = p.startsWith('📱') ? tgParts(p) : null;
    if (!c || !c.sys) return {text: preview(t), z: ''};
    return {text: tgTelo(c.body).replace(/\s+/g,' ').trim(), z: tgSys(c.sys).split(' – ')[0]};
  }

  // ── dáta ──────────────────────────────────────────────────────────────────────────────────────────
  async function loadThreads(){
    const r = await get('/api/msg/threads'); if(!r || !r.ok) return;
    S.threads = r.items || []; S.unread = r.unread || 0; badge(); renderList();
    if (!S.caseMode && S.cur == null && !isMobile()) { const f = filtered()[0]; if (f) openThread(f.id); }   // v2: prvé (najnovšie) vlákno sa vyberie samo
  }
  async function loadUsers(){ const r = await get('/api/msg/users'); if(r && r.ok){ S.users = r.items||[]; S.me = r.me; } }
  function badge(){
    const el = document.querySelector('.nav-item[data-view="messages"] .count');
    if (el) el.textContent = S.unread || '';
    else if (S.unread && typeof renderRail === 'function') renderRail();
  }
  async function openThread(id){
    S.cur = id; S.thread = null; S.msgs = []; S.lastId = 0; S.pending = []; S.send = 'chat'; S.mobileList = false; renderList(); renderThread();
    const r = await get('/api/msg/thread?id='+id); if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('vlákno nenájdené'))); return; }
    if (S.cur !== id) return;
    S.thread = r; S.msgs = r.messages||[]; S.lastId = S.msgs.length ? S.msgs[S.msgs.length-1].id : 0;
    renderThread(); markRead(); renderCase();
  }
  async function poll(){
    if (state.view !== 'messages' && !(state.view === 'case' && S.caseMode && $('#msgThread'))) return;   // + detail prípadu (vlákno prípadu)
    if (S.cur){
      if (S.msgs.some(m => m.kind === 'telegram' && m.meta && m.meta.tg_stav === 'caka')) { await reloadThread(); loadThreads(); return; }   // čakajúca Telegram správa: stav sa mení bez novej správy
      const r = await get('/api/msg/thread?id='+S.cur+'&after='+S.lastId);
      if (r && r.ok && (r.messages||[]).length){
        if (r.messages.some(m => m.kind === 'telegram')) await reloadThread();   // nová Telegram správa mení zámok rozhovoru
        else { S.msgs = S.msgs.concat(r.messages); S.lastId = r.messages[r.messages.length-1].id; renderLog(); markRead(); }
      }
    }
    loadThreads();
  }
  async function reloadThread(full){   // celé vlákno znova (stav ciest Telegramu, zmenené stavy doručenia); full = prekresliť aj pole správy
    const id = S.cur; if (!id) return;
    const r = await get('/api/msg/thread?id='+id); if (!r || !r.ok || S.cur !== id) return;
    const old = S.lastId; S.thread = r; S.msgs = r.messages||[]; S.lastId = S.msgs.length ? S.msgs[S.msgs.length-1].id : 0;
    if (full) renderThread(); else { renderLog(); renderHint(); }
    if (S.lastId !== old) markRead();
  }
  async function markRead(){ if(!S.cur || !S.lastId) return; const r = await post('/api/msg/read', {thread_id: S.cur, last_id: S.lastId}); if(r && r.ok){ S.unread = r.unread||0; badge(); } }
  const isMobile = () => !!(window.matchMedia && window.matchMedia('(max-width: 720px)').matches);
  const copilotHidden = () => !!(window.matchMedia && window.matchMedia('(max-width: 1180px)').matches);

  // ── mount ─────────────────────────────────────────────────────────────────────────────────────────
  function mount(){
    const root = $('#msgRoot'); if(!root) return;
    if (S.caseMode) { S.caseMode = false; S.cur = null; S.thread = null; }   // návrat z detailu prípadu → bežné Správy
    root.innerHTML = `
      <div class="msg2${S.cur && !S.mobileList ? ' thread' : ''}" id="msg2">
        <aside class="msg2-list">
          <div class="msg2-tools">
            <div style="display:flex;gap:6px;align-items:center"><input id="msgQ" class="msg2-search" placeholder="${Tx('Hľadať vlákno, prípad, text…')}" value="${esc2(S.q)}"><button class="btn btn-ghost btn-sm" id="msgNew" title="${Tx('Nové vlákno')}">＋</button></div>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <span class="msg2-seg" id="msgChanF">${[['all',Tx('všetko')],['✉️','✉️'],['💬','💬'],['📱','📱']].map(([v,l])=>`<button data-chanf="${v}" class="${S.chan===v?'on':''}" title="${v==='all'?Tx('všetky kanály'):Tx('len vlákna s poslednou správou cez ')+l}">${l}</button>`).join('')}</span>
              <label class="muted" style="font-size:12px;cursor:pointer"><input type="checkbox" id="msgOnlyOpen" ${S.onlyOpen?'checked':''}> ${Tx('len otvorené')}</label>
              <select id="msgSort" style="font-size:12px;margin-left:auto;border:1px solid var(--line);border-radius:8px;padding:2px 4px;background:var(--surface)">
                <option value="activity"${S.sort==='activity'?' selected':''}>${Tx('posledná aktivita')}</option><option value="unread"${S.sort==='unread'?' selected':''}>${Tx('nepriečítané prvé')}</option><option value="open"${S.sort==='open'?' selected':''}>${Tx('nedoriešené prvé')}</option><option value="case"${S.sort==='case'?' selected':''}>${Tx('podľa prípadu')}</option>
              </select>
            </div>
          </div>
          <div id="msgNewBox" hidden style="padding:10px 12px;border-bottom:1px solid var(--line);background:var(--surface-2)">
            <b style="font-size:13px">${Tx('Nové vlákno')}</b>
            <div id="msgUsers" style="display:flex;flex-wrap:wrap;gap:4px 12px;margin:6px 0"></div>
            <input id="msgSubject" placeholder="${Tx('Predmet (voliteľné)')}" class="msg2-search" style="margin-bottom:6px">
            <textarea id="msgFirst" rows="2" placeholder="${Tx('Prvá správa…')}" class="msg2-search"></textarea>
            <div style="margin-top:6px;display:flex;gap:6px"><button class="btn btn-primary btn-sm" id="msgCreate">${Tx('Vytvoriť a odoslať')}</button><button class="btn btn-ghost btn-sm" id="msgCancel">${Tx('Zrušiť')}</button></div>
          </div>
          <div id="msgList" class="msg2-rows"></div>
        </aside>
        <section class="msg2-thread" id="msgThread"></section>
      </div>`;
    loadUsers().then(() => renderUsers()); loadThreads();
    if (!root.dataset.bound) { root.addEventListener('click', onClick); root.addEventListener('change', onChange); root.addEventListener('input', onInput); root.addEventListener('toggle', onToggle, true); root.dataset.bound = '1'; }
    if (S.timer) clearInterval(S.timer); S.timer = setInterval(poll, 10000);
    renderThread(); renderCase();
    if (S.cur) openThread(S.cur);
  }
  function renderUsers(){
    const box = $('#msgUsers'); if(!box) return;
    box.innerHTML = S.users.length ? S.users.map(u => `<label style="font-size:12px"><input type="checkbox" data-uid="${u.id}"> ${esc2(u.name)}${u.admin?' <span class="muted">(admin)</span>':''}</label>`).join('') : `<span class="muted">${Tx('Nikto ďalší nemá modul Správy.')}</span>`;
  }

  // ── zoznam vlákien ────────────────────────────────────────────────────────────────────────────────
  function filtered(){
    const q = S.q.trim().toLowerCase();
    let items = S.threads.filter(t => (!S.onlyOpen || (t.open_actions||0) > 0) && (S.chan === 'all' || chanOf(t) === S.chan)
      && (!q || [t.title, t.case_id, t.subject, preview(t), (t.members||[]).map(m=>m.name).join(' ')].join(' ').toLowerCase().includes(q)));
    const at = t => t.last_msg_at || t.created_at || '';
    if (S.sort === 'unread') items.sort((a,b) => (b.unread||0)-(a.unread||0) || at(b).localeCompare(at(a)));
    else if (S.sort === 'open') items.sort((a,b) => (b.open_actions||0)-(a.open_actions||0) || at(b).localeCompare(at(a)));
    else if (S.sort === 'case') items.sort((a,b) => String(a.case_id||'~').localeCompare(String(b.case_id||'~')) || at(b).localeCompare(at(a)));
    else items.sort((a,b) => at(b).localeCompare(at(a)));
    return items;
  }
  function renderList(){
    const box = $('#msgList'); if(!box) return;
    if (!S.threads.length){ box.innerHTML = `<div class="muted" style="padding:12px">${Tx('Zatiaľ žiadne vlákna.')}</div>`; return; }
    const items = filtered();
    if (!items.length){ box.innerHTML = `<div class="muted" style="padding:12px">${Tx('Nič nezodpovedá filtru.')}</div>`; return; }
    const week = new Date(); week.setDate(week.getDate()-7); const wk = week.toISOString();
    const grp = t => { const a = t.last_msg_at || t.created_at || ''; return dayKey(a) === today() ? Tx('Dnes') : a >= wk ? Tx('Tento týždeň') : Tx('Staršie'); };
    let last = null, html = '';
    for (const t of items){
      if (S.sort !== 'case') { const g = grp(t); if (g !== last) { html += `<div class="msg2-group">${g}</div>`; last = g; } }
      else { const g = t.case_id ? '🗂️ '+t.case_id : Tx('bez prípadu'); if (g !== last) { html += `<div class="msg2-group">${esc2(g)}</div>`; last = g; } }
      const st = t.status !== 'open' ? 'closed' : (t.open_actions||0) > 0 ? 'open' : t.case_state === 'resolved' ? 'resolved' : '', pv = previewParts(t);
      html += `<div class="msg2-row ${st}${S.cur===t.id?' sel':''}${t.unread?' unread':''}" data-thread="${t.id}" title="${esc2(t.title)}${t.case_id?' · '+esc2(t.case_id):''}">
        ${avatar(t)}
        <div style="min-width:0"><div class="t">${esc2(t.title)}</div><div class="p">${t.kind==='case'?'':'<span class="muted">👥</span> '}${esc2(pv.text||'—')}</div>${pv.z?`<div class="p z">${esc2(pv.z)}</div>`:''}</div>
        <div class="r"><span>${fmt(t.last_msg_at||t.created_at)}</span><span style="display:flex;gap:3px">${t.unread?`<span class="msg2-pill u">${t.unread}</span>`:''}${(t.open_actions||0)>0?`<span class="msg2-pill o" title="${Tx('nedoriešené akcie prípadu')}">${Tx('${t.open_actions} otv.', {'t.open_actions': t.open_actions})}</span>`:''}${t.status!=='open'?`<span title="${Tx('uzavreté')}">🔒</span>`:''}</span></div>
      </div>`;
    }
    box.innerHTML = html;
  }

  // ── vlákno ────────────────────────────────────────────────────────────────────────────────────────
  function mine(m){ return m.direction === 'out' || m.kind === 'claude' || (m.kind !== 'email' && m.kind !== 'telegram' && m.sender_id === S.me); }
  function bubble(m){
    const out = mine(m), att = (m.attachments||[]).map(a => `<div><a href="/api/msg/attachment/${a.id}" target="_blank" rel="noopener">📎 ${esc2(a.filename)}</a> <span class="muted">(${kb(a.size_bytes||0)})</span></div>`).join('');
    if (m.kind === 'email') {   // zbalený na 1 riadok „✉️ Od → Komu · Predmet · čas"; rozbalenie = hlavička + text + prílohy + otvoriť mail
      const meta = m.meta || {}, ex = !!S.open[m.id];
      const hdr = /^✉️[^\n]*\n(?:Od: ([^\n]*)\n)?(?:Komu: ([^\n]*)\n)?(?:Predmet: ([^\n]*))?\n*/.exec(m.body) || [];
      const from = meta.from || hdr[1] || '', to = meta.to || hdr[2] || '', subj = meta.subject || hdr[3] || Tx('(bez predmetu)');
      const text = m.body.replace(/^✉️[^\n]*\n(?:Od:[^\n]*\n)?(?:Komu:[^\n]*\n)?(?:Predmet:[^\n]*)?\n*/, '').replace(/\n\nPrílohy: (?=[^\n]*$)/, () => '\n\n' + Tx('Prílohy: '));   // popis „Prílohy:“ je v údajoch slovenský – preklad pri výpise
      const openBtn = meta.can_open && meta.email_rowid ? `<button class="btn btn-ghost btn-sm" data-openmail="${meta.email_rowid}">${Tx('otvoriť mail')}</button>` : `<span class="muted" style="font-size:11px">${Tx('celý obsah po pripojení schránky (Nastavenia → Účty)')}</span>`;
      return `<div class="msg2-mail ${out?'out':'in'}" data-mid="${m.id}">
        <div class="l" data-toggle="${m.id}" title="${ex?Tx('zbaliť'):Tx('rozbaliť')}"><span>✉️ ${out?'→':'←'}</span><span class="s">${esc2(short(from))} → ${esc2(short(to))} · ${esc2(subj)}</span><span class="muted" style="font-size:11px">${fmt(m.created_at)}</span><span class="muted">${ex?'▴':'▾'}</span></div>
        ${ex ? `<div class="x"><div class="muted" style="font-size:11px;margin-bottom:4px">${Tx('Od: ${esc2(from)}<br>Komu: ${esc2(to)}<br>Predmet: ${esc2(subj)} · ${fmt(m.created_at, true)}', {'esc2(from)': esc2(from), 'esc2(to)': esc2(to), 'esc2(subj)': esc2(subj), 'fmt(m.created_at, true)': fmt(m.created_at, true)})}</div>${esc2(text)||`<i class="muted">${Tx('bez textu')}</i>`}${(meta.attachments||[]).length?`<div class="muted" style="font-size:11px;margin-top:4px">📎 ${meta.attachments.map(esc2).join(', ')}</div>`:''}<div style="margin-top:6px">${openBtn}</div></div>` : ''}
      </div>`;
    }
    let body = m.body || '', sys = '', act = '', ico = '';
    if (m.kind === 'telegram') {
      const p = tgParts(body), mt = m.meta || {}; body = p.body; sys = p.sys;
      ico = !out ? '📱 ' : mt.cesta === 'oznam' ? `<span title="${Tx('oznam robota centrály (kontakt naň nemôže odpovedať)')}">📣</span> ` : `<span title="${Tx('do vášho súkromného rozhovoru (robot v tvojom profile)')}">👤</span> `;
      if (mt.tg_stav === 'caka' && mt.outbox_id) {   // čaká vo fronte: dôvod (ak je) + zrušenie
        const c = ((S.thread && S.thread.tg && S.thread.tg.cakajuce) || []).find(x => x.outbox_id === mt.outbox_id);
        if (c && c.chyba) sys += ' · ' + c.chyba;
        act = ` <button class="btn btn-ghost btn-sm" data-tgzrus="${mt.outbox_id}" title="${Tx('zrušiť čakajúcu správu – už sa nebude skúšať doručiť')}">${Tx('Zrušiť')}</button>`;
      } else if (mt.tg_stav === 'nedorucene') {
        act = ` <button class="btn btn-ghost btn-sm" data-tgznova="oznam" data-mid="${m.id}" title="${Tx('pripraví ten istý text ako oznam robota centrály')}">${Tx('📣 Poslať oznamom robota')}</button>${lastMailRow()?` <button class="btn btn-ghost btn-sm" data-tgznova="mail" data-mid="${m.id}" title="${Tx('skopíruje text a otvorí posledný mail prípadu')}">${Tx('✉️ Poslať mailom')}</button>`:''}`;
      }
    }
    const who = m.kind === 'claude' ? Tx('✦ asistent · schválil správca', null, 'ui_spravy_komunikacia') : esc2(m.sender);
    return `<div class="msg2-b ${out?'out':'in'}${m.kind==='telegram'?' tg':''}"><div class="m">${ico}${who} · ${fmt(m.created_at)}</div>${m.deleted?`<i class="muted">${Tx('správa zmazaná')}</i>`:esc2(m.kind==='telegram'?tgTelo(body):body)}${att}</div>${sys?`<div class="msg2-sys">${esc2(tgSys(sys))}${act}</div>`:''}`;
  }
  /* Značky stavu doručenia a prepisu sú v tele správy uložené slovensky (služba aj tgParts ich hľadajú v slovenskom znení);
     prekladajú sa až pri výpise. V slovenčine vráti text bez zmeny. Značka prepisu môže nasledovať za popisom prílohy (nový riadok). */
  const tgSys = s => s.replace(/^⏳ čaká na doručenie mostom/, () => Tx('⏳ čaká na doručenie mostom')).replace(/^⚠️ nedoručené –/, () => Tx('⚠️ nedoručené –')).replace(/^🚫 zrušené/, () => Tx('🚫 zrušené'));
  const tgTelo = s => s.replace(/^🎤 \[hlasová správa – prepis\]/m, () => Tx('🎤 [hlasová správa – prepis]')).replace(/^📎 \[príloha: ([^\]\n]*) – obsah\]/m, (m, typ) => Tx('📎 [príloha: ${typ} – obsah]', {typ: typ}));
  function tgParts(raw){   // záznam Telegramu → text správy + stavový riadok (čaká / nedoručené / zrušené)
    let body = String(raw||'').replace(/^📱[^\n]*\n[^\n]*\n\n?/, ''), sys = '';
    const x = /\n\n(⏳|⚠️ nedoručené|🚫 zrušené|✖ nedoručené)/.exec(body); if (x) { sys = body.slice(x.index+2); body = body.slice(0, x.index); }
    return {body, sys};
  }
  function hintHtml(){   // veta pod poľom správy: čo vybraná cesta Telegramu znamená a či je zamknutá
    const tg = S.thread && S.thread.tg; if (!tg || (S.send !== 'telegram' && S.send !== 'tg_oznam')) return '';
    if (S.send === 'telegram') {
      const r = tg.rozhovor || {};
      if (r.stav === 'otvorene') return Tx('👤 Príde do vášho súkromného rozhovoru (robot v tvojom profile). Rozhovor je otvorený do ${esc2(fmt(r.do, true))}.', {'esc2(fmt(r.do, true))': esc2(fmt(r.do, true))});
      return Tx('<span class="lock">🔒 Rozhovor je zamknutý – ${1}.</span> Odomkne ho správa kontaktu vo vašom rozhovore; dovtedy 📣 oznam robota alebo ✉️ e-mail.', {1: esc2(r.dovod||'')})
        + (S.lockAsk ? ` <button class="btn btn-sm" data-send="tg_oznam">${Tx('📣 Poslať oznamom robota')}</button> <button class="btn btn-ghost btn-sm" id="msgTgForce" title="${Tx('Telegram správu pravdepodobne odmietne – ukáže sa ako nedoručená')}">${Tx('Odoslať aj tak')}</button>` : '');
    }
    const o = tg.oznam || {};
    return Tx('📣 Pošle robot centrály pod svojím menom; kontakt naň nemôže odpovedať. Na koniec sa pridá: <i>„${1}“</i>', {1: esc2(o.paticka||'')})
      + (o.stav === 'neda_sa' ? ` <span class="lock">${Tx('🔒 Oznam robota zatiaľ nejde – ${1}.', {1: esc2(o.dovod||'')})}</span>${o.rada ? ' ' + esc2(o.rada) : ''}` : o.stav === 'neoverene' ? Tx(' Robot tomuto kontaktu ešte nepísal – ak si ho kontakt nespustil, Telegram oznam odmietne.') : '');
  }
  function renderHint(){ const h = $('#msgTgHint'); if (h) h.innerHTML = hintHtml(); }
  const short = a => String(a||'').replace(/<[^>]*>/g, '').trim().split(',')[0].trim() || String(a||'');
  function logHtml(){
    let last = null, html = '';
    for (const m of S.msgs){ const k = dayKey(m.created_at); if (k !== last) { html += `<div class="msg2-day">${esc2(dayLabel(m.created_at))}</div>`; last = k; } html += bubble(m); }
    return html || `<div class="muted" style="align-self:center;padding:20px">${Tx('Zatiaľ žiadne správy.')}</div>`;
  }
  function renderLog(){ const log = $('#msgLog'); if (!log) return; log.innerHTML = logHtml(); log.scrollTop = 1e9; }
  function lastMailRow(){ for (let i = S.msgs.length-1; i >= 0; i--) { const m = S.msgs[i]; if (m.kind === 'email' && m.meta && m.meta.can_open && m.meta.email_rowid) return m.meta.email_rowid; } return null; }
  function renderThread(){
    const box = $('#msgThread'); if(!box) return;
    const wrap = $('#msg2'); if (wrap) wrap.classList.toggle('thread', !!S.cur && !S.mobileList);
    if (!S.cur){ box.innerHTML = `<div class="empty"><div class="big">💬</div><div style="font-weight:700;color:var(--ink)">${Tx('Vyber vlákno')}</div><div>${Tx('alebo vytvor nové tlačidlom ＋')}</div></div>`; return; }
    const t = S.thread || {};
    if (!t.id) { box.innerHTML = `<div class="muted" style="padding:16px">${Tx('Načítavam vlákno…')}</div>`; return; }
    const title = t.subject || (t.members||[]).filter(x=>x.id!==S.me).map(x=>x.name).join(', ') || Tx('Vlákno');
    const caseChip = t.case_id ? `<span class="vchip case" data-opencase="${esc2(t.case_id)}" style="cursor:pointer" title="${Tx('Otvoriť detail prípadu')}">🗂️ ${esc2(t.case_id)}${t.case_state?' · '+(t.case_state==='resolved'?Tx('vyriešený'):Tx('otvorený')):''}</span>` : '';
    const head = `<div class="msg2-head">
      ${isMobile() && !S.caseMode ? `<button class="btn btn-ghost btn-sm" id="msgBack">${Tx('← Vlákna')}</button>` : ''}
      <div style="flex:1;min-width:0"><div style="font-weight:800;font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${t.kind==='case'?'🗂️ ':''}${esc2(title)}</div>
        <div class="muted" style="font-size:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">${(t.members||[]).map(x=>esc2(x.name)).join(' · ')} ${caseChip}${(t.open_actions||0)>0?`<span class="msg2-pill o">${Tx('${t.open_actions} nedoriešené', {'t.open_actions': t.open_actions})}</span>`:''}${t.status!=='open'?`<span>${Tx('🔒 uzavreté')}</span>`:''}</div></div>
      ${t.case_id && !S.caseMode ? `<button class="btn btn-ghost btn-sm msg2-casebtn" id="msgCaseTgl" title="${Tx('Karta prípadu (stav, akcie, kontext)')}">${Tx('🗂️ Prípad ${1}', {1: S.showCase?'▴':'▾'})}</button>` : ''}
      ${t.case_id ? `<button class="btn btn-sm" id="msgPreskumat" title="${Tx('Odovzdať prípad asistentovi (centrále): prečíta kontext a všetky kanály, pripraví odpoveď, zapíše po tvojom ok')}">${Tx('🔎 Preskúmať')}</button>` : ''}
    </div>`;
    const inlineCase = t.case_id && !S.caseMode && S.showCase ? `<div id="msgCaseInline" class="msg2-case inline">${caseHtml(t.case_id)}</div>` : '';
    const mail = lastMailRow(), keep = ($('#msgBody') || {}).value || '';
    const tg = t.tg || null, lockR = tg && tg.rozhovor.stav !== 'otvorene', lockO = tg && tg.oznam.stav === 'neda_sa';
    const composer = t.status === 'closed' ? `<div class="msg2-comp muted" style="display:flex;gap:10px;align-items:center">${Tx('Vlákno je uzavreté.')} <button class="btn btn-ghost btn-sm" id="msgReopen">${Tx('↩ Otvoriť znovu')}</button></div>` : `
      <div class="msg2-comp">
        <textarea id="msgBody" rows="2" placeholder="${S.send==='telegram'?Tx('Správa do vášho súkromného rozhovoru na Telegrame…'):S.send==='tg_oznam'?Tx('Oznam, ktorý kontaktu pošle robot centrály…'):Tx('Napíš správu… (Ctrl+Enter odošle)')}"></textarea>
        <div id="msgPending" style="font-size:12px;margin:4px 0"></div>
        <div id="msgTgHint" class="msg2-hint">${hintHtml()}</div>
        <div style="display:flex;gap:8px;align-items:center;margin-top:6px;flex-wrap:wrap">
          <span class="msg2-seg" title="${Tx('kanál odoslania')}"><button data-send="chat" class="${S.send==='chat'?'on':''}">💬 chat</button>${t.tg_chat_id?`<button data-send="telegram" class="${S.send==='telegram'?'on':''}" title="${Tx('správa odíde do vášho súkromného rozhovoru na Telegrame (robot v tvojom profile), záznam ostane tu${1}', {1: lockR?Tx(' — rozhovor je teraz zamknutý'):''})}">${lockR?'🔒':'👤'} Telegram</button>`:''}${tg?`<button data-send="tg_oznam" class="${S.send==='tg_oznam'?'on':''}" title="${Tx('oznam pošle robot centrály pod svojím menom; kontakt naň nemôže odpovedať')}">${Tx('${1} oznam robota', {1: lockO?'🔒':'📣'})}</button>`:''}${mail?`<button data-replymail="${mail}" title="${Tx('odpovedať e-mailom (otvorí posledný mail prípadu)')}">${Tx('✉️ e-mail')}</button>`:''}</span>
          <label class="btn btn-ghost btn-sm" style="cursor:pointer">📎<input type="file" id="msgFile" multiple hidden accept=".pdf,.png,.jpg,.jpeg,.gif,.csv,.txt,.xlsx,.xls,.docx,.doc,.odt,.ods"></label>
          <span style="flex:1"></span>
          ${t.kind==='case' ? '' : `<button class="btn btn-ghost btn-sm" id="msgClose" title="${Tx('uzavrieť vlákno')}">🔒</button>`}
          <button class="btn btn-primary btn-sm" id="msgSend">${Tx('Odoslať')}</button>
        </div></div>`;
    box.innerHTML = `${head}${inlineCase}<div id="msgLog" class="msg2-log">${logHtml()}</div>${composer}`;
    const log = $('#msgLog'); if (log) log.scrollTop = 1e9;
    const ta = $('#msgBody'); if (ta && keep) ta.value = keep;   // prepnutie cesty nesmie zmazať rozpísaný text
    if (ta) ta.addEventListener('keydown', e => { if (e.key==='Enter' && (e.ctrlKey||e.metaKey)) { e.preventDefault(); send(); } });
    renderPending();
  }

  // ── karta prípadu (pravý stĺpec = #copilot; pod 1 180 px panel nad vláknom) ───────────────────────
  const ACT = {reply:Tx('✉️ odpovedať'), task:Tx('☑️ úloha'), event:Tx('📅 udalosť'), read:Tx('👁 prečítať'), none:'ℹ️ info'};
  function caseHtml(cid){
    const c = (window.CASES||[]).find(x => x.id === cid);
    if (!c) return `<div class="muted" style="font-size:12px">${Tx('Prípad ${esc2(cid)} nie je medzi tvojimi sledovanými prípadmi.', {'esc2(cid)': esc2(cid)})}</div>`;
    const open = (c.actions && c.actions.items || []).filter(x => x.open);
    const ctx = S.ctx[cid];
    return `<div class="msg2-ctop"><div class="c-ico" style="background:${c.color}">${c.ico}</div><div style="flex:1;min-width:0"><div style="font-weight:800" data-opencase="${esc2(c.id)}" title="${Tx('Detail prípadu')}">${esc2(c.title)}</div><div class="muted" style="font-size:11px">${esc2(c.sub||'')}</div></div>${typeof caseBadge==='function'?caseBadge(c.state):''}</div>
      ${open.length ? `<div class="msg2-acts"><div style="font-weight:700;font-size:12px;margin-bottom:4px">${Tx('Otvorené akcie (${open.length})', {'open.length': open.length})}</div>${open.map(x => `<div class="a"><span class="vchip" title="#${x.id}">${ACT[x.kind]||esc2(x.kind)}</span><span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis" title="${esc2(x.note||'')}">${esc2(x.subject||x.note||Tx('odporúčanie'))}</span><button class="btn btn-ghost btn-sm" data-cact="done" data-aid="${x.id}" title="${Tx('Hotovo')}">✓</button><button class="btn btn-ghost btn-sm" data-cact="rejected" data-aid="${x.id}" title="${Tx('Zamietnuť')}">✗</button></div>`).join('')}</div>` : `<div class="muted" style="font-size:12px">${Tx('✅ Žiadne otvorené akcie')}</div>`}
      <div style="display:flex;gap:6px;flex-wrap:wrap"><button class="btn btn-sm" data-cop="preskumat">${Tx('🔎 Preskúmať')}</button><button class="btn btn-ai btn-sm" data-cop="analyze">${Tx('✦ AI súhrn')}</button>${c.state==='resolved'?`<button class="btn btn-ghost btn-sm" data-cop="reopen">${Tx('↩ Otvoriť')}</button>`:`<button class="btn btn-ghost btn-sm" data-cop="resolve">${Tx('✓ Vyriešené')}</button>`}</div>
      ${c.ai_summary || c.ai ? `<details class="msg2-det"><summary>${Tx('✦ Súhrn AI')}</summary><div class="md" style="font-size:12.5px">${typeof renderMD==='function'?renderMD(c.ai_summary||c.ai, true):esc2(c.ai_summary||c.ai)}</div></details>` : ''}
      <details class="msg2-det" data-ctx="${esc2(cid)}"${ctx?' open':''}><summary>${Tx('📋 Kontext (inštrukcie, fakty, účastníci)')}</summary><div id="msgCtx">${ctx ? ctxHtml(cid, ctx) : `<span class="muted" style="font-size:12px">${Tx('klikni pre načítanie…')}</span>`}</div></details>
      <div class="muted" style="font-size:12px;display:flex;gap:10px"><span>${Tx('${c.mails||0} mailov · ${c.days||0} dní', {'c.mails||0': c.mails||0, 'c.days||0': c.days||0})}</span><span style="flex:1"></span><a href="#case/${esc2(cid)}" data-opencase="${esc2(cid)}">${Tx('Detail prípadu →')}</a></div>`;
  }
  function ctxHtml(cid, res){
    const secs = res.sections || {}, T = {instructions:Tx('Inštrukcie'), facts:Tx('Fakty'), notes:Tx('Poznámky'), tone:Tx('Tón'), goals:Tx('Ciele')};
    const sh = Object.keys(T).map(k => { const items = (secs[k]||[]).filter(x => x.layer!=='*' && (x.content||'').trim()); if (!items.length) return '';
      return `<div style="margin:6px 0"><div style="font-weight:700;font-size:12px">${T[k]}</div>${items.map(x=>`<div class="c-ai md" style="margin:3px 0;font-size:12px">${typeof renderMD==='function'?renderMD(x.content, true):esc2(x.content)}</div>`).join('')}</div>`; }).join('');
    const addr = a => { a = String(a||''); return /^tg:/i.test(a) ? '📱 '+esc2(a.slice(3)) : (a.indexOf('@')>0 ? '✉️ '+esc2(a) : esc2(a)); };
    const parties = (res.parties||[]).filter(p => p.case_id !== '*');
    const ph = parties.length ? `<div style="margin:6px 0"><div style="font-weight:700;font-size:12px">${Tx('Účastníci')}</div>${parties.map(p=>`<div style="font-size:12px;padding:2px 0"><b>${esc2(p.name)}</b>${p.role?' · '+esc2(p.role):''}<div class="muted" style="font-size:11px">${(p.addresses||[]).map(addr).join(' · ')}</div></div>`).join('')}</div>` : '';
    return (sh + ph + (res.model ? `<div class="muted" style="font-size:11px">${Tx('Model odpovedí: <b>${esc2(res.model)}</b>', {'esc2(res.model)': esc2(res.model)})}</div>` : '')) || `<span class="muted" style="font-size:12px">${Tx('Prípad zatiaľ nemá zapísaný kontext.')}</span>`;
  }
  async function loadCtx(cid){
    const r = await post('/api/chat/action', {name:'case_context', args:{case_id: cid}});
    S.ctx[cid] = (r && r.ok && r.result) ? r.result : {sections:{}, parties:[]};
    const box = $('#msgCtx'); if (box) box.innerHTML = ctxHtml(cid, S.ctx[cid]);
  }
  function renderCase(){   // hook z app.js renderCopilot (view messages): pravý stĺpec = karta prípadu aktuálneho vlákna
    if (S.caseMode || state.view !== 'messages') return;
    const cop = $('#copilot'); if (!cop) return;
    const cid = S.thread && S.cur && S.thread.case_id;
    const ht = cop.querySelector('.cop-head .ht'), hs = cop.querySelector('.cop-head .hs');
    if (ht) ht.textContent = cid ? Tx('🗂️ Prípad') : Tx('💬 Správy');
    if (hs) hs.textContent = cid ? cid : Tx('karta prípadu sa zobrazí pri vlákne prípadu');
    cop.querySelector('.cop-body').innerHTML = cid ? `<div class="msg2-case" id="msgCaseCop">${caseHtml(cid)}</div>` : `<div class="cop-section"><div class="cop-analysis">${Tx('Vlákna prípadov majú vpravo kartu prípadu: stav, otvorené akcie (Hotovo / Zamietnuť), 🔎 Preskúmať, ✦ AI súhrn, kontext a účastníkov.')}</div></div>`;
    if (!cop.dataset.msgBound) { cop.addEventListener('click', onClick); cop.addEventListener('toggle', onToggle, true); cop.dataset.msgBound = '1'; }
    const inl = $('#msgCaseInline'); if (inl && cid) inl.innerHTML = caseHtml(cid);
  }
  async function refreshCase(){ if (typeof reloadCases === 'function') await reloadCases(); renderCase(); if (typeof renderRail === 'function') renderRail(); loadThreads(); if (S.cur) { const r = await get('/api/msg/thread?id='+S.cur); if (r && r.ok && S.cur === r.id) { S.thread = r; S.msgs = r.messages||[]; S.lastId = S.msgs.length ? S.msgs[S.msgs.length-1].id : 0; renderThread(); } } }
  async function copAction(type){
    const cid = S.thread && S.thread.case_id; if (!cid) return;
    if (type === 'analyze') toast(Tx('✦ Analyzujem prípad… (~20 s)'), 4);
    const r = await post('/api/case_action', {type, id: cid});
    if (!r || !r.ok) { toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); return; }
    if (type === 'preskumat') { toast(r.sprava || Tx('🔎 Odovzdané asistentovi — odpoveď príde do Telegramu a do Správ (do minúty začne)'), 5); return; }
    toast({analyze: r.cached ? Tx('✓ Žiadne nové — zobrazený posledný rozbor') : Tx('✦ Súhrn hotový'), resolve:Tx('✓ Vyriešené'), reopen:Tx('↩ Znova otvorené')}[type] || Tx('✓ Hotovo'));
    refreshCase();
  }
  async function actStatus(aid, status){
    const r = await post('/api/case_action', {type:'action_status', action_id: Number(aid), status});
    if (!r || !r.ok) { toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); return; }
    toast(status === 'done' ? Tx('✓ Akcia hotová') : Tx('✗ Akcia zamietnutá')); refreshCase();
  }

  // ── odosielanie ───────────────────────────────────────────────────────────────────────────────────
  async function send(force){
    const ta = $('#msgBody'); if(!ta) return; const body = ta.value.trim();
    if (!body && !S.pending.length) { toast(Tx('⚠️ Prázdna správa')); return; }
    const ch = S.send === 'telegram' || S.send === 'tg_oznam' ? S.send : 'chat', toTg = ch !== 'chat';   // F11: do Telegramu (bez príloh); 18. 11. 2026: + oznam robota
    if (toTg && S.pending.length) { toast(Tx('⚠️ Do Telegramu idú len textové správy (prílohy pošli chatom)')); return; }
    const r = await post('/api/msg/send', {thread_id: S.cur, body, attachments: S.pending.map(a=>a.id), channel: ch, force: force === true});
    if (r && r.zamknute) { S.lockAsk = true; renderHint(); toast('🔒 '+r.error, 5); return; }   // zamknutý rozhovor: ponuka oznamu / odoslať aj tak
    if (!r || !r.ok) { toast('⚠️ '+((r&&r.error)||Tx('odoslanie zlyhalo')), 6); if (toTg) reloadThread(); return; }
    if (toTg) toast(ch === 'tg_oznam' ? Tx('📣 Oznam odoslal robot centrály') : Tx('📱 Odoslané do fronty — doručenie do Telegramu o pár sekúnd'), 4);
    ta.value = ''; S.pending = []; S.lockAsk = false; renderPending();
    if (toTg) { await reloadThread(); loadThreads(); } else await poll();
  }
  async function tgZrus(oid){
    const r = await post('/api/msg/tg_zrus', {thread_id: S.cur, outbox_id: Number(oid)});
    toast(r && r.ok ? Tx('🚫 Správa zrušená – už sa nebude doručovať') : '⚠️ '+((r&&r.error)||Tx('zrušenie zlyhalo')), 4); reloadThread();
  }
  function tgZnova(kind, mid){   // nedoručená správa: ten istý text inou cestou
    const m = S.msgs.find(x => x.id === Number(mid)); if (!m) return; const text = tgParts(m.body).body.trim();
    if (kind === 'mail') {
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(() => toast(Tx('✉️ Text správy je skopírovaný – vlož ho do odpovede'), 5), () => {});
      const id = lastMailRow(); if (id && typeof openMail === 'function') openMail(id); return;
    }
    S.send = 'tg_oznam'; S.lockAsk = false; renderThread();
    const ta = $('#msgBody'); if (ta) { ta.value = text; ta.focus(); } toast(Tx('📣 Text je pripravený ako oznam robota – skontroluj ho a klikni Odoslať'), 5);
  }
  function renderPending(){ const b = $('#msgPending'); if (b) b.innerHTML = S.pending.map(a => `📎 ${esc2(a.filename)} <span class="muted">(${kb(a.size_bytes)})</span>`).join(' · '); }
  async function upload(files){
    for (const f of files){
      if (f.size > 10*1048576) { toast('⚠️ '+f.name+Tx(': väčší ako 10 MB')); continue; }
      toast(Tx('⬆️ Nahrávam ')+f.name+'…', 2);
      const r = await fetch('/api/msg/upload?thread_id='+S.cur+'&filename='+encodeURIComponent(f.name), {method:'PUT', headers:{'Content-Type':'application/octet-stream'}, body: f}).then(x=>x.json()).catch(()=>null);
      if (!r || !r.ok) { toast('⚠️ '+f.name+': '+((r&&r.error)||Tx('upload zlyhal'))); continue; }
      S.pending.push(r); renderPending();
    }
  }
  async function createThread(){
    const ids = [...document.querySelectorAll('#msgUsers input:checked')].map(i => Number(i.dataset.uid));
    if (!ids.length) { toast(Tx('⚠️ Vyber príjemcu')); return; }
    const r = await post('/api/msg/thread', {members: ids, subject: $('#msgSubject').value});
    if (!r || !r.ok) { toast('⚠️ '+((r&&r.error)||Tx('vlákno sa nepodarilo vytvoriť'))); return; }
    const first = ($('#msgFirst').value||'').trim();
    if (first) { const s = await post('/api/msg/send', {thread_id: r.thread_id, body: first}); if (!s || !s.ok) toast('⚠️ '+((s&&s.error)||Tx('správa neodišla'))); }
    $('#msgNewBox').hidden = true; $('#msgSubject').value = ''; $('#msgFirst').value = '';
    await loadThreads(); openThread(r.thread_id);
  }

  // ── udalosti ──────────────────────────────────────────────────────────────────────────────────────
  function onClick(e){
    const oc = e.target.closest('[data-opencase]');   // názov/🗂️ prípadu → detail prípadu
    if (oc) { e.preventDefault(); e.stopPropagation(); if (typeof openCaseDetail === 'function') openCaseDetail(oc.dataset.opencase); return; }
    const tg = e.target.closest('[data-toggle]'); if (tg) { S.open[tg.dataset.toggle] = !S.open[tg.dataset.toggle]; renderLog(); return; }
    const t = e.target.closest('[data-thread]'); if (t) { openThread(Number(t.dataset.thread)); return; }
    const om = e.target.closest('[data-openmail],[data-replymail]'); if (om) { e.stopPropagation(); const id = om.dataset.openmail || om.dataset.replymail; if (typeof openMail === 'function') openMail(id); else toast(Tx('⚠️ Mail sa otvára v pohľade Triage')); return; }
    const sd = e.target.closest('[data-send]'); if (sd) { S.send = sd.dataset.send; S.lockAsk = false; renderThread(); return; }
    const tz = e.target.closest('[data-tgzrus]'); if (tz) { e.stopPropagation(); tgZrus(tz.dataset.tgzrus); return; }
    const tn = e.target.closest('[data-tgznova]'); if (tn) { e.stopPropagation(); tgZnova(tn.dataset.tgznova, tn.dataset.mid); return; }
    const cf = e.target.closest('[data-chanf]'); if (cf) { S.chan = cf.dataset.chanf; cf.parentNode.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === cf)); renderList(); return; }
    const ca = e.target.closest('[data-cact]'); if (ca) { e.stopPropagation(); actStatus(ca.dataset.aid, ca.dataset.cact); return; }
    const cp = e.target.closest('[data-cop]'); if (cp) { e.stopPropagation(); copAction(cp.dataset.cop); return; }
    const id = e.target.id;
    if (id === 'msgNew') { const b = $('#msgNewBox'); b.hidden = !b.hidden; renderUsers(); return; }
    if (id === 'msgCancel') { $('#msgNewBox').hidden = true; return; }
    if (id === 'msgCreate') { createThread(); return; }
    if (id === 'msgSend') { send(); return; }
    if (id === 'msgTgForce') { send(true); return; }
    if (id === 'msgBack') { S.mobileList = true; const w = $('#msg2'); if (w) w.classList.remove('thread'); return; }
    if (id === 'msgCaseTgl') { S.showCase = !S.showCase; renderThread(); return; }
    if (id === 'msgClose') { post('/api/msg/close', {thread_id: S.cur, status: 'closed'}).then(r => { if (!r || !r.ok) toast('⚠️ '+((r&&r.error)||Tx('uzavretie zlyhalo'))); openThread(S.cur); loadThreads(); }); return; }
    if (id === 'msgReopen') { post('/api/msg/close', {thread_id: S.cur, status: 'open'}).then(r => { if (!r || !r.ok) toast('⚠️ '+((r&&r.error)||Tx('otvorenie zlyhalo'))); openThread(S.cur); loadThreads(); }); return; }
    if (id === 'msgPreskumat') { copAction('preskumat'); return; }   // F11: 🔎 Preskúmať z vlákna → signál centrále (rovnaké ako tlačidlo 🔎 v Telegrame)
  }
  function onChange(e){
    if (e.target.id === 'msgFile' && e.target.files.length) { upload([...e.target.files]); e.target.value = ''; }
    if (e.target.id === 'msgOnlyOpen') { S.onlyOpen = e.target.checked; renderList(); }
    if (e.target.id === 'msgSort') { S.sort = e.target.value; renderList(); }
  }
  let qT; function onInput(e){ if (e.target.id === 'msgQ') { S.q = e.target.value; clearTimeout(qT); qT = setTimeout(renderList, 120); } }
  function onToggle(e){ const d = e.target; if (d && d.matches && d.matches('details[data-ctx]') && d.open && !S.ctx[d.dataset.ctx]) loadCtx(d.dataset.ctx); }
  async function pollBadge(){ if (state.view === 'messages') return; const r = await get('/api/msg/unread'); if (r && r.ok) { S.unread = r.unread||0; badge(); } }
  setInterval(pollBadge, 30000);

  // Detail prípadu (plán v1, 12. 10. 2026): hlavné vlákno prípadu (kind 'case') vykreslené do #caseMsg — rovnaký renderThread + composer (📱 Telegram)
  async function mountThread(caseId){
    const host = $('#caseMsg'); if (!host) return;
    const cid = String(caseId||'').trim().toLowerCase();
    S.caseMode = true; S.caseThreadId = null; S.cur = null; S.thread = null; S.msgs = []; S.lastId = 0; S.pending = []; S.send = 'chat';
    host.innerHTML = `<div id="msgThread" class="msg2-thread inline"><div class="muted" style="padding:6px 0">${Tx('Načítavam vlákno…')}</div></div>`;
    if (!host.dataset.msgBound) { host.addEventListener('click', onClick); host.addEventListener('change', onChange); host.dataset.msgBound = '1'; }
    if (S.me == null) await loadUsers();
    const r = await get('/api/msg/threads');
    if (state.view !== 'case' || $('#caseMsg') !== host) return;   // user medzitým odišiel
    if (!r || !r.ok) { host.innerHTML = `<div class="muted">${Tx('Správy nie sú dostupné (modul Správy nie je povolený).')}</div>`; return; }
    S.threads = r.items || []; S.unread = r.unread || 0; badge();
    const t = S.threads.find(x => x.kind === 'case' && String(x.case_id||'').toLowerCase() === cid);
    if (!t) { host.innerHTML = `<div class="muted">${Tx('Hlavné vlákno prípadu zatiaľ nevzniklo — vznikne pri prvom e-maile, správe alebo Telegrame prípadu.')}</div>`; return; }
    S.caseThreadId = t.id;
    if (S.timer) clearInterval(S.timer); S.timer = setInterval(poll, 10000);
    await openThread(t.id);
  }
  window.Messages = { mount, unread: () => S.unread, refresh: loadThreads, mountThread, openThread, caseThread: () => S.caseThreadId, renderCase };
})();
