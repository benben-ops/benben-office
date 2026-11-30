/* ui/navrhy_karta.js — karta „💡 Návrhy (N)" nad zoznamom Triage (19. 11. 2026, plán plans/plan-mobil-navrhy-automatiky-v1-2026-11-19.md, krok C).
   Rovnaké texty a správanie ako karta navrchu mobilnej Pošty (ui/m/m_navrhy.js) — texty otázok a potvrdení skladá služba.
   Zbalená; ukáže sa len vtedy, keď nejaký návrh je; po rozbalení najviac toľko návrhov naraz, koľko povie služba (3), ďalšie po vybavení.
   Rozhranie: GET /api/navrhy (len čítanie). Potvrdenia existujúcimi cestami:
     skupina      Áno = POST /api/groups/<id>/automation (skúšobný režim — nič sa nevykoná) + POST /api/groups/<id>/suggest {op: accept};
                  Nie = POST /api/groups/<id>/suggest {op: dismiss}
     odosielateľ  Áno = POST /api/policy/confirm {email_id}; Nie = POST /api/policy/reject {email_id}
   „Neskôr" návrh len skryje do zavretia prehliadača (sessionStorage) — službe sa nič neposiela.
   Hook: app_pohlady.js viewTriage (1 výraz: NavrhyKarta.card()). Globály z app.js: esc, toast, state, renderCenter. */
