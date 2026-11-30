/* ============================================================
   V6 F22 (8. 11. 2026) — Nastavenia › Používatelia (admin): zoznam + zmazať používateľa
   Dôvod: IMAP účty sú viazané na používateľa a admin cudzí účet v Nastaveniach nevidí (test-example-org).
   Zmazanie používateľa odstráni aj jeho účty a uložené heslá; pošta, prípady a úlohy ostávajú.
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: esc, toast, loadAccounts.
   ============================================================ */
(function(){
  async function load(){
    const box = document.getElementById('usersBox'); if(!box) return;
    const d = await fetch('/api/admin/users').then(r=>r.ok?r.json():null).catch(()=>null);
    if(!d || !d.ok){ box.innerHTML=''; return; }   // nie admin → sekcia sa nezobrazí
    const rows = (d.users||[]).map(u=>{
      const me = u.id===d.me;
      const accs = (u.account_ids||[]).map(esc).join(', ') || '—';
      return `<div style="display:flex;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--line);flex-wrap:wrap">
        <span style="flex:1;min-width:200px"><b style="color:var(--ink-2)">${esc(u.name||u.email)}</b>${u.role==='admin'?` <small title="${Tx('Typ účtu: správca (smie spravovať systém)')}">${Tx('· správca')}</small>`:''}${me?` <small>${Tx('· ty')}</small>`:''}
          <small style="display:block;color:var(--ink-3)">${Tx('${esc(u.email)} · ${1} · účty: ${accs} · maily: ${u.emails} · moduly: ${u.modules}', {'esc(u.email)': esc(u.email), 1: u.has_password?Tx('heslo nastavené'):Tx('bez hesla (pozvánka)'), accs: accs, 'u.emails': u.emails, 'u.modules': u.modules})}</small></span>
        ${me?'':`<button class="btn btn-ghost btn-sm" data-user-del="${u.id}" data-user-label="${esc(u.email)}" data-user-accs="${(u.account_ids||[]).length}">${Tx('Zmazať')}</button>`}
      </div>`;
    }).join('');
    box.innerHTML = `
      <div class="case-card" style="max-width:680px;margin-bottom:16px">
        <div class="c-title" style="margin-bottom:4px">${Tx('👥 Používatelia (admin)')}</div>
        <div class="c-sub" style="margin-bottom:6px">${Tx('Zmazanie používateľa odstráni aj jeho IMAP účty a uložené heslá; pošta, prípady a úlohy v databáze ostávajú. Seba ani posledného admina zmazať nemožno.')}</div>
        ${rows || `<div style="color:var(--ink-3);font-size:13px">${Tx('žiadni používatelia')}</div>`}
      </div>`;
  }
  async function del(id, label, accs){
    const msg = Tx('Zmazať používateľa ${label}?', {label: label}) + (accs>0 ? '\n' + Tx('Zmažú sa aj jeho IMAP účty (${accs}) a uložené heslá. Pošta v databáze ostane.', {accs: accs}) : '');
    if(!confirm(msg)) return;
    const r = await fetch('/api/admin/users/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:id})}).then(r=>r.json()).catch(()=>null);
    if(r && r.ok){ toast(Tx('✓ Používateľ zmazaný')); await load(); if(typeof loadAccounts==='function') loadAccounts(); }
    else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  document.addEventListener('click', e=>{
    const b = e.target.closest('[data-user-del]'); if(!b) return;
    del(parseInt(b.dataset.userDel,10), b.dataset.userLabel, parseInt(b.dataset.userAccs||'0',10));
  });
  window.Users = { mount: load };
})();
