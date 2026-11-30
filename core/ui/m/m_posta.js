/* Mobilné zobrazenie – Pošta (triage): zoznam, tri najpoužívanejšie akcie, detail mailu. Rozhranie: /api/mails, /api/mail/<id>, /api/action.
   25. 11. 2026: prepínač Kôš / Archív (/api/mails?folder=) a „Obnoviť do Doručených“ v zozname aj v detaile (/api/batch restore). */
(() => {
  const { el, btn, api, toast } = M;
  const KROK = 40;                                   // koľko riadkov naraz
  const DRUH = { do: ['do', Tx('treba konať')], wait: ['wait', Tx('čaká sa')], info: ['', 'info'] };
  const s = { mails: null, filter: 'unread', shown: KROK, open: null, busy: false, folder: { trash: null, archived: null } };
  const PRIECINKY = ['trash', 'archived'];   // 25. 11. 2026: Kôš a Archív na mobile – zoznam a „Obnoviť do Doručených“

  async function load(main, force) {
    if (PRIECINKY.includes(s.filter)) return loadFolder(main, s.filter);
    if (s.mails && !force) return draw(main);
    main.textContent = ''; main.append(el('div', 'm-empty', Tx('Načítavam…')));
    const r = await api('/api/mails');
    if (!Array.isArray(r)) { main.textContent = ''; main.append(el('div', 'm-empty', Tx('Poštu sa nepodarilo načítať') + (r && r.error ? ' (' + r.error + ')' : ''))); return; }
    s.mails = r; s.shown = KROK; draw(main);
  }
  /* 17. 11. 2026 (mapa tokov pošty §4 bod 6): skutočný stav mailu pred hodnotením AI – zodpovedané / vybavené / návrh – neodoslaný.
     Vracia zoznam štítkov (triedy z m.css); používa riadok Pošty, detail aj Odpovede (M.mails.stav). */
  function stav(m) {
    const out = [];
    if (m.replied) out.push(el('span', 'm-chip ok', Tx('✓ zodpovedané')));
    else if (m.handled && m.handled_auto) { const c = el('span', 'm-chip ok', Tx('✔ vybavené – auto')); c.title = Tx('Vybavil automat') + ': ' + (m.handled_auto.dovod || m.handled_auto.kto || ''); out.push(c); }   // 27. 11. 2026: kontrola vykonaného
    else if (m.handled) out.push(el('span', 'm-chip ok', Tx('✔ vybavené')));
    if (m.draft) out.push(el('span', 'm-chip', Tx('✍ návrh – neodoslaný')));
    return out;
  }
  /* 17. 11. 2026: AI napíše návrh odpovede (uloží sa medzi Navrhnuté, nič sa neodosiela) – spoločné pre zoznam Treba v Odpovediach
     aj detail mailu (M.mails.navrhni). Vracia odpoveď služby alebo null. */
  async function navrhni(m) {
    if (s.busy) return null; s.busy = true; toast(Tx('AI píše návrh odpovede…'), 30);
    const r = await api('/api/action', { type: 'gen_reply', id: m.id }); s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('návrh sa nepodarilo vytvoriť')), 6); return null; }
    m.draft = r.draft_id || m.draft;
    return r;
  }
  function visible() { return PRIECINKY.includes(s.filter) ? (s.folder[s.filter] || []) : s.filter === 'unread' ? s.mails.filter(m => m.unread) : s.mails; }

  async function loadFolder(main, f) {
    main.textContent = ''; main.append(el('div', 'm-empty', Tx('Načítavam…')));
    const r = await api('/api/mails?folder=' + f);
    if (!Array.isArray(r)) { main.textContent = ''; main.append(el('div', 'm-empty', Tx('Poštu sa nepodarilo načítať') + (r && r.error ? ' (' + r.error + ')' : ''))); return; }
    r.forEach(m => { m.folder = f; });
    s.folder[f] = r; s.shown = KROK;
    if (!s.mails) { const d = await api('/api/mails'); if (Array.isArray(d)) s.mails = d; }   // počet neprečítaných v prepínači
    draw(main);
  }

  function draw(main) {
    main.textContent = '';
    if (M.navrhy) main.append(M.navrhy.karta());   // 19. 11. 2026: zbalená karta „Návrhy (N)“ – len keď nejaké sú (m_navrhy.js)
    const seg = el('div', 'm-seg four');
    const mails = s.mails || [];
    const n = mails.filter(m => m.unread).length;
    for (const [k, t] of [['unread', Tx('Neprečítané ') + n], ['all', Tx('Všetko ') + mails.length], ['trash', Tx('Kôš')], ['archived', Tx('Archív')]])
      seg.append(btn(s.filter === k ? 'on' : '', t, () => { s.filter = k; s.shown = KROK; s.open = null; if (PRIECINKY.includes(k)) loadFolder(main, k); else if (!s.mails) load(main, true); else draw(main); }));
    main.append(seg);
    const list = visible();
    if (!list.length) { main.append(el('div', 'm-empty', s.filter === 'unread' ? Tx('Žiadne neprečítané maily') : s.filter === 'trash' ? Tx('Kôš je prázdny') : s.filter === 'archived' ? Tx('Archív je prázdny') : Tx('Žiadne maily'))); return; }
    const ul = el('ul', 'm-list');
    for (const m of list.slice(0, s.shown)) ul.append(row(m, () => draw(main)));
    main.append(ul);
    if (list.length > s.shown) main.append(btn('m-btn wide m-more', Tx('Zobraziť ďalšie (') + (list.length - s.shown) + ')', () => { s.shown += KROK; draw(main); }));
  }

  function row(m, redraw) {
    const li = el('li', 'm-row' + (m.unread ? ' unread' : ''));
    const b = btn('m-row-btn', null, () => { s.open = s.open === m.id ? null : m.id; redraw(); });
    const meta = el('div', 'm-meta'); meta.append(el('span', null, m.from || m.from_addr || ''), el('span', null, m.time || ''));
    const snip = el('div', 'm-snip');
    snip.append(...stav(m));   // 17. 11. 2026: skutočný stav pred štítkom AI
    const d = DRUH[m.ai_kind]; if (d && m.ai_kind !== 'info') snip.append(el('span', 'm-chip ' + d[0], d[1]));
    snip.append(document.createTextNode(m.snip || ''));
    b.append(meta, el('div', 'm-subj', m.subj || Tx('(bez predmetu)')), snip);
    li.append(b);
    if (s.open === m.id) li.append(acts(m, redraw, null));
    return li;
  }

  /* Tri najpoužívanejšie akcie + otvorenie detailu. close = zavretie detailu (ak sme v ňom). */
  function acts(m, redraw, close) {
    const a = el('div', close ? 'm-foot' : 'm-acts');
    if (!close) a.append(btn('m-btn primary wide', Tx('Otvoriť'), () => openDetail(m, redraw)));
    if (PRIECINKY.includes(m.folder)) {   // 25. 11. 2026: v Koši / Archíve len obnova (prečítané / archív / kôš tam nedávajú zmysel – uid po presune neplatí)
      a.append(btn('m-btn' + (close ? ' primary' : ''), Tx('↩ Obnoviť do Doručených'), () => obnov(m, redraw, close)));
      return a;
    }
    a.append(btn('m-btn', m.unread ? Tx('✓ Prečítané') : Tx('Neprečítané'), () => act(m, m.unread ? 'mark_read' : 'mark_unread', redraw, close)));
    a.append(btn('m-btn', Tx('Archív'), () => act(m, 'archive', redraw, close)));
    const del = btn('m-btn danger', Tx('Zmazať'), () => {
      if (del.classList.contains('sure')) return act(m, 'delete', redraw, close);
      del.classList.add('sure'); del.textContent = Tx('Naozaj?');           // dvojité ťuknutie namiesto okna s otázkou
      setTimeout(() => { del.classList.remove('sure'); del.textContent = Tx('Zmazať'); }, 3000);
    });
    a.append(del);
    return a;
  }

  async function act(m, type, redraw, close) {
    if (s.busy) return; s.busy = true;
    const r = await api('/api/action', { type, id: m.id });
    s.busy = false;
    if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
    if (type === 'mark_read') m.unread = false;
    else if (type === 'mark_unread') m.unread = true;
    else s.mails = s.mails.filter(x => x.id !== m.id);
    toast({ mark_read: Tx('Označené ako prečítané'), mark_unread: Tx('Označené ako neprečítané'), archive: Tx('Presunuté do archívu'), delete: Tx('Presunuté do koša') }[type]);
    s.open = null;
    if (close) close();
    redraw();
  }

  /* 25. 11. 2026: obnova z Koša / Archívu – tá istá akcia restore ako v plnej verzii (POST /api/batch, beh na pozadí, výsledok /api/bulk/<id>) */
  async function obnov(m, redraw, close) {
    if (s.busy) return; s.busy = true; toast(Tx('Obnovujem do Doručených…'), 30);
    const r = await api('/api/batch', { action: 'restore', ids: [m.id] });
    if (!r || !r.ok) { s.busy = false; toast('⚠️ ' + ((r && r.error) || Tx('obnova zlyhala')), 6); return; }
    for (let i = 0; i < 90; i++) { await new Promise(res => setTimeout(res, 1000)); const st = await api('/api/run_status'); if (st && !st.running) break; }
    const b = await api('/api/bulk/' + r.bulk_id);
    s.busy = false;
    const bl = (b && b.ok && b.bulk) || {};
    if (!(bl.applied || []).map(String).includes(String(m.id))) { toast('⚠️ ' + (((bl.failed || [])[0] || {}).error || bl.error || Tx('obnova zlyhala')), 6); return; }
    for (const f of PRIECINKY) if (s.folder[f]) s.folder[f] = s.folder[f].filter(x => x.id !== m.id);
    m.folder = 'inbox';
    const d = await api('/api/mails'); if (Array.isArray(d)) s.mails = d;   // Doručené znova (s obnovenou správou)
    toast(Tx('Obnovené do Doručených'));
    s.open = null;
    if (close) close();
    redraw();
  }

  function openDetail(m, redraw) {
    M.detail(async (body, foot, close) => {
      body.append(el('h1', 'm-h', m.subj || Tx('(bez predmetu)')), el('div', 'm-sub', (m.from || '') + (m.from_addr ? ' · ' + m.from_addr : '') + ' · ' + (m.time || '')));
      const st = stav(m); if (st.length) { const sr = el('div', 'm-sub'); sr.append(...st); body.append(sr); }   // 17. 11. 2026: skutočný stav pred hodnotením AI
      if (m.ai_verdict) { const ai = el('div', 'm-ai'); ai.append(el('b', null, '✦ AI: ' + ((DRUH[m.ai_kind] || [0, m.ai_kind || ''])[1])), document.createTextNode(m.ai_verdict)); body.append(ai); }
      const text = el('pre', 'm-text m-card', Tx('Načítavam…')); body.append(text);
      // 17. 11. 2026: „Navrhnúť odpoveď“ aj v detaile (predtým len v zozname Treba) – po úspechu otvorí Odpovede → Navrhnuté s týmto návrhom
      const na = el('div', 'm-acts');
      // doplnok TG: ak už otvorený návrh existuje, ponúkne sa jeho otvorenie – aby nevznikal ďalší
      if (m.draft) na.append(btn('m-btn wide', Tx('Otvoriť návrh'), () => { close(); M.st.otvorNavrh = m.draft; M.go('odpovede'); }));
      else na.append(btn('m-btn wide', Tx('✍ Navrhnúť odpoveď'), async () => { const r = await navrhni(m); if (!r) return; close(); M.st.otvorNavrh = r.draft_id || null; toast(Tx('Návrh je pripravený – skontroluj ho')); M.go('odpovede'); }));
      body.append(na);
      let pata = acts(m, redraw, close);
      foot.replaceWith(pata);
      const d = await api('/api/mail/' + encodeURIComponent(m.id));
      text.textContent = d && !d.error ? (d.body || m.snip || Tx('(prázdna správa)')) : Tx('Správu sa nepodarilo načítať.');
      if (d && d.attachment_count) body.append(el('div', 'm-sub', Tx('📎 Prílohy: ') + d.attachment_count + Tx(' – otvoríš v plnej verzii')));
      if (d && !d.error && PRIECINKY.includes(d.folder) && m.folder !== d.folder) { m.folder = d.folder; const nova = acts(m, redraw, close); pata.replaceWith(nova); pata = nova; }   // 25. 11. 2026: otvorené inde (Odpovede…), správa je v Koši / Archíve
      if (PRIECINKY.includes(m.folder)) return;   // v Koši / Archíve sa neoznačuje ako prečítaná (uid po presune neplatí)
      if (m.unread && d && !d.error) { const r = await api('/api/action', { type: 'mark_read', id: m.id }); if (r && r.ok !== false) { m.unread = false; redraw(); } }
    });
  }

  async function stiahni(b, main) {
    if (b.classList.contains('busy')) return; b.classList.add('busy');
    toast(Tx('Sťahujem novú poštu…'), 8);
    const r = await api('/api/fetch', {});
    if (!r || !r.ok) { b.classList.remove('busy'); toast('⚠️ ' + ((r && r.error) || Tx('stiahnutie zlyhalo')), 5); return; }
    let n = 0;
    const iv = setInterval(async () => {
      n++; const stv = await api('/api/run_status');
      if (!stv || !stv.running || n > 60) { clearInterval(iv); b.classList.remove('busy'); toast(Tx('Pošta je stiahnutá')); if (M.st.cur === 'posta') load(main, true); }
    }, 5000);
  }

  /* Spoločné pre ďalšie obrazovky (Odpovede): ten istý zoznam mailov v pamäti, ten istý detail a akcie. */
  M.mails = {
    async get(force) { if (!s.mails || force) { const r = await api('/api/mails'); if (!Array.isArray(r)) return null; s.mails = r; } return s.mails; },
    get cached() { return s.mails; },
    stav, navrhni,   // 17. 11. 2026: štítky skutočného stavu + spoločné „Navrhnúť odpoveď“
    open: openDetail, chip(m) { const d = DRUH[m.ai_kind]; return d && m.ai_kind !== 'info' ? el('span', 'm-chip ' + d[0], d[1]) : null; },
  };

  M.screen('posta', {
    title: Tx('Pošta'), icon: '✉', label: Tx('Pošta'),
    top(top) { const b = btn('m-icon', '⟳', () => stiahni(b, document.getElementById('main'))); b.setAttribute('aria-label', Tx('Stiahnuť novú poštu')); top.append(b); },
    render(main) { load(main, true); if (M.navrhy) M.navrhy.nacitaj(); },
  });
})();
