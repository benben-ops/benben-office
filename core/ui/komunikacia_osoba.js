/* ============================================================
   Komunikácia v2 – krok 6 (16. 11. 2026, plans/plan-komunikacia-v2-krok06-2026-11-16.md) — nastavenia prenesené z mosta
   Karta osoby, blok „AI odpovede": Cieľ rozhovoru, Oneskorenie odpovede, Dĺžka kontextu, Limit za hodinu (akcia osoba_set).
   Záložka Osoby: „＋ Nová osoba" (meno, kanál, hodnota, profil) → akcia osoba_nova (osoba bez účtu, Auto vypnuté).
   Čítanie: karta osoby z GET /api/comm/osoba?id= (polia ciel, oneskorenie_s, kontext_n, limit_hod); zápis cez Komunikacia.act
   (návrh → potvrdenie tokenom; src/ai/actions_osoby.py — len správca, audit).
   Vykresľuje ui/komunikacia.js (KomOsoba.polia / nova / nazvy / prazdne); bez tohto súboru alebo bez polí sa karta správa ako doteraz.
   Krok 12a (16. 11. 2026, plans/plan-komunikacia-v2-krok12a-2026-11-16.md S3): riadok „Šablóna oprávnení" hore v karte osoby (KomOsoba.sablona) —
   výber → „Zobraziť rozdiely" (čítacia akcia osoba_sablona_nahlad) → „Použiť šablónu" s potvrdením v stránke (akcia osoba_sablona_pouzi).
   Pri osobe správcu sa riadok nezobrazuje. Šablóna sa nikdy nepoužije sama.
   Viac profilov na osobu (18. 11. 2026, plans/plan-viac-profilov-na-osobu-a-prieskum-v1-2026-11-18.md krok B): riadok „Ďalšie profily" pod
   „Profil odpovedí" (KomOsoba.dalsie) — najviac 2 ďalšie profily z rovnakého zoznamu, uloženie hneď po výbere akciou osoba_set {dalsie_profily: "id,id"}.
   Bez poľa dalsie_profily v karte (služba pred reštartom) sa riadok nezobrazí a karta sa správa ako doteraz.
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: esc, toast.
   ============================================================ */
