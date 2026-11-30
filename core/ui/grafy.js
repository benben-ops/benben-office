/* ui/grafy.js — spoločné kreslenie malých grafov priamo v stránke (20. 11. 2026, plán modulu Výsledky, časť D). Bez cudzej knižnice.
   Tri tvary, každý vracia text SVG (obsahuje len čísla a popisy, ktoré dá volajúci – ten ich musí mať bezpečné):
     Grafy.stlpce(rad, { rad2, dni, nazov, nazov2 })   stĺpčeky po dňoch; s rad2 dvojfarebné (rad dole, rad2 nad ním)
     Grafy.ciara(rad, { dni, nazov })                  čiara trendu
     Grafy.pasik([{ nazov, hodnota }, …])              vodorovný pásik podielu (najviac dve časti)
   Hodnota null = deň bez údajov: nekreslí sa stĺpček, len sivá čiarka pri osi (nula je prázdne miesto bez čiarky).
   Farby: triedy .vg-a (prvý rad), .vg-b (druhý rad), .vg-nic (bez údajov), .vg-os (os) – určuje ich ui/vysledky.css pre svetlý aj
   tmavý režim; poradie farieb je pevné. Pod grafom má volajúci vždy aj čísla – graf nikdy nie je jediný nositeľ údaja.
   Ukazovátko nad dňom ukáže deň a hodnoty (značka title). */
window.Grafy = (function(){
  const V = 44, MEDZERA = 2, ROH = 2;                       // výška kresby, medzera medzi výplňami, zaoblenie konca stĺpčeka
  const den = d => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || ''); return m ? I18N.den(new Date(+m[1], +m[2] - 1, +m[3])) : ''; };
  const cislo = n => n == null ? Tx('bez údajov') : Number(n).toLocaleString(I18N.loc);
  const obal = (sirka, popis, vnutro) => `<svg class="vg" viewBox="0 0 ${sirka} ${V + 2}" preserveAspectRatio="none" role="img" aria-label="${popis}">${vnutro}</svg>`;
  const popisDna = (o, i, a, b) => [den((o.dni || [])[i]), o.rad2 ? `${o.nazov || ''} ${cislo(a)}, ${o.nazov2 || ''} ${cislo(b)}` : `${o.nazov || ''} ${cislo(a)}`].filter(Boolean).join(' – ').trim();

  function stlpce(rad, o){
    o = o || {};
    const r2 = o.rad2 || [], n = rad.length, krok = n > 45 ? 4 : n > 14 ? 8 : 16, w = krok - MEDZERA, sirka = n * krok;
    const max = Math.max(1, ...rad.map((a, i) => (a || 0) + (r2[i] || 0)));
    let s = `<line class="vg-os" x1="0" y1="${V + 1}" x2="${sirka}" y2="${V + 1}"/>`;
    rad.forEach((a, i) => {
      const b = o.rad2 ? r2[i] : 0, x = i * krok;
      if (a == null && (b == null || !o.rad2)) s += `<rect class="vg-nic" x="${x + w / 4}" y="${V - 2}" width="${w / 2}" height="2"/>`;
      else {
        const ha = (a || 0) / max * V, hb = (b || 0) / max * V, medz = ha > 0 && hb > 0 ? MEDZERA : 0;
        if (ha > 0) s += `<rect class="vg-a" x="${x}" y="${(V - Math.max(ha, 1)).toFixed(1)}" width="${w}" height="${Math.max(ha, 1).toFixed(1)}" rx="${hb > 0 ? 0 : ROH}"/>`;
        if (hb > 0) s += `<rect class="vg-b" x="${x}" y="${Math.max(0, V - ha - medz - Math.max(hb, 1)).toFixed(1)}" width="${w}" height="${Math.max(hb, 1).toFixed(1)}" rx="${ROH}"/>`;
      }
      s += `<rect class="vg-ciel" x="${x}" y="0" width="${krok}" height="${V + 2}"><title>${popisDna(o, i, a, b)}</title></rect>`;
    });
    return obal(sirka, Tx('${1} po dňoch', {1: o.nazov || Tx('graf')}), s);
  }

  function ciara(rad, o){
    o = o || {};
    const n = rad.length, sirka = Math.max(1, n - 1) * 10, max = Math.max(1, ...rad.map(a => a || 0));
    const bod = (a, i) => [(n > 1 ? i / (n - 1) * sirka : 0).toFixed(1), (V - (a / max) * (V - 4) - 1).toFixed(1)];
    let s = `<line class="vg-os" x1="0" y1="${V + 1}" x2="${sirka}" y2="${V + 1}"/>`, cesta = '', pero = false;
    rad.forEach((a, i) => {
      if (a == null) { pero = false; return; }
      const [x, y] = bod(a, i); cesta += (pero ? 'L' : 'M') + x + ' ' + y; pero = true;
    });
    if (cesta) s += `<path class="vg-ciara" d="${cesta}" vector-effect="non-scaling-stroke"/>`;
    rad.forEach((a, i) => { const k = sirka / n; s += `<rect class="vg-ciel" x="${(i * k).toFixed(1)}" y="0" width="${k.toFixed(1)}" height="${V + 2}"><title>${popisDna(o, i, a)}</title></rect>`; });
    return obal(sirka, Tx('${1} po dňoch', {1: o.nazov || 'trend'}), s);
  }

  function pasik(casti){
    const c = (casti || []).slice(0, 2).map(x => ({ nazov: x.nazov, hodnota: Math.max(0, x.hodnota || 0) })), spolu = c.reduce((a, x) => a + x.hodnota, 0);
    if (!spolu) return '';
    const S = 200, plne = c.filter(x => x.hodnota > 0).length, volne = S - (plne > 1 ? MEDZERA : 0);
    let x = 0, s = '';
    c.forEach((cast, i) => {
      if (!cast.hodnota) return;
      const w = cast.hodnota / spolu * volne;
      s += `<rect class="${i ? 'vg-b' : 'vg-a'}" x="${x.toFixed(1)}" y="0" width="${w.toFixed(1)}" height="6" rx="2"><title>${cast.nazov} ${cislo(cast.hodnota)} (${I18N.percent(Math.round(cast.hodnota / spolu * 100))})</title></rect>`;
      x += w + MEDZERA;
    });
    return `<svg class="vg vg-pasik" viewBox="0 0 ${S} 6" preserveAspectRatio="none" role="img" aria-label="${Tx('podiel')}">${s}</svg>`;
  }

  return { stlpce, ciara, pasik, den, cislo };
})();
