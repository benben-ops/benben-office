/* ui/groups.js — F3 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §5 + §6 F3):
   🧩 Skupiny — automatické skupiny mailov (pohľad = uložený filter; nikdy nemení stav mailu, nič nevykonáva automaticky).
   - položka menu „🧩 Skupiny" medzi Triage a Treba odpovedať (počet skupín s neprečítanými; hook renderRail)
   - stránka: zoznam skupín (názov, auto/upravená, celkom / nepreč. / otvorené, posledný mail) → klik = zoznam mailov skupiny
     (existujúce karty mailCard + lišta hromadných akcií Bulk.bar vrátane „vybrať všetko (N)" podľa id) + predvolená akcia
   - editor skupiny (vzor policy.js: tabuľka + formulár): názov, ikona, adresy, domény, prefixy, regex, účty, AI druh, príloha,
     prípad, odporúčanie pre triage, predvolená akcia, zlúčiť s…, skryť; náhľad „zhoda: N mailov" cez POST /api/groups/preview
   - chip skupiny na karte mailu (ako chip prípadu), zoskupenie Triage „podľa skupiny" (state.group='smart' → keyOf)
   - „🗂️ Sledovať odosielateľov" (watch_mail vzor) a „✉️ verdikt odosielateľov skupiny" (policy/set vzor) — vždy s potvrdením v stránke
   - Nastavenia: prepínač „Automaticky navrhovať skupiny" (groups.auto, predvolene 1; ukladá existujúce ✓ Uložiť cez data-set)
   Server: GET /api/groups, GET /api/groups/<id>/mails, POST /api/groups (op), /api/groups/preview, /api/groups/detect.
   Globály z app.js: $, esc, toast, MAILS, CASES, ACCOUNTS, state, renderRail, renderCenter, mailCard, emptyState. Z bulk.js: Bulk. */
