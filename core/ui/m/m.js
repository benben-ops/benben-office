/* Mobilné zobrazenie – jadro: stav, volania rozhrania služby, spodná lišta, hlásenie.
   Obrazovky sa registrujú cez M.screen(kľúč, {title, icon, label, render(main), top(top)?}). Žiadne štýly v kóde – len triedy z m.css. */
const M = (() => {
  const screens = {}, order = [], doListy = [];
  const st = { cur: null, user: null };
  const $ = id => document.getElementById(id);

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function btn(cls, text, onTap) {
    const b = el('button', cls, text); b.type = 'button';
    if (onTap) b.addEventListener('click', onTap);
    return b;
  }
  async function api(path, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    let r;
    try { r = await fetch(path, opt); } catch (e) { return { ok: false, error: Tx('bez spojenia') }; }
    if (r.status === 401) { location.href = '/'; return { ok: false, error: Tx('neprihlásený') }; }
    try { return await r.json(); } catch (e) { return { ok: false, error: Tx('chyba ') + r.status }; }
  }
  /* Údaje, ktoré služba podáva len v /data.js (udalosti, prípady): súbor sa načíta ako text a vyberú sa z neho pomenované zoznamy
     (riadok „const NÁZOV = <JSON>;“ – src/api/serialize.py build_data_js). Vracia {NÁZOV: hodnota} alebo null. */
  function dataParse(text, names) {
    const out = {}, lines = String(text || '').split('\n');
    for (const n of names) {
      const p = 'const ' + n + ' = ', l = lines.find(x => x.startsWith(p));
      if (!l) return null;
      try { out[n] = JSON.parse(l.slice(p.length).replace(/;\s*$/, '')); } catch (e) { return null; }
    }
    return out;
  }
  async function data(...names) {
    try { const r = await fetch('/data.js'); if (!r.ok) return null; return dataParse(await r.text(), names); } catch (e) { return null; }
  }
  function dvakrat(b, text, otazka, fn) {            // dvojité ťuknutie namiesto okna s otázkou
    b.addEventListener('click', () => {
      if (b.classList.contains('sure')) { b.classList.remove('sure'); b.textContent = text; return fn(); }
      b.classList.add('sure'); b.textContent = otazka;
      setTimeout(() => { b.classList.remove('sure'); b.textContent = text; }, 3000);
    });
    return b;
  }
  let toastT = null;
  function toast(text, sec) {
    const t = $('toast'); t.textContent = text; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, (sec || 3) * 1000);
  }
  function screen(key, def) { screens[key] = def; order.push(key); }
  function nav() {
    const n = $('nav'); n.textContent = '';
    const cur = (screens[st.cur] || {}).parent || st.cur;   // obrazovka bez miesta v lište (Kalendár) rozsvieti položku, pod ktorú patrí
    for (const k of order) {
      const s = screens[k]; if (!s.label) continue;
      const b = btn(k === cur ? 'on' : '', null, () => go(k));
      b.append(el('span', null, s.icon), document.createTextNode(s.label));
      if (k === cur) b.setAttribute('aria-current', 'page');
      n.append(b);
    }
  }
  function go(key) {
    if (!screens[key]) key = order[0];
    st.cur = key;
    try { localStorage.setItem('m.screen', key); } catch (e) { /* súkromné okno */ }
    const s = screens[key], top = $('top'), main = $('main');
    top.textContent = '';
    const logo = el('img', 'm-logo'); logo.src = '/assets/logo.png'; logo.alt = '';
    top.append(logo, el('div', 'm-title', s.title));
    if (!document.querySelector('body>a[title="Portál"],body>a[data-portal]')) {   // 19. 11. 2026: jedno plávajúce tlačidlo Portál vpravo hore na každej inštalácii – ak ho do stránky nevložila brána, vloží ho aplikácia sama v rovnakej podobe (polohu určuje m.css; odkaz aplikácie nesie atribút data-portal, lebo jeho titulok sa prekladá – odkaz brány má titulok „Portál“)
      const a = document.createElement('a'); a.href = '/portal'; a.title = Tx('Portál'); a.setAttribute('aria-label', Tx('Portál')); a.setAttribute('data-portal', ''); a.textContent = '⌂';
      a.style.cssText = 'position:fixed;display:flex;align-items:center;justify-content:center;background:rgba(26,23,38,.88);color:#fff;border-radius:50%;font:700 20px system-ui;text-decoration:none';
      document.body.append(a);
    }
    for (const f of doListy) f(top, key);   // tlačidlá spoločné pre každú obrazovku (💬 Správy s počtom neprečítaných – m_spravy.js)
    if (s.top) s.top(top);
    main.textContent = ''; window.scrollTo(0, 0);
    nav();
    s.render(main);
  }
  /* Detail na celú obrazovku: M.detail(fn(body, foot, close)) */
  function detail(build) {
    const d = $('detail'); d.textContent = '';
    const top = el('header', 'm-top'), body = el('div', 'm-detail-body'), foot = el('footer', 'm-foot');
    const close = () => { d.hidden = true; d.textContent = ''; document.body.classList.remove('m-lock'); };   // m-lock: pod otvoreným detailom sa stránka neposúva
    top.append(btn('m-icon', '‹', close), el('div', 'm-title', ''));
    top.firstChild.setAttribute('aria-label', Tx('Späť'));
    d.append(top, body, foot); d.hidden = false; document.body.classList.add('m-lock');
    build(body, foot, close);
  }
  async function start() {
    const me = await api('/api/auth/me');
    if (!me || !me.ok) { location.href = '/'; return; }
    st.user = me.user;
    let k = null, bol = false;
    try { k = localStorage.getItem('m.screen'); bol = sessionStorage.getItem('m.uvod') === '1'; sessionStorage.setItem('m.uvod', '1'); } catch (e) { /* nič */ }
    const o = new URLSearchParams(location.search).get('o');   // príchod z dlaždice Portálu: /m?o=<obrazovka>
    if (o && screens[o]) { k = o; try { history.replaceState(null, '', location.pathname); } catch (e) { /* nič */ } }
    else if (!bol) {   // Portál (18. 11. 2026): po prihlásení úvodná stránka používateľa, ak má mobilnú obrazovku; inak Portál
      const p = await api('/api/portal'), t = p && p.ok && p.uvod ? (p.dlazdice || []).find(x => x.id === p.uvod) : null;
      if (t && t.m && screens[t.m]) k = t.m; else { location.replace('/portal'); return; }
    }
    go(k || order[0]);
  }
  return { el, btn, api, toast, screen, go, detail, start, st, data, dataParse, dvakrat, ma: k => !!screens[k], doListy: f => { doListy.push(f); } };
})();