(function(){
  const KOLKO = 3;                       // HARDCODED: koľko návrhov naraz, ak služba počet nepovie (rozhodnutie správcu 19. 11. 2026)
  const KLUC = 'navrhy.neskor';          // HARDCODED: kde si prehliadač pamätá návrhy odložené cez „Neskôr"
  const PLATNOST_MS = 5 * 60 * 1000;     // HARDCODED: po 5 minútach sa zoznam pri ďalšom zobrazení Triage načíta znova
  const S = { data: null, at: 0, loading: false, open: false, pyta: null, dovody: null, busy: false, skryte: citaj() };
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body||{})})
    .then(r => r.json()).catch(() => null);
  const getJ = path => fetch(path).then(r => r.json()).catch(() => null);
  const rerender = () => { if (typeof state !== 'undefined' && state.view === 'triage' && typeof renderCenter === 'function') renderCenter(); };

  function citaj(){ try { return new Set(JSON.parse(sessionStorage.getItem(KLUC) || '[]')); } catch(e){ return new Set(); } }
  function uloz(){ try { sessionStorage.setItem(KLUC, JSON.stringify([...S.skryte])); } catch(e){ /* súkromné okno */ } }

  /* ── čistá logika (test) — zhodná s ui/m/m_navrhy.js ── */
  function viditelne(items, skryte, kolko){ return (items||[]).filter(x => !skryte.has(x.id)).slice(0, kolko); }
  function pocet(data, skryte){
    if (!data || !data.ok) return 0;
    return Math.max(0, (data.total||0) - (data.items||[]).filter(x => skryte.has(x.id)).length);
  }
  function volania(x, ano){
    if (x.druh === 'skupina') {
      const g = '/api/groups/' + encodeURIComponent(x.group_id);
      return ano ? [[g + '/automation', x.pravidlo], [g + '/suggest', {op:'accept'}]] : [[g + '/suggest', {op:'dismiss'}]];
    }
    if (x.druh === 'odosielatel') return [['/api/policy/' + (ano ? 'confirm' : 'reject'), {email_id: x.email_id}]];
    return [];
  }

  async function nacitaj(){
    if (S.loading) return; S.loading = true;
    const r = await getJ('/api/navrhy');
    S.loading = false; S.at = Date.now(); S.data = r && r.ok ? r : null; rerender();
  }
  async function odpovedz(x, ano){
    if (S.busy) return; S.busy = true;
    for (const [cesta, telo] of volania(x, ano)) {
      const r = await post(cesta, telo);
      if (!r || !r.ok) { S.busy = false; toast('⚠️ ' + ((r && r.error) || Tx('nepodarilo sa')), 6); return; }
    }
    S.busy = false; S.pyta = null;
    toast(ano ? x.ano_hotovo : x.nie_hotovo, 5);
    nacitaj();
  }

  function navrh(x){
    const id = esc(x.id), ot = S.dovody === x.id, n = (x.dovody||[]).length;
    const preco = n ? `<button class="btn btn-ghost btn-sm" data-nk-preco="${id}" aria-expanded="${ot?'true':'false'}">${Tx('${1} Prečo (${n})', {1: ot?'▾':'▸', n: n})}</button>` : '';
    const dovody = ot ? `<ul class="nk-dovody">${x.dovody.map(d => `<li>${esc(d)}</li>`).join('')}</ul>` : '';
    const akcie = S.pyta === x.id
      ? `<div class="bulk-confirm nk-pyta"><span>${esc(x.ano)}</span><button class="btn btn-approve btn-sm" data-nk-potvrd="${id}">${Tx('Áno, potvrdiť')}</button><button class="btn btn-ghost btn-sm" data-nk-spat>${Tx('Späť')}</button></div>`
      : `<div class="nk-akcie"><button class="btn btn-approve btn-sm" data-nk-ano="${id}">${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-nk-nie="${id}">${Tx('Nie')}</button><button class="btn btn-ghost btn-sm" data-nk-neskor="${id}">${Tx('Neskôr')}</button>${preco}</div>`;
    return `<div class="nk-item"><div><b>${esc((x.ikona ? x.ikona + ' ' : '') + x.otazka)}</b></div>
      <div class="c-sub">${esc((x.veta ? x.veta + ' ' : '') + Tx('Istota ${n} %.', {n: Math.round((x.istota||0)*100)}))}</div>${akcie}${dovody}</div>`;
  }

  /* HTML karty pre viewTriage; prázdny reťazec, keď žiadny návrh nie je (alebo služba cestu ešte nemá). */
  function card(){
    if (!S.loading && (!S.at || Date.now() - S.at > PLATNOST_MS)) nacitaj();
    const n = pocet(S.data, S.skryte);
    if (!n) return '';
    const head = `<button class="nk-head" data-nk-toggle aria-expanded="${S.open?'true':'false'}"><b>${Tx('💡 Návrhy (${n})', {n: n})}</b><small>${S.open?Tx('zbaliť ▾'):Tx('ukázať ▸')}</small></button>`;
    if (!S.open) return `<div class="case-card nk-card" id="nkCard">${head}</div>`;
    const list = viditelne(S.data.items, S.skryte, S.data.zobrazit || KOLKO), zvysok = n - list.length;
    const pata = !list.length ? Tx('Ostatné návrhy sa ukážu pri ďalšej návšteve.') : zvysok > 0 ? Tx('Ďalšie návrhy (${zvysok}) sa ukážu po vybavení týchto.', {zvysok: zvysok}) : Tx('Nič sa nevykoná bez tvojho potvrdenia.');
    return `<div class="case-card nk-card" id="nkCard">${head}${list.map(navrh).join('')}<div class="c-sub nk-item">${esc(pata)}</div></div>`;
  }

  document.addEventListener('click', e => {
    const t = e.target.closest('#nkCard [data-nk-toggle], #nkCard [data-nk-preco], #nkCard [data-nk-ano], #nkCard [data-nk-nie], #nkCard [data-nk-neskor], #nkCard [data-nk-potvrd], #nkCard [data-nk-spat]');
    if (!t) return;
    e.stopPropagation();
    const d = t.dataset, najdi = id => ((S.data && S.data.items) || []).find(x => x.id === id);
    if ('nkToggle' in d) { S.open = !S.open; S.pyta = null; rerender(); return; }
    if ('nkSpat' in d) { S.pyta = null; rerender(); return; }
    if (d.nkPreco) { S.dovody = S.dovody === d.nkPreco ? null : d.nkPreco; rerender(); return; }
    if (d.nkAno) { S.pyta = d.nkAno; rerender(); return; }
    const x = najdi(d.nkPotvrd || d.nkNie || d.nkNeskor); if (!x) return;
    if (d.nkPotvrd) { odpovedz(x, true); return; }
    if (d.nkNie) { odpovedz(x, false); return; }
    S.skryte.add(x.id); uloz(); S.pyta = null; toast(Tx('Návrh sa ukáže znova pri ďalšej návšteve')); rerender();
  }, true);

  if (!document.getElementById('navrhyKartaCss')) {
    const st = document.createElement('style'); st.id = 'navrhyKartaCss';
    st.textContent = `.nk-card { margin:0 0 12px; padding:0; border-left:3px solid var(--ai, #7C5CFC); overflow:hidden; }
      .nk-head { display:flex; justify-content:space-between; align-items:center; gap:8px; width:100%; padding:10px 14px; background:none; border:0; font:inherit; color:inherit; cursor:pointer; text-align:left; }
      .nk-head small { color:var(--ink-3); }
      .nk-item { padding:10px 14px; border-top:1px solid var(--line); }
      .nk-akcie { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:8px; }
      .nk-pyta { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:8px; padding:8px 10px; border-radius:10px; background:var(--ai-soft, #efeaff); font-weight:600; }
      .nk-pyta span { flex-basis:100%; }
      .nk-dovody { margin:6px 0 0 18px; font-size:12px; color:var(--ink-3); }`;
    document.head.appendChild(st);
  }
  window.NavrhyKarta = { card, nacitaj, viditelne, pocet, volania, state: S };
  rerender();
})();
