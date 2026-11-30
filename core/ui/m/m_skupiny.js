/* Mobilné zobrazenie – Skupiny: zoznam automatických skupín mailov s počtom neprečítaných, maily skupiny (spoločný detail Pošty)
   a dve hromadné akcie nad celou skupinou – „označiť ako prečítané“ (všetky neprečítané) a „vybavené“ (všetky otvorené).
   Editor pravidiel a ostatné hromadné akcie sú v plnej verzii. Karta „Automatika skupiny“ a značka „návrh“: m_skupiny_auto.js (19. 11. 2026).
   Rozhranie (to isté ako plná verzia – ui/groups.js, ui/groups_auto.js): GET /api/groups, GET /api/groups/<id>/mails?state=all,
   POST /api/groups/<id>/process {action: mark_read | done, scope: unread | open, confirm: true}, po spustení na pozadí
   GET /api/run_status a GET /api/bulk/<id>. Zoznam mailov a detail: M.mails (/api/mails, /api/mail/<id>). */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const KROK = 40;                                   // koľko mailov skupiny naraz
  const CAKAJ_MS = 2000, CAKAJ_N = 90;               // čakanie na beh na pozadí: každé 2 s, najviac 3 minúty
  const s = { items: null, cur: null, ids: null, filter: 'unread', shown: KROK, busy: false };
  const main = () => document.getElementById('main');
  const tu = () => M.st.cur === 'skupiny';
  const sklon = n => (Txn(n, n === 1 ? ' mail' : n > 1 && n < 5 ? ' maily' : ' mailov'));

  /* Čistá logika (test): bez skrytých skupín; navrchu skupiny s neprečítanými (viac = vyššie), potom podľa posledného mailu. */
  function zorad(items) {
    return (items || []).filter(g => !g.hidden).sort((a, b) => (b.unread || 0) - (a.unread || 0) || (b.last_ts || 0) - (a.last_ts || 0));
  }
  function den(ts) { if (!ts) return ''; const d = new Date(ts * 1000); return I18N.den(d, true); }

  async function load() {
    const m = main();
    if (!s.items) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Načítavam…'))); }
    const r = await api('/api/groups');
    if (!tu()) return;
    if (!r || !r.ok) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Skupiny sa nepodarilo načítať') + (r && r.error ? ' (' + r.error + ')' : ''))); return; }
    s.items = r.items || [];
    if (s.cur && !s.items.some(g => g.id === s.cur)) s.cur = null;
    draw();
    if (M.skupinyAuto && !s.cur) M.skupinyAuto.nacitajZnacky(() => { if (tu() && !s.cur) zoznam(); });   // značka „návrh“ pri skupine s odporúčaním
  }
  function draw() { if (s.cur) skupina(); else zoznam(); }
  function plna() { const a = el('a', 'm-link m-more', Tx('Pravidlá skupín a podrobné nastavenie automatiky v plnej verzii')); a.href = '/?full=1#view:groups'; a.append(el('small', null, '›')); return a; }

  function zoznam() {
    const m = main(); m.textContent = '';
    const list = zorad(s.items);
    if (!list.length) { m.append(el('div', 'm-empty', Tx('Žiadne skupiny – vzniknú samy z opakujúcich sa mailov')), plna()); return; }
    const ul = el('ul', 'm-list');
    for (const g of list) {
      const li = el('li', 'm-row' + (g.unread ? ' unread' : '')), b = btn('m-row-btn', null, () => otvor(g.id));
      const meta = el('div', 'm-meta'); meta.append(el('span', null, (g.total || 0) + sklon(g.total || 0)), el('span', null, g.last_ts ? Tx('posledný ') + den(g.last_ts) : ''));
      const sn = el('div', 'm-snip');
      if (g.unread) sn.append(el('span', 'm-chip', g.unread + (Txn(g.unread, g.unread === 1 ? ' neprečítaný' : g.unread < 5 ? ' neprečítané' : ' neprečítaných'))));
      if (g.open) sn.append(el('span', 'm-chip do', g.open + (Txn(g.open, g.open === 1 ? ' otvorený' : g.open < 5 ? ' otvorené' : ' otvorených'))));
      if (M.skupinyAuto && M.skupinyAuto.maNavrh(g.id)) sn.append(el('span', 'm-chip', Tx('návrh', null, 'ui_mobil_posta')));
      if (!g.unread && !g.open) sn.append(document.createTextNode(Tx('všetko prečítané')));
      b.append(meta, el('div', 'm-subj', (g.icon || '🧩') + ' ' + (g.name || g.id)), sn);
      li.append(b); ul.append(li);
    }
    m.append(ul, plna());
  }

  async function otvor(id) {
    s.cur = id; s.ids = null; s.shown = KROK; s.filter = 'unread'; skupina();
    const [r, ml] = await Promise.all([api('/api/groups/' + encodeURIComponent(id) + '/mails?state=all&limit=5000'), M.mails.get(false)]);
    if (s.cur !== id) return;
    s.ids = r && r.ok && ml ? new Set((r.ids || []).map(String)) : false;
    if (tu()) skupina();
  }
  function skupina() {
    const m = main(), g = (s.items || []).find(x => x.id === s.cur); m.textContent = '';
    m.append(btn('m-btn wide m-back', Tx('‹ Všetky skupiny'), () => { s.cur = null; s.ids = null; draw(); window.scrollTo(0, 0); }));
    if (!g) return;
    m.append(el('h1', 'm-h m-pad', (g.icon || '🧩') + ' ' + (g.name || g.id)));
    m.append(el('div', 'm-sub m-pad', (g.total || 0) + sklon(g.total || 0) + Tx(' · neprečítané ') + (g.unread || 0) + Tx(' · otvorené ') + (g.open || 0)));
    if (g.unread || g.open) {                        // hromadne nad celou skupinou – s potvrdením druhým ťuknutím
      const a = el('div', 'm-acts flat m-gap');
      if (g.unread) { const t = Tx('✓ Označiť ako prečítané (') + g.unread + ')'; a.append(dvakrat(btn('m-btn wide', t), t, Txn(g.unread, g.unread === 1 ? 'Naozaj ${n} mail?' : g.unread > 1 && g.unread < 5 ? 'Naozaj ${n} maily?' : 'Naozaj ${n} mailov?', {n: g.unread}, 'precitane'), () => hromadne(g, 'mark_read', 'unread'))); }
      if (g.open) { const t = Tx('✔ Označiť ako vybavené (') + g.open + ')'; a.append(dvakrat(btn('m-btn wide', t), t, Txn(g.open, g.open === 1 ? 'Naozaj ${n} mail?' : g.open > 1 && g.open < 5 ? 'Naozaj ${n} maily?' : 'Naozaj ${n} mailov?', {n: g.open}, 'vybavene'), () => hromadne(g, 'done', 'open'))); }
      m.append(a);
    }
    if (M.skupinyAuto) m.append(M.skupinyAuto.karta(g, () => { if (tu() && s.cur === g.id) skupina(); }));   // návrh automatiky, skúška nanečisto, zapnutie a vypnutie
    if (s.ids === null) { m.append(el('div', 'm-empty', Tx('Načítavam maily skupiny…'))); return; }
    if (s.ids === false) { m.append(el('div', 'm-empty', Tx('Maily skupiny sa nepodarilo načítať')), plna()); return; }
    const vsetky = (M.mails.cached || []).filter(x => s.ids.has(String(x.id))), nepr = vsetky.filter(x => x.unread);
    const seg = el('div', 'm-seg');
    for (const [k, t] of [['unread', Tx('Neprečítané ') + nepr.length], ['all', Tx('Všetko ') + vsetky.length]])
      seg.append(btn(s.filter === k ? 'on' : '', t, () => { s.filter = k; s.shown = KROK; skupina(); }));
    m.append(seg);
    const list = s.filter === 'unread' ? nepr : vsetky;
    if (!list.length) m.append(el('div', 'm-empty', s.filter === 'unread' ? Tx('Žiadne neprečítané maily v skupine') : Tx('Skupina nemá v doručenej pošte žiadne maily')));
    else {
      const ul = el('ul', 'm-list');
      for (const x of list.slice(0, s.shown)) ul.append(riadok(x));
      m.append(ul);
      if (list.length > s.shown) m.append(btn('m-btn wide m-more', Tx('Zobraziť ďalšie (') + (list.length - s.shown) + ')', () => { s.shown += KROK; skupina(); }));
    }
    m.append(plna());
  }
  function riadok(x) {                               // riadok mailu – ťuknutím spoločný detail Pošty (akcie Prečítané / Archív / Zmazať sú v ňom)
    const li = el('li', 'm-row' + (x.unread ? ' unread' : '')), b = btn('m-row-btn', null, () => M.mails.open(x, () => { if (tu()) load(); }));
    const meta = el('div', 'm-meta'); meta.append(el('span', null, x.from || x.from_addr || ''), el('span', null, x.time || ''));
    const sn = el('div', 'm-snip'); sn.append(...M.mails.stav(x));
    const c = M.mails.chip(x); if (c) sn.append(c);
    sn.append(document.createTextNode(x.snip || ''));
    b.append(meta, el('div', 'm-subj', x.subj || Tx('(bez predmetu)')), sn);
    li.append(b);
    return li;
  }

  /* Celá skupina jednou akciou: službe sa posiela len skupina, akcia a stav – ktoré maily to sú, vyberie služba sama. */
  async function hromadne(g, action, scope) {
    if (s.busy) return; s.busy = true;
    toast(Tx('Pracujem…'), 20);
    let r = await api('/api/groups/' + encodeURIComponent(g.id) + '/process', { action, scope, confirm: true });
    if (!r || !r.ok) { s.busy = false; toast('⚠️ ' + ((r && r.error) || Tx('akcia sa nespustila')), 6); return; }
    let hotove = (r.applied || []).length, zlyhalo = (r.failed || []).length, chyba = '';
    if (r.started) {                                 // označenie prečítania beží na pozadí (zápis do schránky) – počká sa na koniec behu
      for (let i = 0; i < CAKAJ_N; i++) { await new Promise(f => setTimeout(f, CAKAJ_MS)); const st = await api('/api/run_status'); if (!st || !st.running) break; }
      const b = r.bulk_id ? await api('/api/bulk/' + r.bulk_id) : null;
      if (b && b.ok && b.bulk) { hotove = (b.bulk.applied || []).length; zlyhalo = (b.bulk.failed || []).length; if (b.bulk.status === 'error') chyba = b.bulk.error || Tx('beh zlyhal'); }
    }
    s.busy = false;
    toast(chyba ? '⚠️ ' + chyba : (action === 'mark_read' ? Tx('Označené ako prečítané: ') : Tx('Označené ako vybavené: ')) + hotove + (zlyhalo ? Tx(' · zlyhalo ') + zlyhalo : '') + Tx(' – vrátiš v plnej verzii (Nastavenia › Audit)'), 6);
    await M.mails.get(true);
    if (tu()) load();
  }

  M.skupiny = { zorad };
  M.screen('skupiny', { title: Tx('Skupiny'), parent: 'viac', render() { s.cur = null; s.ids = null; load(); } });
})();
