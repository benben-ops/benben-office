/* ============================================================
   Komunikácia v2 – krok 4 (16. 11. 2026, plans/plan-komunikacia-v2-krok04-2026-11-16.md) — karta osoby: „📎 Prílohy podľa typu"
   Tabuľka typ × smer pod hlavnými prepínačmi „Posielanie príloh" / „Príjem príloh" (tie ostávajú nadradené).
   Čítanie: karta osoby z GET /api/comm/osoba?id= (pole `prilohy`), zoznam osôb (pole `prilohy_von`).
   Zápis: akcia osoba_priloha_set cez Komunikacia.act (návrh → potvrdenie tokenom; src/ai/actions_osoby.py — len správca, audit).
   Vykresľuje ui/komunikacia.js (KomPrilohy.render / skratka / nazvy); bez tohto súboru alebo bez poľa `prilohy` sa karta správa ako doteraz.
   Hlas odpovedí podľa osoby (19. 11. 2026, src/modules/hlas_hlasy.py): pod vetou o zvuku výber „Hlas odpovedí" (pole `hlasy` karty osoby:
   zoznam hlasov inštalácie s označením dodávateľa a ceny, pri hlase mimo počítača vždy viditeľná veta, kam text odchádza), tlačidlo Uložiť
   (akcia osoba_set {hlas}) a dve skúšky (akcia osoba_hlas_skuska): „Otestovať – pošli mne" a „Pošli osobe znova novým hlasom" (potvrdenie
   druhým ťuknutím). Bez poľa `hlasy` (služba pred reštartom) sa nič nevykreslí; prázdny zoznam = veta, prečo výber nie je.
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: esc, toast.
   ============================================================ */
