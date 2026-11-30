"""Zamietnutie ochrannej kontroly pri odoslaní osobe → riadok v zázname prípadu (19. 11. 2026).

Ochranná kontrola Claude Code (posudzovač režimu auto) môže centrále zamietnuť príkaz, ktorým chcela cez službu odoslať odpoveď osobe.
Služba o tom inak nevie: znamenie Auto ďalej čaká a správca vidí len „čaká“. Tento modul pri každej kontrole znamení (case_auto.tick,
raz za 5 minút) prejde koniec súboru zamietnutí (nastavenie inštalácie `centrala.denied_log`, ten istý súbor ako karta Centrála) a keď
nájde zamietnutý príkaz odoslania pre prípad, ktorý má čakajúce znamenie Auto, zapíše do záznamu prípadu jeden riadok
„odoslanie zamietla ochranná kontrola – čaká na správcu“. Upozornenie správcovi neposiela – to ide doterajšou cestou čakajúceho
znamenia (centrala_znamenia.upozorni, prah `centrala.upozornit_min`).

Prípad sa určuje LEN z presných údajov príkazu, nikdy odhadom:
  act tg_send / hlas_odpoved   argument case_id
  act auto_send / hlas_odpoved argument navrh  → prípad návrhu (tabuľka auto_navrhy)
  act send_reply               argument rowid  → odosielateľ mailu → jeho prípad (odpoveď inému adresátovi sa neráta)
Súbor zamietnutí ukladá z príkazu len začiatok (asi 400 znakov); keď v ňom údaj nie je celý (useknutý text, hodnota v premennej shellu),
nezapíše sa nič. Zamietnutý `confirm <kód>` sa nepriraďuje (kód návrhu akcie služba po čase maže).
Súkromie: do záznamu ide názov akcie a aktér – nikdy text príkazu ani obsah správy. Raz na zamietnutie (odtlačok `zam=` v zázname);
z viacerých zamietnutí toho istého prípadu sa pri jednej kontrole zapíše len posledné."""
import hashlib
import json
import os
import re

from src.store import db
from src.modules import audit, case_auto
from src.modules.centrala_znamenia import epoch
from src.i18n import Tx_

KEY = "centrala.denied_log"
AUDIT = "auto_zamietla_ochrana"
TEXT = Tx_("odoslanie zamietla ochranná kontrola – čaká na správcu")
AKCIE = ("tg_send", "send_reply", "hlas_odpoved", "auto_send")
TAIL_BYTES = 200_000
_PRIKAZ = re.compile(r"claude_case\.py(?:\s+--actor\s+([\w-]{1,30}))?\s+act\s+(\w{1,40})\s")
_UV = r'\\*"'                                          # úvodzovka argumentu, v zázname aj so spätnými lomkami
_TEXTOVY = {k: re.compile(_UV + k + _UV + r"\s*:\s*" + _UV + r"([^\"\\\s]{1,200})" + _UV) for k in ("case_id", "navrh", "to_addr")}
_ROWID = re.compile(_UV + "rowid" + _UV + r"\s*:\s*(\d{1,12})\s*[,}]")


def _riadky():
    """Koniec súboru zamietnutí → zoznam slovníkov od najnovšieho; chýbajúce nastavenie alebo nečitateľný súbor → []."""
    path = (db.APP_DEFAULTS.get(KEY) or "").strip()
    if not path:
        return []
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()[(1 if size > TAIL_BYTES else 0):]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


def rozbor(tool_input):
    """Text zamietnutého príkazu → {akcia, akter, case_id?, navrh?, rowid?, to_addr?} | None (nie je to príkaz odoslania cez službu)."""
    s = str(tool_input or "")
    m = _PRIKAZ.search(s)
    if not m or m.group(2) not in AKCIE:
        return None
    zvysok = s[m.end():]
    dalsi = _PRIKAZ.search(zvysok)          # ďalší príkaz skriptu v tom istom riadku už k tejto akcii nepatrí
    if dalsi:
        zvysok = zvysok[:dalsi.start()]
    out = {"akcia": m.group(2), "akter": m.group(1) or ""}
    for k, vzor in _TEXTOVY.items():
        x = vzor.search(zvysok)
        if x:
            out[k] = x.group(1)
    x = _ROWID.search(zvysok)
    if x:
        out["rowid"] = int(x.group(1))
    return out


def pripad(conn, user_id, r):
    """Rozbor príkazu → id prípadu | None. Len presné priradenie (pozri úvod modulu)."""
    uid = int(user_id)
    if r["akcia"] in ("tg_send", "hlas_odpoved") and r.get("case_id"):
        return r["case_id"].strip().lower()
    if r["akcia"] in ("auto_send", "hlas_odpoved") and r.get("navrh"):
        n = conn.execute("SELECT case_id FROM auto_navrhy WHERE id=? AND user_id=?", (r["navrh"], uid)).fetchone()
        return (n["case_id"] or "").strip().lower() or None if n else None
    if r["akcia"] == "send_reply" and r.get("rowid"):
        e = conn.execute("SELECT from_addr FROM emails WHERE rowid=? AND user_id=?", (int(r["rowid"]), uid)).fetchone()
        od = ((e["from_addr"] if e else "") or "").strip().lower()
        if not od or (r.get("to_addr") and r["to_addr"].strip().lower() != od):
            return None
        from src.modules import komunikacia
        try:
            return komunikacia.case_id_for_kanal(conn, uid, "email", od) or None
        except ValueError:
            return None
    return None


def zapis(conn, user_id=1, riadky=None):
    """Jedna kontrola: zamietnuté príkazy odoslania → riadok v zázname prípadu s čakajúcim znamením Auto. → počet zapísaných riadkov.
    Necommituje (commit robí case_auto.tick). `riadky` nahrádza čítanie súboru v testoch."""
    from src.modules import centrala_instalacia
    if riadky is None:
        if not centrala_instalacia.ma():
            return 0
        riadky = _riadky()
    uid, hotove, n = int(user_id), set(), 0
    for d in riadky:                                   # od najnovšieho
        r = rozbor(d.get("tool_input"))
        ts = epoch(d.get("ts"))
        if not r or ts is None:
            continue
        cid = pripad(conn, uid, r)
        if not cid or cid in hotove:
            continue
        hotove.add(cid)                                # staršie zamietnutia toho istého prípadu sa pri tejto kontrole už nezapisujú
        raw = (db.get_setting(conn, case_auto.PENDING_PREFIX + cid, uid) or "").strip()
        if not raw.isdigit() or ts < int(raw):         # prípad nemá čakajúce znamenie, alebo zamietnutie je staršie než znamenie
            continue
        zam = hashlib.sha256(f"{d.get('tool_use_id')}|{d.get('ts')}".encode("utf-8")).hexdigest()[:12]
        if conn.execute("SELECT 1 FROM audit_log WHERE user_id=? AND action=? AND target=? AND detail LIKE ? LIMIT 1",
                        (uid, AUDIT, cid, f"% zam={zam} %")).fetchone():
            continue
        akter = r["akter"] if re.fullmatch(r"[\w-]{1,30}", r["akter"] or "") else "bez-aktera"
        audit.log(conn, uid, "system", AUDIT, cid, None, ok=False, detail=f"{TEXT} · akcia={r['akcia']} akter={akter} zam={zam} ")
        n += 1
    return n
