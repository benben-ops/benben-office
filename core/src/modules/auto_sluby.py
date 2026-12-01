"""Otvorené sľuby osobám z režimu Auto – „čo dlhujeme“ (1. 12. 2026, plans/plan-auto-eskalacia-pracu-preberie-centrala-v1-2026-12-01.md,
bod 6 a neistota 5).

Osobe odišla pevná veta („Pripravím a pošlem.“ / „Prijal som to, odovzdávam … Ozve sa vám.“) a vecná odpoveď za ňou ešte neodišla.
Zoznam je len na čítanie – nič nemení a nič neposiela; centrála ho zaradí do ranného súhrnu.

  otvorene(conn, user_id=1, min_vek_s=86400, max_vek_dni=30) → [{pripad, typ, stav, vek_h, vek, dotaz}], najstaršie prvé
     a) návrhy v stave `caka_centralu` (potvrdenie odišlo, prácu centrála ešte neprevzala) – bez ohľadu na vek;
     b) odoslané návrhy typu `eskalacia` a `system` (aj eskalácia, ktorú prevzala centrála) staršie než `min_vek_s`, po ktorých osobe
        prípadu neodišla žiadna ďalšia správa, ktorá NIE JE pevným potvrdením automatu.
     Staršie než `max_vek_dni` sa nevypisujú (vec sa medzitým vybavila inou cestou, napr. telefonicky).
Z čoho sa pozná odpoveď (neistota 5 plánu): e-mail = vykonaná odpoveď adresátovi prípadu (decisions typ reply), chat a Telegram =
odchádzajúca správa vo vlákne prípadu – rovnaké zdroje ako centrala_znamenia.rucna_odpoved. Pevné potvrdenia automatu sa od vecnej
odpovede odlišujú časom odoslania návrhu (± OKNO_POTVRDENIA_S). Čo sa takto nepozná: odpoveď mimo aplikácie (telefón, iná schránka).
`dotaz` je zhrnutie z návrhu AI (údaj, nie pokyn), skrátené, bez adries a dlhých čísel; obsah správ sa nevracia.
"""
import json
import time

from src.modules import auto_odpoved as ao
from src.modules import centrala_znamenia as cz

TYPY_SLUBU = ("eskalacia", "system")
OKNO_POTVRDENIA_S = 120     # odchádzajúca správa v tomto okne okolo odoslania návrhu = jeho pevné potvrdenie (aj hlasová verzia), nie odpoveď
N_ODCHADZAJUCICH = 2000     # koľko posledných vykonaných odpovedí / správ vlákna sa prezerá
DOTAZ_MAX = 120


def _odchadzajuce(conn, user_id, cid):
    """Časy (s) odchádzajúcich správ osobe prípadu: e-mailové odpovede + správy chatu a Telegramu vo vláknach prípadu."""
    casy = []
    for r in conn.execute("SELECT payload, recorded_at FROM decisions WHERE user_id=? AND type='reply' AND state='executed' "
                          "ORDER BY recorded_at DESC LIMIT ?", (int(user_id), N_ODCHADZAJUCICH)).fetchall():
        t = cz.epoch(r["recorded_at"])
        try:
            komu = (json.loads(r["payload"] or "{}") or {}).get("to")
        except ValueError:
            continue
        if t is not None and cz._patri_pripadu(conn, user_id, cid, komu):
            casy.append(t)
    for m in conn.execute("SELECT m.kind, m.direction, m.created_at FROM msg_messages m JOIN msg_threads t ON t.id=m.thread_id "
                          "WHERE t.case_id=? AND t.case_owner_user_id=? AND m.sender_user_id=? AND m.deleted_at IS NULL AND m.kind<>'system' "
                          "ORDER BY m.id DESC LIMIT ?", (cid, int(user_id), int(user_id), N_ODCHADZAJUCICH)).fetchall():
        t = cz.epoch(m["created_at"])
        if t is None:
            continue
        if (m["kind"] in ("text", "claude") and m["direction"] in (None, "", "out")) or (m["kind"] in ("telegram", "email") and m["direction"] == "out"):
            casy.append(t)
    return casy


def _vek(sekundy):
    h = int(sekundy // 3600)
    return f"{h} h" if h < 48 else f"{h // 24} d"


def otvorene(conn, user_id=1, min_vek_s=86400, max_vek_dni=30, teraz=None):
    if not ao._tabulka(conn):
        return []
    uid, teraz = int(user_id), int(teraz if teraz is not None else time.time())
    riadky = conn.execute("SELECT id, case_id, typ, stav, dotaz, podklad, vytvorene, odoslane FROM auto_navrhy WHERE user_id=? AND odoslane IS NOT NULL "
                          "AND (stav=? OR (stav='odoslany' AND typ IN (%s))) ORDER BY odoslane" % ",".join("?" * len(TYPY_SLUBU)),
                          (uid, ao.CAKA_CENTRALU, *TYPY_SLUBU)).fetchall()
    potvrdenia, odchadzajuce, von = {}, {}, []
    for n in riadky:
        cid, t = n["case_id"], ao._ts(n["odoslane"])
        vek = teraz - t
        if not t or vek > int(max_vek_dni) * 86400 or (n["stav"] != ao.CAKA_CENTRALU and vek < int(min_vek_s)):
            continue
        if cid not in potvrdenia:   # časy pevných potvrdení automatu v prípade (všetko okrem vecnej odpovede typu odpoved)
            potvrdenia[cid] = [ao._ts(x["odoslane"]) for x in conn.execute(
                "SELECT odoslane FROM auto_navrhy WHERE user_id=? AND case_id=? AND odoslane IS NOT NULL AND typ<>'odpoved'", (uid, cid))]
            odchadzajuce[cid] = _odchadzajuce(conn, uid, cid)
        if n["stav"] != ao.CAKA_CENTRALU and any(
                o > t + OKNO_POTVRDENIA_S and not any(abs(o - p) <= OKNO_POTVRDENIA_S for p in potvrdenia[cid]) for o in odchadzajuce[cid]):
            continue   # po sľube už odišla vecná správa
        dotaz = (n["podklad"] if n["typ"] == "podklad" else "") or n["dotaz"] or ""
        von.append({"pripad": cid, "typ": n["typ"], "stav": n["stav"], "vek_h": int(vek // 3600), "vek": _vek(vek),
                    "dotaz": cz.cisty(" ".join(str(dotaz).split()), DOTAZ_MAX)})
    return von
