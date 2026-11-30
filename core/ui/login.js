// Login / bootstrap admin / pozvánka / F10 obnova hesla (6. 10. 2026: režimy 'forgot' a 'reset')
// Jazyková vrstva (22. 11. 2026): texty cez Tx() z /assets/i18n.js, prepínač jazyka pod formulárom (ukáže sa, len keď služba jazyky pozná)
(function () {
  const $ = (id) => document.getElementById(id);
  let mode = 'login'; // 'login' | 'bootstrap' | 'invite' | 'forgot' | 'reset'
  const params = new URLSearchParams(location.search);
  const inviteToken = params.get('invite') || '';
  const resetToken = params.get('reset') || '';

  function setMode(m, info) {
    mode = m;
    const boot = m === 'bootstrap', inv = m === 'invite', forgot = m === 'forgot', reset = m === 'reset';
    $('title').textContent = boot ? Tx('Vytvoriť admin účet') : inv ? Tx('Vytvorte si heslo') : forgot ? Tx('Zabudnuté heslo') : reset ? Tx('Nastavte si nové heslo') : Tx('Prihlásenie', null, 'ui_prihlasenie_portal');
    $('sub').textContent = boot ? Tx('Prvý účet bude administrátor')
      : (inv || reset) ? (Tx('Účet ') + (info && info.email || '') + Tx(' · heslo aspoň 8 znakov, odporúčame 12+'))
      : forgot ? Tx('Zadajte e-mail účtu — pošleme naň odkaz na nastavenie nového hesla') : 'Email-Tasks v5';
    $('nameRow').style.display = boot ? 'block' : 'none';
    $('pwRow').style.display = forgot ? 'none' : 'block';
    $('password').required = !forgot;
    $('pw2Row').style.display = reset ? 'block' : 'none';
    $('password2').required = reset;
    $('submit').textContent = boot ? Tx('Vytvoriť účet') : inv ? Tx('Uložiť heslo a prihlásiť sa') : forgot ? Tx('Poslať odkaz') : reset ? Tx('Nastaviť heslo a prihlásiť sa') : Tx('Prihlásiť sa');
    $('password').setAttribute('autocomplete', (boot || inv || reset) ? 'new-password' : 'current-password');
    if (inv || reset) { $('email').value = info.email || ''; $('email').readOnly = true; $('password').minLength = 8; }
    $('forgot').style.display = (m === 'login') ? 'inline' : 'none';
    $('back').style.display = (forgot || reset) ? 'inline' : 'none';
    $('err').textContent = ''; $('err').classList.remove('ok');
  }

  I18N.prepinac($('lang'));

  fetch('/api/auth/me').then(r => r.json()).then(d => {
    if (d.ok) { location.href = '/'; return; }       // už prihlásený
    if (d.needs_bootstrap) { setMode('bootstrap'); return; }
    if (inviteToken) {   // pozvánka: prvé prihlásenie = vytvorenie hesla
      fetch('/api/auth/invite?token=' + encodeURIComponent(inviteToken)).then(r => r.json()).then(i => {
        if (i.ok) setMode('invite', i); else $('err').textContent = i.error || Tx('Pozvánka je neplatná');
      }).catch(() => { $('err').textContent = Tx('Chyba spojenia so serverom'); });
    } else if (resetToken) {   // F10: odkaz z e-mailu „obnovenie hesla"
      fetch('/api/auth/reset?token=' + encodeURIComponent(resetToken)).then(r => r.json()).then(i => {
        if (i.ok) setMode('reset', i); else { $('err').textContent = i.error || Tx('Odkaz je neplatný'); $('back').style.display = 'inline'; $('forgot').style.display = 'inline'; }
      }).catch(() => { $('err').textContent = Tx('Chyba spojenia so serverom'); });
    }
  }).catch(() => {});

  $('forgot').addEventListener('click', (e) => { e.preventDefault(); setMode('forgot'); $('email').readOnly = false; $('email').focus(); });
  $('back').addEventListener('click', (e) => { e.preventDefault(); if (resetToken) { location.href = '/login'; return; } setMode('login'); $('email').readOnly = false; });

  $('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('err').textContent = ''; $('err').classList.remove('ok');
    if (mode === 'reset' && $('password').value !== $('password2').value) { $('err').textContent = Tx('Heslá sa nezhodujú'); return; }
    $('submit').disabled = true;
    const body = {
      email: $('email').value.trim(),
      password: $('password').value,
      name: $('name').value.trim(),
    };
    if (mode === 'invite') { body.token = inviteToken; delete body.email; delete body.name; }
    if (mode === 'reset') { body.token = resetToken; delete body.email; delete body.name; }
    if (mode === 'forgot') { delete body.password; delete body.name; }
    const url = mode === 'bootstrap' ? '/api/auth/register' : mode === 'invite' ? '/api/auth/invite_set'
      : mode === 'forgot' ? '/api/auth/reset_request' : mode === 'reset' ? '/api/auth/reset_set' : '/api/auth/login';
    try {
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }).then(r => r.json());
      if (res.ok && mode === 'forgot') { $('err').textContent = res.message || Tx('Ak e-mail existuje, poslali sme naň odkaz.'); $('err').classList.add('ok'); $('submit').disabled = false; return; }
      if (res.ok) { await I18N.poPrihlaseni(); location.href = '/'; return; }   // jazyk zvolený v tomto zariadení sa uloží k účtu
      $('err').textContent = res.error || Tx('Prihlásenie zlyhalo');
    } catch (_) {
      $('err').textContent = Tx('Chyba spojenia so serverom');
    }
    $('submit').disabled = false;
  });
})();
