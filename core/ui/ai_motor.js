/* AI motor (17. 11. 2026) — Nastavenia › AI motor (len správca): stav programu Claude, prihlásenie odkazom a kódom, skúška, odhlásenie.
   Rozhranie: GET/POST /api/ai_motor (src/api/routes_ai_motor.py). Sekcia sa zobrazí len keď ju inštalácia zapla (ai.motor_ui).
   Režim (18. 11. 2026): st.rezim 'len_stav' = beží centrála alebo sa to nedá zistiť → server nespúšťa program claude, Prihlásiť/Odhlásiť sa
   neponúkajú (server ich odmietne kódom 409); 'plny' = všetko ako doteraz. Skúška ostáva v oboch režimoch.
   Spôsob platby (19. 11. 2026, st.platba zo src/modules/ai_motor_platba.py): riadok „Motor beží na“, prepínač s potvrdením druhým ťuknutím,
   pole kľúča API (typ heslo; kľúč sa zo servera nikdy nevracia), stav kľúča. Pri vypnutej sekcii (st.enabled = false) ostáva len
   zobrazenie spôsobu platby s vetou, prečo sa tu nedá meniť – žiadne tlačidlo.
   Bez štýlov v kóde (triedy .aim* v styles.css), bez okien s otázkou; globály z app.js: esc, toast. */
