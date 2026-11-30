/* ============================================================
   V6 F1 — Sender policy UI (samostatný modul; app.js má len hooky)
   - hviezdička na karte mailu (IMAP-first flag/unflag cez /api/action)
   - Settings › „Odosielatelia (policy)": zoznam, formulár, režimy + metrika,
     Simulovať, Návrhy policy (potvrdiť/zamietnuť), načítanie Sent whitelistu
   Žiadne externé assety (CSP script-src 'self'). Používa globály z app.js:
   $, esc, api, toast, MAILS, renderCenter, ACCOUNTS.
   ============================================================ */
(function(){
  const VL = { case:Tx('Prípad'), watch:Tx('Sledovať'), normal:Tx('Normál'), noise:Tx('Šum'), block:Tx('Blok') };
  const ML = { list:Tx('list — len zobraziť'), label:Tx('label — označiť (default)'), auto:Tx('auto — vykonať') };
  const SRC = { user:Tx('ručne'), star:Tx('hviezdička'), ai:'AI', learned:Tx('naučené (V5)'), sent:'Sent' };
  const INP = 'box-sizing:border-box;padding:8px 10px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  let DATA = null;

  /* ---------- hviezdička na karte ---------- */
  function starBtn(m){
    return `<button class="star ${m.starred?'on':''}" data-star="${m.id}" title="${m.starred?Tx('Zrušiť hviezdičku'):Tx('Hviezdička (\\Flagged) — odosielateľ sa začne sledovať')}">${m.starred?'★':'☆'}</button>`;
  }
  async function toggleStar(btn){
    const id = btn.dataset.star;
    const m = (typeof MAILS!=='undefined'?MAILS:[]).find(x=>String(x.id)===String(id));
    const on = m ? !!m.starred : btn.classList.contains('on');
    btn.disabled = true;
    const r = await api(on?'unflag':'flag', {id});
    btn.disabled = false;
    if(r && r.ok){ if(m) m.starred = !on; toast(on?Tx('☆ Hviezdička zrušená'):Tx('★ Hviezdička — odosielateľ je sledovaný (policy watch)')); renderCenter(); }
    else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-star]');
    if(!b) return;
    e.stopPropagation(); e.preventDefault();
    toggleStar(b);
  }, true);

  /* ---------- Settings sekcia ---------- */
  function vchip(v){ return v ? `<span class="pol-v ${esc(v)}">${VL[v]||esc(v)}</span>` : '<span style="color:var(--ink-3)">—</span>'; }
  function fmtTs(t){ if(!t) return ''; try { return new Date(t*1000).toLocaleDateString(I18N.loc); } catch(e){ return ''; } }

  function metricRow(v){
    const m = (DATA.metrics||{})[v] || {};
    const mode = (DATA.modes||{})[v] || 'label';
    const opts = ['list','label','auto'].map(o=>{
      const dis = (o==='auto' && !m.auto_allowed) ? 'disabled' : '';
      return `<option value="${o}" ${o===mode?'selected':''} ${dis}>${ML[o]}</option>`;
    }).join('');
    const pct = Math.round((m.agreement||0)*100);
    const stat = Tx('zhoda ${pct} % · vzoriek ${m.samples||0}/${20}', {pct: pct, 'm.samples||0': m.samples||0, 20: 20}) + (m.auto_allowed?Tx(' · auto povolené'):'');
    return `<tr><td>${vchip(v)}</td>
      <td><select data-pol-mode="${v}" style="${INP};padding:5px 8px">${opts}</select></td>
      <td style="color:var(--ink-3)" title="${esc(m.reason||'')}">${esc(stat)}</td></tr>`;
  }

  function render(){
    const box = document.getElementById('policyBox'); if(!box || !DATA) return;
    const items = DATA.items||[];
    const rows = items.length ? items.map(p=>`
      <tr><td><code style="font-size:12px">${esc(p.key)}</code>${p.scope!=='me'?` <small style="color:var(--ink-3)">[${esc(p.scope)}]</small>`:''}</td>
        <td>${vchip(p.verdict)}${p.force?` <span title="${Tx('force: doména prebije email(all)')}">⚑</span>`:''}</td>
        <td style="color:var(--ink-3)">${SRC[p.source]||esc(p.source)}</td>
        <td style="color:var(--ink-3)">${p.hits||0}</td>
        <td style="color:var(--ink-3);white-space:nowrap">${fmtTs(p.updated_at)}</td>
        <td><button class="btn btn-ghost btn-sm" data-pol-del="${esc(p.key)}" data-scope="${esc(p.scope)}" title="${Tx('Zmazať policy')}">✕</button></td></tr>`).join('')
      : `<tr><td colspan="6" style="color:var(--ink-3)">${Tx('Zatiaľ žiadne policy — pridaj nižšie, alebo klikni hviezdičku na maile.')}</td></tr>`;
    const props = DATA.proposals||[];
    const propRows = props.length ? props.map(p=>`
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:7px 0;border-bottom:1px solid var(--line)">
        <span style="flex:1;min-width:200px"><code style="font-size:12px">${esc(p.key)}</code> → ${vchip(p.verdict)}
          <small style="display:block;color:var(--ink-3)">${esc(p.reason||'')}${p.subject?' · '+esc(p.subject):''}</small></span>
        <button class="btn btn-approve btn-sm" data-pol-confirm="${esc(p.email_id)}">${Tx('✓ Potvrdiť')}</button>
        <button class="btn btn-ghost btn-sm" data-pol-reject="${esc(p.email_id)}">${Tx('Zamietnuť')}</button>
      </div>`).join('')
      : `<div style="color:var(--ink-3);font-size:13px">${Tx('Žiadne čakajúce návrhy (AI ich začne navrhovať vo fáze F2).')}</div>`;
    const accs = (typeof ACCOUNTS!=='undefined'?ACCOUNTS:[]);
    const accOpts = accs.map(a=>`<option value="${esc(a.id)}">${esc(a.email)}</option>`).join('');
    box.innerHTML = `
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('✉️ Odosielatelia (policy)')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Verdikt per odosielateľ/doména: <b>Prípad</b>')} › <b>${Tx('Sledovať</b> › Normál › <b>Šum')}</b> › ${Tx('<b>Blok</b>. Priorita: email › doména (force ⚑ prebije email pre všetkých) › adresy zo Sent (min. Normál). Hviezdička na maile = Sledovať.')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Kľúč')}</th><th>${Tx('Verdikt')}</th><th>${Tx('Zdroj')}</th><th>${Tx('Zásahy')}</th><th>${Tx('Zmena')}</th><th></th></tr></thead>
        <tbody>${rows}</tbody></table></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;margin-top:12px">
        <label style="flex:2;min-width:200px;font-size:12px;color:var(--ink-3)">${Tx('Kľúč (adresa alebo doména)')}
          <input id="polKey" placeholder="${Tx('email:niekto@firma.sk alebo domain:firma.sk')}" style="width:100%;${INP};margin-top:4px"></label>
        <label style="flex:1;min-width:130px;font-size:12px;color:var(--ink-3)">${Tx('Verdikt')}
          <select id="polVerdict" style="width:100%;${INP};margin-top:4px">${Object.keys(VL).map(v=>`<option value="${v}" ${v==='watch'?'selected':''}>${VL[v]}</option>`).join('')}</select></label>
        <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-3);padding-bottom:9px" title="${Tx('Doména s force prebije email-policy so scope all')}">
          <input type="checkbox" id="polForce"> force ⚑</label>
        <button class="btn btn-primary btn-sm" data-pol-add style="margin-bottom:1px">${Tx('＋ Pridať')}</button>
      </div>
      <input id="polReason" placeholder="${Tx('dôvod (voliteľné)')}" style="width:100%;${INP};margin-top:8px">
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px">
        <select id="polSentAcc" style="${INP};padding:5px 8px">${accOpts||`<option value="">${Tx('žiadne účty')}</option>`}</select>
        <button class="btn btn-ghost btn-sm" data-pol-sent title="${Tx('Adresáti z priečinka Odoslané → Normál (source sent); existujúce policy sa neprepisujú')}">${Tx('📤 Načítať adresy zo Sent')}</button>
        <span id="polSentStatus" style="font-size:12px;color:var(--ink-3)"></span>
      </div>
    </div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('⚙️ Režimy per verdikt')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('<b>list</b> = len zobraziť · <b>label</b> = zapísať verdikt, nič nevykonať · <b>auto</b> = vykonať (Šum → archív, Blok → kôš, Sledovať/Prípad → len notifikácia). <b>auto</b> sa dá zapnúť až pri zhode ≥ 90 % a ≥ 20 vzorkách za 7 dní (tvoje rozhodnutia vs verdikt).')}</div>
      <table class="pol-table"><thead><tr><th>${Tx('Verdikt')}</th><th>${Tx('Režim')}</th><th>${Tx('Metrika (7 dní)')}</th></tr></thead>
        <tbody>${['noise','block','watch','case'].map(metricRow).join('')}</tbody></table>
      <div style="display:flex;gap:8px;align-items:center;margin-top:12px;flex-wrap:wrap">
        <button class="btn btn-ghost btn-sm" data-pol-sim title="${Tx('Čo by sa stalo pre posledných 50 mailov — nič sa nezapíše')}">${Tx('🧪 Simulovať (50 mailov)')}</button>
        <span id="polSimStatus" style="font-size:12px;color:var(--ink-3)"></span>
      </div>
      <div id="polSimOut" style="margin-top:8px"></div>
    </div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('⚡ Návrhy policy')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Návrh verdiktu pre neznámeho odosielateľa (len návrh — nič sa nevykonalo). Potvrdením vznikne policy.')}</div>
      <div id="polProps">${propRows}</div>
    </div>
    <div id="${window.Komunikacia?'commLinkBox':'commBox'}"></div>`;
    // menu Komunikácia v1 (16. 11. 2026): karta 🛡 je v menu Komunikácia › Poistka (ui/komunikacia.js), tu ostáva len odkaz; bez toho modulu pôvodná karta
    if(window.Komunikacia) Komunikacia.mountSettingsLink(); else loadComm();
  }

  /* ---------- F3 komunikačný firewall (11. 11. 2026): karta 🛡 Komunikácia ----------
     GET /api/comm/stav (src/api/routes_comm.py, len admin); zápisy cez existujúce endpointy:
     príznak auto = POST /api/case/auto {case_id, on}; „Povoliť raz" = akcia comm_ticket_set (POST /api/chat/action → /api/chat/confirm). */
  let COMM = null;
  const CARD = 'class="case-card" style="max-width:680px;margin-bottom:16px"';
  const fmtDT = ts => { try { return new Date(ts*1000).toLocaleString(I18N.loc,{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}); } catch(e){ return ''; } };
  const fmtISO = s => { try { const d = new Date(s); return isNaN(d) ? esc(s||'') : d.toLocaleString(I18N.loc,{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}); } catch(e){ return esc(s||''); } };
  const list = (arr, empty) => (arr||[]).length ? arr.map(x=>`<code style="font-size:12px">${esc(x)}</code>`).join(', ') : `<span style="color:var(--ink-3)">${empty||'—'}</span>`;
  function renderComm(){
    const box = document.getElementById('commBox'); if(!box) return;
    if(!COMM){ box.innerHTML = ''; return; }   // nie admin / 403 → karta sa nezobrazí
    if(!COMM.ok){ box.innerHTML = `<div ${CARD}><div class="c-title" style="margin-bottom:4px">${Tx('🛡 Komunikácia')}</div><div class="c-sub" style="color:var(--p-crit)">⚠️ ${esc(COMM.error||Tx('stav firewallu sa nepodarilo načítať'))}</div></div>`; return; }
    const g = COMM.groups||{}, ga = g.AUTO||{}, gi = g.INTERNE||{};
    const autoRows = (COMM.auto||[]).map(a=>`<tr><td><code style="font-size:12px">${esc(a.case_id)}</code>${a.exists?'':` <small style="color:var(--ink-3)" title="${Tx('prípad nie je v zozname prípadov tohto používateľa — vypnutie tu nefunguje, použi akciu case_auto_set')}">${Tx('(bez prípadu)')}</small>`}</td>
        <td style="text-align:right;white-space:nowrap" title="${Tx('dnes odoslané automaticky (audit actor claude-auto) / denný limit')}">${a.count_today} / ${a.limit}</td>
        <td><button class="btn btn-ghost btn-sm" data-comm-auto="${esc(a.case_id)}" data-on="0" title="${Tx('Odobrať zo skupiny AUTO (= 🤖 Auto: vypnuté na karte prípadu)')}">${Tx('⏸ Vypnúť')}</button></td></tr>`).join('')
      || `<tr><td colspan="3" style="color:var(--ink-3)">${Tx('nikto — zapni tlačidlom „🤖 Auto" na karte prípadu alebo nižšie')}</td></tr>`;
    const tickRows = (COMM.tickets||[]).map(t=>`<tr><td><code style="font-size:12px">${esc(t.adresa||t.chat_id||'')}</code></td><td style="white-space:nowrap">${fmtISO(t.platnost_do)}</td><td style="color:var(--ink-3)">${esc(t.dovod||'')}${t.vytvoril?` <small>· ${esc(t.vytvoril)}</small>`:''}</td></tr>`).join('')
      || `<tr><td colspan="3" style="color:var(--ink-3)">${Tx('žiadne platné tickety')}</td></tr>`;
    const decRows = (COMM.decisions||[]).map(d=>`<tr ${d.ok?'':'style="background:color-mix(in srgb, var(--p-crit) 8%, transparent)"'}>
        <td style="white-space:nowrap">${fmtDT(d.ts)}</td><td title="${esc(d.stage||'')}">${d.ok?'✓':'<b>✗</b>'}</td><td>${esc(d.kanal||'')}</td>
        <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="to=${esc(d.to||'')} cc=${esc(d.cc||'')}${d.cc_add?' cc_add='+esc(d.cc_add):''}">${esc(d.target||'')}</td>
        <td>${esc(d.skupina||'—')}<small style="display:block;color:var(--ink-3)">${esc(d.actor||'')}${d.akcia?' · '+esc(d.akcia):''}</small></td>
        <td style="color:var(--ink-3);font-size:12px">${esc(d.dovod||'')}</td>
        <td>${d.ticket_mozny?`<button class="btn btn-ghost btn-sm" data-comm-ticket="${esc(d.target)}" title="${Tx('Ticket JEDNORAZOVO na 24 h (akcia comm_ticket_set, audit)')}">${Tx('Povoliť raz')}</button>`:''}</td></tr>`).join('')
      || `<tr><td colspan="7" style="color:var(--ink-3)">${Tx('zatiaľ žiadne rozhodnutia (audit comm_allow / comm_deny vzniká až po reštarte služby s firewallom)')}</td></tr>`;
    // Komunikácia v2 krok 10a (16. 11. 2026): systémové a ručné odosielanie — len čítanie (režim mení akcia správcu comm_system_rezim_set)
    const od = COMM.odosielanie, VYS = {povolene:Tx('povolené'), bolo_by_zamietnute:Tx('bolo by zamietnuté'), zamietnute:Tx('zamietnuté – neodoslané'), chyba:Tx('kontrola zlyhala – odoslané'), odoslane:Tx('odoslané')};
    const KAN = {tg:'Telegram', email:Tx('e-mail')};
    const odRows = ((od||{}).zaznamy||[]).map(z=>{ const zle = z.vysledok==='bolo_by_zamietnute' || z.vysledok==='zamietnute' || z.vysledok==='chyba';
      return `<tr ${zle?'style="background:color-mix(in srgb, var(--p-crit) 8%, transparent)"':''}>
        <td style="white-space:nowrap">${fmtDT(z.ts)}</td><td>${z.typ==='human'?'👤 ':'⚙️ '}${esc(z.zdroj||'')}<small style="display:block;color:var(--ink-3)">${esc(z.akcia&&z.akcia!=='-'?z.akcia:'')}</small></td>
        <td>${esc(KAN[z.kanal]||z.kanal||'')}</td><td><code style="font-size:12px">${esc(z.adresat||'')}</code>${z.prilohy?` <small style="color:var(--ink-3)">${Tx('· príloh ${esc(String(z.prilohy))}', {'esc(String(z.prilohy))': esc(String(z.prilohy))})}</small>`:''}</td>
        <td>${zle?'<b>':''}${esc(VYS[z.vysledok]||z.vysledok||'')}${zle?'</b>':''}<small style="display:block;color:var(--ink-3)">${esc(z.dovod||'')}</small></td></tr>`; }).join('')
      || `<tr><td colspan="5" style="color:var(--ink-3)">${Tx('zatiaľ žiadne záznamy')}</td></tr>`;
    const odBlok = od ? `<div style="font-weight:700;margin:14px 0 4px">${Tx('📤 Systémové a ručné odosielanie')}</div>
      <div class="c-sub" style="margin-bottom:4px">${Tx('Ranný súhrn, report zálohy, monitor, systémové e-maily a ručné odoslania z aplikácie. Režim kontroly systémových správ: <b>${1}</b> ${2} Ručné odoslania sa len zapisujú. Adresát je skrátený, text správ sa neukladá.', {1: od.rezim==='vynucuj'?Tx('vynucuje'):Tx('len zapisuje'),
        2: od.rezim==='vynucuj'?Tx('– adresát mimo pravidiel správu nedostane.'):Tx('– nič sa nezastavuje; „bolo by zamietnuté“ ukazuje, čo by režim „vynucuje“ neodoslal.')})}</div>
      <div style="overflow-x:auto"><table class="pol-table" style="font-size:12px"><thead><tr><th>${Tx('Kedy')}</th><th>${Tx('Zdroj')}</th><th>${Tx('Kanál')}</th><th>${Tx('Adresát')}</th><th>${Tx('Výsledok')}</th></tr></thead><tbody>${odRows}</tbody></table></div>` : '';
    // Overený pôvod aktéra (23. 11. 2026): volania s ľudským menom aktéra bez overeného prihlásenia + prepínač režimu (akcia comm_povod_rezim_set)
    const pv = COMM.povod, PVYS = {povolene_pravidlami:Tx('povolené pravidlami'), bolo_by_zamietnute:Tx('bolo by zamietnuté'), zamietnute:Tx('zamietnuté'), bez_znacky:Tx('zápis bez overeného pôvodu'), chyba:Tx('posúdenie zlyhalo')};
    const pvRows = ((pv||{}).zaznamy||[]).map(z=>{ const zle = z.vysledok!=='povolene_pravidlami';
      return `<tr ${zle?'style="background:color-mix(in srgb, var(--p-crit) 8%, transparent)"':''}>
        <td style="white-space:nowrap">${fmtDT(z.ts)}</td><td>${esc(z.akter||'')}<small style="display:block;color:var(--ink-3)">${esc(z.akcia&&z.akcia!=='-'?z.akcia:'')}${z.stage?' · '+esc(z.stage):''}</small></td>
        <td>${esc(KAN[z.kanal]||z.kanal||'')}</td><td><code style="font-size:12px">${esc(z.adresat||'')}</code></td>
        <td>${zle?'<b>':''}${esc(PVYS[z.vysledok]||z.vysledok||'')}${zle?'</b>':''}<small style="display:block;color:var(--ink-3)">${esc(z.dovod||'')}</small></td></tr>`; }).join('')
      || `<tr><td colspan="5" style="color:var(--ink-3)">${Tx('zatiaľ žiadne záznamy')}</td></tr>`;
    const pvBlok = pv ? `<div style="font-weight:700;margin:14px 0 4px">${Tx('🪪 Overený pôvod aktéra')}</div>
      <div class="c-sub" style="margin-bottom:4px">${Tx('Človeka poistka pozná podľa overeného prihlásenia (obrazovka, príkaz z Telegramu), nie podľa mena. Nižšie sú volania s ľudským menom bez overeného pôvodu. Režim: <b>${1}</b> ${2}', {1: pv.rezim==='vynucuj'?Tx('vynucuje'):Tx('len zapisuje'),
        2: pv.rezim==='vynucuj'?Tx('– také volanie sa posúdi podľa pravidiel ako AI.'):Tx('– nič sa nezastavuje; „bolo by zamietnuté“ ukazuje, čo by režim „vynucuje“ zastavil.')})}
        <button class="btn btn-ghost btn-sm" data-comm-povod="${pv.rezim==='vynucuj'?'zapisuj':'vynucuj'}" style="margin-left:6px">${pv.rezim==='vynucuj'?Tx('Prepnúť na „len zapisuje“'):Tx('Prepnúť na „vynucuje“')}</button></div>
      <div style="overflow-x:auto"><table class="pol-table" style="font-size:12px"><thead><tr><th>${Tx('Kedy')}</th><th>${Tx('Aktér')}</th><th>${Tx('Kanál')}</th><th>${Tx('Adresát')}</th><th>${Tx('Výsledok')}</th></tr></thead><tbody>${pvRows}</tbody></table></div>` : '';
    box.innerHTML = `
    <div ${CARD}>
      <div class="c-title" style="margin-bottom:4px">${Tx('🛡 Komunikácia (firewall)')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Všetka odchádzajúca komunikácia AI a služby (e-mail, Telegram, Správy) je zakázaná okrem skupín <b>AUTO</b> (prípady s 🤖 Auto; limit ${1}/deň, Cc ${2}) › <b>INTERNE</b> (bez limitu) › <b>SYSTEM</b> (len uvedené akcie) › <b>JEDNORAZOVO</b> (ticket 24 h, limit ${3}/deň). Ty z UI nie si obmedzený. Predvolené: <b>${4}</b>${5}', {1: esc(String(ga.limit_den==null?'—':ga.limit_den)), 2: list(ga.cc_povinne,'—'), 3: esc(String(COMM.limit_ticket==null?'—':COMM.limit_ticket)), 4: esc((COMM.firewall||{}).default||'?'), 5: COMM.chyba?` · <span style="color:var(--p-crit)">${Tx('⚠️ ${esc(COMM.chyba)} — firewall všetko zamieta', {'esc(COMM.chyba)': esc(COMM.chyba)})}</span>`:''})}
        <button class="btn btn-ghost btn-sm" data-comm-reload style="margin-left:6px">${Tx('↻ obnoviť')}</button></div>
      <div style="font-weight:700;margin:8px 0 4px">${Tx('🤖 AUTO — kanály ${1}', {1: list(ga.kanaly,Tx('žiadne'))})}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Prípad')}</th><th style="text-align:right">${Tx('Dnes / limit')}</th><th></th></tr></thead><tbody>${autoRows}</tbody></table></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px">
        <input id="commAutoNew" placeholder="${Tx('prípad (e-mail, doména alebo kľúč prípadu)')}" style="flex:1;min-width:220px;${INP}">
        <button class="btn btn-ghost btn-sm" data-comm-add title="${Tx('Pridať prípad do skupiny AUTO (= 🤖 Auto: zapnuté)')}">${Tx('＋ Zapnúť auto')}</button>
      </div>
      <div style="font-weight:700;margin:14px 0 4px">${Tx('🏠 INTERNE — kanály ${1}', {1: list(gi.kanaly,Tx('žiadne'))})}</div>
      <div class="c-sub">${Tx('Adresy: ${1}<br>Vlastné účty: ${2}<br>Telegram chaty používateľov služby: ${3}', {1: list((COMM.interne||{}).clenovia,Tx('žiadne')), 2: list((COMM.interne||{}).ucty,Tx('žiadne')), 3: esc(String((COMM.interne||{}).tg_chaty||0))})}</div>
      <div style="font-weight:700;margin:14px 0 4px">${Tx('⚙️ SYSTEM — len akcie ${1}', {1: list((COMM.system||{}).len_akcie,Tx('žiadne'))})}</div>
      <div class="c-sub">${Tx('Adresy: ${1} · Telegram chat admina vždy', {1: list((COMM.system||{}).clenovia,Tx('žiadne'))})}</div>
      <div style="font-weight:700;margin:14px 0 4px">${Tx('🎟 JEDNORAZOVO — platné tickety')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Adresát')}</th><th>${Tx('Platí do')}</th><th>${Tx('Dôvod')}</th></tr></thead><tbody>${tickRows}</tbody></table></div>
      <div class="c-sub" style="margin-top:4px">${Tx('Ticket vzniká len tlačidlom „Povoliť raz" alebo akciou <code>comm_ticket_set</code>; zrušiť sa nedá, vyprší sám (24 h).')}</div>
      <div style="font-weight:700;margin:14px 0 4px">${Tx('🧾 Posledných ${(COMM.decisions||[]).length} rozhodnutí firewallu', {'(COMM.decisions||[]).length': (COMM.decisions||[]).length})}</div>
      <div style="overflow-x:auto"><table class="pol-table" style="font-size:12px"><thead><tr><th>${Tx('Kedy')}</th><th></th><th>${Tx('Kanál')}</th><th>${Tx('Adresát')}</th><th>${Tx('Skupina · kto')}</th><th>${Tx('Dôvod')}</th><th></th></tr></thead><tbody>${decRows}</tbody></table></div>
      ${odBlok}
      ${pvBlok}
    </div>`;
  }
  async function loadComm(){
    const box = document.getElementById('commBox'); if(!box) return;
    const r = await fetch('/api/comm/stav').then(async x=>{ if(x.status===403) return null; const j = await x.json().catch(()=>({})); return j; }).catch(()=>null);
    COMM = r; renderComm();
  }
  async function commAuto(case_id, on){
    const id = (case_id||'').trim().toLowerCase();
    if(!id){ toast(Tx('⚠️ Zadaj prípad')); return; }
    if(on && !confirm(Tx('Zapnúť auto odpovede pre ')+id+Tx('? Claude bude odpovedať sám (chat, e-mail, Telegram), vy dostanete súhrn každej výmeny.'))) return;
    const r = await fetch('/api/case/auto',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({case_id:id, on})}).then(x=>x.json()).catch(()=>null);
    if(!(r && r.ok)){ toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); return; }
    toast(on?Tx('🤖 Auto odpovede zapnuté: ')+id:Tx('🤖 Auto odpovede vypnuté: ')+id);
    if(window.Cases && typeof CASES!=='undefined'){ try { Cases.refreshCard(id, r); } catch(e){} }
    loadComm();
  }
  async function commTicket(adresa){
    const dovod = prompt(Tx('Povoliť raz (24 h) adresáta ')+adresa+Tx(' — dôvod:'), ''); if(dovod===null) return;
    const hdr = {method:'POST',headers:{'Content-Type':'application/json'}};
    const r = await fetch('/api/chat/action',Object.assign({body:JSON.stringify({name:'comm_ticket_set', args:{adresa, dovod}})},hdr)).then(x=>x.json()).catch(()=>null);
    if(!(r && r.ok && r.proposal && r.proposal.token)){ toast('⚠️ '+((r&&r.error)||Tx('návrh ticketu zlyhal'))); return; }
    const c = await fetch('/api/chat/confirm',Object.assign({body:JSON.stringify({token:r.proposal.token})},hdr)).then(x=>x.json()).catch(()=>null);
    if(c && c.ok){ toast(Tx('✓ Povolené raz (24 h): ')+adresa); loadComm(); } else toast('⚠️ '+((c&&c.error)||Tx('potvrdenie ticketu zlyhalo')));
  }
  async function commPovod(rezim){   // overený pôvod aktéra (23. 11. 2026): prepínač režimu – návrh a potvrdenie akcie správcu
    if(rezim==='vynucuj' && !confirm(Tx('Zapnúť vynucovanie overeného pôvodu? Volanie s ľudským menom bez overeného prihlásenia sa potom posúdi podľa pravidiel ako AI.'))) return;
    const hdr = {method:'POST',headers:{'Content-Type':'application/json'}};
    const r = await fetch('/api/chat/action',Object.assign({body:JSON.stringify({name:'comm_povod_rezim_set', args:{rezim}})},hdr)).then(x=>x.json()).catch(()=>null);
    if(!(r && r.ok && r.proposal && r.proposal.token)){ toast('⚠️ '+((r&&r.error)||Tx('zmena režimu zlyhala'))); return; }
    const c = await fetch('/api/chat/confirm',Object.assign({body:JSON.stringify({token:r.proposal.token})},hdr)).then(x=>x.json()).catch(()=>null);
    if(c && c.ok){ toast(rezim==='vynucuj'?Tx('✓ Overený pôvod aktéra: vynucuje'):Tx('✓ Overený pôvod aktéra: len zapisuje')); loadComm(); } else toast('⚠️ '+((c&&c.error)||Tx('zmena režimu zlyhala')));
  }

  async function load(){
    const box = document.getElementById('policyBox'); if(!box) return;
    if(!DATA) box.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--ink-3);font-size:13px">${Tx('✉️ Odosielatelia (policy) — načítavam…')}</div>`;
    DATA = await fetch('/api/policy').then(r=>r.json()).catch(()=>null);
    if(!DATA || !DATA.ok){ box.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--p-crit);font-size:13px">${Tx('⚠️ Policy sa nepodarilo načítať')}</div>`; return; }
    render();
  }
  function mount(){ DATA = null; load(); }

  async function post(op, body){
    return fetch('/api/policy/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})})
      .then(async r=>{ const j = await r.json().catch(()=>({})); j._status = r.status; return j; }).catch(()=>null);
  }
  async function add(){
    const key = ($('#polKey')||{}).value||'', verdict = ($('#polVerdict')||{}).value||'watch';
    const force = !!(($('#polForce')||{}).checked), reason = ($('#polReason')||{}).value||'';
    if(!key.trim()){ toast(Tx('⚠️ Zadaj kľúč (adresu alebo doménu)')); return; }
    const r = await post('set', {key, verdict, force, reason});
    if(r && r.ok){ toast(Tx('✓ Policy uložená')); load(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  async function del(key, scope){
    if(!confirm(Tx('Zmazať policy ')+key+'?')) return;
    const r = await post('delete', {key, scope});
    if(r && r.ok){ toast(Tx('✕ Policy zmazaná')); load(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  async function setMode(verdict, mode, sel){
    const r = await post('mode', {verdict, mode});
    if(r && r.ok){ toast(Tx('✓ Režim ')+(VL[verdict]||verdict)+' = '+mode); DATA.modes = r.modes||DATA.modes; }
    else { toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); if(sel) sel.value = (DATA.modes||{})[verdict]||'label'; }
  }
  async function simulate(){
    const st = $('#polSimStatus'), out = $('#polSimOut');
    if(st) st.textContent = Tx('simulujem…');
    const r = await post('simulate', {limit:50});
    if(!r || !r.ok){ if(st) st.textContent = '⚠️ '+((r&&r.error)||Tx('zlyhalo')); return; }
    const items = r.items||[];
    const known = items.filter(i=>i.verdict).length;
    if(st) st.textContent = Tx('${items.length} mailov · so známou policy ${known} · neznámych ${items.length-known} (nič sa nezapísalo)', {'items.length': items.length, known: known, 'items.length-known': items.length-known});
    if(out) out.innerHTML = `<div style="overflow-x:auto;max-height:320px;overflow-y:auto"><table class="pol-table"><thead><tr><th>${Tx('Od')}</th><th>${Tx('Verdikt')}</th><th>${Tx('Zdroj')}</th><th>${Tx('Čo by sa stalo')}</th></tr></thead><tbody>${
      items.map(i=>`<tr><td title="${esc(i.subject)}">${esc(i.from_name||i.from)}<small style="display:block;color:var(--ink-3)">${esc(i.from)}</small></td><td>${vchip(i.verdict)}</td><td style="color:var(--ink-3)">${i.source?(SRC[i.source]||esc(i.source)):'—'}</td><td>${esc(i.would_do)}</td></tr>`).join('')
    }</tbody></table></div>`;
  }
  async function sentRefresh(){
    const acc = ($('#polSentAcc')||{}).value, st = $('#polSentStatus');
    if(!acc){ toast(Tx('⚠️ Vyber účet')); return; }
    if(st) st.textContent = Tx('čítam priečinok Sent… (read-only)');
    const r = await post('sent_refresh', {account_id: acc});
    if(r && r.ok){ if(st) st.textContent = Tx('✓ ${r.folder}: ${r.scanned} adresátov, nových policy ${r.added}', {'r.folder': r.folder, 'r.scanned': r.scanned, 'r.added': r.added}); load(); }
    else if(st) st.textContent = '⚠️ '+((r&&r.error)||Tx('zlyhalo'));
  }
  async function decide(op, email_id){
    const r = await post(op, {email_id});
    if(r && r.ok){ toast(op==='confirm'?Tx('✓ Policy potvrdená'):Tx('Návrh zamietnutý')); load(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }

  document.addEventListener('click', e => {
    if(e.target.closest('[data-pol-add]')) { add(); return; }
    const d = e.target.closest('[data-pol-del]'); if(d){ del(d.dataset.polDel, d.dataset.scope); return; }
    if(e.target.closest('[data-pol-sim]')) { simulate(); return; }
    if(e.target.closest('[data-pol-sent]')) { sentRefresh(); return; }
    const c = e.target.closest('[data-pol-confirm]'); if(c){ decide('confirm', c.dataset.polConfirm); return; }
    const j = e.target.closest('[data-pol-reject]'); if(j){ decide('reject', j.dataset.polReject); return; }
    if(e.target.closest('[data-comm-reload]')) { loadComm(); return; }   // F3 firewall
    const ca = e.target.closest('[data-comm-auto]'); if(ca){ commAuto(ca.dataset.commAuto, ca.dataset.on==='1'); return; }
    if(e.target.closest('[data-comm-add]')) { commAuto(($('#commAutoNew')||{}).value||'', true); return; }
    const ct = e.target.closest('[data-comm-ticket]'); if(ct){ commTicket(ct.dataset.commTicket); return; }
    const cp = e.target.closest('[data-comm-povod]'); if(cp){ commPovod(cp.dataset.commPovod); return; }
  });
  document.addEventListener('change', e => {
    const t = e.target; if(!t || !t.dataset || !t.dataset.polMode) return;
    setMode(t.dataset.polMode, t.value, t);
  });

  window.Policy = { starBtn, toggleStar, mount, load, simulate, loadComm };
})();
