/* Mobilné zobrazenie – karta „Návrhy (N)“ navrchu Pošty (19. 11. 2026, plans/plan-mobil-navrhy-automatiky-v1-2026-11-19.md, krok B).
   Zbalená; ukáže sa len vtedy, keď nejaký návrh je. Po rozbalení najviac toľko návrhov naraz, koľko povie služba (3); ďalšie po vybavení.
   Dva druhy: návrh pre skupinu mailov a návrh označenia odosielateľa. Texty otázok a potvrdení skladá služba – rovnaké ako v plnej verzii.
   Rozhranie: GET /api/navrhy (len čítanie). Potvrdenia existujúcimi cestami:
     skupina      Áno = POST /api/groups/<id>/automation (skúšobný režim – nič sa nevykoná) + POST /api/groups/<id>/suggest {op: accept};
                  Nie = POST /api/groups/<id>/suggest {op: dismiss}
     odosielateľ  Áno = POST /api/policy/confirm {email_id}; Nie = POST /api/policy/reject {email_id}
   „Neskôr“ návrh len skryje do zavretia prehliadača (sessionStorage) – službe sa nič neposiela. Žiadne štýly v kóde – triedy z m.css. */
(() => {
  const { el, btn, api, toast } = M;
  const KOLKO = 3;                                   // HARDCODED: koľko návrhov naraz, ak služba počet nepovie (rozhodnutie správcu 19. 11. 2026)
  const KLUC = 'm.navrhy.neskor';                    // HARDCODED: kde si prehliadač pamätá návrhy odložené cez „Neskôr“
  const s = { data: null, open: false, pyta: null, dovody: null, busy: false, caka: false, skryte: citaj() };
  const root = el('section', 'm-nv'); root.hidden = true; root.setAttribute('aria-label', Tx('Návrhy', null, 'navrhy_ai'));

  function citaj() { try { return new Set(JSON.parse(sessionStorage.getItem(KLUC) || '[]')); } catch (e) { return new Set(); } }
  function uloz() { try { sessionStorage.setItem(KLUC, JSON.stringify([...s.skryte])); } catch (e) { /* súkromné okno */ } }

  /* ── čistá logika (test) ── */
  function viditelne(items, skryte, kolko) { return (items || []).filter(x => !skryte.has(x.id)).slice(0, kolko); }
  function pocet(data, skryte) {                      // koľko návrhov čaká: všetky mínus tie, ktoré sú v tejto relácii odložené
    if (!data || !data.ok) return 0;
    return Math.max(0, (data.total || 0) - (data.items || []).filter(x => skryte.has(x.id)).length);
  }
  /* Volania služby pre odpoveď na návrh: zoznam [cesta, telo] v poradí, v akom sa pošlú. */
  function volania(x, ano) {
    if (x.druh === 'skupina') {
      const g = '/api/groups/' + encodeURIComponent(x.group_id);
      return ano ? [[g + '/automation', x.pravidlo], [g + '/suggest', { op: 'accept' }]] : [[g + '/suggest', { op: 'dismiss' }]];
    }
    if (x.druh === 'odosielatel') return [['/api/policy/' + (ano ? 'confirm' : 'reject'), { email_id: x.email_id }]];
    return [];
  }

  async function nacitaj() {
    if (s.caka) return; s.caka = true;
    const r = await api('/api/navrhy');
    s.caka = false; s.data = r && r.ok ? r : null; kresli();
  }
  async function odpovedz(x, ano) {
    if (s.busy) return; s.busy = true;
    for (const [cesta, telo] of volania(x, ano)) {
      const r = await api(cesta, telo);
      if (!r || !r.ok) { s.busy = false; toast('⚠️ ' + ((r && r.error) || Tx('nepodarilo sa')), 6); return; }
    }
    s.busy = false; s.pyta = null;
    toast(ano ? x.ano_hotovo : x.nie_hotovo, 5);
    nacitaj();
  }
  function neskor(x) { s.skryte.add(x.id); uloz(); s.pyta = null; toast(Tx('Návrh sa ukáže znova pri ďalšej návšteve')); kresli(); }

  function navrh(x) {
    const i = el('div', 'm-nv-i');
    i.append(el('div', 'm-veta', (x.ikona ? x.ikona + ' ' : '') + x.otazka));
    i.append(el('div', 'm-sub', (x.veta ? x.veta + ' ' : '') + Tx('Istota ${n} %.', {n: Math.round((x.istota || 0) * 100)})));
    const n = (x.dovody || []).length, ot = s.dovody === x.id;
    if (n) {
      const p = btn('m-na-preco', (ot ? '▾ ' : '▸ ') + Tx('Prečo (') + n + ')', () => { s.dovody = ot ? null : x.id; kresli(); });
      p.setAttribute('aria-expanded', ot ? 'true' : 'false'); i.append(p);
      if (ot) for (const d of x.dovody) i.append(el('div', 'm-sub', '• ' + d));
    }
    const a = el('div', 'm-acts flat');
    if (s.pyta === x.id) {                           // potvrdenie: veta, čo presne sa stane
      const q = el('div', 'm-na-box'); q.append(el('div', 'm-veta', x.ano));
      a.append(btn('m-btn primary', Tx('Áno, potvrdiť'), () => odpovedz(x, true)), btn('m-btn', Tx('Späť'), () => { s.pyta = null; kresli(); }));
      a.classList.add('m-gap'); q.append(a); i.append(q);
    } else {
      a.append(btn('m-btn primary', Tx('Áno'), () => { s.pyta = x.id; kresli(); }), btn('m-btn', Tx('Nie'), () => odpovedz(x, false)), btn('m-btn', Tx('Neskôr'), () => neskor(x)));
      i.append(a);
    }
    return i;
  }

  function kresli() {
    const n = pocet(s.data, s.skryte);
    root.textContent = ''; root.hidden = !n;
    if (!n) return;
    const h = btn('m-nv-h', null, () => { s.open = !s.open; s.pyta = null; kresli(); });
    h.append(el('span', null, Tx('💡 Návrhy (') + n + ')'), el('small', null, s.open ? Tx('zbaliť ▾') : Tx('ukázať ▸')));
    h.setAttribute('aria-expanded', s.open ? 'true' : 'false');
    root.append(h);
    if (!s.open) return;
    const kolko = s.data.zobrazit || KOLKO, list = viditelne(s.data.items, s.skryte, kolko);
    for (const x of list) root.append(navrh(x));
    const zvysok = n - list.length, p = el('div', 'm-nv-i');
    if (!list.length) p.append(el('div', 'm-sub', Tx('Ostatné návrhy sa ukážu pri ďalšej návšteve.')));
    else if (zvysok > 0) p.append(el('div', 'm-sub', Tx('Ďalšie návrhy (') + zvysok + Tx(') sa ukážu po vybavení týchto.')));
    else p.append(el('div', 'm-sub', Tx('Nič sa nevykoná bez tvojho potvrdenia.')));
    root.append(p);
  }

  /* karta() vráti stále ten istý prvok – obrazovka Pošty si ho pri každom prekreslení vloží navrch zoznamu. */
  M.navrhy = { karta() { return root; }, nacitaj, zastarane() { s.data = null; kresli(); }, viditelne, pocet, volania };
})();