(function(){
  let st = null, busy = false;
  const post = (body) => fetch('/api/ai_motor',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()).catch(()=>({ok:false,error:Tx('bez spojenia')}));
  async function load(){
    const box = document.getElementById('aiMotorBox'); if(!box) return;
    st = await fetch('/api/ai_motor').then(r=>r.ok?r.json():null).catch(()=>null);
    if(!st || !st.ok){ box.innerHTML=''; return; }                  // nie správca alebo bez spojenia → sekcia sa nezobrazí
    if(!st.enabled){ box.innerHTML = st.platba ? lenZobrazenie() : ''; return; }   // vypnuté → len zobrazenie spôsobu platby
    draw(box);
  }
  /* Spôsob platby – spoločné časti. Text stavu kľúča a chyby prichádza zo služby a nikdy neobsahuje kľúč. */
  const NA = { prihlasenie: Tx('predplatnom (prihlásenie účtom)'), kluc: Tx('kľúči API (platba podľa spotreby)') };
  function platbaRiadky(p){
    const na = NA[p.sposob] ? '<b>'+NA[p.sposob]+'</b>' : `<span class="aim-no">${Tx('nezistené')}</span>`;
    const k = p.kluc || {};
    return `<dt>${Tx('Motor beží na')}</dt><dd>${na}${p.chyba?' · <span class="aim-no">'+esc(p.chyba)+'</span>':''}</dd><dt>${Tx('Kľúč API')}</dt><dd>${k.ulozeny?`<span class="aim-ok">${Tx('uložený')}</span>`:k.je_subor?`<span class="aim-no">${Tx('nepoužiteľný')}</span>`:Tx('neuložený')} · ${esc(k.text||'')}</dd>`;
  }
  function lenZobrazenie(){
    const p = st.platba;
    return `<div class="case-card aim">
      <div class="c-title">${Tx('🤖 AI motor (správca)')}</div>
      <div class="c-sub">${Tx('Program Claude, ktorý pre túto inštaláciu hodnotí poštu a píše návrhy odpovedí.')}</div>
      <dl class="aim-rows">${platbaRiadky(p)}</dl>
      <div class="aim-note">${esc(p.rozdiel||'')}</div>
      <div class="aim-note">${esc(p.preco_nie||'')}</div>
    </div>`;
  }
  function platbaOvladanie(p){
    const k = p.kluc || {}, ina = p.sposob === 'kluc' ? 'prihlasenie' : 'kluc';
    const prepni = p.sposob === 'kluc' ? Tx('Prepnúť na predplatné (prihlásenie účtom)') : Tx('Prepnúť na kľúč API (platba podľa spotreby)');
    const daSa = ina === 'prihlasenie' || k.ulozeny;
    return `<div class="aim-platba">
      <div class="aim-note">${esc(p.rozdiel||'')}</div>
      ${p.v_prostredi_sluzby ? `<div class="aim-note">${Tx('Služba má kľúč API aj vo vlastnom prostredí; motoru sa z neho neodovzdáva – platí len spôsob zvolený tu.')}</div>` : ''}
      <div class="aim-acts">${daSa ? `<button class="btn btn-ghost" data-aim="platba_nastav" data-sposob="${ina}" data-text="${esc(prepni)}">${esc(prepni)}</button>` : ''}</div>
      ${daSa ? '' : `<div class="aim-note">${Tx('Na kľúč API sa dá prepnúť až po uložení kľúča.')}</div>`}
      <div class="aim-kluc"><input id="aimKluc" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="${Tx('kľúč API z konzoly výrobcu')}" aria-label="${Tx('Kľúč API')}">
        <div class="aim-acts"><button class="btn btn-ghost" data-aim="kluc_uloz"${k.je_subor?' data-nahradit="1"':''} data-text="${k.je_subor?Tx('Nahradiť kľúč'):Tx('Uložiť kľúč', null, 'ui_nastavenia_ai_motor')}">${k.je_subor?Tx('Nahradiť kľúč'):Tx('Uložiť kľúč', null, 'ui_nastavenia_ai_motor')}</button>
        ${k.je_subor && p.sposob === 'prihlasenie' ? `<button class="btn btn-ghost" data-aim="kluc_odstran" data-text="${Tx('Odstrániť kľúč')}">${Tx('Odstrániť kľúč')}</button>` : ''}</div></div>
      <div class="aim-note">${Tx('Kľúč sa uloží do súboru s právami 600. Nikde sa nezobrazí, nevracia sa na obrazovku a nezapíše sa do záznamov. Zmena spôsobu platby sa do záznamu zapíše.${1}', {1: k.je_subor && p.sposob === 'kluc' ? Tx(' Odstrániť sa dá až po prepnutí na predplatné.') : ''})}</div>
    </div>`;
  }
  function draw(box, vysledok){
    const stav = st.rezim === 'len_stav';
    const prihl = stav ? esc(st.ucet||'') : st.logged_in ? `<span class="aim-ok">${Tx('prihlásený')}</span>` : `<span class="aim-no">${Tx('neprihlásený')}</span>`;
    const verzia = st.version ? esc(st.version) : (stav ? Tx('verzia: nezistená bez spustenia') : '');
    const inst = st.installed ? `<span class="aim-ok">${Tx('nainštalovaný')}</span>`+(verzia?' · '+verzia:'') : `<span class="aim-no">${Tx('nenainštalovaný')}</span>`;
    const pb = st.posledny_beh;
    const beh = pb ? esc(new Date(pb.ts*1000).toLocaleString(I18N.loc))+' · '+(pb.ok?`<span class="aim-ok">${Tx('úspešný')}</span>`:`<span class="aim-no">${Tx('neúspešný')}</span>`)+' · '+esc(pb.zdroj||'') : Tx('bez záznamu (triedenie pošty čas behu nezapisuje)');
    const rezim = stav ? `<span class="aim-mode aim-mode-stav">${Tx('len stav – beží centrála')}</span>` : `<span class="aim-mode aim-mode-plny">${Tx('plný režim')}</span>`;
    const preco = stav ? `<div class="aim-note">${Tx('Na tomto počítači beží centrála; prihlásenie a odhlásenie programu by ju odpojilo – dostupné, keď centrála nebeží. Zistené: ${1}.', {1: esc(st.rezim_dovod||'')})}</div>` : '';
    const login = st.login_pending ? `<div class="aim-login">
        <div><b>1.</b> ${Tx('Otvor prihlásenie a prihlás sa svojím účtom Claude:')}</div>
        <a href="${esc(st.login_url)}" target="_blank" rel="noopener">${Tx('Otvoriť prihlásenie Claude ↗')}</a>
        <div><b>2.</b> ${Tx('Stránka ti ukáže kód. Vlož ho sem:')}</div>
        <input id="aimCode" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="${Tx('kód z prihlasovacej stránky')}" aria-label="${Tx('Kód z prihlasovacej stránky')}">
        <div class="aim-acts"><button class="btn btn-primary" data-aim="login_code">${Tx('Dokončiť prihlásenie')}</button><button class="btn btn-ghost" data-aim="login_cancel">${Tx('Zrušiť')}</button></div>
        <div class="aim-note">${Tx('Kód sa nikam neukladá. Rozrobené prihlásenie samo skončí po 10 minútach.')}</div></div>` : '';
    box.innerHTML = `<div class="case-card aim">
      <div class="c-title">${Tx('🤖 AI motor (správca)')}</div>
      <div class="c-sub">${Tx('Program Claude, ktorý pre túto inštaláciu hodnotí poštu a píše návrhy odpovedí. Prihlasuje sa účtom človeka.')}</div>
      <dl class="aim-rows"><dt>${Tx('Režim')}</dt><dd>${rezim}</dd><dt>Program</dt><dd>${inst}</dd><dt>${Tx('Účet')}</dt><dd>${prihl}${st.method&&st.logged_in?' · '+esc(st.method):''}</dd><dt>${Tx('Príkaz motora')}</dt><dd>${esc(st.engine||'—')}</dd><dt>Model</dt><dd>${esc(st.model||'—')}</dd>${st.platba?platbaRiadky(st.platba):''}<dt>${Tx('Posledný beh')}</dt><dd>${beh}</dd>${vysledok?`<dt>${Tx('Skúška')}</dt><dd>${vysledok}</dd>`:''}</dl>
      <div class="aim-acts">
        ${!stav && st.installed && !st.logged_in && !st.login_pending ? `<button class="btn btn-primary" data-aim="login_start">${Tx('Prihlásiť')}</button>` : ''}
        ${st.installed ? `<button class="btn btn-ghost" data-aim="test">${Tx('Skúška motora')}</button>` : ''}
        ${!stav && st.logged_in ? `<button class="btn btn-ghost" data-aim="logout">${Tx('Odhlásiť')}</button>` : ''}
        <button class="btn btn-ghost" data-aim="refresh">${Tx('Obnoviť stav')}</button>
      </div>${preco}${stav?'':login}
      ${st.platba ? platbaOvladanie(st.platba) : ''}
      <div class="aim-note">${st.platba && st.platba.sposob === 'kluc' ? Tx('Motor beží na kľúči API; prihlásenie účtom používa len centrála a spravuje sa v Nastavenia › Centrála.') : Tx('Prihlásenie je spoločné s centrálou; spravuje sa v Nastavenia › Centrála.')}</div>
      <div class="aim-note">${Tx('Záloha cez terminál na stroji inštalácie: <code>tmux new -s ai</code>')} → <code>claude</code> → <code>${Tx('/login</code> → po prihlásení <code>/exit')}</code> → <code>exit</code>.</div>
    </div>`;
  }
  async function act(a, btn){
    const box = document.getElementById('aiMotorBox'); if(!box || busy) return;
    if(a==='refresh'){ toast(Tx('Zisťujem stav…')); return load(); }
    if(a==='logout' && !btn.dataset.sure){ btn.dataset.sure='1'; btn.textContent=Tx('Naozaj odhlásiť?'); setTimeout(()=>{ delete btn.dataset.sure; btn.textContent=Tx('Odhlásiť'); },3000); return; }
    const POTVRD = { platba_nastav:Tx('Naozaj zmeniť spôsob platby?'), kluc_odstran:Tx('Naozaj odstrániť kľúč?'), kluc_uloz:Tx('Naozaj nahradiť uložený kľúč?') };
    if(POTVRD[a] && (a!=='kluc_uloz' || btn.dataset.nahradit) && !btn.dataset.sure){ btn.dataset.sure='1'; btn.textContent=POTVRD[a]; setTimeout(()=>{ delete btn.dataset.sure; btn.textContent=btn.dataset.text; },3000); return; }
    const body = {action:a};
    if(a==='platba_nastav') body.sposob = btn.dataset.sposob;
    if(a==='kluc_uloz'){ const i=document.getElementById('aimKluc'); body.hodnota=(i&&i.value||'').trim(); if(i) i.value=''; body.nahradit=!!btn.dataset.nahradit; if(!body.hodnota){ toast(Tx('Vlož kľúč API')); return; } }
    if(a==='login_code'){ const i=document.getElementById('aimCode'); body.code=(i&&i.value||'').trim(); if(!body.code){ toast(Tx('Vlož kód z prihlasovacej stránky')); return; } }
    busy = true; toast(a==='test'?Tx('Pýtam sa motora… (môže trvať)'):Tx('Pracujem…'));
    const r = await post(body); busy = false;
    if(a==='test'){ await load(); if(!st || !st.enabled) return; const cim = r.sposob_nazov ? Tx(' · skúška bežala na ')+esc(r.sposob_nazov) : ''; draw(box, (r.ok ? `<span class="aim-ok">${Tx('odpovedal')}</span> `+Tx('„${odpoved}“ za ${s} s', {odpoved: esc(r.answer||''), s: Math.round((r.ms||0)/100)/10}) : `<span class="aim-no">${Tx('neodpovedal')}</span> · `+esc(r.error||''))+cim); return; }
    if(!r.ok) toast('⚠️ '+(r.error||Tx('zlyhalo')), 6); else toast(a==='login_code'?Tx('✓ Prihlásené'):a==='logout'?Tx('Odhlásené'):a==='platba_nastav'?Tx('✓ Spôsob platby zmenený'):r.vystup?'✓ '+r.vystup:'✓');
    await load();
  }
  document.addEventListener('click', e=>{ const b = e.target.closest('[data-aim]'); if(b) act(b.dataset.aim, b); });
  window.AiMotor = { mount: load };
})();
