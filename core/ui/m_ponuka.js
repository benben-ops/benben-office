/* Ponuka mobilného zobrazenia (17. 11. 2026): na úzkom displeji raz ponúkne /m a voľbu si zapamätá.
   Voľba: localStorage 'm.pref' = 'm' (vždy mobilné) | 'full' (vždy plná verzia). Odkaz „Plná verzia“ z /m ide na /?full=1 – platí len pre túto návštevu.
   V bočnom menu plnej verzie je vždy položka „📱 Mobilné zobrazenie“ (cesta späť – doplnené 17. 11. 2026 po pripomienke z mobilu). */
(() => {
  let pref = null, raz = false;
  try { pref = localStorage.getItem('m.pref'); raz = sessionStorage.getItem('m.full') === '1'; } catch (e) { /* súkromné okno */ }
  const uloz = v => { try { localStorage.setItem('m.pref', v); } catch (e) { /* nič */ } };
  const uzky = Math.min(screen.width, window.innerWidth || screen.width) <= 700;
  if (/[?&]full=1/.test(location.search)) { raz = true; try { sessionStorage.setItem('m.full', '1'); } catch (e) { /* nič */ } }
  if (!raz && pref === 'm' && uzky) { location.replace('/m'); return; }
  document.addEventListener('DOMContentLoaded', () => {
    const sek = document.querySelector('.rail .rail-section');
    if (sek) {                                                  // cesta späť na mobilné zobrazenie – vždy v menu
      const b = document.createElement('button'); b.type = 'button'; b.className = 'nav-item'; b.textContent = Tx('📱 Mobilné zobrazenie');
      b.addEventListener('click', () => { uloz('m'); try { sessionStorage.removeItem('m.full'); } catch (e) { /* nič */ } location.href = '/m'; });
      sek.append(b);
    }
    if (raz || pref === 'full' || !uzky) return;
    const bar = document.createElement('div'); bar.className = 'm-ponuka';
    const t = document.createElement('span'); t.textContent = Tx('Na mobile je k dispozícii zjednodušené zobrazenie.');
    const ano = document.createElement('button'); ano.type = 'button'; ano.className = 'yes'; ano.textContent = Tx('Použiť mobilné');
    const nie = document.createElement('button'); nie.type = 'button'; nie.textContent = Tx('Ostať tu');
    ano.addEventListener('click', () => { uloz('m'); location.href = '/m'; });
    nie.addEventListener('click', () => { uloz('full'); bar.remove(); });
    bar.append(t, ano, nie); document.body.append(bar);
  });
})();
