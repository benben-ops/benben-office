/* Centrála – vlastná položka v menu a jeden jasný stav navrchu karty (19. 11. 2026). Len správca.
   Pohľad „centrala“ kreslí tú istú kartu ako doteraz Nastavenia (ui/centrala.js, rozhranie GET/POST /api/centrala) – tu je len cesta
   k nej: položka ľavého menu, samostatný pohľad a krátky odkaz v Nastaveniach. Nesprávca položku nevidí a priamy odkaz mu ukáže len
   vetu, že časť je pre správcu (služba mu údaje nevydá – 403).
   Zapojenie v ui/app.js (2 riadky): CentralaPohlad.navItem() v renderRail, CentralaPohlad.view()/mount() v renderCenter;
   v ui/app_nastavenia.js: CentralaPohlad.settingsLink() namiesto celej karty.
   zhrnutie(d) = stav navrchu karty z poľa d.zhrnutie (src/modules/centrala_zhrnutie.py): jedna veta, čo zostáva, čím sa centrála líši
   od AI motora. Bez štýlov v kóde (triedy .cen-zhr* a .cen-odkaz* v styles.css). */
(function(){
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const C = { admin: null };   // null = ešte nezistené
  const HLAVA = `<div class="view-head"><div><h1>${Tx('🛰 Centrála')}</h1><div class="sub">${Tx('Stály asistent správcu s vlastným robotom na Telegrame – stav, zapnutie a kto robí čo.')}</div></div></div>`;
  const ODKAZ = `<div class="case-card cen-odkaz"><div class="cen-odkaz-r"><span>${Tx('<b>🛰 Centrála</b> má vlastnú položku v menu.')}</span>`
    + `<button class="btn btn-ghost cen-odkaz-b" data-view="centrala">${Tx('Otvoriť Centrálu')}</button></div></div>`;

  function navItem(){ return C.admin ? { id: 'centrala', ic: '🛰', label: Tx('Centrála'), count: '', title: Tx('Stály asistent správcu – stav a zapnutie (len správca)') } : null; }
  function view(){ return '<div id="cenPohlad">' + HLAVA + `<div class="cen-note">${Tx('Načítavam…')}</div></div>`; }
  function settingsLink(){ return '<div id="centralaLinkBox">' + (C.admin ? ODKAZ : '') + '</div>'; }

  /* Čistá logika (test): HTML stavu navrchu karty; bez údaju zo služby = nič (karta ukáže pôvodné riadky). */
  function zhrnutie(d){
    const z = d && d.zhrnutie;
    if (!z || !z.veta) return '';
    return `<div class="cen-zhr cen-zhr-${e(z.ton || 'neviem')}"><div class="cen-zhr-veta">${e(z.veta)}</div>`
      + (z.dalej ? `<div class="cen-zhr-dalej">${e(z.dalej)}</div>` : '')
      + (z.vysvetlenie ? `<div class="cen-note">${e(z.vysvetlenie)}</div>` : '') + '</div>';
  }

  async function whoami(){
    const d = await fetch('/api/auth/me').then(r => r.json()).catch(() => null);
    C.admin = !!(d && d.user && d.user.role === 'admin');
    if (C.admin && typeof renderRail === 'function') { try { renderRail(); } catch (x) { /* menu sa doplní pri najbližšom prekreslení */ } }
    const box = document.getElementById('centralaLinkBox');
    if (box && C.admin) box.innerHTML = ODKAZ;
  }
  async function mount(){
    if (C.admin === null) await whoami();
    const root = document.getElementById('cenPohlad'); if (!root) return;
    if (!C.admin) { root.innerHTML = HLAVA + `<div class="cen-note">${Tx('Túto časť vidí len správca.')}</div>`; return; }
    root.innerHTML = HLAVA + `<div id="centralaBox"><div class="cen-note">${Tx('Načítavam…')}</div></div>`;
    if (window.Centrala) Centrala.mount();
  }

  if (typeof document !== 'undefined' && typeof fetch === 'function') whoami();
  const api = { navItem, view, mount, settingsLink, zhrnutie, state: C };
  if (typeof window !== 'undefined') window.CentralaPohlad = api;
  if (typeof module !== 'undefined') module.exports = api;
})();
