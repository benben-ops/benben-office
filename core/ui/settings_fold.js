/* ui/settings_fold.js — F3 firewall / UX (11. 11. 2026, Bohuslav: „Nastavenia obsahujú veľmi dlhé rozbalené sekcie, neprehľadné"):
   sekcie Nastavení (každá .case-card s nadpisom .c-title) sú predvolene ZBALENÉ — vidno len nadpis, klik rozbalí/zbalí.
   Stav rozbalenia per sekcia v localStorage (kľúč v6.settings.open = JSON zoznam názvov bez čísel). Obsah sekcií sa nemení,
   skryté polia [data-set] ostávajú v DOM → „✓ Uložiť" ukladá všetko ako doteraz. Bez zásahu do app.js: MutationObserver
   nad #center sleduje, kedy je view 'settings' (globál state z app.js) a nové karty (moduly vkladajú karty asynchrónne). */
(function(){
  const KEY = 'v6.settings.open', CLS = 'sf-fold';
  let OPEN = new Set();
  try { OPEN = new Set(JSON.parse(localStorage.getItem(KEY) || '[]')); } catch (e) { OPEN = new Set(); }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(Array.from(OPEN))); } catch (e) {} };
  const keyOf = t => (t.textContent || '').replace(/[0-9]+/g, '').replace(/\s+/g, ' ').trim().slice(0, 40);
  const isSettings = () => (typeof state !== 'undefined' && state && state.view === 'settings');
  const center = () => document.getElementById('center');

  if (!document.getElementById('settingsFoldCss')) {
    const st = document.createElement('style'); st.id = 'settingsFoldCss';
    st.textContent = `#center.${CLS} .sf-card > .c-title:first-child { cursor:pointer; user-select:none; margin-bottom:0 !important; }
      #center.${CLS} .sf-card > .c-title:first-child::before { content:'▸ '; color:var(--ink-3); font-size:12px; }
      #center.${CLS} .sf-card.sf-open > .c-title:first-child::before { content:'▾ '; }
      #center.${CLS} .sf-card.sf-open > .c-title:first-child { margin-bottom:4px !important; }
      #center.${CLS} .sf-card:not(.sf-open) > :not(:first-child) { display:none !important; }
      #center.${CLS} .sf-card:not(.sf-open) { padding-top:10px; padding-bottom:10px; }`;
    document.head.appendChild(st);
  }

  function apply(){
    const c = center(); if (!c) return;
    if (!isSettings()) { c.classList.remove(CLS); return; }
    c.classList.add(CLS);
    c.querySelectorAll('.case-card').forEach(card => {
      const t = card.firstElementChild;
      if (!t || !t.classList.contains('c-title')) { card.classList.remove('sf-card'); return; }   // karta bez nadpisu (napr. „načítavam…") ostáva celá
      card.classList.add('sf-card');
      card.classList.toggle('sf-open', OPEN.has(keyOf(t)));
    });
  }
  document.addEventListener('click', e => {
    if (!isSettings()) return;
    const t = e.target.closest('#center .sf-card > .c-title:first-child'); if (!t) return;
    if (e.target.closest('button, a, input, select, textarea, label')) return;   // ovládacie prvky v nadpise fungujú ako doteraz
    const card = t.parentElement, k = keyOf(t);
    if (card.classList.toggle('sf-open')) OPEN.add(k); else OPEN.delete(k);
    save();
  });
  const c0 = center();
  if (c0) new MutationObserver(apply).observe(c0, { childList: true, subtree: true });
  apply();
  window.SettingsFold = { apply, open: OPEN, keyOf };
})();
