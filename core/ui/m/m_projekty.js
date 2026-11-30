/* Mobilné zobrazenie – Projekty (19. 11. 2026, plán „modul Projekty v jadre“ v1, krok 2; popis jednou vetou). Len čítanie: zoznam z oboch zdrojov
   (register zo súboru, vlastná evidencia), filter podľa stavu, detail projektu, veta o stave centrály. Pod názvom je popis jednou
   vetou (ak ho projekt má; inak nič); kľúč projektu sa v zozname ukáže len pri projektoch s rovnakým názvom (určuje služba). Zakladanie a úpravy sú len
   v plnej verzii (správca) – obrazovka na ne odkazuje. Otvára sa z „Viac“ a z dlaždice Portálu (/m?o=projekty); položku vo „Viac“
   má len ten, kto má modul pridelený (inak mu služba údaje nevydá a obrazovka ukáže jej vetu).
   Rozhranie: GET /api/projekty?stav=, GET /api/projekty/<kľúč>?zdroj=. Žiadne štýly v kóde – triedy z m.css. */
(() => {
  const { el, btn, api } = M;
  const st = { stav: 'vsetky' };
  const ZDROJ = { register: Tx('z registra projektov (len na čítanie)'), vlastny: Tx('vlastný projekt tejto inštalácie') };
  const KRATKO = { register: 'register', vlastny: Tx('vlastný') };
  const CHIP = { aktivny: 'ok', archiv: 'wait' };
  let pridelene = null;

  async function dostupne() {                         // modul je pridelený práve vtedy, keď má používateľ jeho dlaždicu na Portáli
    if (pridelene === null) { const p = await api('/api/portal'); pridelene = !!(p && p.ok && (p.dlazdice || []).some(t => t.id === 'mod:projekty')); }
    return pridelene;
  }
  const spravca = () => ((M.st.user || {}).role || '') === 'admin';
  function plna(text, maly) { const a = el('a', 'm-link', text); a.href = '/?full=1#mod:projekty'; a.append(el('small', null, maly)); return a; }
  function karta(nadpis, ...deti) { const c = el('div', 'm-card'); c.append(...deti); return [el('div', 'm-lbl', nadpis), c]; }

  function detail(p0) {
    M.detail(async (body, foot) => {
      foot.remove();
      body.append(el('h1', 'm-h', p0.nazov), el('div', 'm-sub', Tx('Načítavam…')));
      const r = await api('/api/projekty/' + encodeURIComponent(p0.kluc) + '?zdroj=' + encodeURIComponent(p0.zdroj || ''));
      if (!body.isConnected) return;
      body.textContent = '';
      if (!r || !r.ok) { body.append(el('h1', 'm-h', p0.nazov), el('div', 'm-empty', Tx('Projekt sa nepodarilo načítať: ') + ((r && r.error) || Tx('neznáma chyba')))); return; }
      const p = r.projekt, vlastny = p.zdroj === 'vlastny', hlava = el('div', 'm-sub');
      hlava.append(el('span', 'm-chip ' + (CHIP[p.stav] || ''), p.stav_nazov), ZDROJ[p.zdroj] || '');
      body.append(el('h1', 'm-h', p.nazov), ...(p.popis ? [el('div', 'm-text', p.popis)] : []), hlava, ...karta(Tx('Účel'), el('div', 'm-text', p.ucel || Tx('Účel nie je vyplnený.'))));
      if (vlastny) {
        const s = p.schopnosti || [];
        body.append(...karta(Tx('Schopnosti'), ...(s.length ? s.map(x => el('div', 'm-wrap', '• ' + x)) : [el('div', 'm-sub', Tx('Schopnosti nie sú vyplnené.'))])));
        if (p.odkaz && /^https?:\/\/\S+$/.test(p.odkaz)) { const a = el('a', 'm-link', Tx('🔗 Odkaz projektu')); a.href = p.odkaz; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.append(el('small', null, '↗')); body.append(a, el('div', 'm-sub', p.odkaz)); }
        if (p.poznamka) body.append(...karta(Tx('Poznámka'), el('div', 'm-text', p.poznamka)));
      } else {
        const rut = (p.rutiny || []).map(x => { const k = el('div', 'm-kv'); k.append(el('span', null, x.nazov), el('b', null, x.cas || '–')); return k; });
        body.append(...karta(Tx('Rutiny'), ...(rut.length ? rut : [el('div', 'm-sub', Tx('Projekt nemá žiadnu rutinu.'))])));
      }
      body.append(el('div', 'm-sub', Tx('Kľúč projektu: ') + p.kluc + (vlastny ? Tx(' · založený ') + (p.zalozene || '–') + Tx(' · naposledy zmenený ') + (p.zmenene || '–') : '')));
      if (vlastny && spravca()) body.append(plna(Tx('🖥 Upraviť alebo archivovať'), Tx('v plnej verzii ›')));
    });
  }

  function riadok(p, oznacit) {
    const li = el('li', 'm-row'), b = btn('m-row-btn', null, () => detail(p)), meta = el('div', 'm-meta'), vlavo = el('span');
    vlavo.append(el('span', 'm-chip ' + (CHIP[p.stav] || ''), p.stav_nazov), oznacit ? (KRATKO[p.zdroj] || '') : '');
    meta.append(vlavo, el('span', null, p.n_rutin ? '⏱ ' + p.n_rutin : ''));
    b.append(meta, el('div', 'm-subj', p.nazov));
    if (p.ukaz_kluc) b.append(el('div', 'm-sub', Tx('kľúč: ') + p.kluc));
    if (p.popis) b.append(el('div', 'm-sub', p.popis));
    li.append(b); return li;
  }

  async function render(main) {
    main.append(el('div', 'm-empty', Tx('Načítavam…')));
    const stav = st.stav, d = await api('/api/projekty?stav=' + encodeURIComponent(stav));
    if (M.st.cur !== 'projekty' || st.stav !== stav) return;
    main.textContent = '';
    if (!d || !d.ok) { main.append(el('div', 'm-card', Tx('Projekty sa nepodarilo načítať: ') + ((d && d.error) || Tx('neznáma chyba')) + '.')); return; }
    const c = d.centrala || {}, z = d.zdroj || {}, e = d.evidencia || {}, citatelny = z.stav === 'ok' || z.stav === 'nenastaveny';
    const spolu = ((d.filtre || [])[0] || {}).pocet || 0;
    if (c.veta) { const k = el('div', 'm-card'); k.append(el('div', 'm-cen-veta ' + (c.ton || 'neviem'), Tx('Centrála: ') + c.veta)); main.append(k); }
    if (!citatelny) main.append(el('div', 'm-card m-gap', '⚠️ ' + z.veta));
    if (!spolu) {
      if (citatelny) main.append(el('div', 'm-empty', d.prazdna_veta));
      if (d.smie_zapisovat) main.append(plna(Tx('🖥 Založiť projekt'), Tx('v plnej verzii ›')));
      return;
    }
    const f = el('select', 'm-field m-gap'); f.setAttribute('aria-label', Tx('Filter podľa stavu'));
    for (const x of d.filtre || []) { const o = el('option', null, x.nazov + ' (' + x.pocet + ')'); o.value = x.kluc; o.selected = x.kluc === stav; f.append(o); }
    f.addEventListener('change', () => { st.stav = f.value; M.go('projekty'); });
    main.append(f, el('div', 'm-lbl', Tx('Projekty')));
    const zoznam = d.projekty || [], ul = el('ul', 'm-list');
    if (!zoznam.length) main.append(el('div', 'm-empty', Tx('V tomto stave nie je žiadny projekt.')));
    else { for (const p of zoznam) ul.append(riadok(p, d.oznacit_zdroj)); main.append(ul); }
    const vety = [z.stav === 'ok' ? z.veta : '', e.veta || ''].filter(Boolean);
    if (vety.length) main.append(el('div', 'm-sub m-pad', vety.join(' ')));
    if (d.smie_zapisovat) { const a = plna(Tx('🖥 Zakladanie a úpravy'), Tx('v plnej verzii ›')); a.classList.add('m-gap'); main.append(a); }
  }

  M.projekty = { dostupne };
  M.screen('projekty', { title: Tx('Projekty'), parent: 'viac', render });
})();
