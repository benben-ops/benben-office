/* app_nastavenia.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): správa modulov a práv, Nastavenia, IMAP účty */
/* ---------- ADMIN: moduly + práva + prompty jadra (len pre rolu admin) ---------- */
// 25. 11. 2026: či je prihlásený správca (/api/auth/me, rovnako ako ui/stroj.js) – nesprávcovi Nastavenia správcovské adresy nevolajú (služba by vrátila 403)
let _jaSpravca = null;
function jaSpravca(){
  if (!_jaSpravca) _jaSpravca = fetch('/api/auth/me').then(r=>r.json()).then(d=>!!(d && d.user && d.user.role==='admin')).catch(()=>{ _jaSpravca = null; return false; });
  return _jaSpravca;
}
async function loadAdminModules(){
  const box = document.getElementById('adminModules'); if(!box) return;
  let d = null;
  try { d = await fetch('/api/admin/modules').then(r=>r.json()); } catch(e){ return; }
  if(!d || d.error || !d.modules){ box.innerHTML = ''; return; }   // nie admin → sekcia skrytá
  const users = d.users||[], grants = d.grants||{};
  const mlist = (d.modules||[]).filter(m=>m.key!=='core');
  const modsHtml = mlist.length ? mlist.map(m=>`
    <div style="border-top:1px solid var(--line);padding:10px 0">
      <label style="display:flex;align-items:center;gap:8px;font-weight:700">
        <input type="checkbox" data-mod-enable="${esc(m.key)}" ${m.enabled?'checked':''}> ${esc(m.name||m.key)}
      </label>
      <div style="font-size:12px;color:var(--ink-3);margin:2px 0 6px 26px">${esc(m.description||'')}</div>
      <div style="margin-left:26px;font-size:12px">${Tx('Prístup užívateľov: ${1}', {1: users.map(u=>`<label style="display:flex;align-items:center;gap:8px;padding:3px 0">
          <input type="checkbox" data-mod-grant="${esc(m.key)}:${u.id}" ${(grants[String(u.id)]||{})[m.key]?'checked':''}>
          ${esc(u.name||u.email)} <small style="color:var(--ink-3)">${esc(u.email)}${u.role==='admin'?Tx(' · správca'):''}</small></label>`).join('')})}
      </div>
    </div>`).join('') : `<div style="color:var(--ink-3);font-size:13px;padding:8px 0">${Tx('žiadne moduly (okrem jadra)')}</div>`;
  const core = (d.modules||[]).find(m=>m.key==='core')||{};
  let cp={}; try{ cp=(JSON.parse(core.config||'{}').prompts)||{}; }catch(e){}
  const ta='box-sizing:border-box;width:100%;min-height:64px;padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:12px;resize:vertical';
  const promptKeys=[['triage',Tx('Triage (klasifikácia mailov)')],['draft',Tx('Návrh odpovede')],['event',Tx('Udalosť z mailu')],['case',Tx('Analýza prípadu')]];
  box.innerHTML = `
    <div class="case-card" data-karta="moduly" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🧩 Moduly (admin)')}</div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('Admin povolí modul a pridelí ho užívateľom. Zmeny sa ukladajú okamžite.')}</div>
      ${modsHtml}
    </div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('📝 Prompty jadra (admin)')}</div>
      <div class="c-sub" style="margin-bottom:8px">${Tx('Prepíš vstavané prompty. Prázdne pole = použije sa vstavaný default zo súboru.')}</div>
      ${promptKeys.map(([k,lab])=>`<label style="display:block;font-size:12px;color:var(--ink-3);margin-bottom:8px">${lab}<textarea data-coreprompt="${k}" style="${ta}">${esc(cp[k]||'')}</textarea></label>`).join('')}
      <button class="btn btn-primary btn-sm" data-act="savecoreprompts">${Tx('✓ Uložiť prompty')}</button>
    </div>`;
  if (window.Reports) Reports.mountModules();   // F1 ranný súhrn (6. 11. 2026): riadky „Hlásenie: vyp / denne / týždenne" v karte 🧩 Moduly
}
async function setModuleEnabled(key, enabled){
  const r = await fetch('/api/admin/modules',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key,enabled})}).then(r=>r.json()).catch(()=>null);
  toast(r&&r.ok ? Tx('✓ Modul ')+(enabled?Tx('povolený', null, 'ui_nastavenia_ai_motor'):Tx('zakázaný')) : Tx('⚠️ zlyhalo'));
}
async function setGrant(key, uid, granted){
  const r = await fetch('/api/admin/grants',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:uid,key,granted})}).then(r=>r.json()).catch(()=>null);
  toast(r&&r.ok ? Tx('✓ Prístup ')+(granted?Tx('pridelený'):Tx('odobraný')) : Tx('⚠️ zlyhalo'));
}
async function saveCorePrompts(){
  const prompts={}; $$('[data-coreprompt]').forEach(el=>{ const v=(el.value||'').trim(); if(v) prompts[el.dataset.coreprompt]=v; });
  const r = await fetch('/api/admin/modules',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:'core',config:{prompts}})}).then(r=>r.json()).catch(()=>null);
  toast(r&&r.ok ? Tx('✓ Prompty jadra uložené') : Tx('⚠️ zlyhalo'));
}

