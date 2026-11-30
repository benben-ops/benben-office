/* Mobilné zobrazenie – Prípady: zoznam sledovaných prípadov, detail (súhrn, otvorené akcie, posledné správy vlákna – len čítanie),
   Preskúmať (signál asistentovi), vyriešený / znovu otvoriť. Celé vlákno a písanie: tlačidlo „Otvoriť vlákno v Správach“ (m_spravy_vlakno.js).
   Rozhranie (to isté ako plná verzia – ui/app_pripady.js, ui/messages.js): zoznam CASES z /data.js (M.data),
   POST /api/case_action {type: action_status, action_id, status: done | rejected} a {type: preskumat | resolve | reopen, id},
   GET /api/msg/threads a /api/msg/thread?id= (vlákno prípadu; bez prideleného modulu Správy sa časť správ nezobrazí). */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const STAV = { action_pending: ['do', Tx('akcia'), 0], task_active: ['do', Tx('úloha aktívna'), 1], awaiting_reply: ['wait', Tx('čaká odpoveď'), 2], info: ['wait', 'info', 3], resolved: ['ok', Tx('vyriešený'), 4] };
  const DRUH = { reply: Tx('✉ odpovedať'), task: Tx('☑ úloha'), event: Tx('📅 udalosť'), read: Tx('👁 prečítať'), none: 'ℹ info' };
  const SPRAV = 8;                                   // koľko posledných správ vlákna ukázať
  const s = { cases: null, tab: 'open', busy: false };
  const stav = c => STAV[c.state] || STAV.info;
  const otvorene = c => ((c.actions && c.actions.items) || []).filter(x => x.open);
  const cisty = t => String(t || '').replace(/[*_`#>]+/g, '').replace(/\s+/g, ' ').trim();   // súhrn AI je písaný so značkami – do riadka zoznamu bez nich

  /* Čistá logika (test): otvorené prípady v poradí akcia → úloha aktívna → čaká odpoveď → info, pri zhode viac nových správ vyššie. */
  function zorad(cases) {
    return (cases || []).slice().sort((a, b) => stav(a)[2] - stav(b)[2] || (b.new_since || 0) - (a.new_since || 0) || otvorene(b).length - otvorene(a).length);
  }

  const main = () => document.getElementById('main');
  async function nacitaj() { const d = await M.data('CASES'); if (d) s.cases = d.CASES || []; return !!d; }
  async function load() {
    const m = main(); m.textContent = ''; m.append(el('div', 'm-empty', Tx('Načítavam…')));
    const ok = await nacitaj();
    if (M.st.cur !== 'pripady') return;
    if (!ok) { m.textContent = ''; m.append(el('div', 'm-empty', Tx('Prípady sa nepodarilo načítať'))); return; }
    draw();
  }
  function draw() {
    const m = main(); m.textContent = '';
    const otv = zorad(s.cases.filter(c => c.state !== 'resolved')), vyr = s.cases.filter(c => c.state === 'resolved');
    const seg = el('div', 'm-seg');
    for (const [k, t] of [['open', Tx('Otvorené ') + otv.length], ['resolved', Tx('Vyriešené ') + vyr.length]])
      seg.append(btn(s.tab === k ? 'on' : '', t, () => { s.tab = k; draw(); }));
    m.append(seg);
    const list = s.tab === 'open' ? otv : vyr;
    if (!list.length) { m.append(el('div', 'm-empty', s.tab === 'open' ? Tx('Žiadne otvorené prípady') : Tx('Žiadne vyriešené prípady'))); return; }
    const ul = el('ul', 'm-list');
    for (const c of list) {
      const st = stav(c), n = otvorene(c).length;
      const li = el('li', 'm-row' + (c.state === 'action_pending' ? ' late' : c.new_since > 0 ? ' unread' : '')), b = btn('m-row-btn', null, () => open(c));
      const meta = el('div', 'm-meta'); meta.append(el('span', null, c.sub || ''), el('span', null, st[1]));
      const sn = el('div', 'm-snip');
      if (c.analyzing) sn.append(el('span', 'm-chip', Tx('⏳ analyzujem')));
      if (c.new_since > 0) sn.append(el('span', 'm-chip', c.new_since + Tx(' nových')));
      if (n) sn.append(el('span', 'm-chip do', n + (Txn(n, n === 1 ? ' akcia' : n < 5 ? ' akcie' : ' akcií'))));
      if (c.auto) sn.append(el('span', 'm-chip wait', '🤖 auto'));
      sn.append(document.createTextNode(cisty(c.ai_summary).slice(0, 140)));
      b.append(meta, el('div', 'm-subj', c.title || c.id), sn);
      li.append(b); ul.append(li);
    }
    m.append(ul);
  }

  function open(c0) {
    M.detail((body, foot, close) => {
      let c = c0;
      const kresli = () => {
        body.textContent = ''; foot.textContent = '';
        const st = stav(c), otv = otvorene(c), vsetky = (c.actions && c.actions.items) || [];
        body.append(el('h1', 'm-h', c.title || c.id));
        const sub = el('div', 'm-sub'); sub.append(el('span', 'm-chip ' + st[0], st[1]));
        if (c.new_since > 0) sub.append(el('span', 'm-chip', c.new_since + Tx(' nových správ')));
        sub.append(document.createTextNode((c.sub || '') + (c.tasks ? ' · ' + c.tasks + Tx(' úloh') : '')));
        body.append(sub);
        if (c.flow && c.flow.explicit_resolved && c.flow.late_actions > 0) body.append(el('div', 'm-ai', Tx('Prípad bol označený ako vyriešený, neskoršia analýza pridala ') + c.flow.late_actions + Tx(' nových akcií – znovu ho otvor, alebo ho označ ako vyriešený znova.')));
        if (c.ai_summary) { const a = el('div', 'm-ai m-wrap'); a.append(el('b', null, Tx('✦ Súhrn')), document.createTextNode(c.ai_summary)); body.append(a); }
        else body.append(el('div', 'm-sub', Tx('Prípad zatiaľ nemá súhrn AI – vytvoríš ho v plnej verzii.')));
        if (c.ai_recommendation) { const a = el('div', 'm-ai m-wrap'); a.append(el('b', null, Tx('🎯 Odporúčanie')), document.createTextNode(c.ai_recommendation)); body.append(a); }
        body.append(el('div', 'm-flabel', Tx('Otvorené akcie · ') + otv.length));
        if (!otv.length) body.append(el('div', 'm-sub', vsetky.length ? Tx('Žiadne otvorené akcie (') + vsetky.length + Tx(' vybavených).') : Tx('Žiadne akcie.')));
        for (const x of otv) {
          const k = el('div', 'm-row'), t = el('div', 'm-row-txt');
          const h = el('div', 'm-meta'); h.append(el('span', null, DRUH[x.kind] || x.kind || ''), el('span', null, x.from || ''));
          t.append(h, el('div', 'm-subj', x.subject || x.note || Tx('odporúčanie prípadu')));
          if (x.subject && x.note) t.append(el('div', 'm-sub', x.note));
          const a = el('div', 'm-acts');
          a.append(btn('m-btn', Tx('✓ Hotovo'), () => akcia(x, 'done')), dvakrat(btn('m-btn danger', Tx('✗ Zamietnuť')), Tx('✗ Zamietnuť'), Tx('Naozaj?'), () => akcia(x, 'rejected')));
          k.append(t, a); body.append(k);
        }
        const tm = c.timeline_mails || [];   // 25. 11. 2026: posledné maily prípadu – ťuknutie otvorí detail mailu; všetky = hľadanie v plnej verzii
        if (tm.length || c.search_q) body.append(el('div', 'm-flabel', Tx('Posledné maily')));
        for (const t of tm) body.append(btn('m-link', t.subj || Tx('(bez predmetu)'), () => otvorMail(t.id)));
        if (c.search_q) { const v = el('a', 'm-link', Tx('🔎 Otvoriť všetky maily prípadu')); v.href = '/?full=1#hladaj/' + encodeURIComponent(c.search_q); v.append(el('small', null, '›')); body.append(v); }
        body.append(el('div', 'm-flabel', Tx('Posledné správy')));
        const box = el('div', 'm-msgs'); box.append(el('div', 'm-sub', Tx('Načítavam…'))); body.append(box);
        spravy(c, box);
        if (M.spravy) body.append(btn('m-link', Tx('💬 Otvoriť vlákno v Správach'), () => M.spravy.otvorPripad(c.id, c.title)));   // celé vlákno + písanie (m_spravy_vlakno.js)
        const a = el('a', 'm-link', Tx('Celý prípad v plnej verzii')); a.href = '/?full=1#case/' + encodeURIComponent(c.id); a.append(el('small', null, '›')); body.append(a);
        foot.append(dvakrat(btn('m-btn', Tx('🔎 Preskúmať')), Tx('🔎 Preskúmať'), Tx('Odovzdať asistentovi?'), () => pripad('preskumat')));
        foot.append(c.state === 'resolved' ? btn('m-btn primary', Tx('↩ Znovu otvoriť'), () => pripad('reopen'))
                                           : dvakrat(btn('m-btn primary', Tx('✓ Vyriešený')), Tx('✓ Vyriešený'), Tx('Naozaj vyriešený?'), () => pripad('resolve')));
      };
      const obnov = async () => {                    // nové údaje zo služby (stav prípadu sa po akcii prepočíta) + prekreslenie
        if (await nacitaj()) c = s.cases.find(x => x.id === c.id) || c;
        if (!document.getElementById('detail').hidden) kresli();
        if (M.st.cur === 'pripady') draw();
      };
      async function akcia(x, status) {
        if (s.busy) return; s.busy = true;
        const r = await api('/api/case_action', { type: 'action_status', action_id: Number(x.id), status }); s.busy = false;
        if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
        x.open = false; toast(status === 'done' ? Tx('Akcia je hotová') : Tx('Akcia zamietnutá')); kresli(); obnov();
      }
      async function pripad(type) {
        if (s.busy) return; s.busy = true;
        const r = await api('/api/case_action', { type, id: c.id }); s.busy = false;
        if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
        if (type === 'preskumat') { toast(r.sprava || Tx('Odovzdané asistentovi – odpoveď príde do Telegramu a do Správ'), 5); return; }
        toast(type === 'resolve' ? Tx('Prípad je vyriešený') : Tx('Prípad je znovu otvorený'));
        await obnov();
      }
      kresli();
    });
  }
  /* 25. 11. 2026: detail mailu z karty prípadu – ten istý detail a akcie ako v Pošte (M.mails.open); mail mimo zoznamu Doručených
     (Archív, Kôš) sa poskladá z detailu služby, detail potom ponúkne „Obnoviť do Doručených“. */
  async function otvorMail(id) {
    if (!M.mails) return;
    const list = await M.mails.get();
    let m = (list || []).find(x => String(x.id) === String(id));
    if (!m) {
      const d = await api('/api/mail/' + encodeURIComponent(id));
      if (!d || d.error) { toast(Tx('Správu sa nepodarilo načítať.'), 4); return; }
      m = { id: d.id, subj: d.subj, from: d.from, from_addr: d.from_addr, time: d.time, ai_verdict: d.ai_verdict, ai_kind: d.ai_kind,
            unread: d.unread, draft: d.draft, folder: d.folder, snip: '' };
    }
    M.mails.open(m, () => {});
  }
  /* Posledné správy vlákna prípadu (čítanie). Stav prečítania sa nemení – službe sa neposiela /api/msg/read. */
  async function spravy(c, box) {
    const th = await api('/api/msg/threads'), cid = String(c.id || '').toLowerCase();
    const t = th && th.ok ? (th.items || []).find(x => x.kind === 'case' && String(x.case_id || '').toLowerCase() === cid) : null;
    const r = t ? await api('/api/msg/thread?id=' + encodeURIComponent(t.id)) : null;
    box.textContent = '';
    if (!th || !th.ok) { box.append(el('div', 'm-sub', Tx('Správy sa tu nedajú zobraziť') + (th && th.error ? ' (' + th.error + ')' : '') + '.')); return; }
    const ms = r && r.ok ? (r.messages || []).filter(x => !x.deleted) : [];
    if (!ms.length) { box.append(el('div', 'm-sub', Tx('Vlákno prípadu zatiaľ nemá žiadne správy.'))); return; }
    if (ms.length > SPRAV) box.append(el('div', 'm-sub', Tx('Posledných ${n} z ${m} správ – celé vlákno otvoríš tlačidlom nižšie.', {n: SPRAV, m: ms.length})));
    for (const x of ms.slice(-SPRAV)) {
      const k = el('div', 'm-card m-msg'), h = el('div', 'm-meta');
      h.append(el('span', null, (x.sender || '?') + ({ email: Tx(' · e-mail'), telegram: ' · Telegram' }[x.kind] || '')), el('span', null, cas(x.created_at)));
      const telo = String(x.body || ''), kratke = telo.length > 400 ? telo.slice(0, 400) + '…' : telo;
      k.append(h, el('pre', 'm-text', kratke || (x.attachments && x.attachments.length ? Tx('📎 príloha') : '')));
      box.append(k);
    }
  }
  function cas(iso) { const d = new Date(iso); return isNaN(d) ? '' : I18N.den(d) + ' ' + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); }

  /* 25. 11. 2026: „＋ Založiť prípad“ – adresa alebo doména aj bez prijatej správy; POST /api/case_action {type: create, value, title} (ui/app_pripady.js caseCreate). */
  function zaloz() {
    M.detail((body, foot, close) => {
      const adr = el('input', 'm-field'); adr.type = 'text'; adr.inputMode = 'email'; adr.autocapitalize = 'off'; adr.id = 'mCfValue'; adr.autocomplete = 'off'; adr.setAttribute('aria-label', Tx('Adresa alebo doména')); adr.placeholder = Tx('meno@firma.sk alebo firma.sk');
      const naz = el('input', 'm-field'); naz.type = 'text'; naz.id = 'mCfTitle'; naz.maxLength = 120; naz.setAttribute('aria-label', Tx('Názov (nepovinný, napr. meno osoby)'));
      body.append(el('h1', 'm-h', Tx('＋ Založiť prípad')), el('div', 'm-flabel', Tx('Adresa alebo doména')), adr, el('div', 'm-flabel', Tx('Názov (nepovinný, napr. meno osoby)')), naz,
        el('div', 'm-sub', Tx('Adresa = prípad jedného odosielateľa, doména = celá firma. Správy, ktoré už prišli, sa k prípadu pridajú hneď.')));
      const ok = btn('m-btn primary', Tx('Založiť'), async () => {
        const value = adr.value.trim();
        if (!value) { toast(Tx('⚠️ Zadaj adresu alebo doménu')); adr.focus(); return; }
        if (s.busy) return; s.busy = true;
        const r = await api('/api/case_action', { type: 'create', value, title: naz.value.trim() }); s.busy = false;
        if (!r || r.ok === false) { toast('⚠️ ' + ((r && r.error) || Tx('akcia zlyhala')), 5); return; }
        toast(r.sprava || Tx('✓ Hotovo'), 4); close(); s.tab = 'open';
        if (await nacitaj() && M.st.cur === 'pripady') draw();
      });
      ok.id = 'mCfCreate';
      foot.append(btn('m-btn', Tx('Zrušiť'), close), ok);
      adr.focus();
    });
  }

  M.pripady = { zorad };
  M.screen('pripady', { title: Tx('Prípady'), icon: '▤', label: Tx('Prípady'),
    top(top) { const b = btn('m-icon', '＋', zaloz); b.id = 'mCaseNewBtn'; b.setAttribute('aria-label', Tx('＋ Založiť prípad')); top.append(b); },
    render() { load(); } });
})();
