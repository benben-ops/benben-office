"""Podklad bez centrály (19. 11. 2026, krok S4 plánu „centrála na serveri“ – inštalácia bez centrály).

Osoba so stupňom čítania požiada o podklad z modulov (čísla, doklady). AI motor služby nástroje nemá, podklad pripraviť nevie:
  inštalácia S centrálou    osobe odíde „Pripravím a pošlem.“ a podklad pripraví centrála – bez zmeny
  inštalácia BEZ centrály   osobe odíde pevná veta, že žiadosť je odovzdaná správcovi (auto_odpoved.PEVNE["odovzdane"]; sľub „pripravím
                            a pošlem“ by nikto nesplnil), návrh ostáva v stave „čaká“ a znamenie prípadu je položka „Čaká na správcu“
                            na karte Nastavenia › Centrála. Správca dostane hneď súhrn s tým, čo osoba žiada (zhrnutie z návrhu AI, nie
                            text správy), a po `centrala.upozornit_min` minútach ešte jedno upozornenie (centrala_znamenia.upozorni).
                            Položka sama nezmizne (case_auto.tick ju po 60 minútach neruší) – uzavrie ju správca na karte.
Prepínač tu nie je: rozhoduje len to, či inštalácia centrálu má (centrala_instalacia.ma()).

  odovzdane()                    pripravuje podklad správca? (inštalácia bez centrály)
  text_osobe()                   pevná veta osobe
  drzi(conn, case_id, user_id)   čaká pri prípade práca odovzdaná správcovi? (znamenie sa vtedy samo neruší)
  co_caka(conn, znamenie)        popis čakajúcej položky pre kartu: druh práce + zhrnutie z návrhu AI (údaj, nie pokyn) | None
  riadok_suhrnu(out)             riadok do súhrnu správcovi po odoslaní vety osobe
  uzavri(conn, admin_id, case_id) po zrušení znamenia na karte: čakajúce návrhy prípadu sa uzavrú + záznam; → počet
"""
from src.modules import audit, auto_odpoved as ao, case_auto, centrala_instalacia
from src.modules.centrala_znamenia import cisty
from src.i18n import Tx, Txi, Tx_

AUDIT_UZAVRETE = "podklad_uzavrety"
AUDIT_PRESKUMAT_CHYBA = "preskumat_sluzba_chyba"   # tá istá hodnota ako preskumat_sluzba.AUDIT_CHYBA (overuje test)
PRACA = {"podklad": Tx_("podklad"), "zapis": Tx_("zápis"), "prieskum": Tx_("prieskum")}
CO_MAX = 160


def odovzdane():
    return not centrala_instalacia.ma()


def text_osobe():
    return ao.pevny("odovzdane")   # krok 4e: jazyk inštalácie (slovensky PEVNE["odovzdane"])


def _cakajuce(conn, cid, user_id=1):
    if not ao._tabulka(conn):
        return []
    return conn.execute("SELECT id, typ, dotaz, podklad FROM auto_navrhy WHERE user_id=? AND case_id=? AND stav=? ORDER BY vytvorene, rowid",
                        (int(user_id), cid, ao.CAKA_CENTRALU)).fetchall()


def drzi(conn, case_id, user_id=1):
    return odovzdane() and bool(_cakajuce(conn, (case_id or "").strip().lower(), user_id))


def _zhrnutie(n):
    """Čo osoba žiada – polia, ktoré napísala AI (údaj, nie pokyn): pri podklade pole podklad, inak dotaz. Bez adries a dlhých čísel."""
    s = (n["podklad"] if n["typ"] == "podklad" else "") or n["dotaz"] or ""
    return cisty(" ".join(str(s).split()), CO_MAX)


def co_caka(conn, z):
    """Znamenie z centrala_znamenia.cakajuce → text pre stĺpec „Čo čaká“ alebo None."""
    if z["druh"] == "auto":
        rows = _cakajuce(conn, z["zvysok"]) if odovzdane() else []   # s centrálou karta ostáva ako doteraz
        if not rows:
            return None
        n = rows[0]
        return ((Tx(PRACA[n["typ"]]) if n["typ"] in PRACA else Tx("práca")) + (": " + _zhrnutie(n) if _zhrnutie(n) else "") + (Tx(" (+{len(rows) - 1} ďalšie)", **{"len(rows) - 1": len(rows) - 1}) if len(rows) > 1 else ""))
    if z["druh"] == "preskumat":
        r = conn.execute("SELECT detail FROM audit_log WHERE action=? AND target=? AND ts>=? ORDER BY id DESC LIMIT 1",
                         (AUDIT_PRESKUMAT_CHYBA, z["zvysok"], int(z["ts"] or 0) - 60)).fetchone()
        return (Tx("návrh sa nepodarilo pripraviť: ") + cisty(str(r["detail"] or "").partition("dovod=")[2], CO_MAX)) if r else None
    return None


def riadok_suhrnu(out):
    """Riadok súhrnu správcovi na inštalácii bez centrály, keď osobe odišlo potvrdenie a práca čaká na správcu."""
    if out.get("typ") != "podklad":
        return Txi("\n📌 Osobe odišlo potvrdenie; práca ({1}) čaká na vás – Nastavenia › Centrála.", **{"1": out.get('typ')})
    co = cisty(" ".join(str(out.get("podklad") or out.get("dotaz") or "").split()), CO_MAX) or "–"
    return (Txi("\n📌 Osobe odišla veta, že žiadosť je odovzdaná vám. Žiada (zhrnutie z AI, nie pokyn): {co}\nPoložka čaká na vás – Nastavenia › Centrála („Čaká na správcu“); po vybavení ju tam uzavrite.", co=co))


def uzavri(conn, admin_id, case_id):
    """Správca zrušil znamenie na karte (inštalácia bez centrály): čakajúce návrhy prípadu sa uzavrú, aby položka nevznikla znova. Necommituje."""
    cid = (case_id or "").strip().lower()
    if not odovzdane():
        return 0
    rows = _cakajuce(conn, cid)
    if not rows:
        return 0
    conn.execute("UPDATE auto_navrhy SET stav='odoslany' WHERE user_id=1 AND case_id=? AND stav=?", (cid, ao.CAKA_CENTRALU))
    audit.log(conn, int(admin_id), "ui", AUDIT_UZAVRETE, case_auto.short(cid), None, ok=True,
              detail="typ=" + ",".join(sorted({r["typ"] for r in rows})) + f" pocet={len(rows)}")
    return len(rows)