/* Voľba jazyka obrazovky (SK · EN, 22. 11. 2026): uloží sa v zariadení aj k účtu a stránka sa načíta znova (ui/assets/i18n.js).
   Ukáže sa, len keď služba jazyky pozná. */
function jazykPrepinac(){
  if (!window.I18N || I18N.jazyky.length < 2) return '';
  return `<span class="set-lang" style="font-size:13px;color:var(--ink-2);margin-right:8px">${Tx('Jazyk · Language')}: ` + I18N.jazyky.map(l =>
    `<a href="#" data-set-lang="${l}" lang="${l}" style="color:inherit;padding:2px 4px;${l === I18N.lang ? 'font-weight:700;text-decoration:none;cursor:default' : ''}">${l.toUpperCase()}</a>`).join(' · ') + '</span>';
}
document.addEventListener('click', e => {
  const a = e.target.closest && e.target.closest('[data-set-lang]');
  if (!a) return;
  e.preventDefault();
  if (window.I18N && a.dataset.setLang !== I18N.lang) I18N.prepni(a.dataset.setLang, true);
});

function viewSettings() {
  const s = (typeof SETTINGS!=='undefined'?SETTINGS:{core_path:'',fetch_interval_min:0,sync_interval_min:0,window_days:90,triage_cap:150,case_auto_analyze:false,case_ai_member_cap:30,case_ai_new_cap:50,case_freemail:'',account_sync:{}});
  const inp = 'box-sizing:border-box;padding:9px 12px;border:1px solid var(--line);border-radius:10px;font:inherit;font-size:13px';
  const accs = (typeof ACCOUNTS!=='undefined'?ACCOUNTS:[]);
  const toggles = accs.map(a=>`
    <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
      <input type="checkbox" data-set="sync.account.${a.id}" ${s.account_sync&&s.account_sync[a.id]?'checked':''}>
      <span>${esc(a.label)} <small style="color:var(--ink-3)">${esc(a.email)}</small></span>
    </label>`).join('') || `<div style="color:var(--ink-3);font-size:13px">${Tx('žiadne účty')}</div>`;
  return `
    <div class="view-head">
      <div><h1>${Tx('Nastavenia')}</h1><div class="sub">${Tx('Voliteľné nastavenia · synchronizácia · automatizácia')}</div></div>
      <div class="right">${jazykPrepinac()}<button class="btn btn-primary" data-act="savesettings">${Tx('✓ Uložiť')}</button></div>
    </div>
    ${window.CentralaPohlad ? CentralaPohlad.settingsLink() : '<div id="centralaBox"></div>'}<div id="adminModules"></div><div id="aiMotorBox"></div><div id="usersBox"></div><div id="policyBox"></div><div id="rolesBox"></div><div id="notifyBox"></div><div id="tokensBox"></div><div id="auditBox"></div><div id="groupsBox"></div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('📧 IMAP účty')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Pridaj alebo uprav e-mailové schránky. Heslo = <b>App Password</b> (nie bežné heslo do Gmailu).')}</div>
      <div class="c-sub" style="margin-bottom:12px;background:var(--surface-2);border:1px solid var(--line);border-radius:8px;padding:10px 12px;line-height:1.6">
        ${Tx('<b>Čo sa stane po pridaní účtu?</b><br> • Heslo (App Password) sa uloží zašifrovane na server (len pre teba, chmod 600) — nikdy nie do databázy.')}<br>
        • ${Tx('<b>Nová pošta sa sťahuje automaticky</b> — nemusíš robiť nič (štandardne každých ~30 min; interval zmeníš v Nastaveniach).')}<br>
        • ${Tx('<b>Chceš ju hneď?</b> Klikni hore <b>„Stiahni poštu"</b> — stiahne sa okamžite.<br> • Prvé stiahnutie načíta poštu za posledných <b>~90 dní</b> (okno), ďalej už len nové správy.<br> • Po stiahnutí AI automaticky <b>roztriedi</b> e-maily (priorita, kategórie, návrhy odpovedí).<br> <b>Odporúčaný postup:</b> ulož účet → <b>„Otestovať pripojenie"</b> (over heslo a server) → <b>„Stiahni poštu"</b> pre okamžitý prvý import.')}
      </div>
      <div id="acctList" style="font-size:13px;color:var(--ink-3)">${Tx('načítavam…')}</div>
      <div id="acctForm"></div>
      <div style="margin-top:12px"><button class="btn btn-ghost btn-sm" data-act="acct-add">${Tx('➕ Pridať účet')}</button></div>
    </div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🔄 Synchronizácia (repo-core)')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Lokálna cesta ku klonu privátneho repa <b>…-core</b>. Sync sa aktivuje až po jeho zadaní a validácii.')}</div>
      <label style="font-size:12px;color:var(--ink-3)">${Tx('Cesta ku core repo')}</label>
      <input data-set="sync.core_path" id="corePath" value="${esc(s.core_path||'')}" placeholder="${Tx('/cesta/k/core-data')}" style="width:100%;${inp};margin:4px 0 8px">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:14px">
        <button class="btn btn-ghost btn-sm" data-act="validatecore">${Tx('Overiť core')}</button>
        <span id="coreStatus" style="font-size:12px;color:var(--ink-3)"></span>
      </div>
      <div style="font-size:12px;color:var(--ink-3);margin-bottom:4px" title="${Tx('Vyberá, ktorých účtov sa stav (prečítané/archív/úlohy) zálohuje do …-core git repa kvôli synchronizácii medzi tvojimi PC. NEovplyvňuje sťahovanie pošty ani zobrazenie — tie idú vždy pre všetky účty.')}">${Tx('Zálohovať stav účtov do …-core repa (synchronizácia medzi PC; funkčné po validnom core):')}</div>
      ${toggles}
    </div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('📥 Sťahovanie a spracovanie')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Okno = koľko dní pošty držať v zozname (neprečítané sú zahrnuté vždy). Strop = max e-mailov spracovaných AI na jeden beh.')}</div>
      <div style="display:flex;gap:16px;flex-wrap:wrap">
        <label style="flex:1;min-width:190px;font-size:12px;color:var(--ink-3)">${Tx('Okno pošty (dni)')}
          <input type="number" min="1" data-set="sync.window_days" value="${s.window_days||90}" style="width:100%;${inp};margin-top:4px"></label>
        <label style="flex:1;min-width:190px;font-size:12px;color:var(--ink-3)">${Tx('Strop spracovania / beh')}
          <input type="number" min="1" data-set="triage.cap_per_run" value="${s.triage_cap||150}" style="width:100%;${inp};margin-top:4px"></label>
      </div>
    </div>
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🗂️ Prípady')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('AI analýza prípadu je úsporná — rozoberá len nové správy od poslednej analýzy a ak nič nepribudlo, použije uložený súhrn (0 tokenov).')}</div>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
        <input type="checkbox" data-set="cases.auto_analyze" ${s.case_auto_analyze?'checked':''}>
        <span>${Tx('Automaticky analyzovať sledované prípady pri novej pošte <small style="color:var(--ink-3)">(inkrementálne, vždy keď príde nový email sledovanej domény)</small>')}</span>
      </label>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
        <input type="checkbox" data-set="cases.analyze_attachments" ${s.case_analyze_attachments?'checked':''}>
        <span>${Tx('V prípadoch zahrnúť aj analýzu príloh <small style="color:var(--ink-3)">(obrázky/dokumenty — AI ich prečíta; presnejšie, ale drahšie ~$0.15/príloha)</small>')}</span>
      </label>
      <div style="display:flex;gap:16px;flex-wrap:wrap;margin-top:8px">
        <label style="flex:1;min-width:190px;font-size:12px;color:var(--ink-3)">${Tx('AI – max. správ v prvom (bootstrap) rozbore')}
          <input type="number" min="1" data-set="cases.ai_member_cap" value="${s.case_ai_member_cap||30}" style="width:100%;${inp};margin-top:4px"></label>
        <label style="flex:1;min-width:190px;font-size:12px;color:var(--ink-3)">${Tx('AI – max. nových správ na inkrement')}
          <input type="number" min="1" data-set="cases.ai_new_cap" value="${s.case_ai_new_cap||50}" style="width:100%;${inp};margin-top:4px"></label>
      </div>
      <label style="display:block;margin-top:10px;font-size:12px;color:var(--ink-3)">${Tx('Ďalšie freemail domény (medzerou — pri nich = prípad podľa odosielateľa, nie domény)')}
        <input data-set="cases.freemail_domains" value="${esc(s.case_freemail||'')}" placeholder="${Tx('gmail/yahoo/seznam… sú zabudované; sem pridaj ďalšie')}" style="width:100%;${inp};margin-top:4px"></label>
    </div>
    <div class="case-card" style="max-width:680px">
      <div class="c-title" style="margin-bottom:12px">${Tx('⏱ Automatické sťahovanie pošty')}</div>
      <div style="display:flex;gap:16px;flex-wrap:wrap">
        <label style="flex:1;min-width:190px;font-size:12px;color:var(--ink-3)">${Tx('Auto-sťahovanie pošty (min, 0=vyp)')}
          <input type="number" min="0" data-set="auto.fetch_interval_min" value="${s.fetch_interval_min||0}" style="width:100%;${inp};margin-top:4px"></label>
        <label style="flex:1;min-width:190px;font-size:12px;color:var(--ink-3)">${Tx('Auto-synchronizácia (min, 0=vyp)')}
          <input type="number" min="0" data-set="auto.sync_interval_min" value="${s.sync_interval_min||0}" style="width:100%;${inp};margin-top:4px"></label>
      </div>
    </div>
    <div class="case-card" style="max-width:680px;margin-top:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🔔 Upozornenia')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Po každom stiahnutí/synchronizácii pošty: Telegram správa za sledovaný prípad s novou vyžadovanou akciou (odpovedať/úloha/udalosť z AI analýzy) alebo s novou neprečítanou správou (informačné prípady); otvorené akcie sa pripomínajú.')}</div>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
        <input type="checkbox" data-set="notify.enabled" ${s.notify_enabled?'checked':''}>
        <span>${Tx('Telegram upozornenia na prípady')}</span>
      </label>
      <label style="display:block;margin-top:6px;font-size:12px;color:var(--ink-3)">${Tx('Telegram chat_id (prázdne = prvý povolený z access.json Telegram kanála)')}
        <input data-set="notify.telegram_chat_id" value="${esc(s.notify_chat_id||'')}" placeholder="${Tx('napr. 123456789')}" style="width:100%;${inp};margin-top:4px"></label>
      <label style="display:block;margin-top:6px;font-size:12px;color:var(--ink-3)">${Tx('Pripomienka otvorených akcií (hodiny, 0 = vypnuté)')}
        <input type="number" min="0" data-set="notify.remind_hours" value="${s.notify_remind_hours??24}" style="width:100%;${inp};margin-top:4px"></label>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0;margin-top:4px">
        <input type="checkbox" data-set="notify.claude_buttons" ${s.notify_claude_buttons?'checked':''}>
        <span>${Tx('Tlačidlá „🔎 Preskúmať prípad“ pod Telegram správou (signál pre Claude Code)')}</span>
      </label>
    </div>

    <div class="case-card" style="max-width:680px;margin-top:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('⭐ Google recenzie → návrh odpovede')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Upozornenie z Firemného profilu („Používateľ X napísal recenziu…“) sa po každom stiahnutí pošty spracuje samo: 4–5★ poďakovanie (pri texte recenzie krátku odpoveď napíše AI, inak šablóna), 1–3★ ospravedlnenie s kontaktom. E-mail s recenziou, návrhom odpovede a odkazom na tlačidlo „Odpovedať“ ide na adresu nižšie, kópia na účet, kam upozornenie prišlo. Akcia prípadu sa uzavrie, príde Telegram správa. Dokumentácia: docs/REVIEWS-RULE.md')}</div>
      ${(()=>{const r=s.reviews||{};return `
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
        <input type="checkbox" data-set="reviews.enabled" ${r.enabled==='1'?'checked':''}>
        <span>${Tx('Pravidlo zapnuté')}</span>
      </label>
      <div style="display:flex;gap:16px;flex-wrap:wrap">
        <label style="flex:2;min-width:220px;font-size:12px;color:var(--ink-3)">${Tx('Adresa pre návrhy odpovedí (obchodné oddelenie)')}
          <input data-set="reviews.to_addr" value="${esc(r.to_addr||'')}" placeholder="${Tx('napr. obchod@example.com')}" style="width:100%;${inp};margin-top:4px"></label>
        <label style="flex:1;min-width:160px;font-size:12px;color:var(--ink-3)">${Tx('Režim')}
          <select data-set="reviews.mode" style="width:100%;${inp};margin-top:4px">
            <option value="auto" ${r.mode==='auto'?'selected':''}>${Tx('auto — odoslať hneď')}</option>
            <option value="propose" ${r.mode==='propose'?'selected':''}>${Tx('návrh — len Telegram, potvrdíš')}</option>
          </select></label>
        <label style="flex:1;min-width:140px;font-size:12px;color:var(--ink-3)">${Tx('Spracovať recenzie mladšie než (dní)')}
          <input type="number" min="1" data-set="reviews.max_age_days" value="${r.max_age_days||30}" style="width:100%;${inp};margin-top:4px"></label>
      </div>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0;margin-top:6px">
        <input type="checkbox" data-set="reviews.cc_self" ${r.cc_self==='1'?'checked':''}>
        <span>${Tx('Kópia každého odoslaného mailu na adresu účtu, kam upozornenie prišlo (kontrola)')}</span>
      </label>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0">
        <input type="checkbox" data-set="reviews.ai" ${r.ai==='1'?'checked':''}>
        <span>${Tx('Pri recenzii s textom skúsiť AI odpoveď (inak vždy šablóna)')}</span>
      </label>`;})()}
    </div>

    <div class="case-card" style="max-width:680px">
      <div class="c-title" style="margin-bottom:6px">${Tx('✦ Povolené nástroje pre AI chat nad správou')}</div>
      <div class="c-sub" style="margin-bottom:10px;color:var(--ink-3);font-size:12px">
        ${Tx('E-mail je <b>nedôveryhodný obsah</b> (prompt-injection). Bash/Write/Edit sa nikdy nepovolia. Default: len <b>Read</b> obmedzený na prílohy danej správy.')}
      </div>
      ${(()=>{const mt=(typeof SETTINGS!=='undefined'&&SETTINGS.mailchat_tools)||{read:true};
        const ms=(typeof SETTINGS!=='undefined'&&SETTINGS.mailchat_strop)||null;   // Komunikácia v2 krok 3: strop od správcu (vynucuje server)
        const T=[['read',Tx('📄 Read — čítať prílohy tejto správy (obmedzené na jej adresár)')],
                 ['grep',Tx('🔎 Grep — hľadať v prílohách')],
                 ['glob',Tx('🗂️ Glob — vypísať súbory príloh')],
                 ['websearch',Tx('🌐 WebSearch — vyhľadávať na webe')],
                 ['webfetch',Tx('🔗 WebFetch — načítať URL z webu')]];
        return T.map(([k,lbl])=>{const nad=!!ms&&!ms[k];
          return `<label style="display:flex;gap:8px;align-items:center;font-size:13px;margin:6px 0${nad?';color:var(--ink-3)':''}">
          <input type="checkbox" data-set="mailchat.tool.${k}" ${mt[k]&&!nad?'checked':''} ${nad?'disabled':''}> ${lbl}${nad?` <small>${Tx('· povoľuje správca v menu Komunikácia')}</small>`:''}</label>`;}).join('');})()}
    </div>
  `;
}

