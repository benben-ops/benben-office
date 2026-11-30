"""Centrála (18. 11. 2026) – HTTP cesty pre sekciu Nastavenia › Centrála; len správca, len prihlásená session (nie prístupový kľúč API).

  GET  /api/centrala    prehľad: popis, stav (okno, znamenia, návrhy, posledná odpoveď, zamietnutia poistky), povolenia,
                        zamietnutia centrály, log, dokumentácia (src/modules/centrala.py)
  POST /api/centrala    krok 2: {"action": "zrus_znamenie", "id": <odtlačok znamenia z prehľadu>, "ts": <čas znamenia z prehľadu>}
                        → zruší čakajúce znamenie (Auto odpoveď, Preskúmať, rutina) a vráti nový prehľad + "zrusene": {druh, nazov};
                        znamenie, ktoré už nečaká alebo sa medzitým zmenilo → 409 {ok: false, error}; neznáma akcia → 400.
                        Ruší sa len to, čo práve čaká (src/modules/centrala_znamenia.py) – iné nastavenie sa touto cestou zmeniť nedá.
                        krok 3: {"action": "auto_odosiela", "hodnota": "centrala" | "sluzba" | "nasucho"} → nastavenie `auto.odosiela`
                        (kto odosiela automatickú odpoveď; src/modules/auto_rezim.py), audit `auto_odosiela_zmena` stará → nová, vráti nový
                        prehľad + "zmenene": {stara, nova}; neplatná hodnota → 400.
                        krok S2: {"action": "auto_zapis", "hodnota": "centrala" | "sluzba"} → nastavenie `auto.zapis` (kto zapíše úlohu /
                        udalosť / poznámku na žiadosť osoby; src/modules/auto_zapis.py), audit `auto_zapis_zmena`; vráti nový prehľad + "zmenene".
                        krok S3: {"action": "auto_preskumat", "hodnota": "centrala" | "sluzba"} → nastavenie `auto.preskumat` (kto vybaví
                        tlačidlo Preskúmať; src/modules/preskumat_sluzba.py), audit `auto_preskumat_zmena`; vráti nový prehľad + "zmenene".
                        Voľba "centrala" na inštalácii bez centrály → 400 s vysvetlením (src/modules/centrala_instalacia.py).
                        zapnutie (19. 11. 2026): {"action": "priprav" (+nazov, oslovenie, jazyk) | "dopln_instrukcie" (+nazov, oslovenie, jazyk)
                        | "nainstaluj_doplnok" | "uloz_kluc_robota" (+hodnota, nahradit) | "sparuj" (+kod) | "len_povolenych" | "zapni" (+okno)
                        | "vypni" | "prihlas_start" | "prihlas_kod" (+kod) | "prihlas_zrus"}  (prihlásenie centrály = funkcie src/modules/ai_motor.py)
                        → úkon časti „Zapnutie centrály“ (src/modules/centrala_zapnutie_ukony.py); vráti nový prehľad + "ukon": {ok, vystup, error}.
                        Dostupné len v režime „balik“; inak 409. Audit `centrala_<úkon>` bez tajomstiev – kľúč robota sa nikam nezapisuje
                        a v odpovedi sa nevracia; párovací kód a číslo účtu Telegram tiež nie.
GET aj každá odpoveď POST nesie pole "zapnutie" (src/modules/centrala_zapnutie.py: režim, riadky stavu, dostupné úkony, poistky).
GET aj každá odpoveď POST nesie pole "zhrnutie" (src/modules/centrala_zhrnutie.py): jedna veta o stave centrály navrchu karty.
Iná zmena sa z obrazovky nerobí.
"""
import json

from src.store import db
from src.modules import (audit, auto_rezim, auto_zapis, centrala, centrala_instrukcie, centrala_zapnutie, centrala_zapnutie_ukony, centrala_zhrnutie,
                         centrala_znamenia, preskumat_sluzba, users_admin)
from src.i18n import Tx, Txi

PATH = "/api/centrala"
PREPINACE = {"auto_odosiela": auto_rezim, "auto_zapis": auto_zapis, "auto_preskumat": preskumat_sluzba}


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _prehlad(actor=None, **navyse):
    d = centrala.prehlad()
    d["zapnutie"] = centrala._bezpecne(centrala_zapnutie.stav, (d.get("stav") or {}).get("okno"))
    if isinstance(d["zapnutie"], dict) and d["zapnutie"].get("rezim") == centrala_zapnutie.BALIK:
        d["zapnutie"]["instrukcie_navrh"] = centrala_instrukcie.navrh(actor)   # predvolené hodnoty troch polí inštrukcií centrály
    centrala_zhrnutie.dopln(d)   # 19. 11. 2026: jeden jasný stav navrchu karty (pole "zhrnutie") – len text z údajov vyššie
    d.update(navyse)
    return d


def _ukon(h, actor, p):
    """Úkon zapnutia centrály + audit bez tajomstiev (druh úkonu, výsledok, kódy skriptov – nikdy hodnota z poľa)."""
    res = centrala_zapnutie_ukony.vykonaj(p["action"], p)
    kod, detail = int(res.pop("http", 200)), str(res.pop("audit", "") or "")
    try:
        conn = db.get_conn()
        try:
            audit.log(conn, actor["id"], "ui", "centrala_" + p["action"], None, None, ok=bool(res.get("ok")), detail=detail or (Txi("odmietnuté") if kod != 200 else ""), commit=True)
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 – zlyhanie zápisu do záznamu nesmie zakryť výsledok úkonu
        pass
    if kod != 200:
        return _json(h, res, kod)
    return _json(h, _prehlad(actor, ukon={"druh": p["action"], "ok": bool(res.get("ok")), "vystup": res.get("vystup") or "", "error": res.get("error") or ""}))


def handle_get(h, path):
    if path != PATH:
        return False
    if not users_admin._is_admin(h._auth_user()):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    return _json(h, _prehlad(h._auth_user()))


def handle_post(h, path, payload):
    if path != PATH:
        return False
    actor = h._auth_user()
    if not users_admin._is_admin(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    p = payload if isinstance(payload, dict) else {}
    if p.get("action") in centrala_zapnutie_ukony.UKONY:
        if actor.get("via") == "token":   # druhá poistka k zoznamu routes_v6b.TOKEN_NEVER: úkony zapnutia nikdy cez prístupový kľúč rozhrania
            return _json(h, {"ok": False, "error": "forbidden"}, 403)
        return _ukon(h, actor, p)
    if p.get("action") in PREPINACE:
        res = PREPINACE[p["action"]].nastav(actor["id"], p.get("hodnota"))
        if not res.get("ok"):
            return _json(h, res, 400)
        return _json(h, _prehlad(actor, zmenene={"stara": res["stara"], "nova": res["nova"]}))
    if p.get("action") != "zrus_znamenie":
        return _json(h, {"ok": False, "error": Tx("neznáma akcia")}, 400)
    res = centrala_znamenia.zrus(actor["id"], p.get("id"), p.get("ts"))
    if not res.get("ok"):
        return _json(h, res, 409)
    return _json(h, _prehlad(actor, zrusene={"druh": res["druh"], "nazov": res["nazov"]}))
