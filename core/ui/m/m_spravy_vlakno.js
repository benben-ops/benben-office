/* Mobilné zobrazenie – Správy: vlákno ako rozhovor (bubliny, denné oddeľovače, e-mail zbalený na jeden riadok, značky 👤 / 📣 pri
   odoslaných správach Telegramu, stavový riadok čaká / nedoručené / zrušené) a písanie správy. Cesty odoslania: 💬 chat vždy;
   pri vlákne prípadu s Telegram kontaktom 👤 súkromný rozhovor (zámok 24 h vidno pred odoslaním) a 📣 oznam robota centrály (s pätičkou).
   Rozhranie (to isté ako plná verzia – ui/messages.js): GET /api/msg/thread?id=&after=, POST /api/msg/send {thread_id, body,
   attachments: [], channel: chat | telegram | tg_oznam, force}, POST /api/msg/read {thread_id, last_id}, POST /api/msg/tg_zrus
   {thread_id, outbox_id}, GET /api/msg/attachment/<id>. Prílohy sa tu len zobrazujú a otvárajú – nahrávanie je v plnej verzii. */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const P = M.spravy;
  const OBNOVA_MS = 10000;                           // obnovovanie otvoreného vlákna (plná verzia: 10 s)
  const CESTY = { chat: Tx('Napíš správu…'), telegram: Tx('Správa do vášho súkromného rozhovoru na Telegrame…'), tg_oznam: Tx('Oznam, ktorý kontaktu pošle robot centrály…') };

  function otvor(id, nazov) {
    M.detail((body, foot, close) => {
      const v = { t: null, msgs: [], last: 0, send: 'chat', lockAsk: false, open: {}, busy: false, stopa: null, timer: null };
      const ja = (M.st.user || {}).id;
      const hlava = body.parentNode.firstChild;
      hlava.querySelector('.m-title').textContent = nazov || Tx('Vlákno');
      body.classList.add('m-chat'); foot.classList.add('m-comp');
      body.append(el('div', 'm-empty', Tx('Načítavam…')));
      const ta = el('textarea', 'm-field m-ta'); ta.rows = 2; ta.setAttribute('aria-label', Tx('Správa'));
      const seg = el('div', 'm-seg three'), hint = el('div', 'm-hint');
      const koniec = () => { clearInterval(v.timer); v.timer = null; P.obnovZoznam(); };
      hlava.firstChild.addEventListener('click', koniec);

      /* ── správy ── */
      function mail(m, von) {                        // zbalený na jeden riadok (← od koho / → komu · predmet); ťuknutím hlavička, text a prílohy
        const c = P.mailCasti(m), meta = m.meta || {}, ex = !!v.open[m.id], k = el('div', 'm-mailrow');
        const h = btn('m-mail-h', null, () => { v.open[m.id] = !ex; kresli(false); });
        h.setAttribute('aria-expanded', ex ? 'true' : 'false');
        h.append(el('span', null, '✉️ ' + (von ? '→' : '←')), el('span', 'm-mail-s', P.kratko(von ? c.to : c.from) + ' · ' + c.subj), el('span', 'm-mail-t', P.cas(m.created_at) + (ex ? ' ▴' : ' ▾')));
        k.append(h);
        if (!ex) return [k];
        const x = el('div', 'm-mail-x');
        x.append(el('div', 'm-sub', Tx('Od: ') + c.from), el('div', 'm-sub', Tx('Komu: ') + c.to), el('div', 'm-sub', Tx('Predmet: ') + c.subj + ' · ' + P.cas(m.created_at, true)), el('pre', 'm-text', c.text || Tx('bez textu')));
        if ((meta.attachments || []).length) x.append(el('div', 'm-sub', '📎 ' + meta.attachments.join(', ')));
        if (meta.can_open && meta.email_rowid) x.append(btn('m-btn wide', Tx('Otvoriť mail'), async () => {
          const ml = await M.mails.get(false), najdeny = (ml || []).find(y => String(y.id) === String(meta.email_rowid));
          if (!najdeny) { toast(Tx('Mail nie je v doručenej pošte – otvoríš ho v plnej verzii'), 5); return; }
          koniec(); M.mails.open(najdeny, () => {});
        }));
        else x.append(el('div', 'm-sub', Tx('Celý obsah po pripojení schránky (plná verzia: Nastavenia → Účty).')));
        k.append(x);
        return [k];
      }
      function bublina(m) {
        const von = P.moje(m, ja);
        if (m.kind === 'email') return mail(m, von);
        const mt = m.meta || {}, tg = m.kind === 'telegram', w = el('div', 'm-bub ' + (von ? 'out' : 'in') + (tg ? ' tg' : ''));
        let telo = m.body || '', sys = '';
        if (tg) { const c = P.tgCasti(telo); telo = c.body; sys = c.sys; }
        const ico = !tg ? '' : !von ? '📱 ' : mt.cesta === 'oznam' ? '📣 ' : '👤 ';
        const kto = el('div', 'm-bub-m', ico + (m.kind === 'claude' ? Tx('✦ asistent · schválil správca', null, 'ui_mobil_posta') : (m.sender || '?')) + ' · ' + P.cas(m.created_at));
        if (tg && von) kto.title = mt.cesta === 'oznam' ? Tx('oznam robota centrály (kontakt naň nemôže odpovedať)') : Tx('do vášho súkromného rozhovoru (robot v tvojom profile)');
        w.append(kto, m.deleted ? el('div', 'm-sub', Tx('správa zmazaná')) : el('div', 'm-wrap', tg ? P.tgTelo(telo) : telo));
        for (const a of m.attachments || []) {
          const l = el('a', 'm-att', '📎 ' + a.filename + ' (' + P.kb(a.size_bytes || 0) + ')'); l.href = '/api/msg/attachment/' + a.id; l.target = '_blank'; l.rel = 'noopener'; w.append(l);
        }
        const out = [w];
        if (tg && (sys || mt.tg_stav)) {             // stavový riadok: čaká (dôvod + Zrušiť) / nedoručené (tým istým textom oznam) / zrušené
          const r = el('div', 'm-sys'), cak = mt.tg_stav === 'caka' && mt.outbox_id;
          const c = cak ? ((v.t.tg && v.t.tg.cakajuce) || []).find(y => y.outbox_id === mt.outbox_id) : null;
          r.append(el('span', null, P.tgStav(sys) + (c && c.chyba ? ' · ' + c.chyba : '')));
          if (cak) r.append(dvakrat(btn('m-btn', Tx('Zrušiť')), Tx('Zrušiť'), Tx('Naozaj zrušiť?'), () => zrus(mt.outbox_id)));
          else if (mt.tg_stav === 'nedorucene' && v.t.tg) r.append(btn('m-btn', Tx('📣 Poslať oznamom'), () => { ta.value = telo.trim(); cesta('tg_oznam'); toast(Tx('Text je pripravený ako oznam robota – skontroluj ho a odošli'), 5); }));
          out.push(r);
        }
        return out;
      }
      function kresli(naKoniec) {
        const y = body.scrollTop; body.textContent = '';
        let den = null;
        for (const m of v.msgs) {
          const d = new Date(m.created_at), k = isNaN(d) ? '' : d.toDateString();
          if (k !== den) { body.append(el('div', 'm-day', P.denNazov(m.created_at))); den = k; }
          body.append(...bublina(m));
        }
        if (!v.msgs.length) body.append(el('div', 'm-empty', Tx('Zatiaľ žiadne správy')));
        body.scrollTop = naKoniec ? body.scrollHeight : y;
      }

      /* ── písanie ── */
      function veta() {
        hint.textContent = '';
        const casti = P.vetaCesty(v.t && v.t.tg, v.send, v.t && v.t.tg && v.t.tg.rozhovor ? P.cas(v.t.tg.rozhovor.do, true) : '');
        hint.hidden = !casti.length;
        for (const c of casti) hint.append(c.t === 'text' ? document.createTextNode(c.s) : el(c.t === 'zamok' ? 'b' : 'i', c.t === 'zamok' ? 'm-zamok' : null, c.s));
        if (v.send === 'telegram' && v.lockAsk) {     // zamknutý rozhovor po pokuse o odoslanie: ponuka oznamu / odoslať aj tak
          const a = el('div', 'm-acts flat');
          a.append(btn('m-btn', Tx('📣 Poslať oznamom robota'), () => cesta('tg_oznam')), btn('m-btn danger', Tx('Odoslať aj tak'), () => odosli(true)));
          hint.append(a);
        }
      }
      function prepinac() {                          // 💬 chat · 👤 Telegram · 📣 oznam robota (len vlákno prípadu s Telegram kontaktom)
        const t = v.t, tg = t.tg;
        seg.textContent = ''; seg.hidden = !(t.tg_chat_id || tg);
        const moznosti = [['chat', '💬 chat']];
        if (t.tg_chat_id) moznosti.push(['telegram', (tg && tg.rozhovor.stav !== 'otvorene' ? '🔒' : '👤') + ' Telegram']);
        if (tg) moznosti.push(['tg_oznam', (tg.oznam.stav === 'neda_sa' ? '🔒' : '📣') + Tx(' oznam robota')]);
        if (!moznosti.some(x => x[0] === v.send)) v.send = 'chat';
        for (const [k, popis] of moznosti) { const b = btn(v.send === k ? 'on' : '', popis, () => cesta(k)); b.setAttribute('aria-pressed', v.send === k ? 'true' : 'false'); seg.append(b); }
        ta.placeholder = CESTY[v.send];
        veta();
      }
      function cesta(k) { v.send = k; v.lockAsk = false; prepinac(); }
      function skladac() {                           // postaví sa raz (pole správy sa pri obnove nesmie vymeniť – stratilo by rozpísaný text)
        foot.textContent = '';
        if (v.t.status === 'closed') { foot.append(el('div', 'm-sub', Tx('Vlákno je uzavreté – znovu ho otvoríš v plnej verzii.'))); return; }
        const r = el('div', 'm-comp-row'); r.append(ta, btn('m-btn primary m-send', Tx('Odoslať'), () => odosli(false)));
        foot.append(seg, hint, r); prepinac();
      }
      async function odosli(force) {
        const text = ta.value.trim(), ch = v.send;
        if (!text) { toast(Tx('Prázdna správa')); return; }
        if (v.busy) return; v.busy = true;
        const r = await api('/api/msg/send', { thread_id: id, body: text, attachments: [], channel: ch, force: force === true }); v.busy = false;
        if (r && r.zamknute) { v.lockAsk = true; veta(); toast('🔒 ' + r.error, 5); return; }
        if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('odoslanie zlyhalo')), 6); if (ch !== 'chat') nacitaj(false); return; }
        if (ch !== 'chat') toast(ch === 'tg_oznam' ? Tx('📣 Oznam odoslal robot centrály') : Tx('📱 Odoslané do fronty – doručenie do Telegramu o pár sekúnd'), 4);
        ta.value = ''; v.lockAsk = false; await nacitaj(true);
      }
      async function zrus(outboxId) {
        const r = await api('/api/msg/tg_zrus', { thread_id: id, outbox_id: Number(outboxId) });
        toast(r && r.ok ? Tx('🚫 Správa zrušená – už sa nebude doručovať') : '⚠️ ' + ((r && r.error) || Tx('zrušenie zlyhalo')), 4); nacitaj(false);
      }

      /* ── načítanie, prečítanie, obnovovanie ── */
      async function nacitaj(naKoniec) {
        const r = await api('/api/msg/thread?id=' + id);
        if (!body.isConnected) return;
        if (!r || !r.ok) { if (!v.t) { body.textContent = ''; body.append(el('div', 'm-empty', Tx('Vlákno sa nepodarilo načítať') + (r && r.error ? ' (' + r.error + ')' : ''))); } return; }
        const prve = !v.t, stare = v.last, stav = v.t && v.t.status, st = P.stopa(r);
        v.t = r; v.msgs = r.messages || []; v.last = v.msgs.length ? v.msgs[v.msgs.length - 1].id : 0;
        if (prve || stav !== r.status) skladac();
        if (st !== v.stopa) { v.stopa = st; kresli(prve || naKoniec || v.last !== stare); if (!prve && r.status !== 'closed') prepinac(); }
        if (v.last && v.last !== stare) { const p = await api('/api/msg/read', { thread_id: id, last_id: v.last }); if (p && p.ok) P.nastav(p.unread); }
      }
      async function obnov() {                       // čakajúca Telegram správa mení stav bez novej správy → celé vlákno; inak len dotaz na nové
        if (!body.isConnected) { clearInterval(v.timer); return; }
        if (document.hidden || !v.t) return;
        if (v.msgs.some(m => m.kind === 'telegram' && m.meta && m.meta.tg_stav === 'caka')) return nacitaj(false);
        const r = await api('/api/msg/thread?id=' + id + '&after=' + v.last);
        if (r && r.ok && (r.messages || []).length) nacitaj(false);
      }
      v.timer = setInterval(obnov, OBNOVA_MS);
      nacitaj(true);
    });
  }
  P.otvor = otvor;
})();