(function(){
  const INP = 'box-sizing:border-box;padding:6px 8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;max-width:100%';
  const RIADOK = 'display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap';
  const CISLA = [   // kľúč, názov, popis, najmenej, najviac, hodnota pri nezadanom, text úspechu
    ['oneskorenie_s', Tx('Oneskorenie odpovede (sekundy)'), Tx('o koľko neskôr AI pripraví odpoveď – ak medzitým odpovieš sám, nepripraví ju; najmenej 5 sekúnd'), 0, 3600, 5, Tx('✓ Oneskorenie uložené')],
    ['kontext_n', Tx('Dĺžka kontextu (počet výmen)'), Tx('koľko posledných výmen rozhovoru AI dostane ako podklad'), 1, 50, 6, Tx('✓ Dĺžka kontextu uložená')],
    ['limit_hod', Tx('Limit automatických odpovedí za hodinu'), Tx('prázdne = bez hodinového limitu (platí len limit za deň)'), 0, 100, 0, Tx('✓ Limit za hodinu uložený')],
  ];
  // názvy a „prázdne" hodnoty pre históriu zmien (kľúče z auditu osoba_set)
  const nazvy = { ciel: Tx('Cieľ rozhovoru'), oneskorenie_s: Tx('Oneskorenie odpovede (s)'), kontext_n: Tx('Dĺžka kontextu'), limit_hod: Tx('Limit za hodinu'), dalsie_profily: Tx('Ďalšie profily'), praca_centraly: Tx('Posunuté veci vybaví centrála') };
  const prazdne = { ciel: Tx('nezadaný'), oneskorenie_s: Tx('predvolené'), kontext_n: Tx('predvolené'), limit_hod: Tx('bez limitu'), dalsie_profily: Tx('žiadne'), praca_centraly: Tx('vypnuté') };
  let novaOtvorena = false;
  const attr = v => esc(v || '').replace(/"/g, '&quot;');   // hodnota atribútu: meno z Telegramu je cudzí text
  let predvyplnene = null;   // krok 7: „Založiť osobu" z neznámeho Telegram chatu (záložka Kanály) → {meno, hodnota}

  function polia(o){   // riadky do bloku „AI odpovede"; '' = služba polia nevracia (pred reštartom)
    if (!o || !('kontext_n' in o)) return '';
    const cisla = CISLA.map(([k, n, sub, lo, hi, def]) => `<div style="${RIADOK}"><span>${esc(n)}<small style="display:block;color:var(--ink-3)">${esc(sub)}${o[k] == null && k !== 'limit_hod' ? Tx(' · teraz platí predvolená hodnota') : ''}</small></span>
        <span style="display:flex;gap:6px"><input type="number" min="${lo}" max="${hi}" value="${k === 'limit_hod' && !o[k] ? '' : (o[k] == null ? def : o[k])}" ${k === 'limit_hod' ? `placeholder="${Tx('bez limitu')}"` : ''} data-kom-cislo-inp="${k}" style="${INP};width:104px"><button class="btn btn-ghost btn-sm" data-kom-cislo="${k}">${Tx('Uložiť')}</button></span></div>`).join('');
    return `<div style="padding:8px 0;border-bottom:1px dashed var(--line)"><span>${Tx('Cieľ rozhovoru<small style="display:block;color:var(--ink-3)">k čomu má AI rozhovor s touto osobou viesť; osobe sa neprezrádza · najviac 600 znakov, prázdne = bez cieľa</small>')}</span>
        <textarea id="komCiel" rows="3" maxlength="600" style="${INP};width:100%;margin-top:6px;resize:vertical">${esc(o.ciel || '')}</textarea>
        <div style="text-align:right;margin-top:6px"><button class="btn btn-ghost btn-sm" data-kom-ciel>${Tx('Uložiť cieľ')}</button></div></div>${cisla}${praca(o)}`;
  }

  /* ---------- 1. 12. 2026: posunuté veci osoby vybaví centrála (akcia osoba_set {praca_centraly}) ---------- */
  function praca(o){   // '' = služba pole nevracia (pred reštartom) alebo inštalácia centrálu nemá
    if (!o || !('praca_centraly' in o) || !o.praca_centraly_dostupna) return '';
    return `<label style="${RIADOK};cursor:pointer"><span style="min-width:0;flex:1 1 260px">${Tx('Posunuté veci vybaví centrála<small style="display:block;color:var(--ink-3)">keď AI vec nevie vybaviť sama, osobe odíde „Pripravím a pošlem.“ a prácu urobí centrála – ty dostaneš len informáciu · zásahy do aplikácií a kódu, podozrivé správy a neoverený odosielateľ ostávajú tebe</small>')}</span>
        <input type="checkbox" data-kom-praca ${o.praca_centraly ? 'checked' : ''} style="width:18px;height:18px;flex:none"></label>`;
  }
  document.addEventListener('change', async e => {
    const t = e.target; if (!t || !t.dataset || !('komPraca' in t.dataset) || !t.closest || !t.closest('#komKarta')) return;
    const Kom = window.Komunikacia, sel = Kom && Kom.state && Kom.state.sel; if (!sel || !Kom.act) return;
    const on = !!t.checked;
    if (!confirm(on ? Tx('Zapnúť? Veci, ktoré by AI posunula tebe, vybaví pre túto osobu centrála sama a tebe pošle len informáciu.') : Tx('Vypnúť? Veci, ktoré AI nevie vybaviť, pôjdu znova tebe.'))) { t.checked = !on; return; }
    if (!(await Kom.act('osoba_set', { osoba_id: sel, praca_centraly: on }, on ? Tx('✓ Posunuté veci vybaví centrála') : Tx('✓ Posunuté veci pôjdu správcovi')))) t.checked = !on;
    Kom.refresh();
  });

  /* ---------- viac profilov na osobu (18. 11. 2026): riadok „Ďalšie profily" pod „Profil odpovedí" ---------- */
  const NAJVIAC_DALSICH = 2;
  function dalsie(o, profily){   // '' = služba pole nevracia (pred reštartom) alebo osoba nemá hlavný profil
    if (!o || !Array.isArray(o.dalsie_profily) || !(o.charakter || {}).id) return '';
    const hlavny = o.charakter.id, mam = o.dalsie_profily;
    const vyber = i => {
      const teraz = (mam[i] || {}).id || '', iny = mam.filter((p, j) => j !== i).map(p => p.id);
      const opts = `<option value="">${Tx('— žiadny —')}</option>` + (profily || []).filter(p => p.id === teraz || (p.id !== hlavny && !p.bez_odpovede && !iny.includes(p.id)))
        .map(p => `<option value="${attr(p.id)}" ${p.id === teraz ? 'selected' : ''}>${esc(p.nazov)}</option>`).join('');
      return `<select data-kom-dalsi="${i}" aria-label="${Tx('Ďalší profil ${i + 1}', {'i + 1': i + 1})}" style="${INP}">${opts}</select>`;
    };
    const popisy = mam.map(p => `<small style="display:block;color:var(--ink-3)"><b>${esc(p.nazov)}</b> – ${esc(p.popis || '')}</small>`).join('');
    return `<div id="komDalsie" style="${RIADOK}"><span style="min-width:0;flex:1 1 260px">${Tx('Ďalšie profily<small style="display:block;color:var(--ink-3)">ďalšie oblasti, v ktorých AI smie osobe pomáhať · najviac ${NAJVIAC_DALSICH} · tón a dĺžku odpovede určuje profil odpovedí vyššie</small>', {NAJVIAC_DALSICH: NAJVIAC_DALSICH})}${popisy}</span>
        <span style="display:flex;gap:6px;flex-wrap:wrap">${Array.from({ length: NAJVIAC_DALSICH }, (x, i) => vyber(i)).join('')}</span></div>`;
  }
  document.addEventListener('change', async e => {
    const t = e.target; if (!t || !t.dataset || !('komDalsi' in t.dataset) || !t.closest || !t.closest('#komKarta')) return;
    const Kom = window.Komunikacia, sel = Kom && Kom.state && Kom.state.sel; if (!sel || !Kom.act) return;
    const ids = Array.from(document.querySelectorAll('#komKarta [data-kom-dalsi]')).map(s => s.value).filter(Boolean);
    if (new Set(ids).size !== ids.length) { toast(Tx('⚠️ Ten istý profil nemôže byť medzi ďalšími dvakrát')); Kom.refresh(); return; }
    await Kom.act('osoba_set', { osoba_id: sel, dalsie_profily: ids.join(',') }, ids.length ? Tx('✓ Ďalšie profily uložené') : Tx('✓ Ďalšie profily zrušené'));
    Kom.refresh();   // pri chybe sa výber vráti na uložený stav
  });

  function nova(profily){   // tlačidlo a formulár pod zoznamom osôb
    if (!novaOtvorena) return `<div style="margin-top:10px"><button class="btn btn-ghost btn-sm" data-kom-nova-open>${Tx('＋ Nová osoba')}</button></div>`;
    const opts = `<option value="">${Tx('— vyber profil —')}</option>` + (profily || []).map(p => `<option value="${esc(p.id)}">${esc(p.nazov)}</option>`).join('');
    return `<div id="komNova" style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line)">
      <div style="font-weight:700;margin-bottom:6px">${Tx('＋ Nová osoba (bez účtu v aplikácii)')}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
        <input id="komNovaMeno" placeholder="${Tx('meno')}" maxlength="120" value="${attr((predvyplnene || {}).meno)}" style="${INP};flex:1;min-width:140px">
        <select id="komNovaKanal" style="${INP}"><option value="email">e-mail</option><option value="tg"${predvyplnene ? ' selected' : ''}>Telegram</option></select>
        <input id="komNovaHodnota" placeholder="${Tx('adresa alebo číslo chatu')}" maxlength="200" value="${attr((predvyplnene || {}).hodnota)}" style="${INP};flex:1;min-width:180px">
        <select id="komNovaProfil" style="${INP}">${opts}</select>
        <button class="btn btn-sm" data-kom-nova-save>${Tx('Založiť')}</button><button class="btn btn-ghost btn-sm" data-kom-nova-close>${Tx('Zrušiť')}</button></div>
      <div class="c-sub" style="margin-top:6px">${Tx('Nová osoba má automatické odpovede vypnuté – AI jej nepíše, kým ich nezapneš v jej karte. Model, limity a oprávnenia nastavíš v karte.')}</div></div>`;
  }

  const val = id => ((document.getElementById(id) || {}).value || '').trim();
  document.addEventListener('click', async e => {
    const t = e.target; if (!t || !t.closest || !t.closest('#komRoot')) return;
    const Kom = window.Komunikacia; if (!Kom || !Kom.act) return;
    if (t.closest('[data-kom-nova-open]') || t.closest('[data-kom-nova-close]')) { novaOtvorena = !!t.closest('[data-kom-nova-open]'); predvyplnene = null; Kom.refresh(); return; }
    if (t.closest('[data-kom-nova-save]')) {
      const a = { meno: val('komNovaMeno'), kanal: val('komNovaKanal') || 'email', hodnota: val('komNovaHodnota'), charakter: val('komNovaProfil') };
      if (!a.meno || !a.hodnota || !a.charakter) { toast(Tx('⚠️ Vyplň meno, adresu alebo číslo chatu a vyber profil')); return; }
      if (await Kom.act('osoba_nova', a, Tx('✓ Osoba založená'))) { novaOtvorena = false; predvyplnene = null; Kom.refresh(); }
      return;
    }
    const sel = Kom.state && Kom.state.sel; if (!sel || !t.closest('#komKarta')) return;
    if (t.closest('[data-kom-ciel]')) {
      const ciel = val('komCiel');
      if (ciel.length > 600) { toast(Tx('⚠️ Cieľ rozhovoru môže mať najviac 600 znakov')); return; }
      if (await Kom.act('osoba_set', { osoba_id: sel, ciel }, ciel ? Tx('✓ Cieľ uložený') : Tx('✓ Cieľ zrušený'))) Kom.refresh();
      return;
    }
    const c = t.closest('[data-kom-cislo]');
    if (c) {
      const def = CISLA.find(x => x[0] === c.dataset.komCislo), inp = document.querySelector(`[data-kom-cislo-inp="${c.dataset.komCislo}"]`);
      const raw = ((inp || {}).value || '').trim(), v = (raw === '' && c.dataset.komCislo === 'limit_hod') ? 0 : parseInt(raw, 10);   // prázdne = bez limitu (TG)
      if (!def || isNaN(v) || v < def[3] || v > def[4]) { toast(Tx('⚠️ Hodnota musí byť ${def ? def[3] : 0} až ${def ? def[4] : 0}', {'def ? def[3] : 0': def ? def[3] : 0, 'def ? def[4] : 0': def ? def[4] : 0})); return; }
      if (await Kom.act('osoba_set', { osoba_id: sel, [def[0]]: v }, def[6])) Kom.refresh();
    }
  });

  /* ---------- krok 12a: šablóny oprávnení ---------- */
  const SAB = { zoznam: null, nacitava: false, osoba: null, vyber: '', nahlad: null, potvrd: false };
  const citaj = (name, args) => fetch('/api/chat/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, args }) }).then(r => r.json()).catch(() => null);
  const prekresli = () => { const k = window.Komunikacia; if (k && k.render) k.render(); };
  async function nacitajSablony(){
    if (SAB.nacitava || SAB.zoznam) return;
    SAB.nacitava = true;
    const r = await citaj('osoba_sablony_list', {});
    SAB.nacitava = false; SAB.zoznam = (r && r.ok && r.result && r.result.sablony) || [];
    prekresli();
  }
  function sablona(o){   // riadok hore v karte osoby; '' = osoba správcu alebo služba šablóny nepozná (pred reštartom)
    if (!o || (o.nastroje_chatu && o.nastroje_chatu.neobmedzeny)) return '';
    if (SAB.osoba !== o.id) { SAB.osoba = o.id; SAB.vyber = ''; SAB.nahlad = null; SAB.potvrd = false; }
    if (!SAB.zoznam) { nacitajSablony(); return ''; }
    if (!SAB.zoznam.length) return '';
    const vybrana = SAB.zoznam.find(x => x.id === SAB.vyber);
    const opts = `<option value="">${Tx('— vyber šablónu —')}</option>` + SAB.zoznam.map(x => `<option value="${attr(x.id)}" ${x.id === SAB.vyber ? 'selected' : ''}>${esc(x.nazov)}</option>`).join('');
    const n = SAB.nahlad;
    let nahlad = '';
    if (n) {
      const rozdiely = (n.rozdiely || []).map(r => `<div style="font-size:13px;padding:3px 0">• ${esc(r.nazov)}: <span style="color:var(--ink-3)">${esc(r.teraz)}</span> → <b>${esc(r.po)}</b></div>`).join('')
        || `<div style="font-size:13px;color:var(--ink-3)">${Tx('Žiadny rozdiel – osoba už šablóne zodpovedá.')}</div>`;
      const poznamky = (n.poznamky || []).map(p => `<div class="c-sub" style="color:var(--p-crit)">${esc(p)}</div>`).join('');
      const tlacidla = !(n.rozdiely || []).length ? `<button class="btn btn-ghost btn-sm" data-kom-sab-zrus>${Tx('Zavrieť')}</button>`
        : SAB.potvrd ? `<span style="font-size:13px">${Tx('Naozaj použiť šablónu „${esc(n.nazov)}" pre osobu ${esc(n.meno)}? Zmení sa ${n.rozdiely.length} ${1}.', {'esc(n.nazov)': esc(n.nazov), 'esc(n.meno)': esc(n.meno), 'n.rozdiely.length': n.rozdiely.length, 1: Txn(n.rozdiely.length, n.rozdiely.length === 1 ? 'nastavenie' : 'nastavení')})}</span>
            <button class="btn btn-sm" data-kom-sab-ano>${Tx('Áno, použiť')}</button><button class="btn btn-ghost btn-sm" data-kom-sab-zrus>${Tx('Zrušiť')}</button>`
        : `<button class="btn btn-sm" data-kom-sab-pouzi>${Tx('Použiť šablónu')}</button><button class="btn btn-ghost btn-sm" data-kom-sab-zrus>${Tx('Zrušiť')}</button>`;
      nahlad = `<div style="margin-top:8px;padding:8px 10px;background:var(--surface-2);border-radius:8px"><div style="font-weight:700;font-size:13px;margin-bottom:4px">${Tx('Čo šablóna „${esc(n.nazov)}" zmení', {'esc(n.nazov)': esc(n.nazov)})}</div>
        ${rozdiely}${poznamky}<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;justify-content:flex-end;margin-top:8px">${tlacidla}</div></div>`;
    }
    return `<div id="komSablona" style="padding:8px 0;border-bottom:1px dashed var(--line);margin-top:8px"><div style="${RIADOK};border-bottom:0;padding:0"><span>${Tx('Šablóna oprávnení')}<small style="display:block;color:var(--ink-3)">${esc(vybrana ? vybrana.popis : Tx('nastaví naraz stupeň, oprávnenia, prílohy, nástroje a limity; Auto, profil a model nemení'))}</small></span>
        <span style="display:flex;gap:6px;flex-wrap:wrap"><select data-kom-sab-sel style="${INP}">${opts}</select><button class="btn btn-ghost btn-sm" data-kom-sab-nahlad>${Tx('Zobraziť rozdiely')}</button></span></div>${nahlad}</div>`;
  }
  document.addEventListener('change', e => {
    const t = e.target; if (!t || !t.dataset || !('komSabSel' in t.dataset)) return;
    SAB.vyber = t.value; SAB.nahlad = null; SAB.potvrd = false; prekresli();
  });
  document.addEventListener('click', async e => {
    const t = e.target; if (!t || !t.closest || !t.closest('#komSablona')) return;
    const Kom = window.Komunikacia, sel = Kom && Kom.state && Kom.state.sel; if (!sel) return;
    if (t.closest('[data-kom-sab-zrus]')) { SAB.nahlad = null; SAB.potvrd = false; prekresli(); return; }
    if (t.closest('[data-kom-sab-nahlad]')) {
      if (!SAB.vyber) { toast(Tx('⚠️ Najprv vyber šablónu')); return; }
      const r = await citaj('osoba_sablona_nahlad', { osoba_id: sel, sablona: SAB.vyber });
      if (!(r && r.ok && r.result)) { toast('⚠️ ' + ((r && r.error) || Tx('rozdiely sa nepodarilo načítať'))); return; }
      SAB.nahlad = r.result; SAB.potvrd = false; prekresli(); return;
    }
    if (t.closest('[data-kom-sab-pouzi]')) { SAB.potvrd = true; prekresli(); return; }
    if (t.closest('[data-kom-sab-ano]') && SAB.nahlad) {
      const ok = await Kom.act('osoba_sablona_pouzi', { osoba_id: sel, sablona: SAB.nahlad.sablona }, Tx('✓ Šablóna použitá'));
      SAB.nahlad = null; SAB.potvrd = false; if (ok) SAB.vyber = '';
      Kom.refresh();   // karta sa načíta znova
    }
  });

  function predvypln(p){ predvyplnene = { meno: String((p || {}).meno || ''), hodnota: String((p || {}).hodnota || '') }; novaOtvorena = true; }   // krok 7
  window.KomOsoba = { polia, nova, nazvy, prazdne, predvypln, sablona, dalsie };
})();
