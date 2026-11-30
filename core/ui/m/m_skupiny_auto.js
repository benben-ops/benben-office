/* Mobilné zobrazenie – Skupiny: karta „Automatika skupiny“ v detaile skupiny a značka „návrh“ v zozname (19. 11. 2026,
   plans/plan-mobil-navrhy-automatiky-v1-2026-11-19.md, krok A). Správanie a poistky ako karta Automatika skupiny v plnej verzii
   (ui/groups_suggest.js, ui/groups_auto.js): návrh je len návrh; zapnutie naostro až po zobrazení, čo by sa stalo, a po druhom ťuknutí.
   Rozhranie (existujúce cesty): GET /api/groups/<id>/suggest, POST /api/groups/<id>/suggest {op: dismiss | accept},
   GET /api/groups/<id>/automation, POST /api/groups/<id>/automation {mode, scope, action, action2, action2_after_days, exceptions},
   POST /api/groups/<id>/automation/preview (nič nezapisuje). Značky v zozname: GET /api/navrhy (len čítanie).
   Výnimky a denný limit sa tu nemenia – ostávajú podľa návrhu alebo uloženého pravidla; upravujú sa v plnej verzii.
   Žiadne štýly v kóde – triedy z m.css. */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const UKAZKY = 5;                                  // HARDCODED: koľko mailov z náhľadu sa vypíše
  const CO = { mark_read: Tx('označiť ako prečítané'), archive: Tx('presunúť do archívu'), delete: Tx('presunúť do koša'), done: Tx('označiť ako vybavené'),
    case: Tx('viesť odosielateľov ako prípad'), policy: Tx('nastaviť označenie odosielateľov'), ai_proposals: Tx('spracovať podľa návrhu AI') };
  const VYNIMKY = [['unread_manual', Tx('ručne označené ako neprečítané')], ['open_case_action', Tx('s otvorenou akciou prípadu')], ['starred', Tx('s hviezdičkou')],
    ['attachment', Tx('s prílohou')], ['verdict_do_wait', Tx('kde treba odpovedať alebo sa čaká')], ['policy_watch', Tx('od sledovaných odosielateľov')]];
  const s = { by: {}, caka: {}, znacky: null, busy: false };
  const cesta = (gid, k) => '/api/groups/' + encodeURIComponent(gid) + '/' + k;
  const sklon = n => (Txn(n, n === 1 ? ' mailu' : ' mailov'));   // „z N mailov“
  const pct = x => I18N.percent(Math.round((x || 0) * 100));
  const den = ts => { if (!ts) return ''; const d = new Date(ts * 1000); return I18N.den(d, true); };
  const cas = ts => { if (!ts) return ''; const d = new Date(ts * 1000); return den(ts) + ' ' + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };

  /* ── čistá logika (test) ── */
  /* Čo karta ukazuje: zapnute | nanecisto | navrh | skryte | nic */
  function stav(sug, aut) {
    const m = aut && aut.mode;
    if (m === 'on') return 'zapnute';
    if (m === 'preview') return 'nanecisto';
    if (sug && sug.dismissed) return 'skryte';
    return sug && sug.action ? 'navrh' : 'nic';
  }
  /* Polia pravidla, ktoré sa pošlú službe. Uložené pravidlo (skúšobný režim alebo zapnuté) sa nemení, mení sa len režim;
     pri vypnutej automatike sa pravidlo vezme z návrhu (výnimky: uložené, prepísané návrhom – ako plná verzia). */
  function pravidlo(sug, aut, mode) {
    if (aut && aut.mode && aut.mode !== 'off') return { mode, scope: aut.scope, action: aut.action, action2: aut.action2 || null, action2_after_days: aut.action2_after_days || 0, exceptions: aut.exceptions || {} };
    if (!sug || !sug.action) return null;
    return { mode, scope: sug.scope, action: sug.action, action2: sug.action2 || null, action2_after_days: sug.after_days || 0, exceptions: Object.assign({}, (aut && aut.exceptions) || {}, sug.exceptions || {}) };
  }
  function vetaAkcie(f) {
    if (!f || !f.action) return '';
    let t = CO[f.action] || f.action;
    if (f.action2) t += Tx(' a po ') + (f.action2_after_days || 0) + Tx(' dňoch bez reakcie ') + (CO[f.action2] || f.action2);
    return t + (f.scope === 'all' ? Tx(' – aj maily, ktoré už v skupine sú') : Tx(' – len nové maily'));
  }
  function vetaVynimiek(ex) {
    const z = VYNIMKY.filter(([k]) => ex && ex[k]).map(([, t]) => t), kw = ((ex && ex.keywords) || []).length;
    if (!z.length && !kw) return Tx('Bez výnimiek.');
    return Tx('Vynechajú sa maily: ') + z.join(', ') + (kw ? (z.length ? ', ' : '') + Tx('s vybranými slovami (') + kw + ')' : '') + '.';
  }
  function vetaNahladu(pv) {
    if (!pv) return '';
    const n = (pv.would_apply || 0) + (pv.would_apply2 || 0), sk = Object.values(pv.skipped || {}).reduce((a, b) => a + b, 0);
    return Tx('Počet mailov, ktoré by sa spracovali pri najbližšom stiahnutí pošty: ') + n + '.' + (sk ? Tx(' Vynechaných pre výnimky a poistky: ') + sk + '.' : '')
      + (pv.enabled_global === false ? Tx(' Automatiky skupín sú teraz pozastavené v Nastaveniach – kým sú pozastavené, nevykoná sa nič.') : '');
  }
  function vetaBehu(r) {
    if (!r) return Tx('Zatiaľ žiadny beh.');
    const sk = Object.values(r.skipped || {}).reduce((a, b) => a + b, 0);
    return Tx('Posledný beh ') + cas(r.ts) + ': ' + (r.mode === 'on' ? Tx('spracovaných ') + (r.applied || 0) : Tx('nanečisto – spracovalo by sa ') + Math.max(0, (r.matched || 0) - sk)) + (r.error ? Tx(' (chyba: ') + r.error + ')' : '') + '.';
  }

  /* ── značky „návrh“ v zozname skupín ── */
  async function nacitajZnacky(hotovo) {
    const r = await api('/api/navrhy?limit=1');
    s.znacky = new Set(r && r.ok ? (r.skupiny || []).map(String) : []);
    if (hotovo) hotovo();
  }
  const maNavrh = gid => !!(s.znacky && s.znacky.has(String(gid)));
  function zmena(gid) { if (s.znacky) s.znacky.delete(String(gid)); if (M.navrhy) M.navrhy.zastarane(); }

  /* ── údaje karty ── */
  async function nacitaj(gid, obnov) {
    if (s.caka[gid]) return; s.caka[gid] = true;
    const [a, b] = await Promise.all([api(cesta(gid, 'suggest')), api(cesta(gid, 'automation'))]);
    s.caka[gid] = false;
    const stary = s.by[gid] || {};
    s.by[gid] = a && a.ok && b && b.ok ? { sug: a.suggest, aut: b.automation, behy: b.runs || [], nahlad: stary.nahlad || null, pyta: null, dovody: !!stary.dovody }
      : { chyba: (a && !a.ok && a.error) || (b && !b.ok && b.error) || Tx('nepodarilo sa načítať') };
    obnov();
  }
  async function posli(gid, k, telo, obnov) {
    if (s.busy) return null; s.busy = true;
    const r = await api(cesta(gid, k), telo); s.busy = false;
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('nepodarilo sa')), 6); obnov(); return null; }
    return r;
  }

  /* „Skúsiť nanečisto“: ukáže, čo by sa stalo teraz, a pri vypnutej automatike zapne skúšobný režim (len zaznamenáva, nič nevykoná). */
  async function nanecisto(gid, d, obnov) {
    const f = pravidlo(d.sug, d.aut, 'preview'); if (!f) return;
    toast(Tx('Počítam, čo by sa stalo…'), 10);
    const pv = await posli(gid, 'automation/preview', f, obnov); if (!pv) return;
    d.nahlad = pv; d.pyta = null;
    if (stav(d.sug, d.aut) !== 'navrh') { toast(Tx('Nič sa nevykonalo – toto je len ukážka')); obnov(); return; }
    const r = await posli(gid, 'automation', f, obnov); if (!r) return;
    await api(cesta(gid, 'suggest'), { op: 'accept' });   // záznam, že návrh bol prijatý (nič nevykonáva)
    zmena(gid); toast(Tx('Skúšobný režim je zapnutý – nič sa nevykonáva'), 5);
    nacitaj(gid, obnov);
  }
  /* „Zapnúť“: najprv sa spočíta, čo by sa stalo, a ukáže sa veta s číslami; naostro až po ťuknutí na „Áno, zapnúť“. */
  async function spytajSa(gid, d, obnov) {
    const f = pravidlo(d.sug, d.aut, 'on'); if (!f) return;
    toast(Tx('Počítam, čo by sa stalo…'), 10);
    const pv = await posli(gid, 'automation/preview', f, obnov); if (!pv) return;
    d.nahlad = pv; d.pyta = f; toast(Tx('Skontroluj a potvrď')); obnov();
  }
  async function zapni(gid, d, obnov) {
    const f = d.pyta, zNavrhu = stav(d.sug, d.aut) === 'navrh'; if (!f) return;
    const r = await posli(gid, 'automation', f, obnov); if (!r) return;
    if (zNavrhu) await api(cesta(gid, 'suggest'), { op: 'accept' });
    zmena(gid); toast(Tx('Automatika skupiny je zapnutá – beží po každom stiahnutí pošty'), 5);
    d.nahlad = null; nacitaj(gid, obnov);
  }
  async function vypni(gid, d, obnov) {
    const r = await posli(gid, 'automation', { mode: 'off' }, obnov); if (!r) return;
    d.nahlad = null; toast(Tx('Automatika skupiny je vypnutá')); nacitaj(gid, obnov);
  }
  async function nechcem(gid, obnov) {
    const r = await posli(gid, 'suggest', { op: 'dismiss' }, obnov); if (!r) return;
    zmena(gid); toast(Tx('Návrh je skrytý na 30 dní')); nacitaj(gid, obnov);
  }

  function nahladDo(c, pv) {
    const b = el('div', 'm-na-box'); b.append(el('div', 'm-veta', vetaNahladu(pv)));
    for (const x of (pv.samples || []).slice(0, UKAZKY)) b.append(el('div', 'm-sub', '• ' + (x.from || '') + ' – ' + (x.subject || Tx('(bez predmetu)')) + ' → ' + (CO[x.action] || x.action)));
    c.append(b);
  }

  /* Karta do detailu skupiny. `obnov()` prekreslí detail (karta sa vloží znova s tými istými údajmi). */
  function karta(g, obnov) {
    const gid = g.id, c = el('div', 'm-card m-na'), d = s.by[gid];
    c.append(el('div', 'm-lbl', Tx('Automatika skupiny')));
    if (!d) { c.append(el('div', 'm-sub', Tx('Načítavam…'))); nacitaj(gid, obnov); return c; }
    if (d.chyba) { c.append(el('div', 'm-sub', Tx('Automatiku sa nepodarilo načítať (') + d.chyba + ').'), btn('m-btn wide', Tx('Skúsiť znova'), () => { delete s.by[gid]; obnov(); })); return c; }
    const st = stav(d.sug, d.aut), f = pravidlo(d.sug, d.aut, 'on'), a = el('div', 'm-acts flat m-gap');
    const bVyp = () => dvakrat(btn('m-btn danger', Tx('Vypnúť')), Tx('Vypnúť'), Tx('Naozaj vypnúť?'), () => vypni(gid, d, obnov));
    const bSkus = () => btn('m-btn wide', Tx('Skúsiť nanečisto'), () => nanecisto(gid, d, obnov));
    const bZap = () => btn('m-btn primary', Tx('Zapnúť'), () => spytajSa(gid, d, obnov));
    if (st === 'zapnute') {
      const h = el('div', 'm-veta'); h.append(el('span', 'm-chip ok', Tx('zapnutá')), document.createTextNode(Tx('Po každom stiahnutí pošty: ') + vetaAkcie(f) + '.'));
      c.append(h, el('div', 'm-sub', vetaVynimiek(f.exceptions)), el('div', 'm-sub', vetaBehu(d.behy[0])));
      a.append(bVyp());
    } else if (st === 'nanecisto') {
      const h = el('div', 'm-veta'); h.append(el('span', 'm-chip', Tx('nanečisto')), document.createTextNode(Tx('Nič sa nevykonáva – po každom stiahnutí pošty sa len zaznamená, čo by sa stalo: ') + vetaAkcie(f) + '.'));
      c.append(h, el('div', 'm-sub', vetaVynimiek(f.exceptions)), el('div', 'm-sub', vetaBehu(d.behy[0])));
      a.append(bSkus(), bZap(), bVyp());
    } else if (st === 'navrh') {
      const h = el('div', 'm-veta'); h.append(el('span', 'm-chip', Tx('návrh', null, 'ui_mobil_posta')), document.createTextNode(d.sug.sentence || ''));
      c.append(h, el('div', 'm-sub', Tx('Z histórie tvojich rozhodnutí: ') + (d.sug.sample_n || 0) + Tx(' rozhodnutí z ') + (d.sug.n || 0) + sklon(d.sug.n || 0) + Tx(' · istota ') + pct(d.sug.confidence) + Tx('. Je to len návrh – nič sa nevykoná, kým to nepotvrdíš.')));
      const n = (d.sug.reasons || []).length, p = btn('m-na-preco', (d.dovody ? '▾ ' : '▸ ') + Tx('Prečo (') + n + ')', () => { d.dovody = !d.dovody; obnov(); });
      p.setAttribute('aria-expanded', d.dovody ? 'true' : 'false'); c.append(p);
      if (d.dovody) for (const r of d.sug.reasons || []) c.append(el('div', 'm-sub', '• ' + r));
      c.append(el('div', 'm-sub', vetaVynimiek(f.exceptions)));
      a.append(bSkus(), bZap(), btn('m-btn', Tx('Nechcem'), () => nechcem(gid, obnov)));
    } else if (st === 'skryte') c.append(el('div', 'm-sub', Tx('Návrh pre túto skupinu je skrytý do ') + den(d.sug.until) + Tx('. Ukáže sa skôr, ak sa zmení.')));
    else c.append(el('div', 'm-sub', (d.sug && d.sug.sentence) || Tx('Pre túto skupinu teraz nie je žiadny návrh.')));
    if (d.nahlad && !d.pyta) nahladDo(c, d.nahlad);
    if (d.pyta) {                                    // potvrdenie zapnutia naostro: veta, čo presne sa bude diať, s číslami z náhľadu
      const q = el('div', 'm-na-box'), t = el('div', 'm-acts flat m-gap');
      q.append(el('div', 'm-veta', Tx('Zapnúť naostro? Po každom stiahnutí pošty: ') + vetaAkcie(d.pyta) + '. ' + vetaNahladu(d.nahlad) + Tx(' Nič sa nemaže natrvalo a nič sa neodosiela; každý beh je v zázname a dá sa vrátiť v plnej verzii.')));
      t.append(btn('m-btn primary', Tx('Áno, zapnúť'), () => zapni(gid, d, obnov)), btn('m-btn', Tx('Nie'), () => { d.pyta = null; obnov(); }));
      q.append(t); c.append(q);
    } else if (a.childNodes.length) c.append(a);
    return c;
  }

  M.skupinyAuto = { karta, nacitajZnacky, maNavrh, stav, pravidlo, vetaAkcie, vetaVynimiek, vetaNahladu, vetaBehu };
})();