async function validateCore(){
  const cp = (($('#corePath')||{}).value) || '';
  const el = $('#coreStatus'); if(el){ el.textContent=Tx('overujem…'); el.style.color='var(--ink-3)'; }
  const res = await fetch('/api/validate_core',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({core_path:cp})}).then(r=>r.json()).catch(()=>null);
  if(el){
    if(res && res.valid){ el.textContent=Tx('✓ platný core')+(res.remote?' ('+res.remote+')':''); el.style.color='var(--p-info)'; }
    else { el.textContent='✗ '+((res&&res.error)||Tx('neplatný')); el.style.color='var(--p-crit)'; }
  }
}

async function saveSettings(){
  const updates = {};
  $$('[data-set]').forEach(el=>{
    updates[el.dataset.set] = (el.type==='checkbox') ? (el.checked?'1':'0') : el.value;
  });
  const res = await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({updates})}).then(r=>r.json()).catch(()=>null);
  if(res && res.ok){ toast(Tx('✓ Nastavenia uložené')); setTimeout(()=>location.reload(), 600); }
  else toast(Tx('⚠️ Uloženie zlyhalo'));
}

/* ---------- IMAP účty (CRUD) ---------- */
const _AINP='box-sizing:border-box;padding:8px 10px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;width:100%';
async function loadAccounts(){
  const box=document.getElementById('acctList'); if(!box) return;
  const d=await fetch('/api/accounts').then(r=>r.json()).catch(()=>null);
  if(!d||!d.ok){ box.innerHTML=`<span style="color:var(--p-crit)">${Tx('nepodarilo sa načítať účty')}</span>`; return; }
  window._ACCTS=d.accounts||[];
  if(!window._ACCTS.length){ box.innerHTML=Tx('Žiadne účty — pridaj nový nižšie.'); return; }
  box.innerHTML=window._ACCTS.map(a=>`
    <div style="display:flex;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--line);flex-wrap:wrap">
      <span style="flex:1;min-width:180px"><b style="color:var(--ink-2)">${esc(a.email)}</b>
        <small style="display:block;color:var(--ink-3)">${esc(a.imap_host)}:${a.imap_port} · ${a.has_secret?Tx('🔑 heslo uložené'):Tx('⚠️ bez hesla')}</small></span>
      <button class="btn btn-ghost btn-sm" data-act="acct-test" data-id="${esc(a.id)}">Test</button>
      <button class="btn btn-ghost btn-sm" data-act="acct-edit" data-id="${esc(a.id)}">${Tx('Upraviť')}</button>
      <button class="btn btn-ghost btn-sm" data-act="acct-del" data-id="${esc(a.id)}">${Tx('Zmazať')}</button>
      <span class="acct-status" data-for="${esc(a.id)}" style="font-size:12px;width:100%"></span>
    </div>`).join('');
}
function showAcctForm(a){
  const f=document.getElementById('acctForm'); if(!f) return;
  const isEdit=!!a;
  const v=a||{id:'',email:'',kind:'gmail',imap_host:'imap.gmail.com',imap_port:993,smtp_host:'smtp.gmail.com',smtp_port:587,has_secret:false};
  f.innerHTML=`
    <div style="margin-top:12px;padding:12px;border:1px solid var(--line);border-radius:10px;background:var(--surface-2)">
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)">${Tx('Id účtu (krátky kód)')}
          <input id="af-id" value="${esc(v.id)}" ${isEdit?'readonly':''} placeholder="${Tx('napr. moj-gmail')}" style="${_AINP};margin-top:3px"></label>
        <label style="flex:1;min-width:180px;font-size:12px;color:var(--ink-3)">${Tx('E-mail')}
          <input id="af-email" value="${esc(v.email)}" placeholder="${Tx('ty@gmail.com')}" style="${_AINP};margin-top:3px"></label>
        <label style="min-width:120px;font-size:12px;color:var(--ink-3)">${Tx('Typ')}
          <select id="af-kind" style="${_AINP};margin-top:3px">
            <option value="gmail" ${v.kind==='gmail'?'selected':''}>Gmail</option>
            <option value="imap" ${v.kind!=='gmail'?'selected':''}>${Tx('Iný IMAP')}</option>
          </select></label>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:8px">
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)">IMAP host
          <input id="af-imaph" value="${esc(v.imap_host)}" style="${_AINP};margin-top:3px"></label>
        <label style="min-width:90px;font-size:12px;color:var(--ink-3)">IMAP port
          <input id="af-imapp" type="number" value="${v.imap_port}" style="${_AINP};margin-top:3px"></label>
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)">SMTP host
          <input id="af-smtph" value="${esc(v.smtp_host)}" style="${_AINP};margin-top:3px"></label>
        <label style="min-width:90px;font-size:12px;color:var(--ink-3)">SMTP port
          <input id="af-smtpp" type="number" value="${v.smtp_port}" style="${_AINP};margin-top:3px"></label>
      </div>
      <label style="display:block;margin-top:8px;font-size:12px;color:var(--ink-3)">App Password ${isEdit?`<small>${Tx('(prázdne = nechať pôvodné)')}</small>`:''}
        <input id="af-secret" type="password" autocomplete="new-password" placeholder="${isEdit&&v.has_secret?Tx('•••••••• (uložené)'):Tx('16-znakový App Password')}" style="${_AINP};margin-top:3px"></label>
      <div id="af-guide" style="margin-top:8px;font-size:12px;color:var(--ink-3)"></div>
      <div style="display:flex;gap:8px;margin-top:12px;align-items:center;flex-wrap:wrap">
        <button class="btn btn-primary btn-sm" data-act="acct-save">${Tx('✓ Uložiť účet')}</button>
        <button class="btn btn-ghost btn-sm" data-act="acct-testform">${Tx('Otestovať pripojenie')}</button>
        <button class="btn btn-ghost btn-sm" data-act="acct-cancel">${Tx('Zrušiť')}</button>
        <span id="af-status" style="font-size:12px"></span>
      </div>
    </div>`;
  acctPreset(true);
}
function acctPreset(noOverwrite){
  const k=(document.getElementById('af-kind')||{}).value;
  const g=document.getElementById('af-guide');
  if(k==='gmail'){
    if(!noOverwrite){
      document.getElementById('af-imaph').value='imap.gmail.com';
      document.getElementById('af-imapp').value=993;
      document.getElementById('af-smtph').value='smtp.gmail.com';
      document.getElementById('af-smtpp').value=587;
    }
    if(g) g.innerHTML=Tx('Gmail vyžaduje <b>App Password</b> (nie bežné heslo): zapni 2-krokové overenie, potom ')+
      '<a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener" style="color:var(--p-info)">myaccount.google.com/apppasswords</a>'+
      Tx(' → vytvor heslo pre „Mail" → vlož sem (16 znakov).');
  } else if(g){ g.innerHTML=Tx('Zadaj IMAP/SMTP host a port od svojho poskytovateľa + heslo (alebo App Password).'); }
}
function _acctForm(){
  const g=id=>(document.getElementById(id)||{}).value;
  return {id:g('af-id'),email:g('af-email'),kind:g('af-kind'),imap_host:g('af-imaph'),
    imap_port:g('af-imapp'),smtp_host:g('af-smtph'),smtp_port:g('af-smtpp'),secret:g('af-secret')};
}
function _afStatus(t,c){ const s=document.getElementById('af-status'); if(s){s.textContent=t;s.style.color=c||'var(--ink-3)';} }
async function saveAccount(){
  _afStatus(Tx('ukladám…'));
  const r=await fetch('/api/accounts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(_acctForm())}).then(r=>r.json()).catch(()=>null);
  if(r&&r.ok){ toast(Tx('✓ Účet uložený')); const f=document.getElementById('acctForm'); if(f)f.innerHTML=''; loadAccounts(); }
  else _afStatus('✗ '+((r&&r.error)||Tx('zlyhalo')),'var(--p-crit)');
}
async function testAccountForm(){
  _afStatus(Tx('testujem pripojenie… (môže pár sekúnd)'));
  const r=await fetch('/api/accounts/test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(_acctForm())}).then(r=>r.json()).catch(()=>null);
  if(r&&r.ok) _afStatus(Tx('✓ pripojenie OK'),'var(--p-info)');
  else _afStatus('✗ '+((r&&r.error)||Tx('zlyhalo')),'var(--p-crit)');
}
async function testAccountRow(id){
  const s=document.querySelector('.acct-status[data-for="'+(window.CSS&&CSS.escape?CSS.escape(id):id)+'"]');
  if(s){s.textContent=Tx('testujem…');s.style.color='var(--ink-3)';}
  const r=await fetch('/api/accounts/test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})}).then(r=>r.json()).catch(()=>null);
  if(s){ if(r&&r.ok){s.textContent=Tx('✓ pripojenie OK');s.style.color='var(--p-info)';} else {s.textContent='✗ '+((r&&r.error)||Tx('zlyhalo'));s.style.color='var(--p-crit)';} }
}
async function deleteAccount(id){
  if(!confirm(Tx('Naozaj zmazať účet „')+id+Tx('"? Zmaže sa aj uložené heslo. Stiahnutá pošta v zozname ostáva.'))) return;
  const r=await fetch('/api/accounts/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})}).then(r=>r.json()).catch(()=>null);
  if(r&&r.ok){ toast(Tx('✓ Účet zmazaný')); loadAccounts(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
}
function editAccount(id){ const a=(window._ACCTS||[]).find(x=>x.id===id); if(a) showAcctForm(a); }
