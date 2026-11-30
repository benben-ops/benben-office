/* Mobilné zobrazenie – Kalendár ako agenda: udalosti po dňoch na najbližších 14 dní + úlohy s termínom v tých dňoch (odlíšené riadky).
   Rozhranie: udalosti = zoznam EVENTS z /data.js (služba ich inou cestou nepodáva – M.data), úlohy = GET /api/tasks (spoločné s Úlohami).
   Len čítanie: novú udalosť služba vytvára iba z mailu (/api/action create_event s číslom mailu), samostatnú cestu nemá;
   úprava a zmazanie udalosti (/api/event_action) ostávajú v plnej verzii. */
(() => {
  const { el, btn, toast } = M;
  const DNI = [Tx('nedeľa'), Tx('pondelok'), Tx('utorok'), Tx('streda'), Tx('štvrtok'), Tx('piatok'), Tx('sobota')];
  const KROK = 14;
  const s = { events: null, tasks: null, dni: KROK };
  const U = () => M.ulohy;

  /* Posledný deň udalosti (24. 11. 2026): deň konca; koniec presne o polnoci patrí ešte predošlému dňu. Bez konca = deň začiatku. */
  function posledny(e) {
    const st = String(e.start || '').slice(0, 10), en = String(e.end || '');
    if (!/^\d{4}-\d{2}-\d{2}$/.test(st) || !/^\d{4}-\d{2}-\d{2}/.test(en) || en.slice(0, 10) <= st) return st;
    return /^(T00:00(:00)?)?$/.test(en.slice(10)) ? U().plus(en.slice(0, 10), -1) : en.slice(0, 10);
  }
  /* Dni udalosti v okne od – po (vrátane): viacdňová udalosť je v každom dni, cez ktorý trvá (aj cez hranicu týždňa a mesiaca). */
  function dniUdalosti(e, od, po) {
    const st = String(e.start || '').slice(0, 10), von = [];
    if (!/^\d{4}-\d{2}-\d{2}$/.test(st)) return von;
    for (let d = st < od ? od : st, k = posledny(e); d <= k && d <= po; d = U().plus(d, 1)) von.push(d);
    return von;
  }
  /* Čistá logika (test tests/test_mobil_ulohy_kalendar.py): dni od „dnes“ po dnes + dni − 1, ktoré niečo obsahujú (dnešok vždy).
     V dni: udalosti podľa času začiatku (bez času = celý deň, navrchu; pokračovanie viacdňovej udalosti bez času), za nimi úlohy s termínom v ten deň. */
  function agenda(events, tasks, dnes, dni) {
    const po = U().plus(dnes, dni - 1), by = {};
    const pridaj = (d, x) => { if (d >= dnes && d <= po) (by[d] = by[d] || []).push(x); };
    for (const e of events || []) {
      const st = String(e.start || '');
      for (const d of dniUdalosti(e, dnes, po)) pridaj(d, { typ: 'udalost', cas: d === st.slice(0, 10) ? st.slice(11, 16) : '', e, prvy: d === st.slice(0, 10) });
    }
    for (const t of tasks || []) { const d = U().termin(t); if (d) pridaj(d, { typ: 'uloha', cas: '', t }); }
    if (!by[dnes]) by[dnes] = [];
    return Object.keys(by).sort().map(d => ({
      den: d,
      items: by[d].sort((a, b) => (a.typ === b.typ ? a.cas.localeCompare(b.cas) : a.typ === 'udalost' ? -1 : 1)),
    }));
  }
  function denNazov(d, dnes) {
    const x = new Date(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)), t = DNI[x.getDay()] + ' ' + I18N.den(x);
    return d === dnes ? Tx('Dnes · ') + t : d === U().plus(dnes, 1) ? Tx('Zajtra · ') + t : t;
  }
  const cas = e => { const a = String(e.start || '').slice(11, 16), b = String(e.end || '').slice(11, 16); return a ? a + (b && b !== a ? ' – ' + b : '') : Tx('celý deň'); };
  /* Čas v riadku agendy: viacdňová udalosť má čas začiatku len v prvom dni a koniec ako „(do 7. 3. 18:00)“. */
  const casRiadku = (e, prvy) => {
    const d = String(e.start || '').slice(0, 10), dk = posledny(e), a = String(e.start || '').slice(11, 16), b = String(e.end || '').slice(11, 16);
    if (!(dk > d)) return cas(e);
    return (prvy && a ? a : '') + Tx(' (do ').slice(prvy && a ? 0 : 1) + U().fmt(dk) + (b && b !== '00:00' && String(e.end).slice(0, 10) === dk ? ' ' + b : '') + ')';
  };

  const main = () => document.getElementById('main');
  async function load() {
    const m = main(); m.textContent = ''; m.append(el('div', 'm-empty', Tx('Načítavam…')));
    const [d, t] = await Promise.all([M.data('EVENTS'), U().get(true)]);
    if (M.st.cur !== 'kalendar') return;
    if (!d || !t) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Kalendár sa nepodarilo načítať'))); return; }
    s.events = d.EVENTS || []; s.tasks = t; draw();
  }
  function draw() {
    const m = main(); m.textContent = '';
    const dnes = U().den(new Date()), po = s.tasks.open.filter(t => { const d = U().termin(t); return d && d < dnes; }).length;
    if (po) { const b = btn('m-link', Tx('⚠ Úlohy po termíne: ') + po, () => M.go('ulohy')); b.append(el('small', null, Tx('Úlohy ›'))); m.append(b); }
    for (const g of agenda(s.events, s.tasks.open, dnes, s.dni)) {
      m.append(el('div', 'm-lbl' + (g.den === dnes ? ' now' : ''), denNazov(g.den, dnes)));
      if (!g.items.length) { m.append(el('div', 'm-card m-sub', Tx('Dnes nič v kalendári ani úloha s termínom.'))); continue; }
      const ul = el('ul', 'm-list');
      for (const x of g.items) ul.append(x.typ === 'uloha' ? U().row(x.t) : row(x.e, x.prvy));
      m.append(ul);
    }
    const dalsie = s.events.filter(e => String(e.start || '').slice(0, 10) > U().plus(dnes, s.dni - 1)).length;
    m.append(el('div', 'm-sub m-pad', Tx('Zobrazených najbližších ') + s.dni + Tx(' dní') + (dalsie ? Tx(' · neskôr ešte ') + dalsie + Tx(' udalostí') : '') + '.'));
    m.append(btn('m-btn wide m-more', Tx('Zobraziť ďalších ') + KROK + Tx(' dní'), () => { s.dni += KROK; draw(); }));
  }
  function row(e, prvy = true) {
    const li = el('li', 'm-row event'), b = btn('m-row-btn', null, () => open(e));
    const meta = el('div', 'm-meta'); meta.append(el('span', null, '📅 ' + casRiadku(e, prvy)), el('span', null, e.location || ''));
    b.append(meta, el('div', 'm-subj', e.summary || Tx('(bez názvu)')));
    if (e.notes) b.append(el('div', 'm-snip', String(e.notes).replace(/\s+/g, ' ').slice(0, 140)));
    li.append(b);
    return li;
  }
  function open(e) {
    M.detail((body, foot) => {
      const d = String(e.start || '').slice(0, 10), dk = String(e.end || '').slice(0, 10);
      body.append(el('h1', 'm-h', e.summary || Tx('(bez názvu)')));
      body.append(el('div', 'm-sub', (d ? denNazov(d, U().den(new Date())) + ' ' + d.slice(0, 4) + ' · ' : '') + cas(e) + (dk && dk !== d ? Tx(' (do ') + U().fmt(dk) + ')' : '')));
      if (e.location) body.append(el('div', 'm-flabel', Tx('Miesto')), el('div', 'm-card', e.location));
      body.append(el('div', 'm-flabel', Tx('Poznámka')), el('pre', 'm-text m-card', e.notes || '—'));
      if (e.source) body.append(el('div', 'm-sub', e.source === 'ai' ? Tx('Udalosť navrhla AI z mailu') : Tx('Zdroj: ') + e.source));
      const a = el('a', 'm-link', Tx('Upraviť alebo zmazať v plnej verzii')); a.href = '/?full=1#view:calendar'; a.append(el('small', null, '›'));
      body.append(a);
      foot.remove();
    });
  }

  M.kalendar = { agenda, denNazov, dniUdalosti, casRiadku };
  M.screen('kalendar', {
    title: Tx('Kalendár'), icon: '📅', parent: 'viac',   // bez položky v spodnej lište: šesť položiek sa na šírku 360 px nezmestí (popisy 12 px) – otvára sa z „Viac“ a z dlaždice Portálu
    render() { s.dni = KROK; U().poZmene = () => { if (M.st.cur === 'kalendar') draw(); }; load(); },
  });
})();
