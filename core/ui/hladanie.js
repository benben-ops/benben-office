/* ui/hladanie.js — Hľadanie vo všetkých priečinkoch (25. 11. 2026). Pole #searchInput hore už nefiltruje len Triage: dopyt ide na
   GET /api/hladaj (src/modules/hladanie.py) a výsledok sa ukáže po sekciách v pevnom poradí Doručené · Čaká sa na odpoveď ·
   Navrhnuté odpovede · Odoslaná pošta · Správy · Archív · Kôš (prázdne sekcie sa nezobrazia, v každej najnovšie hore, 50 + „Zobraziť ďalšie“).
   Kliknutie: mail → okno správy (openMail; v Archíve/Koši s „Obnoviť do Doručených“), odoslaná → Sent.open, návrh → openDraft,
   vlákno → Správy (Messages.openThread). Hromadný výber vo výsledkoch hľadania zámerne nie je (výsledok mieša priečinky).
   Prípady: „Otvoriť“ pri riadku správy karty prípadu (data-hl-mail) a „Otvoriť všetky“ (data-hl-all = @doména alebo adresa).
   app.js / app_start.js / app_mail.js majú len jednoriadkové hooky (renderCenter, pole hľadania, #hladaj/<dopyt>, obnova po akcii).
   Globály: state, $, esc, toast, renderRail, renderCenter, renderCopilot, emptyState, openMail, openDraft, PRIORITY, Sent, Messages. */
