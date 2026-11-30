/* Mobilné zobrazenie – Odpovede: Treba odpovedať · Návrhy · Čaká sa · Hotové (17. 11. 2026: štvrtá karta = zodpovedané / vybavené).
   Rozhranie: /api/mails (spoločný zoznam z m_posta.js), /api/action {type:'done'}, /api/drafts, /api/draft/<id>, /api/draft_action.
   Výber mailov je rovnaký ako na veľkej obrazovke (ui/counts.js): treba = AI „treba konať“, nevybavené a nezodpovedané; čaká sa = AI „čaká sa“, nevybavené. */
(() => {
  const { el, btn, api, toast } = M;
  const s = { tab: 'treba', drafts: null, open: null, busy: false };
  const jeTreba = m => m.ai_kind === 'do' && m.priority !== 'info' && m.priority !== 'noise' && !m.handled && !m.replied && !m.respond_old;   // 27. 11. 2026: respond_old = starší než okno sekcie (dáva server)
  const jeCaka = m => m.ai_kind === 'wait' && !m.handled;
  /* 17. 11. 2026 (doplnok TG): karta „Hotové“ = maily, ktoré z Treba / Čaká sa zmizli, lebo sú zodpovedané alebo vybavené */
  const jeHotove = m => (m.ai_kind === 'do' && m.priority !== 'info' && m.priority !== 'noise' && (m.handled || m.replied)) || (m.ai_kind === 'wait' && m.handled);

  async function load(main, force) {
    main.textContent = ''; main.append(el('div', 'm-empty', Tx('Načítavam…')));
    const [mails, dr] = await Promise.all([M.mails.get(force), api('/api/drafts')]);
    if (!mails) { main.textContent = ''; main.append(el('div', 'm-empty', Tx('Poštu sa nepodarilo načítať'))); return; }
    s.mails = mails; s.drafts = dr && Array.isArray(dr.drafts) ? dr.drafts : [];
    draw(main);
  }
  function lists() {
    const all = M.mails.cached || s.mails;
    return { treba: all.filter(jeTreba), caka: all.filter(jeCaka).sort((a, b) => (b.overdue_wait ? 1 : 0) - (a.overdue_wait ? 1 : 0)),
      hotove: all.filter(jeHotove).sort((a, b) => (b.ts || 0) - (a.ts || 0)) };   // najnovšie hore
  }
  async function refresh(main) { s.mails = (await M.mails.get(false)) || s.mails; draw(main); }

  function draw(main) {
    main.textContent = '';
    const L = lists(), seg = el('div', 'm-seg four');   // doplnok TG: štyri karty, kratšie popisy (zmestia sa na 360 px)
    for (const [k, t] of [['treba', Tx('Treba ') + L.treba.length], ['navrhy', Tx('Návrhy ') + s.drafts.length], ['caka', Tx('Čaká ', null, 'ui_mobil_posta') + L.caka.length], ['hotove', Tx('Hotové ') + L.hotove.length]])
      seg.append(btn(s.tab === k ? 'on' : '', t, () => { s.tab = k; s.open = null; draw(main); }));
    main.append(seg);
    if (s.tab === 'navrhy') return drawDrafts(main);
    const list = L[s.tab];
    if (!list.length) { main.append(el('div', 'm-empty', s.tab === 'treba' ? Tx('Nič nečaká na tvoju odpoveď') : s.tab === 'hotove' ? Tx('Zatiaľ nič vybavené') : Tx('Na nič sa nečaká'))); return; }
    const ul = el('ul', 'm-list');
    for (const m of list.slice(0, 60)) ul.append(mailRow(m, main));
    main.append(ul);
    if (list.length > 60) main.append(el('div', 'm-empty', Tx('Zobrazených prvých 60 z ') + list.length + Tx(' – zvyšok v plnej verzii')));
  }

  function mailRow(m, main) {
    const li = el('li', 'm-row' + (m.overdue_wait && s.tab === 'caka' ? ' late' : m.unread ? ' unread' : ''));
    const b = btn('m-row-btn', null, () => { s.open = s.open === m.id ? null : m.id; draw(main); });
    const meta = el('div', 'm-meta'); meta.append(el('span', null, m.from || m.from_addr || ''), el('span', null, m.time || ''));
    const snip = el('div', 'm-snip');
    snip.append(...M.mails.stav(m));   // 17. 11. 2026: skutočný stav (návrh – neodoslaný / zodpovedané / vybavené) pred textom AI
    if (m.overdue_wait && s.tab === 'caka') snip.append(el('span', 'm-chip do', Tx('po lehote')));
    snip.append(document.createTextNode(m.ai_verdict || m.snip || ''));
    b.append(meta, el('div', 'm-subj', m.subj || Tx('(bez predmetu)')), snip);
    li.append(b);
    if (s.open === m.id) {
      const a = el('div', 'm-acts');
      a.append(btn('m-btn primary', Tx('Otvoriť'), () => M.mails.open(m, () => refresh(main))));
      if (s.tab === 'hotove') { if (m.handled && !m.replied) a.append(btn('m-btn', m.ai_kind === 'wait' ? Tx('Vrátiť medzi Čaká sa') : Tx('Vrátiť medzi Treba'), () => vratit(m, main))); }   // zodpovedaný mail sa vrátiť nedá (odpoveď odišla)
      else a.append(btn('m-btn', Tx('✔ Hotovo'), () => hotovo(m, main)));
      // doplnok TG: k mailu s otvoreným návrhom sa nový návrh nepíše – otvorí sa ten existujúci v karte Návrhy
      if (s.tab === 'treba') a.append(m.draft ? btn('m-btn wide', Tx('Otvoriť návrh'), () => { s.tab = 'navrhy'; s.open = m.draft; draw(main); })
                                              : btn('m-btn wide', Tx('✍ Navrhnúť odpoveď'), () => navrhni(m, main)));
      li.append(a);
    }
    return li;
  }
  /* AI napíše návrh odpovede (uloží sa medzi Navrhnuté) – nič sa neodosiela, odoslanie je až tvoje dvojité ťuknutie v Navrhnutých. */
  async function navrhni(m, main) {
    const r = await M.mails.navrhni(m);   // 17. 11. 2026: spoločná funkcia s detailom mailu (ui/m/m_posta.js)
    if (!r) return;
    const dr = await api('/api/drafts'); s.drafts = dr && Array.isArray(dr.drafts) ? dr.drafts : s.drafts;
    s.tab = 'navrhy'; s.open = r.draft_id || null; toast(Tx('Návrh je pripravený – skontroluj ho')); draw(main);
  }
  async function hotovo(m, main) {
    if (s.busy) return; s.busy = true;
    const r = await api('/api/action', { type: 'done', id: m.id }); s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
    m.handled = true; s.open = null; toast(Tx('Vybavené – v Pošte ostáva')); draw(main);
  }
  /* Zrušenie Hotovo (služba: /api/action {type:'undone'}, src/modules/actions_done.py) – mail sa vráti medzi Treba / Čaká sa. */
  async function vratit(m, main) {
    if (s.busy) return; s.busy = true;
    const r = await api('/api/action', { type: 'undone', id: m.id }); s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
    m.handled = false; s.open = null; toast(Tx('Vrátené medzi otvorené')); draw(main);
  }

  /* ── Navrhnuté odpovede ── */
  function drawDrafts(main) {
    if (!s.drafts.length) { main.append(el('div', 'm-empty', Tx('Žiadne navrhnuté odpovede'))); return; }
    const ul = el('ul', 'm-list');
    for (const d of s.drafts) {
      const li = el('li', 'm-row');
      const b = btn('m-row-btn', null, () => { s.open = s.open === d.id ? null : d.id; draw(main); });
      const meta = el('div', 'm-meta'); meta.append(el('span', null, Tx('Komu: ') + (d.to_addr || '?')), el('span', null, ({ button: Tx('návrh AI'), assistant: Tx('návrh AI'), mailchat: Tx('návrh AI'), autoproc: Tx('automatika'), automation: Tx('automatika') })[d.source] || Tx('návrh', null, 'ui_mobil_posta')));
      const snip = el('div', 'm-snip'); snip.append(el('span', 'm-chip do', Tx('neodoslaný')), document.createTextNode((d.body || '').replace(/\s+/g, ' ').slice(0, 140)));   // doplnok TG: stav návrhu
      b.append(meta, el('div', 'm-subj', d.subject || Tx('(bez predmetu)')), snip);
      li.append(b);
      if (s.open === d.id) li.append(draftActs(d, main, null));
      ul.append(li);
    }
    main.append(ul);
  }
  function dvakrat(b, text, otazka, fn) {            // dvojité ťuknutie namiesto okna s otázkou
    b.addEventListener('click', () => {
      if (b.classList.contains('sure')) return fn();
      b.classList.add('sure'); b.textContent = otazka;
      setTimeout(() => { b.classList.remove('sure'); b.textContent = text; }, 3000);
    });
    return b;
  }
  function draftActs(d, main, close) {
    const a = el('div', close ? 'm-foot' : 'm-acts');
    a.append(dvakrat(btn('m-btn primary', Tx('Odoslať')), Tx('Odoslať'), Tx('Naozaj?'), () => draftAct(d, 'send', main, close)));
    if (!close) a.append(btn('m-btn', Tx('Upraviť'), () => edit(d, main)));
    a.append(dvakrat(btn('m-btn danger', Tx('Zahodiť')), Tx('Zahodiť'), Tx('Naozaj?'), () => draftAct(d, 'dismiss', main, close)));
    return a;
  }
  async function draftAct(d, action, main, close, extra) {
    if (s.busy) return false; s.busy = true;
    const r = await api('/api/draft_action', Object.assign({ id: d.id, action }, extra || {})); s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 6); return false; }
    if (action === 'update') { Object.assign(d, extra); toast(Tx('Návrh uložený')); }
    else { s.drafts = s.drafts.filter(x => x.id !== d.id); if (action === 'dismiss') { const lm = (M.mails.cached || []).find(x => x.draft === d.id); if (lm) lm.draft = null; }   // 17. 11. 2026: štítok „návrh pripravený“ zmizne so zahodeným návrhom
      toast(action === 'send' ? Tx('Odoslané') : Tx('Návrh zahodený')); s.open = null; if (close) close(); if (action === 'send') s.mails = (await M.mails.get(true)) || s.mails; }   // po odoslaní znova načítať: zodpovedaný mail zmizne z Treba
    draw(main); return true;
  }
  function edit(d, main) {
    M.detail((body, foot, close) => {
      const komu = el('input', 'm-field'); komu.type = 'email'; komu.value = d.to_addr || ''; komu.setAttribute('aria-label', Tx('Komu')); komu.autocomplete = 'off';
      const pred = el('input', 'm-field'); pred.type = 'text'; pred.value = d.subject || ''; pred.setAttribute('aria-label', Tx('Predmet'));
      const text = el('textarea', 'm-field'); text.value = d.body || ''; text.setAttribute('aria-label', Tx('Text odpovede'));
      body.append(el('h1', 'm-h', Tx('Úprava odpovede')), el('div', 'm-sub', Tx('Na: ') + (d.orig_from || '?') + ' · ' + (d.orig_subject || '')));
      if (d.reason) { const ai = el('div', 'm-ai'); ai.append(el('b', null, Tx('✦ Prečo tento návrh')), document.createTextNode(d.reason)); body.append(ai); }
      body.append(el('div', 'm-flabel', Tx('Komu')), komu, el('div', 'm-flabel', Tx('Predmet')), pred, el('div', 'm-flabel', 'Text'), text);
      if (d.attach_count) body.append(el('div', 'm-sub', Tx('📎 Prílohy: ') + d.attach_count + Tx(' – upravíš v plnej verzii')));
      const f = el('footer', 'm-foot');
      const uloz = () => draftAct(d, 'update', main, null, { to_addr: komu.value.trim(), subject: pred.value, body: text.value });
      f.append(btn('m-btn', Tx('Uložiť'), uloz));
      f.append(dvakrat(btn('m-btn primary', Tx('Uložiť a odoslať')), Tx('Uložiť a odoslať'), Tx('Naozaj odoslať?'), async () => { if (await uloz()) draftAct(d, 'send', main, close); }));
      foot.replaceWith(f);
    });
  }

  M.screen('odpovede', { title: Tx('Odpovede'), icon: '↩', label: Tx('Odpovede'), render(main) { s.open = null; if (M.st.otvorNavrh) { s.tab = 'navrhy'; s.open = M.st.otvorNavrh; M.st.otvorNavrh = null; } load(main, true); } });   // 17. 11. 2026: otvorNavrh = návrh práve vytvorený z detailu mailu
})();
