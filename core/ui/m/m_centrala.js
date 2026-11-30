/* Mobilné zobrazenie – Centrála ako vlastná obrazovka (19. 11. 2026), len správca. Otvára sa z „Viac“ a z dlaždice Portálu (/m?o=centrala).
   Karta je tá istá ako doteraz v mobilných Nastaveniach (M.nastavenia.centrala v m_nastavenia.js, rozhranie GET/POST /api/centrala);
   v Nastaveniach po nej ostáva odkaz. Nesprávca obrazovku v ponuke nemá a pri priamom otvorení uvidí len vetu – služba mu údaje nevydá.
   Žiadne štýly v kóde – triedy z m.css. */
(() => {
  const { el, btn } = M;
  const spravca = () => ((M.st.user || {}).role || '') === 'admin';

  function render(main) {
    if (!spravca()) { main.append(el('div', 'm-card', Tx('Túto časť vidí len správca.'))); return; }
    const c = el('div', 'm-card m-cen', Tx('Načítavam…')); main.append(c);
    M.nastavenia.centrala(c);
    if (M.aiMotor) M.aiMotor.dostupny().then(ano => { if (ano && c.isConnected) { const b = btn('m-link m-gap', Tx('🤖 AI motor'), () => M.aiMotor.open()); b.append(el('small', null, Tx('stav, spôsob platby ›'))); c.after(b); } });
  }

  M.centrala = { spravca };
  M.screen('centrala', { title: Tx('Centrála'), parent: 'viac', render });
})();