(function(){
  const TYPY = [   // kľúč, názov v tabuľke, popis, skratka do zoznamu osôb
    ['obrazok', Tx('Obrázky'), Tx('fotky a snímky obrazovky'), Tx('obrázky')],
    ['dokument', Tx('Dokumenty'), Tx('PDF, tabuľky, texty'), Tx('dokumenty')],
    ['video', 'Video', Tx('cez Telegram zatiaľ len obrázky; video a dokumenty pribudnú s novou Telegram službou'), 'video'],
    ['zvuk', Tx('Zvuk'), Tx('nahrávky a hlasové správy'), Tx('zvuk')],
    ['ostatne', Tx('Ostatné'), Tx('archívy, programy a súbory, ktorých obsah nesedí s príponou'), Tx('ostatné')],
  ];
  const INP = 'box-sizing:border-box;padding:4px 6px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;width:64px';
  // názvy pre históriu zmien (kľúče z auditu osoba_priloha_set); prep = kľúče s hodnotou zapnuté / vypnuté
  const nazvy = {}, prep = [];
  TYPY.forEach(([k, n]) => {
    nazvy['priloha_von_' + k] = n + Tx(' – AI smie poslať'); nazvy['priloha_dnu_' + k] = n + Tx(' – osoba smie poslať nám');
    nazvy['velkost_' + k] = n + Tx(' – najväčšia veľkosť (MB)');
    prep.push('priloha_von_' + k, 'priloha_dnu_' + k);
  });

  function skratka(o){   // stĺpec Prílohy v zozname osôb; null = služba údaj nevracia (pôvodné zobrazenie)
    if (!o || !Array.isArray(o.prilohy_von)) return null;
    if (!o.media_odoslanie) return null;
    return o.prilohy_von.map(t => (TYPY.find(x => x[0] === t) || [])[3] || t).join(', ') || Tx('žiadny typ');
  }

  function hlas(o, p, vonOn){   // K3 (19. 11. 2026): čo znamená „Zvuk – AI smie poslať"; len keď služba pravidlo pozná (pole hlas_odpoved)
    const h = o.hlas_odpoved; if (!h || !h.pravidlo) return '';
    const on = vonOn && !!(p.von.zvuk || {}).povolene;
    return `<div class="c-sub" style="margin-top:6px">🔊 ${Tx('<b>Zvuk – AI smie poslať:</b> ak osoba pošle hlasovú správu, odpoveď dostane textom aj hlasom')}`
      + (on ? Tx(' (pre túto osobu zapnuté).') : Tx(' (pre túto osobu vypnuté – dostane len text).'))
      + (h.nastaveny ? '' : ` <span style="color:var(--p-crit)">${Tx('Výroba hlasu nie je v tejto inštalácii nastavená – odíde len text.')}</span>`) + `</div>`;
  }

  /* ---------- hlas odpovedí podľa osoby (19. 11. 2026) ---------- */
  const HL = { osoba: null, vyber: '', potvrd: false, bezi: false, vysledok: null };   // vysledok = {ok, text}
  const attr = v => esc(v || '').replace(/"/g, '&quot;');
  const SEL = 'box-sizing:border-box;padding:6px 8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;max-width:100%';
  function hlasy(o){
    const H = o.hlasy; if (!H || !Array.isArray(H.zoznam)) return '';
    if (HL.osoba !== o.id) { HL.osoba = o.id; HL.vyber = H.vybrany || ''; HL.potvrd = false; HL.bezi = false; HL.vysledok = null; }
    const nadpis = `<div style="font-weight:700;margin:14px 0 4px">${Tx('🗣 Hlas odpovedí')}</div>`;
    if (!H.zoznam.length) return `<div id="komHlas">${nadpis}<div class="c-sub">${Tx('Výber hlasu tu nie je: ${1}. Hlasové odpovede číta ${esc(H.predvoleny)} – ten určuje nástroj na výrobu hlasu.', {1: esc(H.dovod || Tx('zoznam hlasov nie je nastavený')), 'esc(H.predvoleny)': esc(H.predvoleny)})}</div></div>`;
    const vybrany = H.zoznam.find(x => x.kluc === HL.vyber), mimo = !!HL.vyber && !vybrany, zmena = HL.vyber !== (H.vybrany || '');
    const opts = `<option value="" ${HL.vyber ? '' : 'selected'}>${esc(H.predvoleny)}</option>`
      + H.zoznam.map(x => `<option value="${attr(x.kluc)}" ${x.kluc === HL.vyber ? 'selected' : ''}>${esc(x.nazov)}</option>`).join('')
      + (mimo ? `<option value="${attr(HL.vyber)}" selected>${Tx('— hlas, ktorý v zozname už nie je —')}</option>` : '');
    const veta = vybrany && vybrany.text_odchadza ? `<div id="komHlasVon" class="c-sub" style="color:var(--p-crit);margin-top:6px">⚠️ ${esc(vybrany.veta)}</div>`
      : vybrany ? `<div class="c-sub" style="margin-top:6px">${Tx('Tento hlas sa vyrába na tomto počítači – text odpovede nikam neodchádza.')}</div>`
      : mimo ? '' : `<div class="c-sub" style="margin-top:6px">${Tx('Predvolený hlas určuje nástroj na výrobu hlasu tejto inštalácie.')}</div>`;
    const chyba = (H.vybrany_chyba && !zmena) ? `<div class="c-sub" style="color:var(--p-crit);margin-top:6px">${Tx('Uložený hlas tejto osoby už nie je v zozname hlasov – hlasová odpoveď sa nevyrobí a osoba dostane len text. Vyber iný hlas a ulož ho.')}</div>` : '';
    const neda = H.da_sa_ulozit ? '' : `<div class="c-sub" style="color:var(--p-crit);margin-top:6px">${Tx('Výber sa zatiaľ nedá uložiť – služba ho začne ukladať po svojom reštarte.')}</div>`;
    const vyroba = (o.hlas_odpoved || {}).nastaveny !== false;
    const stop = HL.bezi || mimo || !vyroba ? 'disabled' : '';
    const skusky = HL.potvrd
      ? `<span style="font-size:13px">${Tx('Naozaj poslať skúšku hlasu osobe ${esc(o.meno)} na jej Telegram?', {'esc(o.meno)': esc(o.meno)})}</span>
         <button class="btn btn-sm" data-kom-hlas-ano ${stop}>${Tx('Áno, poslať osobe')}</button><button class="btn btn-ghost btn-sm" data-kom-hlas-zrus>${Tx('Zrušiť')}</button>`
      : `<button class="btn btn-ghost btn-sm" data-kom-hlas-mne ${stop}>${Tx('Otestovať – pošli mne')}</button>
         <button class="btn btn-ghost btn-sm" data-kom-hlas-osobe ${stop || (H.telegram ? '' : 'disabled')}>${Tx('Pošli osobe znova novým hlasom')}</button>`;
    const v = HL.vysledok, vysledok = v ? `<div id="komHlasVysledok" class="c-sub" style="margin-top:6px;${v.ok === false ? 'color:var(--p-crit)' : v.ok ? 'color:var(--ai)' : ''}">${esc(v.text)}</div>` : '';
    return `<div id="komHlas">${nadpis}
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap"><span style="min-width:0;flex:1 1 220px"><small style="color:var(--ink-3)">${Tx('ktorým hlasom služba prečíta odpoveď, keď osoba pošle hlasovú správu; v zátvorke je dodávateľ a cena')}</small></span>
        <span style="display:flex;gap:6px;flex-wrap:wrap"><select data-kom-hlas-sel aria-label="${Tx('Hlas odpovedí')}" style="${SEL}" ${HL.bezi ? 'disabled' : ''}>${opts}</select>
          <button class="btn btn-sm" data-kom-hlas-uloz ${zmena && !mimo && H.da_sa_ulozit && !HL.bezi ? '' : 'disabled'}>${Tx('Uložiť')}</button></span></div>
      ${veta}${chyba}${neda}${zmena && !mimo ? `<div class="c-sub" style="margin-top:6px">${Tx('Výber ešte nie je uložený – skúška použije hlas vybraný vyššie, osobe sa začne používať až po uložení.')}</div>` : ''}
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px">${skusky}</div>
      <div class="c-sub" style="margin-top:6px">${Tx('Skúška prečíta vybraným hlasom poslednú hlasovú odpoveď tejto osobe; ak ešte žiadnu nedostala, prečíta krátku neutrálnu vetu. „Pošli mne" príde len tebe na Telegram, kam chodia upozornenia služby – osobe nič neodíde. „Pošli osobe" odíde osobe jej Telegramom so slovami „🔊 skúška nového hlasu", prejde poistkou komunikácie a počíta sa do jej denného limitu.${1} Skúška sa dá opakovať raz za ${H.odstup_s || 30} sekúnd.${2}${3}', {1: vybrany && vybrany.text_odchadza ? Tx(' Aj pri skúške text odchádza dodávateľovi – ide o test, o použití rozhoduje správca.') : '', 'H.odstup_s || 30': H.odstup_s || 30, 2: vyroba ? '' : Tx(' Výroba hlasu nie je v tejto inštalácii nastavená – skúška sa nedá spustiť.'), 3: H.telegram ? '' : Tx(' Osoba nemá Telegram kontakt – skúšku jej nie je kam poslať.')})}</div>
      ${vysledok}</div>`;
  }
  const kresli = () => { const k = window.Komunikacia; if (k && k.render) k.render(); };
  const posli = (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(r => r.json()).catch(() => null);
  async function skus(sel, komu){
    HL.bezi = true; HL.potvrd = false; HL.vysledok = { text: Tx('Vyrábam hlas a posielam skúšku… môže to trvať aj minútu.') }; kresli();
    const r = await posli('/api/chat/action', { name: 'osoba_hlas_skuska', args: { osoba_id: sel, hlas: HL.vyber, komu } });
    const c = (r && r.ok && r.proposal && r.proposal.token) ? await posli('/api/chat/confirm', { token: r.proposal.token }) : null;
    const x = c && c.ok && c.result && c.result.result;
    HL.bezi = false;
    HL.vysledok = x ? { ok: true, text: (komu === 'osoba' ? Tx('✓ Skúška odišla osobe na Telegram') : Tx('✓ Skúška odišla tebe na Telegram')) + Tx(' – hlas ${x.hlas}, ${x.sekundy} s; čítal sa text: ${x.text}.', {'x.hlas': x.hlas, 'x.sekundy': x.sekundy, 'x.text': x.text}) }
      : { ok: false, text: Tx('⚠️ Skúška neodišla: ') + ((c && c.error) || (r && r.error) || Tx('služba neodpovedala')) };
    kresli();
    if (x && komu === 'osoba' && window.Komunikacia && Komunikacia.refresh) Komunikacia.refresh();   // počítadlo „dnes použité"
  }
  document.addEventListener('change', e => {
    const t = e.target; if (!t || !t.dataset || !('komHlasSel' in t.dataset)) return;
    HL.vyber = t.value; HL.potvrd = false; HL.vysledok = null; kresli();
  });
  document.addEventListener('click', async e => {
    const t = e.target; if (!t || !t.closest || !t.closest('#komHlas')) return;
    const Kom = window.Komunikacia, sel = Kom && Kom.state && Kom.state.sel; if (!sel || HL.bezi) return;
    if (t.closest('[data-kom-hlas-zrus]')) { HL.potvrd = false; kresli(); return; }
    if (t.closest('[data-kom-hlas-uloz]')) {
      if (await Kom.act('osoba_set', { osoba_id: sel, hlas: HL.vyber }, HL.vyber ? Tx('✓ Hlas odpovedí uložený') : Tx('✓ Platí predvolený hlas inštalácie'))) HL.osoba = null;   // výber sa načíta z uloženého stavu
      Kom.refresh(); return;
    }
    if (t.closest('[data-kom-hlas-mne]')) { await skus(sel, 'spravca'); return; }
    if (t.closest('[data-kom-hlas-osobe]')) { HL.potvrd = true; HL.vysledok = null; kresli(); return; }
    if (t.closest('[data-kom-hlas-ano]')) await skus(sel, 'osoba');
  });

  function render(o){
    const p = o && o.prilohy; if (!p || !p.von || !p.dnu) return '';
    const op = o.opravnenia || {}, vonOn = !!op.media_odoslanie, dnuOn = !!op.media_prijem;
    const siva = on => on ? '' : 'opacity:.45;';
    const rows = TYPY.map(([k, n, sub]) => {
      const v = p.von[k] || {}, d = p.dnu[k] || {};
      return `<tr><td><b>${esc(n)}</b><small style="display:block;color:var(--ink-3)">${esc(sub)}</small></td>
        <td style="white-space:nowrap;${siva(vonOn)}"><input type="checkbox" data-kom-pril="${k}" data-smer="von" ${v.povolene ? 'checked' : ''} style="width:18px;height:18px;vertical-align:middle">
          <span style="margin-left:8px;color:var(--ink-3);font-size:12px">${Tx('najviac')}</span> <input type="number" min="1" max="100" value="${esc(String(v.max_mb == null ? '' : v.max_mb))}" data-kom-pril-mb="${k}" style="${INP}" title="${Tx('Najväčšia veľkosť jednej prílohy v MB')}"> <span style="color:var(--ink-3);font-size:12px">MB</span></td>
        <td style="${siva(dnuOn)}"><input type="checkbox" data-kom-pril="${k}" data-smer="dnu" ${d.povolene ? 'checked' : ''} style="width:18px;height:18px"></td></tr>`;
    }).join('');
    const pozn = (vonOn ? '' : `<div class="c-sub" style="color:var(--p-crit)">${Tx('„Posielanie príloh" je vypnuté – AI tejto osobe nepošle žiadnu prílohu; stĺpec „AI smie poslať" sa uplatní až po zapnutí.')}</div>`)
      + (dnuOn ? '' : `<div class="c-sub" style="color:var(--p-crit)">${Tx('„Príjem príloh" je vypnutý – AI nedostane žiadnu prílohu od tejto osoby; stĺpec „Osoba smie poslať nám" sa uplatní až po zapnutí.')}</div>`);
    return `<div style="font-weight:700;margin:16px 0 4px">${Tx('📎 Prílohy podľa typu')}</div>
      <div class="c-sub" style="margin-bottom:4px">${Tx('Podrobnosť pod prepínačmi „Posielanie príloh" a „Príjem príloh". Typ sa určuje podľa obsahu súboru, nie podľa názvu.')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Typ')}</th><th>${Tx('AI smie poslať')}</th><th>${Tx('Osoba smie poslať nám')}</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${pozn}${hlas(o, p, vonOn)}${hlasy(o)}<div class="c-sub" style="margin-top:6px">${Tx('Príloha, ktorú osoba pošle a nemá ju povolenú, ostane uložená – len ju nedostane AI a zásah sa zapíše do Štítu vstupu.')}</div>`;
  }

  document.addEventListener('change', async e => {
    const t = e.target; if (!t || !t.dataset || !t.closest || !t.closest('#komKarta')) return;
    const Kom = window.Komunikacia, sel = Kom && Kom.state && Kom.state.sel; if (!sel || !Kom.act) return;
    const o = (Kom.state.detail && Kom.state.detail.osoba) || {}, p = o.prilohy || { von: {}, dnu: {} };
    if (t.dataset.komPril) {
      const typ = t.dataset.komPril, smer = t.dataset.smer, on = !!t.checked, def = TYPY.find(x => x[0] === typ) || [];
      if (smer === 'von' && on && !confirm(Tx('${def[1]} — povoliť, aby ich AI smela poslať osobe ${1}?', {'def[1]': def[1], 1: o.meno || ''}))) { t.checked = false; return; }
      if (!(await Kom.act('osoba_priloha_set', { osoba_id: sel, typ, smer, povolene: on }))) t.checked = !on;
      Kom.refresh(); return;
    }
    if (t.dataset.komPrilMb) {
      const typ = t.dataset.komPrilMb, mb = parseInt(t.value || '', 10);
      if (isNaN(mb) || mb < 1 || mb > 100) { toast(Tx('⚠️ Najväčšia veľkosť musí byť 1 až 100 MB')); Kom.refresh(); return; }
      await Kom.act('osoba_priloha_set', { osoba_id: sel, typ, smer: 'von', povolene: !!(p.von[typ] || {}).povolene, max_mb: mb }, Tx('✓ Veľkosť uložená'));
      Kom.refresh();
    }
  });

  nazvy.hlas = Tx('Hlas odpovedí');
  window.KomPrilohy = { render, skratka, nazvy, prep, hlasy };
})();