(function(){
  const G = { items: [], auto: true, limits: {}, loaded: false, loading: false, cur: null, ids: null, mstate: 'all', edit: null, pending: null, preview: null, detecting: false };
  const INP = 'box-sizing:border-box;padding:8px 10px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;width:100%';
  const KINDS = { do:Tx('treba odpovedať'), wait:Tx('čaká sa'), info:'info', noise:Tx('šum'), spam:'spam', case:Tx('prípad') };
  const ACTS = { '':Tx('— žiadna —'), mark_read:Tx('✓ Prečítané'), archive:Tx('⌫ Archív'), done:Tx('✔ Hotovo') };
  const VERDICTS = { watch:Tx('Sledovať'), normal:Tx('Normál'), noise:Tx('Šum'), block:Tx('Blok'), case:Tx('Prípad') };
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body||{})})
    .then(async r => { const j = await r.json().catch(()=>({})); j._status = r.status; return j; }).catch(()=>null);
  const getJ = path => fetch(path).then(r=>r.json()).catch(()=>null);
  const mails = () => (typeof MAILS !== 'undefined' ? MAILS : []);
  const byId = id => G.items.find(g => g.id === id);
  const visible = () => G.items.filter(g => !g.hidden);
  const fmt = ts => { if (!ts) return '—'; try { return new Date(ts*1000).toLocaleDateString(I18N.loc); } catch(e){ return ''; } };
  const uvodz = s => (I18N.lang === 'sk' ? '„' + s + '“' : '“' + s + '”');   // hodnota v úvodzovkách jazyka obrazovky (krok 2c, 22. 11. 2026) – v slovenčine presne ako doteraz
  const nUnreadLocal = g => mails().filter(m => m.unread && (m.groups||[]).includes(g.id)).length;

  /* ---------- menu + chip + zoskupenie ---------- */
  function navItem(){
    const n = G.loaded ? visible().filter(g => (g.unread || nUnreadLocal(g)) > 0).length
                       : new Set(mails().filter(m => m.unread).flatMap(m => m.groups||[])).size;
    return { id:'groups', ic:'🧩', label:Tx('Skupiny'), count: n || '', title: Tx('Automatické skupiny mailov (pohľad, nič nevykonávajú) · ${1} · číslo = skupiny s neprečítanými', {1: G.loaded ? visible().length + Tx(' skupín') : '…'}) };
  }
  function chip(m){
    const ids = (m.groups||[]).filter(id => { const g = byId(id); return !g || !g.hidden; });
    if (!ids.length) return '';
    const g = byId(ids[0]);
    const name = g ? g.name : Tx('skupina');
    return `<span class="vchip grp" data-group-open="${esc(ids[0])}" title="${Tx('Skupina „${esc(name)}“${1} — klik otvorí skupinu', {'esc(name)': esc(name), 1: ids.length>1?' (+'+(ids.length-1)+')':''})}">${g&&g.icon?esc(g.icon):'🧩'} ${esc(name)}</span>`;
  }
  function keyOf(m){
    const ids = (m.groups||[]).filter(id => { const g = byId(id); return !g || !g.hidden; });
    if (!ids.length) return Tx('Bez skupiny');
    const g = byId(ids[0]); return (g ? (g.icon||'🧩') + ' ' + g.name : Tx('🧩 skupina'));
  }

  /* ---------- načítanie ---------- */
  async function load(force){
    if (G.loading) return;
    G.loading = true;
    const r = await getJ('/api/groups');
    G.loading = false;
    if (!r || !r.ok) { if (force) toast(Tx('⚠️ Skupiny sa nepodarilo načítať')); return; }
    G.items = r.items || []; G.auto = !!r.auto; G.limits = r.limits || {}; G.loaded = true;
    if (typeof renderRail === 'function') renderRail();
    if (typeof renderCenter === 'function' && (state.view === 'groups' || state.view === 'triage')) renderCenter();
    const sb = document.getElementById('groupsBox'); if (sb) renderSettings();
  }
  function mount(){ if (!G.loaded) load(true); }

  /* ---------- stránka ---------- */
  function view(){
    if (!G.loaded) return `<div class="view-head"><div><h1>${Tx('🧩 Skupiny')}</h1><div class="sub">${Tx('Načítavam…')}</div></div></div>`;
    if (G.cur) return viewGroup();
    return viewIndex();
  }
  function viewIndex(){
    const L = G.limits;
    const rows = G.items.map(g => `
      <tr class="${g.hidden?'grp-hidden':''}">
        <td><button class="btn btn-ghost btn-sm" data-group-open="${esc(g.id)}" title="${Tx('Otvoriť zoznam mailov skupiny')}" ${g.hidden?'disabled':''}>${esc(g.icon||'🧩')} ${esc(g.name)}</button></td>
        <td><span class="vchip ${g.source==='auto'?'ai':'conf'}" title="${g.source==='auto'?Tx('Vytvoril detektor'):Tx('Vytvoril používateľ')}${g.edited?Tx(' · upravená'):''}">${g.source==='auto'?'auto':Tx('moja')}${g.edited?' ✎':''}</span>${g.triage_hint?` <span class="vchip wait" title="${Tx('Odporúčanie pre triage: informačné, nie Treba odpovedať (AI stále rozhoduje)')}">ℹ️ triage</span>`:''}${g.hidden?` <span class="vchip conf">${Tx('skrytá')}</span>`:''}</td>
        <td style="white-space:nowrap">${g.total} / <b>${g.unread}</b> / ${g.open}</td>
        <td style="color:var(--ink-3);white-space:nowrap">${fmt(g.last_ts)}</td>
        <td style="white-space:nowrap"><button class="btn btn-ghost btn-sm" data-group-edit="${esc(g.id)}" title="${Tx('Upraviť')}">✎</button>
          <button class="btn btn-ghost btn-sm" data-group-hide="${esc(g.id)}" data-hidden="${g.hidden?1:0}" title="${g.hidden?Tx('Zobraziť skupinu'):Tx('Skryť skupinu (detekcia ju nevytvorí znova)')}">${g.hidden?Tx('👁 zobraziť'):Tx('🙈 skryť')}</button></td></tr>`).join('')
      || `<tr><td colspan="5" style="color:var(--ink-3)">${Tx('Zatiaľ žiadne skupiny — klikni „🔄 Detekovať teraz" alebo vytvor vlastnú.')}</td></tr>`;
    return `
    <div class="view-head"><div><h1>${Tx('🧩 Skupiny')}</h1>
      <div class="sub">${Tx('Skupina = uložený filter (odosielateľ / doména / prefix predmetu / regex / účet / AI druh / príloha / prípad). Je to <b>pohľad</b> — nemení stav mailu a nič nevykonáva. Automatické skupiny: ≥ ${L.min_mails||20} mailov z ≥ ${L.min_days||3} dní za ${L.window_days||180} dní, max ${L.max_auto||25}; dajú sa upraviť, zlúčiť alebo skryť. Čísla: celkom / <b>neprečítané</b> / otvorené (Treba odpovedať + Čaká na mňa).', {'L.min_mails||20': L.min_mails||20, 'L.min_days||3': L.min_days||3, 'L.window_days||180': L.window_days||180, 'L.max_auto||25': L.max_auto||25})}</div></div>
      <div class="right"><button class="btn btn-ghost btn-sm" data-group-new>${Tx('＋ Nová skupina')}</button>
        <button class="btn btn-ghost btn-sm" data-group-detect ${G.detecting?'disabled':''} title="${Tx('Spustí detekciu kandidátov nad poslednými ${L.window_days||180} dňami; vytvorí len to, čo ešte žiadna skupina nepokrýva', {'L.window_days||180': L.window_days||180})}">${G.detecting?Tx('⏳ detekujem…'):Tx('🔄 Detekovať teraz')}</button></div></div>
    ${G.auto ? '' : `<div class="c-sub" style="margin-bottom:10px">${Tx('⏸ Automatická detekcia po stiahnutí pošty je vypnutá (Nastavenia › Skupiny).')}</div>`}
    <div class="case-card" style="margin-bottom:16px"><div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Skupina')}</th><th>${Tx('Zdroj')}</th><th>${Tx('celkom / nepreč. / otvorené')}</th><th>${Tx('Posledný mail')}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div></div>
    <div id="grpEditor">${G.edit ? editor(G.edit) : ''}</div>`;
  }
  function listOf(g){
    const ids = G.ids && G.ids.gid === g.id ? G.ids.set : null;
    const acc = m => !state.account || m.acct === state.account;
    return mails().filter(m => (ids ? ids.has(String(m.id)) : (m.groups||[]).includes(g.id)) && acc(m)
      && (G.mstate==='all' || (G.mstate==='unread' ? m.unread : G.mstate==='read' ? !m.unread : isOpen(m))));
  }
  const isOpen = m => (m.ai_kind==='do' && m.priority!=='info' && m.priority!=='noise' && !m.handled && !m.replied) || (m.ai_kind==='wait' && !m.handled);
  function viewGroup(){
    const g = byId(G.cur); if (!g) { G.cur = null; return viewIndex(); }
    const list = listOf(g);
    const r = g.rules || {};
    const def = [r.senders&&r.senders.length ? Tx('adresy: ')+r.senders.join(', ') : '', r.domains&&r.domains.length ? Tx('domény: ')+r.domains.join(', ') : '',
      r.subject_prefixes&&r.subject_prefixes.length ? Tx('predmet začína: ${zoznam}', {zoznam: r.subject_prefixes.slice(0,4).map(uvodz).join(', ')})+(r.subject_prefixes.length>4?' …':'') : '',
      r.subject_regex ? 'regex /'+r.subject_regex+'/' : '', r.accounts&&r.accounts.length ? Tx('účty: ')+r.accounts.join(', ') : '',
      r.ai_kind&&r.ai_kind.length ? Tx('AI druh: ')+r.ai_kind.join(', ') : '', r.has_attachment!=null ? (r.has_attachment?Tx('s prílohou'):Tx('bez prílohy')) : '', r.case_id ? Tx('prípad ')+r.case_id : ''].filter(Boolean).join(' · ');
    const seg = (cur, items) => `<span class="msg2-seg" title="${Tx('Stav správ')}">${items.map(([k,t])=>`<button data-group-mstate="${k}" class="${cur===k?'on':''}">${t}</button>`).join('')}</span>`;
    const senders = sendersOf(g);
    const pend = G.pending ? `<div class="bulk-confirm" style="margin:0 0 10px"><span>${esc(G.pending.text)}</span><button class="btn btn-approve btn-sm" data-group-yes>${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-group-no>${Tx('Nie')}</button></div>` : '';
    return `
    <div class="view-head"><div><button class="btn btn-ghost btn-sm" data-group-back>${Tx('← Skupiny')}</button>
      <h1 style="display:inline-block;margin-left:8px">${esc(g.icon||'🧩')} ${esc(g.name)}</h1>
      <div class="sub">${esc(def)||Tx('bez pravidiel')} · ${g.source==='auto'?Tx('automatická skupina'):Tx('moja skupina')}${g.edited?Tx(' (upravená)'):''}${g.triage_hint?Tx(' · ℹ️ odporúčanie pre triage: informačné (AI rozhoduje)'):''}
        · ${Tx('<b>${list.length}</b> ${1} (celkom ${g.total} / nepreč. ${g.unread} / otvorené ${g.open})', {'list.length': list.length, 1: G.mstate==='all'?Tx('mailov v Doručených'):Tx('zobrazených'), 'g.total': g.total, 'g.unread': g.unread, 'g.open': g.open})}</div></div>
      <div class="right"><button class="btn btn-ghost btn-sm" data-group-edit="${esc(g.id)}" title="${Tx('Upraviť skupinu')}">${Tx('✎ Upraviť')}</button>
        ${g.default_action ? `<button class="btn btn-approve btn-sm" data-group-default="${esc(g.default_action)}" title="${Tx('Predvolená hromadná akcia skupiny — vyberie všetky zobrazené maily a spustí ju (s potvrdením)')}">⚡ ${ACTS[g.default_action]||esc(g.default_action)} (${list.length})</button>` : ''}
        <button class="btn btn-ghost btn-sm" data-group-watch title="${Tx('Pridať odosielateľov skupiny (${senders.length}) medzi sledované prípady — nič sa nerobí automaticky', {'senders.length': senders.length})}" ${senders.length?'':'disabled'}>${Tx('🗂️ Sledovať odosielateľov')}</button>
        <select class="tri-sel" data-group-policy title="${Tx('Nastaviť verdikt (policy) odosielateľov skupiny — s potvrdením')}" ${senders.length?'':'disabled'}><option value="">${Tx('✉️ Verdikt odosielateľov…')}</option>${Object.entries(VERDICTS).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select>
        <button class="btn btn-ghost btn-sm" data-group-hide="${esc(g.id)}" data-hidden="0" title="${Tx('Skryť skupinu')}">${Tx('🙈 Skryť')}</button></div></div>
    ${pend}
    ${window.GroupsAuto ? GroupsAuto.row(g, list) : ''}${window.GroupsSuggest ? GroupsSuggest.card(g) : ''}${window.GroupsAuto ? GroupsAuto.card(g) : ''}
    <div class="tri-filters">${seg(G.mstate, [['all',Tx('Všetko')],['unread',Tx('Neprečítané')],['read',Tx('Prečítané')],['open',Tx('Otvorené')]])}</div>
    ${window.Bulk ? Bulk.bar(list) : ''}
    <div id="grpEditor">${G.edit && G.edit.id === g.id ? editor(G.edit) : ''}</div>
    ${list.length ? list.map(mailCard).join('') : emptyState(Tx('Žiadne maily'), Tx('v tomto filtri skupiny'))}`;
  }
  function sendersOf(g){
    const r = g.rules || {}; const seen = new Set(), out = [];
    (r.senders||[]).forEach(a => { if (!seen.has(a)) { seen.add(a); out.push({from_addr:a, domain:a.split('@')[1]||''}); } });
    if (!out.length) listOf(g).forEach(m => { const k = (m.from_addr||'').toLowerCase(); if (k && !seen.has(k)) { seen.add(k); out.push({from_addr:k, domain:m.domain||''}); } });
    return out;
  }
  async function openGroup(id){
    G.cur = id; G.edit = null; G.pending = null; G.ids = null; state.view = 'groups';
    try { localStorage.setItem('v6.view', 'groups'); } catch(e){}
    renderRail(); renderCenter();
    const r = await getJ('/api/groups/' + encodeURIComponent(id) + '/mails?state=all&limit=5000');
    if (r && r.ok && G.cur === id) { G.ids = { gid: id, set: new Set((r.ids||[]).map(String)) }; renderCenter(); }
  }

  /* ---------- editor (vzor policy.js) ---------- */
  function blank(){ return { id:null, name:'', icon:'🧩', source:'user', rules:{senders:[],domains:[],subject_prefixes:[],subject_regex:'',accounts:[],ai_kind:[],has_attachment:null,case_id:''}, triage_hint:'', default_action:'', hidden:0 }; }
  function editor(g){
    const r = g.rules || {};
    const accs = (typeof ACCOUNTS!=='undefined'?ACCOUNTS:[]);
    const cases = (typeof CASES!=='undefined'?CASES:[]);
    const others = G.items.filter(x => x.id !== g.id && !x.hidden);
    const chk = (name, val, on, label) => `<label style="display:inline-flex;align-items:center;gap:4px;margin-right:10px;font-size:12px"><input type="checkbox" data-grp-f="${name}" value="${esc(val)}" ${on?'checked':''}> ${label}</label>`;
    const pv = G.preview && G.preview.for === (g.id||'new') ? G.preview : null;
    return `
    <div class="case-card" style="max-width:760px;margin-bottom:16px" id="grpForm" data-grp-id="${esc(g.id||'')}">
      <div class="c-title" style="margin-bottom:4px">${g.id ? Tx('✎ Upraviť skupinu') : Tx('＋ Nová skupina')}${g.source==='auto'?` <small style="color:var(--ink-3)">${Tx('(automatická — po úprave označená ako upravená)')}</small>`:''}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Mail patrí do skupiny, ak spĺňa <b>všetky</b> vyplnené časti; vnútri časti stačí jedna zhoda (adresa <i>alebo</i> doména; prefix <i>alebo</i> regex). Prázdne = bez obmedzenia.')}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <label style="flex:3;min-width:220px;font-size:12px;color:var(--ink-3)">${Tx('Názov', null, 'ui_skupiny_mailov')}<input data-grp-f="name" value="${esc(g.name||'')}" style="${INP};margin-top:4px"></label>
        <label style="flex:0 0 70px;font-size:12px;color:var(--ink-3)">${Tx('Ikona')}<input data-grp-f="icon" value="${esc(g.icon||'🧩')}" maxlength="4" style="${INP};margin-top:4px"></label></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
        <label style="flex:1;min-width:220px;font-size:12px;color:var(--ink-3)">${Tx('Adresy odosielateľov (čiarka / riadok)')}<textarea data-grp-f="senders" rows="3" style="${INP};margin-top:4px">${esc((r.senders||[]).join('\n'))}</textarea></label>
        <label style="flex:1;min-width:220px;font-size:12px;color:var(--ink-3)">${Tx('Domény (čiarka / riadok)')}<textarea data-grp-f="domains" rows="3" style="${INP};margin-top:4px">${esc((r.domains||[]).join('\n'))}</textarea></label></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
        <label style="flex:1;min-width:220px;font-size:12px;color:var(--ink-3)">${Tx('Prefixy predmetu (riadok = prefix; čísla, dátumy a Re:/Fwd: sa ignorujú)')}<textarea data-grp-f="subject_prefixes" rows="3" style="${INP};margin-top:4px">${esc((r.subject_prefixes||[]).join('\n'))}</textarea></label>
        <label style="flex:1;min-width:220px;font-size:12px;color:var(--ink-3)">${Tx('Regex predmetu (nerozlišuje veľkosť)')}<input data-grp-f="subject_regex" value="${esc(r.subject_regex||'')}" placeholder="${Tx('napr. objednávk|faktúr')}" style="${INP};margin-top:4px"></label></div>
      <div style="margin-top:8px;font-size:12px;color:var(--ink-3)">${Tx('Účty: ${1}', {1: accs.map(a=>chk('accounts', a.id, (r.accounts||[]).includes(a.id), esc(a.email))).join('')||'—'})}</div>
      <div style="margin-top:6px;font-size:12px;color:var(--ink-3)">${Tx('AI druh: ${1}', {1: Object.entries(KINDS).map(([k,v])=>chk('ai_kind', k, (r.ai_kind||[]).includes(k), v)).join('')})}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)">${Tx('Príloha')}<select data-grp-f="has_attachment" style="${INP};margin-top:4px"><option value="" ${r.has_attachment==null?'selected':''}>${Tx('— ľubovoľne —')}</option><option value="1" ${r.has_attachment===true?'selected':''}>${Tx('s prílohou')}</option><option value="0" ${r.has_attachment===false?'selected':''}>${Tx('bez prílohy')}</option></select></label>
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)">${Tx('Prípad')}<select data-grp-f="case_id" style="${INP};margin-top:4px"><option value="">${Tx('— žiadny —')}</option>${cases.map(c=>`<option value="${esc(c.id)}" ${r.case_id===c.id?'selected':''}>${esc(c.title)}</option>`).join('')}</select></label>
        <label style="flex:1;min-width:170px;font-size:12px;color:var(--ink-3)" title="${Tx('Veta v prompte triage: maily skupiny sú spravidla informačné, nie „treba odpovedať“ — AI stále rozhoduje')}">${Tx('Odporúčanie pre triage')}<select data-grp-f="triage_hint" style="${INP};margin-top:4px"><option value="" ${!g.triage_hint?'selected':''}>${Tx('— žiadne —')}</option><option value="info" ${g.triage_hint==='info'?'selected':''}>${Tx('ℹ️ informačné, nie Treba odpovedať')}</option></select></label>
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)" title="${Tx('Len predvolená voľba hromadnej akcie na stránke skupiny — nikdy sa nevykoná sama')}">${Tx('Predvolená akcia')}<select data-grp-f="default_action" style="${INP};margin-top:4px">${Object.entries(ACTS).map(([k,v])=>`<option value="${k}" ${(g.default_action||'')===k?'selected':''}>${v}</option>`).join('')}</select></label></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px">
        <button class="btn btn-ghost btn-sm" data-grp-preview title="${Tx('Spočíta zhody v Doručených — nič sa nezapíše')}">${Tx('🧪 Náhľad zhody')}</button>
        <span style="font-size:12px;color:var(--ink-3)">${pv ? (pv.error ? '⚠️ '+esc(pv.error) : Tx('zhoda: <b>${pv.count}</b> mailov (nepreč. ${pv.unread})', {'pv.count': pv.count, 'pv.unread': pv.unread})) : ''}</span>
        <span style="flex:1"></span>
        ${g.id ? `<select class="tri-sel" data-grp-merge title="${Tx('Zlúčiť túto skupinu do inej (pravidlá sa spoja, táto sa skryje)')}"><option value="">${Tx('⤵ Zlúčiť s…')}</option>${others.map(o=>`<option value="${esc(o.id)}">${esc(o.icon||'🧩')} ${esc(o.name)}</option>`).join('')}</select>` : ''}
        ${g.id && g.source!=='auto' ? `<button class="btn btn-ghost btn-sm" data-grp-delete title="${Tx('Zmazať moju skupinu')}">${Tx('✕ Zmazať')}</button>` : ''}
        <button class="btn btn-ghost btn-sm" data-grp-cancel>${Tx('Zrušiť')}</button>
        <button class="btn btn-primary btn-sm" data-grp-save>${Tx('✓ Uložiť')}</button></div>
      ${pv && pv.samples && pv.samples.length ? `<div style="margin-top:8px;overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Od')}</th><th>${Tx('Predmet')}</th><th></th></tr></thead><tbody>${pv.samples.map(s=>`<tr><td>${esc(s.from)}</td><td>${esc(s.subject)}</td><td style="color:var(--ink-3)">${s.unread?Tx('nepreč.'):''}</td></tr>`).join('')}</tbody></table></div>` : ''}
    </div>`;
  }
  function readForm(){
    const f = document.getElementById('grpForm'); if (!f) return null;
    const v = n => { const el = f.querySelector(`[data-grp-f="${n}"]`); return el ? el.value : ''; };
    const multi = n => Array.from(f.querySelectorAll(`[data-grp-f="${n}"]:checked`)).map(el => el.value);
    const ha = v('has_attachment');
    return { name: v('name'), icon: v('icon'), triage_hint: v('triage_hint'), default_action: v('default_action'),
      rules: { senders: v('senders'), domains: v('domains'), subject_prefixes: v('subject_prefixes').split('\n').map(s=>s.trim()).filter(Boolean), subject_regex: v('subject_regex'),
               accounts: multi('accounts'), ai_kind: multi('ai_kind'), has_attachment: ha==='' ? null : ha==='1', case_id: v('case_id') } };
  }
  async function previewForm(){
    const d = readForm(); if (!d) return;
    const r = await post('/api/groups/preview', { rules: d.rules });
    G.preview = { for: (G.edit && G.edit.id) || 'new', count: r && r.ok ? r.count : 0, unread: r && r.ok ? r.unread : 0, samples: r && r.ok ? r.samples : [], error: r && !r.ok ? (r.error||Tx('zlyhalo')) : (r ? '' : Tx('sieťová chyba')) };
    if (G.edit) { G.edit = Object.assign(G.edit, { name:d.name, icon:d.icon, triage_hint:d.triage_hint, default_action:d.default_action, rules:d.rules }); }
    renderCenter();
  }
  async function saveForm(){
    const d = readForm(); if (!d) return;
    if (!d.name.trim()) { toast(Tx('⚠️ Zadaj názov skupiny')); return; }
    const body = G.edit && G.edit.id ? { op:'update', group_id: G.edit.id, ...d } : { op:'create', ...d };
    const r = await post('/api/groups', body);
    if (r && r.ok) { toast(Tx('✓ Skupina uložená — obnovujem (chipy a počty)')); G.edit = null; G.preview = null; setTimeout(() => location.reload(), 700); }
    else toast('⚠️ ' + ((r && r.error) || Tx('uloženie zlyhalo')), 5);
  }
  async function opGroup(body, okText){
    const r = await post('/api/groups', body);
    if (r && r.ok) { toast(okText + Tx(' — obnovujem')); setTimeout(() => location.reload(), 700); }
    else toast('⚠️ ' + ((r && r.error) || Tx('zlyhalo')), 5);
  }
  async function detect(){
    G.detecting = true; renderCenter();
    const r = await post('/api/groups/detect', {});
    G.detecting = false;
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('detekcia zlyhala')), 5); renderCenter(); return; }
    const n = (r.created||[]).length;
    toast(n ? Tx('🧩 Vytvorených skupín: ${n} (${1}${2}) — obnovujem', {n: n, 1: r.created.map(c=>c.name).slice(0,3).join(', '), 2: n>3?'…':''}) : Tx('Žiadna nová skupina (kandidátov ${(r.candidates||[]).length}, všetko už pokryté${1})', {'(r.candidates||[]).length': (r.candidates||[]).length, 1: r.skipped_limit?Tx(', mimo limit ')+r.skipped_limit:''}), 6);
    if (n) setTimeout(() => location.reload(), 900); else renderCenter();
  }

  /* ---------- vzťahy: prípady / policy (nič automaticky, potvrdenie v stránke) ---------- */
  async function watchSenders(g){
    const s = sendersOf(g); let ok = 0;
    for (const k of s) { const r = await post('/api/case_action', { type:'watch_mail', from_addr:k.from_addr, domain:k.domain }); if (r && r.ok) ok++; }
    toast(Tx('🗂️ Sledované prípady: ${ok} z ${s.length} odosielateľov — obnovujem', {ok: ok, 's.length': s.length}), 4); setTimeout(() => location.reload(), 900);
  }
  async function setPolicy(g, verdict){
    const s = sendersOf(g); let ok = 0;
    for (const k of s) { const r = await post('/api/policy/set', { key:'email:'+k.from_addr, verdict, reason_kod:'group', reason_nazov:g.name }); if (r && r.ok) ok++; }
    toast(Tx('✉️ Policy „${VERDICTS[verdict]||verdict}" nastavená pre ${ok} z ${s.length} odosielateľov skupiny (platí od ďalšieho spracovania)', {'VERDICTS[verdict]||verdict': VERDICTS[verdict]||verdict, ok: ok, 's.length': s.length}), 5);
    G.pending = null; renderCenter();
  }
  function runDefault(action){
    const g = byId(G.cur); if (!g || !window.Bulk) return;
    const list = listOf(g); if (!list.length) { toast(Tx('Žiadne maily')); return; }
    Bulk.clear(); Bulk.selectAll(list); Bulk.refresh();
    const b = document.querySelector(`[data-bulk-act="${action}"]`);
    if (b) b.click(); else toast(Tx('⚠️ akcia nie je v lište'));
  }

  /* ---------- Nastavenia ---------- */
  function renderSettings(){
    const box = document.getElementById('groupsBox'); if (!box) return;
    box.innerHTML = `
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🧩 Skupiny')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Automatické skupiny mailov (Objednávky z webshopov, platby, dopyty, banka, servery…). Skupina je pohľad — nemení stav mailu a nič nevykonáva sama.')}</div>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0"><input type="checkbox" data-set="groups.auto" ${G.auto?'checked':''}>
        <span>${Tx('Automaticky navrhovať skupiny po stiahnutí pošty <small style="color:var(--ink-3)">(≥ ${G.limits.min_mails||20} mailov z ≥ ${G.limits.min_days||3} dní, max ${G.limits.max_auto||25} auto skupín; existujúce / skryté sa nevytvárajú znova)</small>', {'G.limits.min_mails||20': G.limits.min_mails||20, 'G.limits.min_days||3': G.limits.min_days||3, 'G.limits.max_auto||25': G.limits.max_auto||25})}</span></label>
      <div style="font-size:12px;color:var(--ink-3)">${Tx('Skupín: ${G.items.length} (skrytých ${G.items.filter(g=>g.hidden).length}) ·', {'G.items.length': G.items.length, 'G.items.filter(g=>g.hidden).length': G.items.filter(g=>g.hidden).length})} <button class="btn btn-ghost btn-sm" data-view="groups">${Tx('Otvoriť 🧩 Skupiny')}</button></div>
    </div>`;
  }
  function mountSettings(){ if (G.loaded) renderSettings(); else { const b = document.getElementById('groupsBox'); if (b) b.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--ink-3);font-size:13px">${Tx('🧩 Skupiny — načítavam…')}</div>`; load(); } }

  /* ---------- udalosti (capture — pred app.js handlerom karty) ---------- */
  document.addEventListener('click', e => {
    const o = e.target.closest('[data-group-open]'); if (o) { e.stopPropagation(); e.preventDefault(); openGroup(o.dataset.groupOpen); return; }
    if (e.target.closest('[data-group-back]')) { e.stopPropagation(); G.cur = null; G.edit = null; G.pending = null; renderCenter(); return; }
    const ed = e.target.closest('[data-group-edit]'); if (ed) { e.stopPropagation(); const g = byId(ed.dataset.groupEdit); G.edit = g ? JSON.parse(JSON.stringify(g)) : blank(); G.preview = null; renderCenter(); const f = document.getElementById('grpForm'); if (f) f.scrollIntoView({block:'nearest'}); return; }
    if (e.target.closest('[data-group-new]')) { e.stopPropagation(); G.edit = blank(); G.preview = null; renderCenter(); return; }
    if (e.target.closest('[data-group-detect]')) { e.stopPropagation(); detect(); return; }
    const h = e.target.closest('[data-group-hide]'); if (h) { e.stopPropagation(); opGroup({ op: h.dataset.hidden==='1' ? 'unhide' : 'hide', group_id: h.dataset.groupHide }, h.dataset.hidden==='1' ? Tx('👁 Skupina zobrazená') : Tx('🙈 Skupina skrytá')); return; }
    const ms = e.target.closest('[data-group-mstate]'); if (ms) { e.stopPropagation(); G.mstate = ms.dataset.groupMstate; renderCenter(); return; }
    const dfl = e.target.closest('[data-group-default]'); if (dfl) { e.stopPropagation(); runDefault(dfl.dataset.groupDefault); return; }
    if (e.target.closest('[data-group-watch]')) { e.stopPropagation(); const g = byId(G.cur); if (g) { G.pending = { text:Tx('Pridať ${sendersOf(g).length} odosielateľov skupiny „${g.name}" medzi sledované prípady?', {'sendersOf(g).length': sendersOf(g).length, 'g.name': g.name}), run: () => watchSenders(g) }; renderCenter(); } return; }
    if (e.target.closest('[data-group-yes]')) { e.stopPropagation(); const p = G.pending; G.pending = null; if (p) p.run(); return; }
    if (e.target.closest('[data-group-no]')) { e.stopPropagation(); G.pending = null; renderCenter(); return; }
    if (e.target.closest('[data-grp-preview]')) { e.stopPropagation(); previewForm(); return; }
    if (e.target.closest('[data-grp-save]')) { e.stopPropagation(); saveForm(); return; }
    if (e.target.closest('[data-grp-cancel]')) { e.stopPropagation(); G.edit = null; G.preview = null; renderCenter(); return; }
    if (e.target.closest('[data-grp-delete]')) { e.stopPropagation(); if (G.edit && G.edit.id) { G.pending = { text:Tx('Zmazať skupinu „${G.edit.name}"?', {'G.edit.name': G.edit.name}), run: () => opGroup({ op:'delete', group_id: G.edit.id }, Tx('✕ Skupina zmazaná')) }; G.cur = G.cur || null; renderCenter(); if (!G.cur) { const p = G.pending; G.pending = null; if (confirm(p.text)) p.run(); } } return; }
  }, true);
  document.addEventListener('change', e => {
    const t = e.target;
    if (t && t.matches && t.matches('[data-group-policy]') && t.value) { e.stopPropagation(); const g = byId(G.cur), v = t.value; t.value = ''; if (g) { G.pending = { text:Tx('Nastaviť verdikt „${VERDICTS[v]||v}" pre ${sendersOf(g).length} odosielateľov skupiny „${g.name}"?', {'VERDICTS[v]||v': VERDICTS[v]||v, 'sendersOf(g).length': sendersOf(g).length, 'g.name': g.name}), run: () => setPolicy(g, v) }; renderCenter(); } return; }
    if (t && t.matches && t.matches('[data-grp-merge]') && t.value) { e.stopPropagation(); const into = t.value; t.value = ''; if (G.edit && G.edit.id) { const o = byId(into); G.pending = { text:Tx('Zlúčiť „${G.edit.name}" do „${o?o.name:into}"? Pravidlá sa spoja, táto skupina sa skryje.', {'G.edit.name': G.edit.name, 'o?o.name:into': o?o.name:into}), run: () => opGroup({ op:'merge', group_id: G.edit.id, merge_into: into }, Tx('⤵ Skupiny zlúčené')) }; if (G.cur) renderCenter(); else { const p = G.pending; G.pending = null; if (confirm(p.text)) p.run(); } } return; }
  }, true);

  /* ---------- štýl ---------- */
  if (!document.getElementById('groupsCss')) {
    const st = document.createElement('style'); st.id = 'groupsCss';
    st.textContent = `.vchip.grp { cursor:pointer; background: var(--ai-soft, #efeaff); color: var(--ai, #7C5CFC); } .grp-hidden td { opacity:.55; }`;
    document.head.appendChild(st);
  }

  window.Groups = { navItem, chip, keyOf, view, mount, mountSettings, load, openGroup, listOf, readForm, state: G };
  load();   // prvé vykreslenie app.js prebehlo pred načítaním modulu → po načítaní prekreslí menu / Triage / Skupiny
})();
