/* Mobilné zobrazenie – „Viac“: obrazovky bez miesta v spodnej lište (Správy, Kalendár, Skupiny, Nastavenia), plná verzia, obnovenie,
   odhlásenie; správcovi AI motor, Centrála a Hardvér a systém; s prideleným modulom Projekty. */
(() => {
  const { el, btn, api } = M;
  M.screen('viac', {
    title: Tx('Viac'), icon: '⋯', label: Tx('Viac'),
    render(main) {
      const u = M.st.user || {};
      if (M.spravy) {                                // prvá položka: Správy (len s prideleným modulom) s počtom neprečítaných
        const kotva = document.createComment('spravy'); main.append(kotva);
        M.spravy.dostupne().then(ano => {
          if (!ano || M.st.cur !== 'viac' || kotva.parentNode !== main) return;
          const n = M.spravy.neprecitane, b = btn('m-link', Tx('💬 Správy'), () => M.go('spravy'));
          b.append(el('small', null, n ? Tx('neprečítané: ') + n + ' ›' : Tx('chat, e-mail a Telegram ›'))); kotva.replaceWith(b);
        });
      }
      if (M.ma('kalendar')) { const k = btn('m-link', Tx('📅 Kalendár'), () => M.go('kalendar')); k.append(el('small', null, Tx('najbližších 14 dní ›'))); main.append(k); }   // prvá položka: Kalendár nemá miesto v spodnej lište
      if (M.ma('skupiny')) { const k = btn('m-link', Tx('🧩 Skupiny'), () => M.go('skupiny')); k.append(el('small', null, Tx('skupiny mailov ›'))); main.append(k); }
      if (M.ma('nastavenia')) { const k = btn('m-link', Tx('⚙ Nastavenia'), () => M.go('nastavenia')); k.append(el('small', null, Tx('účet, úvodná stránka') + ((u.role || '') === 'admin' && !M.ma('centrala') ? Tx(', centrála') : '') + ' ›')); main.append(k); }
      if ((u.role || '') === 'admin' && M.ma('stroj')) { const k = btn('m-link', Tx('🖥 Hardvér a systém'), () => M.go('stroj')); k.append(el('small', null, Tx('stav počítača ›'))); main.append(k); }   // 19. 11. 2026: len správca (m_stroj.js)
      if ((u.role || '') === 'admin' && M.ma('centrala')) { const k = btn('m-link', Tx('🛰 Centrála'), () => M.go('centrala')); k.append(el('small', null, Tx('stav a zapnutie ›'))); main.append(k); }   // 19. 11. 2026: len správca (m_centrala.js)
      if (M.projekty) {                              // 19. 11. 2026: Projekty len s prideleným modulom (m_projekty.js)
        const kotva = document.createComment('projekty'); main.append(kotva);
        M.projekty.dostupne().then(ano => {
          if (!ano || M.st.cur !== 'viac' || kotva.parentNode !== main) return;
          const b = btn('m-link', Tx('🧭 Projekty'), () => M.go('projekty')); b.append(el('small', null, Tx('zoznam a stav ›'))); kotva.replaceWith(b);
        });
      }
      if (M.vysledky) {                              // 20. 11. 2026: Výsledky len s prideleným modulom (m_vysledky.js)
        const kotva = document.createComment('vysledky'); main.append(kotva);
        M.vysledky.dostupne().then(ano => {
          if (!ano || M.st.cur !== 'viac' || kotva.parentNode !== main) return;
          const b = btn('m-link', Tx('📊 Výsledky'), () => M.go('vysledky')); b.append(el('small', null, Tx('čo kancelária spravila ›'))); kotva.replaceWith(b);
        });
      }
      const ost = el('div', 'm-lbl', Tx('Ostatné'));
      main.append(el('div', 'm-lbl', Tx('Prihlásený')), el('div', 'm-card', (u.name || '') + (u.email ? ' · ' + u.email : '')), ost);
      if ((u.role || '') === 'admin' && M.aiMotor) M.aiMotor.dostupny().then(ano => { if (ano && M.st.cur === 'viac' && ost.parentNode === main) { const b = btn('m-link', Tx('🤖 AI motor'), () => M.aiMotor.open()); b.append(el('small', null, Tx('stav, spôsob platby ›'))); main.insertBefore(b, ost); } });
      const a = el('a', 'm-link', Tx('🖥 Plná verzia')); a.href = '/?full=1'; a.append(el('small', null, Tx('všetky funkcie ›'))); main.append(a);
      main.append(btn('m-link', Tx('⟳ Obnoviť aplikáciu'), () => location.reload()));
      main.append(btn('m-link', Tx('⎋ Odhlásiť'), async () => { await api('/api/auth/logout', {}); location.href = '/'; }));
      if (M.nastavenia) M.nastavenia.jazyk(main);   // voľba jazyka SK · EN (m_nastavenia.js)
      main.append(el('div', 'm-lbl', Tx('Len v plnej verzii')), el('div', 'm-card', Tx('Nové vlákno a nahrávanie príloh v Správach, pravidlá a automatika skupín, schránky, moduly a ostatné nastavenia, úprava udalostí kalendára.')));
    },
  });
})();
