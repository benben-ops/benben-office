/* Portál – samostatná stránka (18. 11. 2026): rozcestník celej inštalácie. Len hlavička a dlaždice – časti aplikácie, pridelené moduly
   a vonkajšie aplikácie zo zoznamu inštalácie (GET /api/portal, src/modules/portal.py). Hviezdička na dlaždici = úvodná stránka po
   prihlásení (POST /api/portal {uvod}); bez výberu je úvodnou stránkou tento Portál.
   Príchod s ?vstup=1 (z hlavnej adresy inštalácie alebo po prihlásení): ak má používateľ zvolenú úvodnú stránku, otvorí sa rovno ona.
   Na úzkom displeji vedú dlaždice častí s mobilnou obrazovkou do mobilného zobrazenia (/m?o=<obrazovka>).
   Dlaždica môže niesť stav (pole stav: {stav, text} – dnes Hardvér a systém, len správca): značka a krátky text pod popisom.
   Jazyková vrstva (22. 11. 2026): texty stránky cez Tx() z /assets/i18n.js; názvy a popisy dlaždíc prekladá služba pri odpovedi. */
(function(){
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const VSTUP = /[?&]vstup=1(&|$)/.test(location.search);
  const UZKY = !!(window.matchMedia && window.matchMedia('(max-width: 720px)').matches);
  let D = null;
  function adresa(t){
    if (t.typ === 'odkaz') return t.url || (location.protocol + '//' + location.hostname + ':' + t.port + (t.cesta || '/'));
    if (UZKY && t.m) return '/m?o=' + encodeURIComponent(t.m);
    return '/' + (UZKY ? '?full=1' : '') + '#' + (t.id.indexOf('mod:') === 0 ? t.id : 'view:' + t.id);
  }
  function zapamataj(){ try { localStorage.setItem('v6.uvod.view', D.uvod || 'portal'); } catch (e) { /* súkromné okno */ } }
  let toastT = null;
  function toast(text){ const t = $('ppToast'); t.textContent = text; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, 3000); }
  const ZNAK = { ok: '🟢', pozor: '🟠', zle: '🔴', neviem: '⚪' };
  function stav(t){
    const s = t.stav; if (!s || !s.text) return '';
    const k = ZNAK[s.stav] ? s.stav : 'neviem';
    return `<small class="p-stav p-stav-${k}">${ZNAK[k]} ${esc(s.text)}</small>`;
  }
  function tile(t){
    const vnutro = `<span class="p-ic">${esc(t.ikona)}</span><span class="p-tx"><b>${esc(t.nazov)}</b><small>${esc(t.popis || '')}</small>${stav(t)}</span>`;
    if (t.typ === 'odkaz') return `<div class="portal-tile"><a class="p-main" href="${esc(adresa(t))}" target="_blank" rel="noopener" title="${Tx('otvorí sa v novej karte')}">${vnutro}<span class="p-go">↗</span></a></div>`;
    const uv = D.uvod === t.id;
    return `<div class="portal-tile${uv ? ' uvod' : ''}"><a class="p-main" href="${esc(adresa(t))}">${vnutro}</a>`
      + `<button class="p-star" data-uvod="${uv ? '' : esc(t.id)}" title="${uv ? Tx('úvodná stránka po prihlásení – kliknutím zrušíš (úvodnou bude Portál)') : Tx('nastaviť ako úvodnú stránku po prihlásení')}">${uv ? '★' : '☆'}</button></div>`;
  }
  function render(){
    document.title = D.nazov || Tx('Portál'); $('ppNazov').textContent = D.nazov || Tx('Portál');
    const u = (D.dlazdice || []).find(t => t.id && t.id === D.uvod);
    $('ppUvod').innerHTML = Tx('Úvodná stránka po prihlásení: <b>${1}</b>', {1: u ? esc(u.ikona + ' ' + u.nazov) : Tx('🏠 Portál')})
      + (u ? ` <button class="btn btn-ghost btn-sm" data-uvod="">${Tx('zrušiť výber (úvodnou bude Portál)')}</button>` : Tx(' · inú vyberieš hviezdičkou ☆ na dlaždici'));
    $('ppGrid').innerHTML = (D.dlazdice || []).map(tile).join('') || `<div class="muted">${Tx('Nemáš pridelený žiadny modul.')}</div>`;
  }
  async function nastavUvod(id){
    const r = await fetch('/api/portal', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({uvod: id})}).then(x => x.json()).catch(() => null);
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('nastavenie sa nepodarilo uložiť'))); return; }
    D = r; zapamataj(); render(); toast(id ? Tx('★ Úvodná stránka nastavená') : Tx('🏠 Úvodnou stránkou je Portál'));
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-uvod]'); if (b) { e.preventDefault(); nastavUvod(b.dataset.uvod); return; }
    if (e.target.closest('#ppLogout')) fetch('/api/auth/logout', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}).then(() => { location.href = '/'; }, () => { location.href = '/'; });
  });
  (async function start(){
    try { sessionStorage.setItem('v6.uvod', '1'); } catch (e) { /* súkromné okno */ }   // táto karta už úvodnú stránku videla – aplikácia sem nebude vracať
    const r = await fetch('/api/portal');
    if (r.status === 401) { location.href = '/'; return; }
    D = await r.json().catch(() => null);
    if (!D || !D.ok) { $('ppGrid').innerHTML = `<div class="muted">${Tx('Portál sa nepodarilo načítať – skús obnoviť stránku.')}</div>`; return; }
    zapamataj();
    const u = (D.dlazdice || []).find(t => t.id && t.id === D.uvod);
    if (VSTUP && u) { location.replace(adresa(u)); return; }                             // príchod po prihlásení a používateľ má zvolenú úvodnú stránku
    if (VSTUP) { try { history.replaceState(null, '', location.pathname); } catch (e) { /* nič */ } }
    render();
    if (window.I18N) I18N.prepinac($('ppLang'), true);   // 26. 11. 2026: prepínač jazyka aj na Portáli (uloží sa k účtu aj do zariadenia)
    fetch('/api/auth/me').then(x => x.json()).then(m => { if (m && m.user) $('ppUser').textContent = m.user.name || m.user.email || ''; }).catch(() => {});
  })();
})();
