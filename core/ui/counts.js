/* ui/counts.js — F1 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §4 + §6):
   jednotné počítadlá ľavého menu (každá sekcia = OTVORENÉ položky), definície sekcií ako podtitul („prečo je to tu"),
   tooltipy počítadiel, Zdieľané skryté pri 0 zdieľaných úloh, tlačidlo ✔ Hotovo (decisions done, bez IMAP) v sekciách
   Treba odpovedať a Čaká na mňa — položka zmizne a počítadlo klesne bez reloadu.
   app.js má len hooky (≤ 1 riadok každý): renderRail (applyRail + title), renderCenter respond/waiting (view), mailCard (doneBtn),
   cardAction (afterDone), viewTriage (triageSub). Triage zoznam a filtre sa NEMENIA (ZERO CHANGE).
   Globály z app.js: MAILS, TASKS, CASES, state, viewList, renderRail, renderCenter, toast, esc. Z data.js: COUNTS, USERS, SETTINGS. */
(function(){
  const C = (typeof COUNTS !== 'undefined' && COUNTS) ? COUNTS : {};
  const WIN = C.window_days || ((typeof SETTINGS !== 'undefined' && SETTINGS.window_days) || 90);
  const isDo   = m => m.ai_kind === 'do' && m.priority !== 'info' && m.priority !== 'noise';
  const isWait = m => m.ai_kind === 'wait';
  const R_DAYS = (typeof C.respond_days === 'number') ? C.respond_days : 0;   // 27. 11. 2026: okno sekcie Treba odpovedať v dňoch (0 = bez okna); hodnotu dáva server (respond.max_age_days)
  const isFresh = m => !m.respond_old;   // príznak dáva server (serialize.mails) – jedno pravidlo pre veľkú obrazovku aj mobil
  const acc    = m => !state.account || m.acct === state.account;
  const n = (k) => (typeof C[k] === 'number' ? C[k] : 0);

  // Zoznamy sekcií (rovnaký výber ako doteraz + filter handled/replied — jediná zmena vo výbere mailov, plán §6 F1)
  const LISTS = {
    respond: () => MAILS.filter(m => isDo(m) && !m.handled && !m.replied && isFresh(m) && acc(m)),
    waiting: () => MAILS.filter(m => isWait(m) && !m.handled && acc(m)).sort((a, b) => (b.overdue_wait ? 1 : 0) - (a.overdue_wait ? 1 : 0)),   // F4: po lehote hore (stabilné)
  };
  // Počítadlá z MAILS (klesajú okamžite po akcii bez reloadu); ostatné z COUNTS (server, rovnaké okno ako sťahovanie)
  const NUM = {
    triage:  () => MAILS.filter(m => m.unread).length,
    respond: () => MAILS.filter(m => isDo(m) && !m.handled && !m.replied && isFresh(m)).length,
    waiting: () => MAILS.filter(m => isWait(m) && !m.handled).length,
    shared:  () => [...TASKS.today, ...TASKS.week, ...TASKS.later].filter(t => t.shared).length,
    cases:   () => `${CASES.filter(c => c.actions && c.actions.pending > 0).length}/${CASES.length}`,
    archive: () => n('archive'),
    trash:   () => n('trash'),
    sent:    () => (window.Sent && Sent.count()) || n('sent'),
  };
  const hidden = (k) => MAILS.filter(m => k === 'respond' ? (isDo(m) && (m.handled || m.replied)) : (isWait(m) && m.handled)).length;

  // Definície: title (nadpis sekcie), sub (podtitul = presná definícia), tip (tooltip počítadla v menu)
  const DEF = {
    triage:   { tip: () => Tx('Neprečítané v Doručených: ${NUM.triage()} · celkom ${MAILS.length} mailov (okno sťahovania ${WIN} dní) · ${1} bez AI verdiktu (staršie, pred aktiváciou)', {'NUM.triage()': NUM.triage(), 'MAILS.length': MAILS.length, WIN: WIN, 1: n('triage_noverdict')}) },
    respond:  { title: Tx('Treba odpovedať'),
                sub: () => Tx('AI verdikt „treba odpovedať" (mimo info/šum) · bez odpovede z aplikácie ani z Odoslanej pošty · bez ✔ Hotovo') + (hidden('respond') ? Tx(' · ${1} vybavených/odpovedaných skrytých', {1: hidden('respond')}) : '') + (R_DAYS ? Tx(' · len posledných ${1} dní', {1: R_DAYS}) : ''),
                tip: () => Tx('Otvorené: AI verdikt „treba odpovedať", mimo šum/info, bez odpovede (aplikácia aj Odoslaná pošta), bez ✔ Hotovo. Celkom s verdiktom: ${1}', {1: n('respond_total')}) },
    waiting:  { title: Tx('Čaká sa na odpoveď'), label: Tx('Čaká sa na odpoveď'),   // F4 (5. 11. 2026): premenované, lehota wait.days (ui/flow.js)
                sub: () => Tx('AI verdikt „čaká sa" (odpoveď druhej strany / úloha) · bez ✔ Hotovo · po lehote ${1} dní chip ⌛ (teraz ${2}) · nový mail od odosielateľa uzavrie automaticky', {1: n('wait_days') || 7, 2: MAILS.filter(m => isWait(m) && !m.handled && m.overdue_wait).length}) + (hidden('waiting') ? Tx(' · ${1} vybavených skrytých', {1: hidden('waiting')}) : ''),
                tip: () => Tx('Otvorené: AI verdikt „čaká sa", bez ✔ Hotovo; po lehote ${1} dní: ${2}. Celkom s verdiktom: ${3}', {1: n('wait_days') || 7, 2: n('overdue_wait'), 3: n('waiting_total')}) },
    drafts:   { tip: () => Tx('Navrhnuté odpovede čakajúce na odoslanie (stav draft)') },
    tasks:    { tip: () => Tx('Otvorené úlohy (hotové sa nepočítajú)') },
    calendar: { tip: () => Tx('Udalosti v kalendári') },
    cases:    { tip: () => Tx('Prípady s otvorenými akčnými akciami (odpoveď/úloha/udalosť) / všetky sledované prípady') },
    shared:   { tip: () => Tx('Otvorené úlohy zdieľané s iným používateľom (sekcia sa zobrazí, len ak existujú)') },
    archive:  { tip: () => Tx('Archivované za posledných ${WIN} dní (rovnaké okno ako sťahovanie)', {WIN: WIN}) },
    sent:     { tip: () => Tx('Odoslané za posledných ${C.sent_window_days || WIN} dní', {'C.sent_window_days || WIN': C.sent_window_days || WIN}) },
    trash:    { tip: () => Tx('V Koši za posledných ${WIN} dní (rovnaké okno ako sťahovanie)', {WIN: WIN}) },
  };

  function applyRail(views){
    for (let i = views.length - 1; i >= 0; i--) {
      const v = views[i], d = DEF[v.id];
      if (!d) continue;
      if (NUM[v.id]) v.count = NUM[v.id]();
      if (d.label) v.label = d.label;   // F4: „Čaká sa na odpoveď"
      v.title = d.tip ? d.tip() : '';
      if (v.id === 'shared' && !NUM.shared()) views.splice(i, 1);   // §7 Q6: Zdieľané skryť, kým 0 zdieľaných úloh
    }
    return views;
  }
  function view(id){ const d = DEF[id]; return viewList(d.title, d.sub(), LISTS[id]()); }
  function triageSub(list, win){
    const w = win || WIN;
    return (state.filter !== 'all' ? Tx('${n} z ${m} mailov · neprečítané hore · okno sťahovania ${w} dní', {n: list.length, m: MAILS.length, w: w}) : Tx('${n} mailov · neprečítané hore · okno sťahovania ${w} dní', {n: list.length, w: w}))
      + Tx(' · v Doručených ${MAILS.length}, z toho ${NUM.triage()} nepreč. a ${1} bez AI verdiktu (staršie)', {'MAILS.length': MAILS.length, 'NUM.triage()': NUM.triage(), 1: n('triage_noverdict')});
  }
  // ✔ Hotovo len v sekciách Treba odpovedať / Čaká na mňa (Triage, Archív, Kôš bez tlačidla — plán §6 F1)
  function doneBtn(m){
    if (!(state.view === 'respond' || state.view === 'waiting') || m.handled) return '';
    return `<button class="iconbtn" data-card-act="done" title="${Tx('✔ Hotovo — vybavené bez archivácie: zmizne z Treba odpovedať / Čaká na mňa, v Triage ostáva')}">✔</button>`;
  }
  function afterDone(type, m){
    if (type === 'done') { if (m) m.handled = true; toast(Tx('✔ Hotovo — vybavené (v Triage ostáva)'), 2); }
    else { if (m) m.handled = false; toast(Tx('↩ Vrátené medzi otvorené'), 2); }
  }

  window.Counts = { applyRail, view, triageSub, doneBtn, afterDone, lists: LISTS, nums: NUM, defs: DEF };
  // Prvé vykreslenie app.js prebehlo pred načítaním tohto modulu → prekresliť menu a aktuálny pohľad (vzor sent.js refreshCounts)
  if (typeof renderRail === 'function') renderRail();
  if (typeof renderCenter === 'function' && ['respond', 'waiting', 'triage'].includes(state.view)) renderCenter();
})();
