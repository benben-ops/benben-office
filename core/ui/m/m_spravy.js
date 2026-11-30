/* Mobilné zobrazenie – Správy: zoznam vlákien (neprečítané navrchu, náhľad poslednej správy, značka kanála), počet neprečítaných
   v hornej lište každej obrazovky a čistá logika vlákna (rozbor záznamu Telegramu a e-mailu, veta o ceste odoslania).
   Vlákno ako rozhovor je v m_spravy_vlakno.js. Rozhranie (to isté ako plná verzia – ui/messages.js, src/api/routes_msg.py):
   GET /api/msg/threads, GET /api/msg/unread. Bez prideleného modulu Správy služba vracia 403 – obrazovka aj tlačidlo sa neponúknu. */
(() => {
  const { el, btn, api } = M;
  const POCET_MS = 30000;                            // obnova počtu neprečítaných (plná verzia: 30 s)
  const s = { threads: null, unread: 0, ok: null, zistuje: null, timer: null, b: null };
  const p2 = n => String(n).padStart(2, '0');
  const denKluc = d => d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate();

  /* ── čistá logika (test tests/test_mobil_spravy_skupiny.py) ── */
  function kanal(t) { const p = (t && t.last_preview) || ''; return p.startsWith('✉️') ? '✉️' : p.startsWith('📱') ? '📱' : '💬'; }
  function nahlad(t) {                               // jeden riadok: e-mail → predmet, Telegram → text, chat → prvý riadok
    const p = (t && t.last_preview) || '';
    if (p.startsWith('✉️')) { const m = /Predmet: ([^\n]*)/.exec(p); return m ? m[1] : 'e-mail'; }
    if (p.startsWith('📱')) { const i = p.indexOf('\n\n'); return i > 0 ? tgTelo(p.slice(i + 2)).replace(/\s+/g, ' ') : 'Telegram'; }   // značky prepisu: preklad pri výpise (v slovenčine bez zmeny)
    return p.replace(/\s+/g, ' ');
  }
  /* Značka stavu doručenia poslednej správy Telegramu (⏳ / ⚠️ nedoručené / 🚫 zrušené) v jazyku obrazovky, bez dôvodu (ten je vo vlákne); inak ''. */
  function znackaDorucenia(t) {
    const p = (t && t.last_preview) || '';
    return p.startsWith('📱') && tgCasti(p).sys ? tgStav(tgCasti(p).sys).split(' – ')[0] : '';
  }
  function zorad(threads) {                          // neprečítané navrchu, potom podľa poslednej aktivity (najnovšie prvé)
    const at = t => t.last_msg_at || t.created_at || '';
    return (threads || []).slice().sort((a, b) => (b.unread > 0) - (a.unread > 0) || at(b).localeCompare(at(a)));
  }
  function tgCasti(raw) {                            // záznam Telegramu → text správy + stavový riadok (čaká / nedoručené / zrušené)
    let body = String(raw || '').replace(/^📱[^\n]*\n[^\n]*\n\n?/, ''), sys = '';
    const x = /\n\n(⏳|⚠️ nedoručené|🚫 zrušené|✖ nedoručené)/.exec(body);
    if (x) { sys = body.slice(x.index + 2); body = body.slice(0, x.index); }
    return { body, sys };
  }
  /* Značky stavu doručenia a prepisu sú v tele správy uložené slovensky (služba aj tgCasti ich hľadajú v slovenskom znení); prekladajú sa až pri výpise
     – zhodne s plnou verziou (ui/messages.js tgSys, tgTelo). V slovenčine vráti text bez zmeny. */
  const tgStav = s => String(s || '').replace(/^⏳ čaká na doručenie mostom/, () => Tx('⏳ čaká na doručenie mostom')).replace(/^⚠️ nedoručené –/, () => Tx('⚠️ nedoručené –')).replace(/^🚫 zrušené/, () => Tx('🚫 zrušené'));
  const tgTelo = s => String(s || '').replace(/^🎤 \[hlasová správa – prepis\]/m, () => Tx('🎤 [hlasová správa – prepis]')).replace(/^📎 \[príloha: ([^\]\n]*) – obsah\]/m, (m, typ) => Tx('📎 [príloha: ${typ} – obsah]', {typ: typ}));
  function mailCasti(m) {                            // záznam e-mailu → od, komu, predmet, text (hlavička je v údajoch správy alebo v jej texte)
    const meta = (m && m.meta) || {}, body = String((m && m.body) || '');
    const h = /^✉️[^\n]*\n(?:Od: ([^\n]*)\n)?(?:Komu: ([^\n]*)\n)?(?:Predmet: ([^\n]*))?\n*/.exec(body) || [];
    return { from: meta.from || h[1] || '', to: meta.to || h[2] || '', subj: meta.subject || h[3] || Tx('(bez predmetu)'),
             text: body.replace(/^✉️[^\n]*\n(?:Od:[^\n]*\n)?(?:Komu:[^\n]*\n)?(?:Predmet:[^\n]*)?\n*/, '').replace(/\n\nPrílohy: (?=[^\n]*$)/, () => '\n\n' + Tx('Prílohy: ')) };   // popis „Prílohy:“ je v údajoch slovenský – preklad pri výpise
  }
  const kratko = a => String(a || '').replace(/<[^>]*>/g, '').trim().split(',')[0].trim() || String(a || '');
  const moje = (m, ja) => m.direction === 'out' || m.kind === 'claude' || (m.kind !== 'email' && m.kind !== 'telegram' && m.sender_id === ja);
  /* Veta pod poľom správy: čo vybraná cesta Telegramu znamená a či je zamknutá. Vracia časti [{t: 'text' | 'zamok' | 'paticka', s}]
     – znenie zhodné s plnou verziou (ui/messages.js hintHtml). casDo = už naformátovaný čas, do ktorého je rozhovor otvorený. */
  function vetaCesty(tg, cesta, casDo) {
    if (!tg || (cesta !== 'telegram' && cesta !== 'tg_oznam')) return [];
    if (cesta === 'telegram') {
      const r = tg.rozhovor || {};
      if (r.stav === 'otvorene') return [{ t: 'text', s: Tx('👤 Príde do vášho súkromného rozhovoru (robot v tvojom profile). Rozhovor je otvorený do ') + (casDo || '') + '.' }];
      return [{ t: 'zamok', s: Tx('🔒 Rozhovor je zamknutý – ') + (r.dovod || '') + '.' }, { t: 'text', s: Tx(' Odomkne ho správa kontaktu vo vašom rozhovore; dovtedy 📣 oznam robota alebo ✉️ e-mail.') }];
    }
    const o = tg.oznam || {}, out = [{ t: 'text', s: Tx('📣 Pošle robot centrály pod svojím menom; kontakt naň nemôže odpovedať. Na koniec sa pridá: ') }, { t: 'paticka', s: '„' + (o.paticka || '') + '“' }];
    if (o.stav === 'neda_sa') { out.push({ t: 'zamok', s: Tx(' 🔒 Oznam robota zatiaľ nejde – ') + (o.dovod || '') + '.' }); if (o.rada) out.push({ t: 'text', s: ' ' + o.rada }); }
    else if (o.stav === 'neoverene') out.push({ t: 'text', s: Tx(' Robot tomuto kontaktu ešte nepísal – ak si ho kontakt nespustil, Telegram oznam odmietne.') });
    return out;
  }
  /* Odtlačok vlákna: zmení sa, keď pribudne správa, zmení sa stav doručenia, zámok rozhovoru alebo stav vlákna → vtedy sa prekresľuje. */
  function stopa(t) {
    const tg = (t && t.tg) || {};
    return [(t && t.status) || '', (tg.rozhovor || {}).stav || '', (tg.oznam || {}).stav || '', ((tg.cakajuce || []).map(c => c.outbox_id + (c.chyba || ''))).join('+')]
      .concat(((t && t.messages) || []).map(m => m.id + ':' + String(m.body || '').length + ':' + ((m.meta || {}).tg_stav || '') + (m.deleted ? 'x' : ''))).join('|');
  }
  function cas(iso, dlhy, teraz) {                   // dnes = hodina, inak deň a mesiac; dlhy = dátum aj čas
    const d = new Date(iso); if (!iso || isNaN(d)) return '';
    const n = teraz || new Date(), hm = p2(d.getHours()) + ':' + p2(d.getMinutes()), dm = I18N.den(d);
    if (dlhy) return dm + ' ' + d.getFullYear() + ' ' + hm;
    if (denKluc(d) === denKluc(n)) return hm;
    return dm + (d.getFullYear() !== n.getFullYear() ? ' ' + d.getFullYear() : '');
  }
  function denNazov(iso, teraz) {                    // oddeľovač dní vo vlákne
    const d = new Date(iso), n = teraz || new Date(); if (isNaN(d)) return '';
    if (denKluc(d) === denKluc(n)) return Tx('Dnes');
    const v = new Date(n.getFullYear(), n.getMonth(), n.getDate() - 1);
    if (denKluc(d) === denKluc(v)) return Tx('Včera');
    return [Tx('nedeľa'), Tx('pondelok'), Tx('utorok'), Tx('streda'), Tx('štvrtok'), Tx('piatok'), Tx('sobota')][d.getDay()] + ' ' + I18N.den(d, d.getFullYear() !== n.getFullYear());
  }
  const kb = n => (n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' kB');

  /* ── počet neprečítaných: tlačidlo 💬 v hornej lište každej obrazovky ── */
  function znacka() {
    const b = s.b; if (!b) return;
    b.hidden = !s.ok; document.body.classList.toggle('m-ma-spravy', !!s.ok);   // vlastná obrazovka Správ nahrádza v /m plávajúce okno správ (m.css)
    const st = b.querySelector('.m-badge'); if (st) { st.textContent = s.unread > 99 ? '99+' : String(s.unread); st.hidden = !s.unread; }
    b.setAttribute('aria-label', Tx('Správy') + (s.unread ? Tx(' – neprečítané: ') + s.unread : ''));
  }
  function nastav(n) { s.unread = Number(n) || 0; znacka(); }
  async function zisti() { const r = await api('/api/msg/unread'); s.ok = !!(r && r.ok); if (s.ok) nastav(r.unread); else znacka(); return s.ok; }
  function dostupne() { if (!s.zistuje) s.zistuje = zisti(); return s.zistuje; }
  M.doListy((top, key) => {
    const b = btn('m-icon m-msgb' + (key === 'spravy' ? ' on' : ''), '💬', () => M.go('spravy')); b.append(el('span', 'm-badge', '')); b.hidden = true;
    s.b = b; top.append(b); znacka();
    dostupne();
    if (!s.timer) s.timer = setInterval(() => { if (!document.hidden) zisti(); }, POCET_MS);
  });

  /* ── zoznam vlákien ── */
  const main = () => document.getElementById('main');
  async function load() {
    const m = main();
    if (!s.threads) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Načítavam…'))); }
    const r = await api('/api/msg/threads');
    if (r && r.ok) { s.threads = r.items || []; s.ok = true; nastav(r.unread); }
    if (M.st.cur !== 'spravy') return;
    if (!r || !r.ok) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Správy sa tu nedajú zobraziť') + (r && r.error ? ' (' + r.error + ')' : '') + '.')); return; }
    draw();
  }
  function draw() {
    const m = main(); m.textContent = '';
    if (!s.threads.length) { m.append(el('div', 'm-empty', Tx('Zatiaľ žiadne vlákna'))); return; }
    const ul = el('ul', 'm-list');
    for (const t of zorad(s.threads)) {
      const li = el('li', 'm-row' + (t.unread ? ' unread' : '')), b = btn('m-row-btn', null, () => M.spravy.otvor(t.id, t.title));
      const meta = el('div', 'm-meta');
      meta.append(el('span', null, kanal(t) + ' ' + (t.kind === 'case' ? Tx('prípad') + (t.case_id ? ' · ' + t.case_id : '') : '👥 ' + ((t.members || []).length) + Tx(' členovia'))), el('span', null, cas(t.last_msg_at || t.created_at)));
      const sn = el('div', 'm-snip');
      if (t.unread) sn.append(el('span', 'm-chip', t.unread + (Txn(t.unread, t.unread === 1 ? ' nová' : t.unread < 5 ? ' nové' : ' nových'))));
      if (t.open_actions > 0) sn.append(el('span', 'm-chip do', Tx('${n} otv.', {n: t.open_actions})));
      if (t.status !== 'open') sn.append(el('span', 'm-chip wait', Tx('🔒 uzavreté')));
      const z = znackaDorucenia(t);
      sn.append(document.createTextNode((z ? tgTelo(tgCasti(t.last_preview).body).replace(/\s+/g, ' ').trim() : nahlad(t)) || '—'));   // značky prepisu v jazyku obrazovky (ako plná verzia)
      b.append(meta, el('div', 'm-subj', t.title || Tx('Vlákno')), sn);
      if (z) b.append(el('div', 'm-sub', z));      // značka stavu doručenia na vlastnom riadku – neoreže ju okraj náhľadu (24. 11. 2026)
      li.append(b); ul.append(li);
    }
    m.append(ul);
    const a = el('a', 'm-link m-more', Tx('Nové vlákno a prílohy v plnej verzii')); a.href = '/?full=1#messages'; a.append(el('small', null, '›')); m.append(a);
  }
  /* Vlákno prípadu (tlačidlo v detaile prípadu): nájde hlavné vlákno prípadu a otvorí ho. */
  async function otvorPripad(caseId, nazov) {
    const r = await api('/api/msg/threads'), cid = String(caseId || '').toLowerCase();
    if (!r || !r.ok) { M.toast(Tx('⚠️ Správy sa tu nedajú zobraziť') + (r && r.error ? ' (' + r.error + ')' : ''), 5); return; }
    s.threads = r.items || []; nastav(r.unread);
    const t = s.threads.find(x => x.kind === 'case' && String(x.case_id || '').toLowerCase() === cid);
    if (!t) { M.toast(Tx('Vlákno prípadu zatiaľ nevzniklo – vznikne pri prvom e-maile, správe alebo Telegrame prípadu'), 5); return; }
    M.spravy.otvor(t.id, t.title || nazov);
  }

  M.spravy = {
    kanal, nahlad, znackaDorucenia, zorad, tgCasti, tgStav, tgTelo, mailCasti, kratko, moje, vetaCesty, stopa, cas, denNazov, kb,
    dostupne, nastav, otvorPripad, get neprecitane() { return s.unread; },
    obnovZoznam() { if (M.st.cur === 'spravy') load(); else zisti(); },
    otvor() { M.toast(Tx('Vlákno sa nedá otvoriť')); },   // nahradí m_spravy_vlakno.js
  };
  M.screen('spravy', { title: Tx('Správy'), parent: 'viac', render() { load(); } });
})();
