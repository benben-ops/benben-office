/* Mobilné zobrazenie – Výsledky (20. 11. 2026, plán modulu Výsledky v1, kroky 3 až 5). Tie isté karty a riadky ako plná verzia:
   skladá ich Vysledky.model z ui/vysledky.js, grafy kreslí ui/grafy.js (oba súbory načíta mobilná stránka pred týmto).
   Karty sú pod sebou, graf na šírku karty, žiadna tabuľka. Prepínač Moje / Systém vidí len správca (služba pohľad Systém inému
   účtu nevydá). Otvára sa z „Viac“ a z dlaždice Portálu (/m?o=vysledky); položku vo „Viac“ má len ten, kto má modul pridelený.
   Druhá vrstva (krok 5): „Podrobnosti“ pri module rozbalia jeho ukazovatele zvlášť s grafom za 90 dní (Vysledky.podrobnosti);
   „Po ľuďoch“ sa ukáže len vtedy, keď rozpad vydá služba (správca, Systém, zapnutý vypínač) – v poradí, v akom ho služba poslala.
   Rozhranie: GET /api/vysledky?pohlad=&obdobie=. Len počty. Triedy z m.css a vysledky.css. */
(() => {
  const { el, btn, api } = M;
  const st = { pohlad: 'moje', obdobie: 7 };
  let pridelene = null;

  async function dostupne() {                         // modul je pridelený práve vtedy, keď má používateľ jeho dlaždicu na Portáli
    if (pridelene === null) { const p = await api('/api/portal'); pridelene = !!(p && p.ok && (p.dlazdice || []).some(t => t.id === 'mod:vysledky')); }
    return pridelene;
  }
  function prepinac(volby, zvolene, zmen) {
    const seg = el('div', 'm-seg vy-m-seg');
    for (const [hodnota, text] of volby) seg.append(btn(hodnota === zvolene ? 'on' : null, text, () => { zmen(hodnota); M.go('vysledky'); }));
    return seg;
  }
  function karta(k, dni, trieda) {
    const c = el('div', 'm-card vy-m-karta' + (trieda ? ' ' + trieda : '')), hlava = el('div', 'vy-hlava');
    for (const [n, v] of k.hlava) { const s = el('span'); s.append(el('small', null, n), el('b', v == null ? 'vy-bez' : null, Vysledky.cislo(v))); hlava.append(s); }
    const graf = el('div', 'vy-graf'); graf.innerHTML = Vysledky.grafSVG(k.graf, dni);      // kresba z čísel; žiadny text od používateľa
    c.append(hlava, graf);
    if (k.graf && k.graf.rad2) { const l = el('div', 'vy-leg'); for (const [t, n] of [['vg-a', k.graf.nazov], ['vg-b', k.graf.nazov2]]) { const s = el('span'); s.append(el('i', t), n); l.append(s); } c.append(l); }
    for (const r of k.riadky) c.append(el('div', 'vy-r', r));
    if (k.pozn) c.append(el('div', 'm-sub', k.pozn));
    return [el('div', 'm-lbl', k.nadpis), c];
  }
  function sekcia(s, udaje90) {
    const c = el('div', 'm-card'), pod = el('div', 'vy-m-pod');
    for (const r of s.riadky) c.append(el('div', 'vy-r', r));
    if (s.odkaz) { const a = el('a', 'vy-r', s.odkaz.text + ' ›'); a.href = s.odkaz.href; c.append(a); }
    if (!s.kluc) return [el('div', 'm-lbl', s.nadpis), c];
    let otvorene = false;
    const b = btn('vy-m-viac', Tx('Podrobnosti – grafy za 90 dní'), async () => {
      otvorene = !otvorene; b.textContent = otvorene ? Tx('Skryť podrobnosti') : Tx('Podrobnosti – grafy za 90 dní'); pod.textContent = '';
      if (!otvorene) return;
      pod.append(el('div', 'm-sub m-pad', Tx('Načítavam…')));
      const d = await udaje90();
      if (!otvorene) return;
      pod.textContent = '';
      if (!d || !d.ok) { pod.append(el('div', 'm-card', Tx('Podrobnosti sa nepodarilo načítať: ') + ((d && d.error) || Tx('neznáma chyba')) + '.')); return; }
      const p = Vysledky.podrobnosti(d, s.kluc);
      if (!p.karty.length) pod.append(el('div', 'm-sub m-pad', Tx('Tento modul nemá ukazovatele po dňoch.')));
      for (const k of p.karty) pod.append(...karta(k, d.dni, 'vy-m-pat'));
    });
    c.append(b);
    return [el('div', 'm-lbl', s.nadpis), c, pod];
  }
  function ludia(p) {
    const out = [el('div', 'm-sub m-pad', Tx('Po ľuďoch · ') + p.veta + (p.bezModulu ? ' ' + p.bezModulu : ''))];
    for (const clovek of p.ludia) { const c = el('div', 'm-card m-gap'); c.append(el('div', 'vy-m-meno', clovek.meno)); for (const r of clovek.riadky) c.append(el('div', 'vy-r', r)); out.push(c); }
    return out;
  }

  async function render(main) {
    main.append(el('div', 'm-empty', Tx('Načítavam…')));
    const pohlad = st.pohlad, obdobie = st.obdobie, d = await api('/api/vysledky?pohlad=' + pohlad + '&obdobie=' + obdobie);
    if (M.st.cur !== 'vysledky' || st.pohlad !== pohlad || st.obdobie !== obdobie) return;
    main.textContent = '';
    if (!d || !d.ok) {
      main.append(el('div', 'm-card', Tx('Výsledky sa nepodarilo načítať: ') + ((d && d.error) || Tx('neznáma chyba')) + '.'));
      if (st.pohlad !== 'moje') { st.pohlad = 'moje'; main.append(btn('m-link', Tx('Späť na Moje výsledky'), () => M.go('vysledky'))); }
      return;
    }
    if (d.smie_system) main.append(prepinac([['moje', Tx('Moje')], ['system', Tx('Systém')]], pohlad, v => { st.pohlad = v; }));
    main.append(prepinac([[7, Tx('7 dní')], [30, Tx('30 dní')], [90, Tx('90 dní')]], obdobie, v => { st.obdobie = v; }));
    const m = Vysledky.model(d);
    let p90 = obdobie === 90 ? Promise.resolve(d) : null;                    // podrobnosti: jedna odpoveď za 90 dní pre celú obrazovku
    const udaje90 = () => p90 || (p90 = api('/api/vysledky?pohlad=' + pohlad + '&obdobie=90'));
    for (const v of m.varovania) main.append(el('div', 'm-card m-gap', v));
    main.append(el('div', 'm-sub m-pad', Tx('Výstupy · ') + m.udajeK));
    for (const k of m.karty) main.append(...karta(k, d.dni));
    main.append(el('div', 'm-sub m-pad', Tx('Stav a moduly · stav je dnešný, ostatné za ') + d.obdobie + Tx(' dní')));
    for (const s of m.sekcie) main.append(...sekcia(s, udaje90));
    if (m.lenSystem.length) { main.append(el('div', 'm-sub m-pad', Tx('Len pohľad Systém'))); for (const s of m.lenSystem) main.append(...sekcia(s, udaje90)); }
    if (m.poLudoch) main.append(...ludia(m.poLudoch));
    const dk = el('div', 'vy vy-dennik m-pad'); main.append(dk); Vysledky.dennik(dk, pohlad);   // 27. 11. 2026: Denník automatizácií – tá istá kresba ako plná verzia
    main.append(el('div', 'm-sub m-pad', (m.prvyDen ? m.prvyDen + ' ' : '') + Tx('Len počty – žiadny obsah správ, adresy ani mená kontaktov.')));
  }

  M.vysledky = { dostupne };
  M.screen('vysledky', { title: Tx('Výsledky'), parent: 'viac', render });
})();
