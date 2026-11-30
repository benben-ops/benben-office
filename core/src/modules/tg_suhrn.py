"""Komunikácia v2 – krok 7 (16. 11. 2026, plans/plan-komunikacia-v2-krok07-NAVRH-2026-11-16.md H10, rozhodnutie R1): denný súhrn
Telegram rozhovorov BEZ AI – náhrada večerného súhrnu mosta.

Pre osoby s prepínačom „denný súhrn" (osoba_opravnenia.digest = 1) a kanálom Telegram spočíta dnešné prijaté a odoslané správy zo Správ
(msg_messages kind = telegram) a pošle JEDNO upozornenie správcovi botom centrály. Texty správ sa do súhrnu nedávajú, nič sa neukladá
(okrem dňa posledného súhrnu). Spúšťa ho vlákno odosielania kanála (tg_kanal_von) raz za minútu – teda len keď kanál osobného bota beží;
kým je kanál vypnutý, súhrn ďalej posiela most.

Nastavenia (user 1): tg_kanal.suhrn_cas (HH:MM miestneho času; predvolené v db.APP_DEFAULTS), tg_kanal.suhrn_den (deň posledného súhrnu).
Neposiela sa pri OFFICE_AI_NOTIFY=0 ani pri notify.enabled = 0; deň bez jedinej správy = bez súhrnu."""
import os
from datetime import datetime, timezone

from src.store import db
from src.modules import komunikacia, notify
from src.modules import tg_kanal_prijem as prijem
from src.i18n import Txi, den_rok

U = prijem.U
CAS_KEY, DEN_KEY = "tg_kanal.suhrn_cas", "tg_kanal.suhrn_den"


def riadky(conn, od_iso):
    """[(meno, prijaté, odoslané)] pre osoby so zapnutým denným súhrnom, ktoré majú dnes aspoň jednu Telegram správu."""
    out = []
    for r in conn.execute("SELECT k.hodnota, o.* FROM osoba_kanaly k JOIN osoby o ON o.id = k.osoba_id WHERE k.kanal='tg' ORDER BY o.meno COLLATE NOCASE"):
        o = dict(r)
        if not int(komunikacia.opravnenia(conn, o).get("digest") or 0):
            continue
        p = {x["direction"]: int(x["n"]) for x in conn.execute(
            "SELECT direction, COUNT(*) AS n FROM msg_messages WHERE kind='telegram' AND created_at>=? "
            "AND CAST(json_extract(meta, '$.chat_id') AS TEXT)=? GROUP BY direction", (od_iso, str(o["hodnota"])))}
        if p.get("in") or p.get("out"):
            out.append((o["meno"], p.get("in", 0), p.get("out", 0)))
    return out


def text(conn, teraz=None):
    teraz = teraz or datetime.now().astimezone()
    polnoc = teraz.replace(hour=0, minute=0, second=0, microsecond=0)
    r = riadky(conn, polnoc.astimezone(timezone.utc).isoformat())   # created_at v Správach je v UTC
    if not r:
        return None
    return "\n".join([Txi("📱 Telegram – súhrn dňa {1}", **{"1": den_rok(teraz, '%d. %m. %Y')})]
                     + [Txi("• {meno}: prijaté {dnu}, odoslané {von}", meno=meno, dnu=dnu, von=von) for meno, dnu, von in r])


def tick(conn, teraz=None):
    """Raz denne po tg_kanal.suhrn_cas → True, ak súhrn odišiel."""
    teraz = teraz or datetime.now().astimezone()
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0" or not notify.enabled(conn, U):
        return False
    cas = (db.get_setting(conn, CAS_KEY, U) or "").strip()
    den = teraz.strftime("%Y-%m-%d")
    if len(cas) != 5 or teraz.strftime("%H:%M") < cas or (db.get_setting(conn, DEN_KEY, U) or "") == den:
        return False
    t = text(conn, teraz)
    db.set_settings(conn, {DEN_KEY: den}, U)
    return bool(t and prijem.upozorni(t))