(function(){
  const PORADIE = ['inbox', 'waiting', 'drafts', 'sent', 'messages', 'archive', 'trash'];
  const NADPIS = {
    inbox: () => Tx('📥 Doručené'), waiting: () => Tx('⏳ Čaká sa na odpoveď'), drafts: () => Tx('✉️ Navrhnuté odpovede'),
    sent: () => Tx('📤 Odoslaná pošta'), messages: () => Tx('💬 Správy'), archive: () => Tx('🗄️ Archív'), trash: () => Tx('🗑️ Kôš'),
  };
  const S = { q: '', res: null, loading: false, from: 'triage', timer: null, seq: 0 };

  /* Čistá logika (test v node): sekcie s výsledkom v poradí PORADIE, prázdne vynechané. */
  function zloz(res){
    const by = {}; ((res && res.sekcie) || []).forEach(s => { by[s.key] = s; });
    return PORADIE.filter(k => by[k] && by[k].total > 0).map(k => by[k]);
  }
  function spolu(res){ return ((res && res.sekcie) || []).reduce((a, s) => a + (s.total || 0), 0); }

  function riadok(it){
    let who, color = 'var(--p-info)', ic = '✉', cls = 'read', kam = it.typ + ':' + it.id, extra = '';
    if (it.typ === 'mail') {
      const p = (typeof PRIORITY !== 'undefined' && PRIORITY[it.priority]) || {};
      color = p.color || color; ic = p.dot || ic; cls = it.unread ? '' : 'read';
      who = `<span class="from">${esc(it.from)}</span><span class="dom">${esc(it.from_addr)}</span>${it.unread ? '<span class="unread-dot"></span>' : ''}`;
    } else if (it.typ === 'sent') {
      color = it.acct_color || color; ic = '📤';
      who = `<span class="from">${Tx('Komu: ${1}', {1: esc(it.to || '?')})}</span>${it.cc ? `<span class="dom">cc ${esc(it.cc)}</span>` : ''}`;
    } else if (it.typ === 'draft') {
      color = 'var(--ai)'; ic = '✍';
      who = `<span class="from">${Tx('Komu: ${1}', {1: esc(it.to || '?')})}</span>`;
    } else {
      color = 'var(--brand-2)'; ic = '💬';
      who = `<span class="from">${esc(it.title || it.case_id || '')}</span>${it.n > 1 ? `<span class="dom">${Txn(it.n, it.n === 1 ? '${n} zhoda' : it.n < 5 ? '${n} zhody' : '${n} zhôd', {n: it.n})}</span>` : ''}`;
    }
    if (it.has_attachment) extra = `<span class="vchip att" title="${Tx('Obsahuje prílohu')}">📎</span>`;
    const subj = it.typ === 'thread' ? (it.subject || '') : (it.subj || Tx('(bez predmetu)'));
    return `
  <div class="card ${cls}" data-hl-open="${esc(kam)}" style="cursor:pointer">
    <div class="pstrip" style="background:${color}"></div>
    <div class="left"><div class="pin" style="background:${color}">${ic}</div></div>
    <div class="mid">
      <div class="row1">${who}</div>
      ${subj ? `<div class="subj">${esc(subj)}</div>` : ''}
      <div class="snip">${esc(it.snip || '')}</div>
      ${extra ? `<div class="verdict">${extra}</div>` : ''}
    </div>
    <div class="right2"><span class="time">${esc(it.time || '')}</span></div>
  </div>`;
  }

  function sekcia(s){
    const more = s.more ? `<button class="btn btn-ghost btn-sm" data-hl-more="${esc(s.key)}" style="margin:6px 0 10px">${Tx('Zobraziť ďalšie (${n})', {n: s.total - s.items.length})}</button>` : '';
    return `<details class="tri-group" open data-hl-sekcia="${esc(s.key)}"><summary>${NADPIS[s.key]()}<span class="n">${s.total}</span></summary>${s.items.map(riadok).join('')}${more}</details>`;
  }

  function popisRezimu(res){
    if (!res) return '';
    if (res.rezim === 'domena') return Tx(' · odosielateľ alebo adresát z domény ${d}', {d: esc(res.q.slice(1))});
    if (res.rezim === 'adresa') return Tx(' · odosielateľ alebo adresát ${a}', {a: esc(res.q)});
    return '';
  }

  function view(){
    const q = S.q;
    const head = (sub) => `<div class="view-head"><div><h1>${Tx('🔎 Hľadanie vo všetkých priečinkoch')}</h1><div class="sub">${sub}</div></div>
      <div class="right"><button class="btn btn-ghost btn-sm" data-hl-close>${Tx('✕ Zrušiť hľadanie')}</button></div></div>`;
    if (S.loading || !S.res) return head(Tx('Hľadám „${q}“…', {q: esc(q)})) + `<div class="task-empty">${Tx('Načítavam…')}</div>`;
    if (S.res.ok === false) return head(Tx('Hľadanie „${q}“', {q: esc(q)})) + `<div class="task-empty">⚠️ ${esc(S.res.error || Tx('hľadanie zlyhalo'))}</div>`;
    const sek = zloz(S.res), n = spolu(S.res);
    const sub = Tx('Hľadanie „${q}“ — nájdené: <b>${n}</b>', {q: esc(q), n: n}) + popisRezimu(S.res)
      + `<br><span style="font-size:11px">${Tx('Vo výsledkoch hľadania nie je hromadný výber – výsledok mieša priečinky. Hromadné akcie sú v jednotlivých priečinkoch v ľavom menu.')}</span>`;
    if (!sek.length) return head(sub) + emptyState(Tx('Nič sa nenašlo v žiadnom priečinku'), Tx('Doručené, Čaká sa na odpoveď, Navrhnuté odpovede, Odoslaná pošta, Správy, Archív ani Kôš neobsahujú „${q}“.', {q: esc(q)}));
    return head(sub) + sek.map(sekcia).join('');
  }

  async function load(){
    const my = ++S.seq, q = S.q;
    S.loading = true; S.res = null; if (state.view === 'search') renderCenter();
    const r = await fetch('/api/hladaj?q=' + encodeURIComponent(q)).then(x => x.json()).catch(() => ({ok: false, error: Tx('sieťová chyba')}));
    if (my !== S.seq) return;   // medzitým nový dopyt
    S.loading = false; S.res = r || {ok: false};
    if (state.view === 'search') renderCenter();
  }
  async function more(key){
    const s = S.res && (S.res.sekcie || []).find(x => x.key === key); if (!s) return;
    const r = await fetch('/api/hladaj?q=' + encodeURIComponent(S.q) + '&sekcia=' + encodeURIComponent(key) + '&od=' + s.items.length).then(x => x.json()).catch(() => null);
    const nove = r && r.ok && (r.sekcie || [])[0];
    if (!nove) { toast('⚠️ ' + ((r && r.error) || Tx('hľadanie zlyhalo'))); return; }
    s.items = s.items.concat(nove.items || []); s.more = nove.more; s.total = nove.total;
    if (state.view === 'search') renderCenter();
  }

  function mount(){ if (S.q !== (state.search || '') || (!S.res && !S.loading)) { S.q = state.search || ''; load(); } }

  /* Pole hľadania: prázdne → späť do pohľadu, z ktorého sa hľadalo; inak pohľad Hľadanie a dopyt o 250 ms po poslednom písmene. */
  function hladaj(q){
    q = (q || '').trim(); state.search = q;
    clearTimeout(S.timer);
    if (!q) { S.q = ''; S.res = null; if (state.view === 'search') { state.view = S.from || 'triage'; renderRail(); renderCenter(); renderCopilot(); } return; }
    if (state.view !== 'search') { S.from = state.view === 'case' ? 'cases' : state.view; state.view = 'search'; renderRail(); renderCopilot(); }
    S.q = q; S.loading = true; renderCenter();
    S.timer = setTimeout(load, 250);
  }
  /* „Otvoriť všetky“ z karty prípadu: vyplní pole hľadania a hneď hľadá (bez čakania). */
  function otvor(q){
    const si = $('#searchInput'); if (si) si.value = q;
    hladaj(q); clearTimeout(S.timer); load();
    const c = $('#center'); if (c && c.scrollTo) c.scrollTo(0, 0); window.scrollTo(0, 0);
  }
  function zavri(){ const si = $('#searchInput'); if (si) si.value = ''; hladaj(''); }
  function obnov(){ if (state.view === 'search' && S.q) load(); }   // po akcii v okne správy (obnova z Koša, archív…) – čerstvé sekcie

  function otvorPolozku(kam){
    const i = kam.indexOf(':'), typ = kam.slice(0, i), id = kam.slice(i + 1);
    if (typ === 'mail') { openMail(id); return; }
    if (typ === 'sent') { if (window.Sent) Sent.open(id); return; }
    if (typ === 'draft') { if (typeof openDraft === 'function') openDraft(id); return; }
    if (typ === 'thread') {
      if (!window.Messages) { toast(Tx('Modul Správy nie je dostupný.')); return; }
      state.view = 'messages'; try { localStorage.setItem('v6.view', 'messages'); } catch (e) {}
      renderRail(); renderCenter(); renderCopilot(); Messages.openThread(Number(id));
    }
  }

  document.addEventListener('click', e => {
    const o = e.target.closest('[data-hl-open]'); if (o) { e.stopPropagation(); otvorPolozku(o.dataset.hlOpen); return; }
    const m = e.target.closest('[data-hl-mail]'); if (m) { e.preventDefault(); e.stopPropagation(); openMail(m.dataset.hlMail); return; }
    const a = e.target.closest('[data-hl-all]'); if (a) { e.preventDefault(); e.stopPropagation(); otvor(a.dataset.hlAll); return; }
    const mo = e.target.closest('[data-hl-more]'); if (mo) { e.stopPropagation(); more(mo.dataset.hlMore); return; }
    if (e.target.closest('[data-hl-close]')) { zavri(); return; }
  });

  function _nastav(r){ clearTimeout(S.timer); S.seq++; S.q = (r && r.q) || S.q; S.res = r; S.loading = false; }   // len pre test v node (tests/test_hladanie.py)
  window.Hladanie = { view, mount, hladaj, otvor, obnov, zloz, spolu, PORADIE, _nastav };
  if (state.view === 'search' && typeof renderCenter === 'function') renderCenter();   // štart s #hladaj/<dopyt>: prvé vykreslenie bolo pred načítaním súboru
})();
