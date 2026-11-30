/* Mobilné zobrazenie – AI motor (len správca; zobrazí sa vo „Viac“, keď to inštalácia zapla). Rozhranie: /api/ai_motor.
   Režim 'len_stav' (beží centrála alebo sa to nedá zistiť): server nespúšťa program claude, Prihlásiť/Odhlásiť sa neponúkajú (server vracia 409).
   Spôsob platby (19. 11. 2026, st.platba): riadok „Motor beží na“, prepínač s potvrdením druhým ťuknutím, pole kľúča API (typ heslo), stav kľúča.
   Pri vypnutej sekcii (st.enabled = false) ostáva len zobrazenie spôsobu platby s vetou, prečo sa tu nedá meniť. */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const NA = { prihlasenie: Tx('predplatnom (prihlásenie účtom)'), kluc: Tx('kľúči API (platba podľa spotreby)') };
  function platbaStav(c, p) {             // dva riadky stavu; texty zo služby nikdy neobsahujú kľúč
    const k = p.kluc || {}, r = el('div', null, Tx('Motor beží na: '));
    r.append(el('span', 'm-chip ' + (NA[p.sposob] && !p.chyba ? 'ok' : 'do'), NA[p.sposob] || Tx('nezistené'))); c.append(r);
    if (p.chyba) c.append(el('div', 'm-sub', '⚠️ ' + p.chyba));
    c.append(el('div', 'm-sub', Tx('Kľúč API: ') + (k.ulozeny ? Tx('uložený') : k.je_subor ? Tx('nepoužiteľný') : Tx('neuložený')) + ' · ' + (k.text || '')));
  }
  async function open() {
    M.detail(async (body, foot, close) => {
      foot.remove();
      const draw = async (vysledok) => {
        body.textContent = ''; body.append(el('h1', 'm-h', Tx('🤖 AI motor')), el('div', 'm-sub', Tx('Program Claude, ktorý hodnotí poštu a píše návrhy odpovedí. Prihlasuje sa účtom človeka.')));
        const st = await api('/api/ai_motor');
        if (st && st.ok && !st.enabled && st.platba) {      // vypnuté v inštalácii → len zobrazenie spôsobu platby, žiadne tlačidlo
          const c = el('div', 'm-card'); platbaStav(c, st.platba); body.append(c, el('div', 'm-sub', st.platba.rozdiel || ''), el('div', 'm-sub', st.platba.preco_nie || '')); return;
        }
        if (!st || !st.ok || !st.enabled) { body.append(el('div', 'm-empty', Tx('AI motor sa tu nedá spravovať.'))); return; }
        const c = el('div', 'm-card');
        const stav = st.rezim === 'len_stav', pb = st.posledny_beh;
        const r = el('div', null, Tx('Režim: ')); r.append(el('span', 'm-chip ' + (stav ? 'do' : 'ok'), stav ? Tx('len stav – beží centrála') : Tx('plný režim'))); c.append(r);
        c.append(el('div', null, 'Program: ' + (st.installed ? Tx('nainštalovaný · ') + (st.version || (stav ? Tx('verzia: nezistená bez spustenia') : '')) : Tx('nenainštalovaný'))));
        const u = el('div', null, Tx('Účet: '));
        if (stav) u.append(st.ucet || ''); else u.append(el('span', 'm-chip ' + (st.logged_in ? 'ok' : 'do'), st.logged_in ? Tx('prihlásený') : Tx('neprihlásený')));
        c.append(u, el('div', 'm-sub', Tx('Príkaz motora: ') + (st.engine || '—')), el('div', 'm-sub', 'Model: ' + (st.model || '—')));
        c.append(el('div', 'm-sub', Tx('Posledný beh: ') + (pb ? new Date(pb.ts * 1000).toLocaleString(I18N.loc) + ' · ' + (pb.ok ? Tx('úspešný') : Tx('neúspešný')) + ' · ' + (pb.zdroj || '') : Tx('bez záznamu (triedenie pošty čas behu nezapisuje)'))));
        if (st.platba) platbaStav(c, st.platba);
        if (vysledok) c.append(el('div', null, Tx('Skúška: ') + vysledok));
        body.append(c);
        const post = async (action, extra, sprava) => { toast(sprava || Tx('Pracujem…'), 8); const r = await api('/api/ai_motor', Object.assign({ action }, extra || {})); if (!r.ok) toast('⚠️ ' + (r.error || Tx('zlyhalo')), 6); return r; };
        if (stav) body.append(el('div', 'm-sub', Tx('Na tomto počítači beží centrála; prihlásenie a odhlásenie programu by ju odpojilo – dostupné, keď centrála nebeží. Zistené: ') + (st.rezim_dovod || '') + '.'));
        if (!stav && st.login_pending) {
          const b = el('div', 'm-ai'); b.append(el('b', null, Tx('1. Prihlás sa svojím účtom Claude')));
          const a = el('a', 'm-link', Tx('Otvoriť prihlásenie Claude')); a.href = st.login_url; a.target = '_blank'; a.rel = 'noopener'; a.append(el('small', null, '↗'));
          const kod = el('input', 'm-field'); kod.type = 'text'; kod.autocomplete = 'off'; kod.autocapitalize = 'off'; kod.spellcheck = false; kod.placeholder = Tx('kód z prihlasovacej stránky'); kod.setAttribute('aria-label', Tx('Kód z prihlasovacej stránky'));
          body.append(b, a, el('div', 'm-flabel', Tx('2. Vlož kód, ktorý ti stránka ukáže')), kod);
          body.append(btn('m-btn primary wide', Tx('Dokončiť prihlásenie'), async () => { if (!kod.value.trim()) { toast(Tx('Vlož kód')); return; } const r = await post('login_code', { code: kod.value.trim() }, Tx('Dokončujem prihlásenie…')); if (r.ok) toast(Tx('Prihlásené')); draw(); }));
          body.append(btn('m-btn wide', Tx('Zrušiť'), async () => { await post('login_cancel'); draw(); }), el('div', 'm-sub', Tx('Kód sa nikam neukladá. Rozrobené prihlásenie samo skončí po 10 minútach.')));
          return;
        }
        if (!stav && st.installed && !st.logged_in) body.append(btn('m-btn primary wide', Tx('Prihlásiť'), async () => { await post('login_start', null, Tx('Pripravujem prihlásenie…')); draw(); }));
        if (st.installed) body.append(btn('m-btn wide', Tx('Skúška motora'), async () => { const r = await post('test', null, Tx('Pýtam sa motora… (môže trvať)')); draw((r.ok ? Tx('odpovedal „') + (r.answer || '') + Tx('“ za ') + (Math.round((r.ms || 0) / 100) / 10) + ' s' : Tx('neodpovedal · ') + (r.error || '')) + (r.sposob_nazov ? Tx(' · skúška bežala na ') + r.sposob_nazov : '')); }));
        if (!stav && st.logged_in) {
          const o = btn('m-btn danger wide', Tx('Odhlásiť'), async () => { if (!o.classList.contains('sure')) { o.classList.add('sure'); o.textContent = Tx('Naozaj odhlásiť?'); setTimeout(() => { o.classList.remove('sure'); o.textContent = Tx('Odhlásiť'); }, 3000); return; } await post('logout'); draw(); });
          body.append(o);
        }
        if (st.platba) {                                    // spôsob platby: prepínač, pole kľúča (typ heslo), odstránenie
          const p = st.platba, k = p.kluc || {}, ina = p.sposob === 'kluc' ? 'prihlasenie' : 'kluc';
          const prepni = ina === 'prihlasenie' ? Tx('Prepnúť na predplatné') : Tx('Prepnúť na kľúč API');
          body.append(el('div', 'm-lbl', Tx('Spôsob platby')), el('div', 'm-sub', p.rozdiel || ''));
          if (p.v_prostredi_sluzby) body.append(el('div', 'm-sub', Tx('Služba má kľúč API aj vo vlastnom prostredí; motoru sa z neho neodovzdáva – platí len spôsob zvolený tu.')));
          if (ina === 'prihlasenie' || k.ulozeny) body.append(dvakrat(btn('m-btn wide', prepni), prepni, Tx('Naozaj zmeniť spôsob platby?'), async () => { const r = await post('platba_nastav', { sposob: ina }); if (r.ok) toast(Tx('Spôsob platby zmenený')); draw(); }));
          else body.append(el('div', 'm-sub', Tx('Na kľúč API sa dá prepnúť až po uložení kľúča.')));
          const kluc = el('input', 'm-field'); kluc.type = 'password'; kluc.autocomplete = 'off'; kluc.autocapitalize = 'off'; kluc.spellcheck = false; kluc.placeholder = Tx('kľúč API z konzoly výrobcu'); kluc.setAttribute('aria-label', Tx('Kľúč API'));
          const uloz = async () => { const h = kluc.value.trim(); kluc.value = ''; if (!h) { toast(Tx('Vlož kľúč API')); return; } const r = await post('kluc_uloz', { hodnota: h, nahradit: !!k.je_subor }); if (r.ok) toast(Tx('Kľúč uložený')); draw(); };
          body.append(kluc, k.je_subor ? dvakrat(btn('m-btn wide', Tx('Nahradiť kľúč')), Tx('Nahradiť kľúč'), Tx('Naozaj nahradiť uložený kľúč?'), uloz) : btn('m-btn wide', Tx('Uložiť kľúč', null, 'ui_mobil_zaklad'), uloz));
          if (k.je_subor && p.sposob === 'prihlasenie') body.append(dvakrat(btn('m-btn danger wide', Tx('Odstrániť kľúč')), Tx('Odstrániť kľúč'), Tx('Naozaj odstrániť kľúč?'), async () => { const r = await post('kluc_odstran'); if (r.ok) toast(Tx('Kľúč odstránený')); draw(); }));
          body.append(el('div', 'm-sub', Tx('Kľúč sa uloží do súboru s právami 600. Nikde sa nezobrazí a nezapíše sa do záznamov. Zmena spôsobu platby sa do záznamu zapíše.') + (k.je_subor && p.sposob === 'kluc' ? Tx(' Odstrániť sa dá až po prepnutí na predplatné.') : '')));
        }
      };
      draw();
    });
  }
  M.aiMotor = { open, async dostupny() { const st = await api('/api/ai_motor'); return !!(st && st.ok && (st.enabled || st.platba)); } };   // vypnuté v inštalácii → obrazovka ukáže len spôsob platby
})();
