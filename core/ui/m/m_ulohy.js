/* Mobilné zobrazenie – Úlohy: otvorené v skupinách podľa termínu, odškrtnutie s vrátením späť, detail, nová úloha, úprava, Hotové.
   Rozhranie (to isté ako plná verzia – ui/app_pohlady.js, ui/bulk_tasks.js): GET /api/tasks,
   POST /api/task_action {type: create | update | done | reopen} a {type:'bulk', op:'postpone', ids:[id]} (termín +7 dní). */
(() => {
  const { el, btn, api, toast } = M;
  const SPAT_S = 7;                                  // koľko sekúnd ostáva ponuka „Vrátiť späť“ po odškrtnutí
  const NAZVY = { late: Tx('Po termíne'), today: Tx('Dnes'), week: Tx('Tento týždeň'), later: Tx('Neskôr'), none: Tx('Bez termínu') };
  const s = { tab: 'open', data: null, undo: null, undoT: null, busy: false };
  const p2 = n => String(n).padStart(2, '0');
  const den = d => d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate());     // miestny deň RRRR-MM-DD
  function plus(d, n) { const x = new Date(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10) + n); return den(x); }
  const termin = t => (/^\d{4}-\d{2}-\d{2}/.test(t.due || '') ? t.due.slice(0, 10) : '');
  function fmt(d) { return d ? I18N.den(new Date(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)), true) : ''; }

  /* Čistá logika (test tests/test_mobil_ulohy_kalendar.py): otvorené úlohy → skupiny v poradí po termíne, dnes, tento týždeň
     (do 7 dní – ako služba), neskôr, bez termínu; v skupine podľa termínu vzostupne. Prázdne skupiny sa nevracajú. */
  function skupiny(tasks, dnes) {
    const g = { late: [], today: [], week: [], later: [], none: [] }, tyz = plus(dnes, 7);
    for (const t of tasks || []) {
      const d = termin(t);
      g[!d ? 'none' : d < dnes ? 'late' : d === dnes ? 'today' : d <= tyz ? 'week' : 'later'].push(t);
    }
    for (const k of Object.keys(g)) if (k !== 'none') g[k].sort((a, b) => termin(a).localeCompare(termin(b)));
    return Object.keys(g).filter(k => g[k].length).map(k => ({ k, nazov: NAZVY[k], items: g[k] }));
  }

  const main = () => document.getElementById('main');
  async function load(force) {
    const m = main();
    if (!s.data || force) {
      if (!s.data) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Načítavam…'))); }
      const r = await api('/api/tasks');
      if (!r || !r.ok) { if (M.st.cur === 'ulohy') { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Úlohy sa nepodarilo načítať') + (r && r.error ? ' (' + r.error + ')' : ''))); } return; }
      s.data = r;
    }
    if (M.st.cur === 'ulohy') draw();
  }
  function draw() {
    const m = main(); m.textContent = '';
    const seg = el('div', 'm-seg');
    for (const [k, t] of [['open', Tx('Otvorené ') + s.data.open.length], ['done', Tx('Hotové ') + s.data.done.length]])
      seg.append(btn(s.tab === k ? 'on' : '', t, () => { s.tab = k; draw(); }));
    m.append(seg);
    if (s.undo) {                                    // práve odškrtnutá úloha – dá sa hneď vrátiť
      const u = el('div', 'm-undo'); u.append(el('span', null, Tx('✓ Hotové: ') + s.undo.title), btn('m-btn', Tx('↩ Vrátiť späť'), () => stav(s.undo, false)));
      m.append(u);
    }
    if (s.tab === 'done') {
      if (!s.data.done.length) { m.append(el('div', 'm-empty', Tx('Žiadne hotové úlohy'))); return; }
      const ul = el('ul', 'm-list'); for (const t of s.data.done.slice(0, 60)) ul.append(row(t)); m.append(ul);
      if (s.data.done.length > 60) m.append(el('div', 'm-empty', Tx('Zobrazených posledných 60 z ') + s.data.done.length + Tx(' – zvyšok v plnej verzii')));
      return;
    }
    const sk = skupiny(s.data.open, den(new Date()));
    if (!sk.length) { m.append(el('div', 'm-empty', Tx('Žiadne otvorené úlohy'))); return; }
    for (const g of sk) {
      m.append(el('div', 'm-lbl' + (g.k === 'late' ? ' warn' : ''), g.nazov + ' · ' + g.items.length));
      const ul = el('ul', 'm-list'); for (const t of g.items) ul.append(row(t, g.k === 'late')); m.append(ul);
    }
  }
  /* Riadok úlohy: vľavo krúžok (odškrtnutie / znovu otvorenie), vpravo názov a termín – ťuknutím detail. Používa aj Kalendár. */
  function row(t, late) {
    const hot = t.status === 'done', li = el('li', 'm-row m-task' + (hot ? ' done' : late ? ' late' : ''));
    const c = btn('m-check' + (hot ? ' on' : ''), null, () => stav(t, !hot)); c.append(el('span', null, hot ? '✓' : ''));
    c.setAttribute('aria-label', hot ? Tx('Znovu otvoriť úlohu') : Tx('Označiť úlohu ako hotovú'));
    const b = btn('m-row-btn', null, () => open(t));
    const sn = el('div', 'm-snip');
    const d = termin(t); if (d) sn.append(el('span', 'm-chip' + (late ? ' do' : ' wait'), '📅 ' + fmt(d)));
    if (t.ai_auto) sn.append(el('span', 'm-chip', '🤖 AI-auto')); else if (t.source === 'ai') sn.append(el('span', 'm-chip', Tx('AI z mailu')));
    if (t.email_rowid) sn.append(el('span', 'm-chip wait', Tx('✉ mail')));
    sn.append(document.createTextNode((t.notes || '').replace(/\s+/g, ' ').slice(0, 120)));
    b.append(el('div', 'm-subj', t.title || Tx('(bez názvu)')), sn);
    li.append(c, b);
    return li;
  }
  function presun(t, hot) {                          // stav v pamäti po úspešnej akcii – bez nového načítania
    const d = s.data; if (!d) return;
    d.open = d.open.filter(x => x.id !== t.id); d.done = d.done.filter(x => x.id !== t.id);
    t.status = hot ? 'done' : 'open';
    (hot ? d.done : d.open).unshift(t);
  }
  async function stav(t, hot, close) {
    if (s.busy) return; s.busy = true;
    const r = await api('/api/task_action', { type: hot ? 'done' : 'reopen', id: t.id }); s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
    presun(t, hot);
    clearTimeout(s.undoT); s.undo = null;
    if (hot) { s.undo = t; s.undoT = setTimeout(() => { s.undo = null; if (M.st.cur === 'ulohy') draw(); }, SPAT_S * 1000); }
    if (hot && M.st.cur !== 'ulohy') toast(Tx('Úloha je hotová – vrátiš ju v Úlohách'));
    else toast(Tx('Úloha je znovu otvorená'));
    if (close) close();
    obnov();
  }
  function obnov() { if (M.st.cur === 'ulohy') draw(); else if (s.poZmene) s.poZmene(); }   // poZmene: obrazovka, ktorá úlohu otvorila (Kalendár)

  function open(t) {
    M.detail((body, foot, close) => {
      const hot = t.status === 'done', d = termin(t);
      body.append(el('h1', 'm-h', t.title || Tx('(bez názvu)')));
      const sub = el('div', 'm-sub'); sub.append(el('span', 'm-chip ' + (hot ? 'ok' : 'do'), hot ? Tx('✓ hotová') : Tx('otvorená')), document.createTextNode(d ? Tx('Termín: ') + fmt(d) : Tx('Bez termínu')));
      body.append(sub);
      if (t.ai_auto || t.source === 'ai') body.append(el('div', 'm-sub', t.ai_auto ? Tx('🤖 Úloha asistenta (AI-auto)') : Tx('Úlohu vytvorila AI z mailu')));
      body.append(el('div', 'm-flabel', Tx('Poznámka')), el('pre', 'm-text m-card', t.notes || '—'));
      if (t.email_rowid) body.append(btn('m-link', Tx('✉ Súvisiaci mail'), async () => {
        const ml = await M.mails.get(false), m = (ml || []).find(x => String(x.id) === String(t.email_rowid));
        if (!m) { toast(Tx('Mail nie je v doručenej pošte – otvoríš ho v plnej verzii'), 5); return; }
        close(); M.mails.open(m, () => {});
      }));
      if (!hot) {
        const a = el('div', 'm-acts flat');
        a.append(btn('m-btn', Tx('✎ Upraviť'), () => formular(t)), btn('m-btn', Tx('📅 +7 dní'), () => posun(t, close)));
        body.append(a);
      }
      foot.append(btn('m-btn primary', hot ? Tx('↩ Znovu otvoriť') : Tx('✓ Hotovo'), () => stav(t, !hot, close)));
    });
  }
  async function posun(t, close) {
    if (s.busy) return; s.busy = true;
    const r = await api('/api/task_action', { type: 'bulk', op: 'postpone', ids: [t.id] }); s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
    toast(Tx('Termín posunutý o 7 dní')); close(); await znova();
  }
  async function znova() { const r = await api('/api/tasks'); if (r && r.ok) s.data = r; obnov(); }

  /* Nová úloha (t = null) alebo úprava názvu, termínu a poznámky. */
  function formular(t) {
    M.detail((body, foot, close) => {
      const naz = el('input', 'm-field'); naz.type = 'text'; naz.value = t ? t.title || '' : ''; naz.maxLength = 200; naz.setAttribute('aria-label', Tx('Názov úlohy')); naz.placeholder = Tx('Čo treba urobiť');
      const ter = el('input', 'm-field'); ter.type = 'date'; ter.value = t ? termin(t) : ''; ter.setAttribute('aria-label', Tx('Termín'));
      const poz = el('textarea', 'm-field short'); poz.value = t ? t.notes || '' : ''; poz.setAttribute('aria-label', Tx('Poznámka'));
      body.append(el('h1', 'm-h', t ? Tx('Úprava úlohy') : Tx('Nová úloha')), el('div', 'm-flabel', Tx('Názov', null, 'ui_mobil_moduly')), naz, el('div', 'm-flabel', Tx('Termín (nepovinný)')), ter, el('div', 'm-flabel', Tx('Poznámka')), poz);
      if (t && ter.value) body.append(btn('m-btn wide', Tx('Zrušiť termín'), () => { ter.value = ''; }));
      foot.append(btn('m-btn', Tx('Zrušiť'), close), btn('m-btn primary', Tx('Uložiť'), async () => {
        const title = naz.value.trim();
        if (!title) { toast(Tx('Zadaj názov úlohy')); naz.focus(); return; }
        if (s.busy) return; s.busy = true;
        const telo = { title, due: ter.value, notes: poz.value };
        const r = await api('/api/task_action', t ? Object.assign({ type: 'update', id: t.id }, telo) : Object.assign({ type: 'create' }, telo)); s.busy = false;
        if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('uloženie zlyhalo')), 5); return; }
        toast(t ? Tx('Úloha upravená') : Tx('Úloha vytvorená')); close();
        if (!t) s.tab = 'open';
        await znova();
      }));
      if (!t) naz.focus();
    });
  }

  /* Spoločné pre Kalendár: tie isté úlohy v pamäti, ten istý riadok a detail. */
  M.ulohy = {
    skupiny, plus, den, termin, fmt, row,
    async get(force) { if (!s.data || force) { const r = await api('/api/tasks'); if (!r || !r.ok) return null; s.data = r; } return s.data; },
    set poZmene(fn) { s.poZmene = fn; },
  };
  M.screen('ulohy', {
    title: Tx('Úlohy'), icon: '✓', label: Tx('Úlohy'),
    top(top) { const b = btn('m-icon', '＋', () => formular(null)); b.setAttribute('aria-label', Tx('Nová úloha')); top.append(b); },
    render() { s.poZmene = null; load(true); },
  });
})();
