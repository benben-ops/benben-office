"""Hlasy odpovedí podľa osoby (19. 11. 2026) – zoznam hlasov inštalácie, výber pri osobe a skúška hlasu z karty osoby.
Dopĺňa src/modules/hlas_odpoved.py (pravidlo „hlas dnu → text aj hlas von“ a výroba hlasu nástrojom inštalácie).

Zoznam hlasov je údaj inštalácie – číta sa LEN zo súboru nastavení (config/local-defaults.json, kľúč `hlas.hlasy`), nikdy z databázy,
aby sa hlas mimo počítača nedal pridať akciou služby. Položka zoznamu:
  {"kluc": "<hlas pre nástroj, prepínač --hlas>", "meno": "<meno pre človeka>", "oznacenie": "<dodávateľ a cena do zátvorky>",
   "text_odchadza": true | false, "dodavatel": "<komu text odchádza; povinné pri text_odchadza>"}
V produkte je zoznam prázdny: obrazovka výber neukáže a povie prečo. Chybný tvar = zoznam sa nepoužije celý a obrazovka ukáže dôvod
(žiadna čiastočná ani náhradná hodnota).

Predvolený hlas inštalácie = volanie nástroja BEZ prepínača --hlas (určuje ho nástroj; správanie pred týmto krokom). Platí, keď osoba
výber nemá. Osoba s výberom: nástroj dostane `--hlas <kľúč>`. Hlas osoby, ktorý v zozname už nie je → hlas sa NEVYROBÍ, odpoveď ostane
textom a do záznamu ide dôvod. Na iný hlas sa samo neprepína nikdy: služba nevie, či predvolený hlas nástroja ostáva na počítači,
a tichá zámena by mohla poslať text dodávateľovi, ktorého správca pre osobu nevybral.

  zoznam()                          → (hlasy, dôvod | None)
  najdi(kluc) / over_vyber(v)       položka zoznamu | None; kontrola hodnoty z obrazovky (ValueError)
  hlas_osoby(conn, osoba_id)        → {kluc, polozka, chyba} – čo sa použije pri výrobe hlasu pre osobu
  pre_kartu(conn, user_id, osoba)   údaje pre kartu osoby (Komunikácia → osoba → Prílohy podľa typu → „Hlas odpovedí“)
  skuska(user_id, osoba_id, hlas, komu, actor)
                                    komu = spravca: skúška vybraným hlasom kanálom upozornení správcu (nič nejde osobe);
                                    komu = osoba: to isté osobe jej Telegramom – cez poistku komunikácie a limity ako každé odoslanie
                                    služby (aktér služby; počíta sa do denného limitu). Text = posledná hlasová odpoveď osobe,
                                    inak neutrálna veta. Najviac raz za ODSTUP_S sekúnd na osobu. Len správca z obrazovky.
Záznam (audit): `hlas_skuska`, cieľ = osoba; bez textu správy. Zmena výberu = akcia osoba_set (pole hlas; src/modules/komunikacia.py)."""
import os
import re
import threading
import time

from src.store import db
from src.modules import audit, komunikacia
from src.i18n import Tx, Txi, Tx_

KEY = "hlas.hlasy"
AUDIT_SKUSKA = "hlas_skuska"
ODSTUP_S = 30
KOMU = ("spravca", "osoba")
LUDIA = ("ui", "chat")                 # skúšku spúšťa len človek z obrazovky – nie centrála ani služba
PREDVOLENY = Tx_("predvolený hlas inštalácie")
SKUSKA_VETA = Tx_("Dobrý deň, toto je skúška hlasu. Takto bude znieť hlasová odpoveď. Ak je všetko zrozumiteľné, hlas je pripravený.")
POPIS_OSOBE = Tx_("🔊 skúška nového hlasu")
ODOSLI_SPRAVCOVI_FN = None             # testy: funkcia (súbor, popis) → (ok, dôvod) namiesto skutočnej správy správcovi
_KLUC = re.compile(r"^[A-Za-z0-9][\w.:-]{0,79}$")
_posledna, _zamok = {}, threading.Lock()


def platny_kluc(kluc):
    return bool(isinstance(kluc, str) and _KLUC.match(kluc))


def zoznam():
    """→ (hlasy, None) | ([], dôvod). Hlas: {kluc, meno, oznacenie, text_odchadza, dodavatel, nazov = „meno (oznacenie)“}."""
    raw = db.LOCAL_DEFAULTS.get(KEY)
    if raw is None or raw == []:
        return [], Tx("zoznam hlasov nie je v nastaveniach tejto inštalácie ({KEY})", KEY=KEY)
    if not isinstance(raw, list):
        return [], Tx("nastavenie {KEY} má zlý tvar (čaká sa zoznam hlasov)", KEY=KEY)
    out, videne = [], set()
    for i, x in enumerate(raw, 1):
        kde = Tx("{KEY}, položka {i}: ", KEY=KEY, i=i)
        if not isinstance(x, dict):
            return [], kde + Tx("čaká sa objekt s poľami kluc, meno, oznacenie, text_odchadza")
        kluc, meno, ozn, dod = x.get("kluc"), x.get("meno"), x.get("oznacenie"), x.get("dodavatel", "")
        if not platny_kluc(kluc):
            return [], kde + Tx("pole kluc chýba alebo má nepovolený tvar")
        if kluc in videne:
            return [], kde + Tx("ten istý kluc je v zozname dvakrát")
        if not isinstance(meno, str) or not meno.strip() or len(meno) > 60:
            return [], kde + Tx("pole meno chýba alebo je dlhšie než 60 znakov")
        if not isinstance(ozn, str) or not ozn.strip() or len(ozn) > 80:
            return [], kde + Tx("pole oznacenie (dodávateľ a cena) chýba alebo je dlhšie než 80 znakov")
        if not isinstance(x.get("text_odchadza"), bool):
            return [], kde + Tx("pole text_odchadza musí byť true alebo false")
        if not isinstance(dod, str) or len(dod) > 60 or (x["text_odchadza"] and not dod.strip()):
            return [], kde + Tx("pri text_odchadza: true je povinné pole dodavatel (komu text odchádza)")
        videne.add(kluc)
        out.append({"kluc": kluc, "meno": meno.strip(), "oznacenie": ozn.strip(), "text_odchadza": x["text_odchadza"], "dodavatel": dod.strip(),
                    "nazov": f"{meno.strip()} ({ozn.strip()})"})
    return out, None


def najdi(kluc):
    return next((h for h in zoznam()[0] if h["kluc"] == kluc), None)


def over_vyber(v):
    """Hodnota výberu z obrazovky → kľúč hlasu | None (predvolený hlas inštalácie). ValueError = hlas sa nedá vybrať."""
    kluc = str(v or "").strip()
    if not kluc:
        return None
    hlasy, dovod = zoznam()
    if dovod:
        raise ValueError(Tx("hlas sa nedá vybrať: {dovod}", dovod=dovod))
    if not any(h["kluc"] == kluc for h in hlasy):
        raise ValueError(Tx("hlas nie je v zozname hlasov tejto inštalácie"))
    return kluc


def veta_odchadza(h):
    """Veta, ktorá je pri hlase mimo počítača vždy viditeľná."""
    return (Tx("Text odpovede sa pri výrobe hlasu posiela dodávateľovi {1} mimo tento počítač. O použití rozhoduje správca.", **{"1": h['dodavatel']}))


def hlas_osoby(conn, osoba_id):
    """Čo sa použije pri výrobe hlasu pre osobu → {kluc: None (predvolený) | kľúč, polozka, chyba: None | dôvod}."""
    o = komunikacia.osoba_get(conn, str(osoba_id or "").strip()) if osoba_id else None
    kluc = str((o or {}).get("hlas") or "").strip()
    if not kluc:
        return {"kluc": None, "polozka": None, "chyba": None}
    h = najdi(kluc)
    if not h:
        return {"kluc": kluc, "polozka": None,
                "chyba": Tx("hlas vybraný pre osobu nie je v zozname hlasov inštalácie – odpoveď ostáva textom, vyber osobe iný hlas (karta osoby)")}
    return {"kluc": kluc, "polozka": h, "chyba": None}


def _tg_pripad(conn, uid, osoba_id):
    """Prípad, ktorým sa osobe dá poslať Telegram správa (kontakt s chatom) | None."""
    from src.modules import messages_tg
    for k in komunikacia.kanaly(conn, osoba_id):
        if k["kanal"] != "tg":
            continue
        try:
            cid = komunikacia.case_id_for_kanal(conn, uid, "tg", k["hodnota"])
        except ValueError:
            continue
        if cid and messages_tg.chat_for_case(conn, uid, cid):
            return cid
    return None


def _caka_odpoved(conn, uid, cid):
    """Čaká prípad práve na automatickú odpoveď (znamenie centrále alebo značka „vybavuje služba“)? Skúška poslaná osobe by sa
    zapísala ako odoslanie automatu a čakajúce znamenie by sa uvoľnilo, akoby odpoveď už odišla."""
    from src.modules import case_auto
    return any((db.get_setting(conn, p + cid, uid) or "").strip() for p in (case_auto.PENDING_PREFIX, case_auto.SLUZBA_PREFIX))


def pre_kartu(conn, user_id, o):
    """Údaje pre kartu osoby: zoznam hlasov (bez technických podrobností nástroja), výber osoby a čo sa dá skúšať."""
    hlasy, dovod = zoznam()
    h = hlas_osoby(conn, o["id"])
    return {"zoznam": [{"kluc": x["kluc"], "nazov": x["nazov"], "text_odchadza": x["text_odchadza"],
                        "veta": veta_odchadza(x) if x["text_odchadza"] else ""} for x in hlasy],
            "dovod": dovod or "", "vybrany": h["kluc"] or "", "vybrany_chyba": h["chyba"] or "", "predvoleny": Tx(PREDVOLENY),
            "da_sa_ulozit": "hlas" in o, "telegram": bool(_tg_pripad(conn, int(user_id), o["id"])), "odstup_s": ODSTUP_S}


# ── skúška hlasu z karty osoby ───────────────────────────────────────────────
def _pole(detail, kluc):
    m = re.search(r"(?:^| )" + kluc + r"=(\S+)", str(detail or ""))
    return m.group(1) if m else ""


def posledna_odpoved(conn, uid, osoba_id):
    """Posledná hlasová odpoveď osobe → {case_id, kanal, text | None} | None (osoba ešte žiadnu nemala).
    Text = textová správa, ku ktorej hlas patril: posledná položka fronty Telegramu toho istého prípadu pred hlasovou správou, bez prílohy.
    Hlas poslaný e-mailom text nevracia (None) – skúška vtedy číta neutrálnu vetu."""
    from src.modules import hlas_odpoved as ho
    for r in conn.execute("SELECT target, detail FROM audit_log WHERE user_id=? AND action=? AND ok=1 ORDER BY id DESC LIMIT 300",
                          (int(uid), ho.AUDIT_ODOSLANY)).fetchall():
        cid = (r["target"] or "").strip().lower()
        o = komunikacia.osoba_for_case(conn, uid, cid) if cid else None
        if not o or o["id"] != osoba_id:
            continue
        kanal, ref, text = _pole(r["detail"], "kanal"), _pole(r["detail"], "ref"), None
        if kanal == "tg" and ref.startswith("tgout:") and ref[6:].isdigit():
            t = conn.execute("SELECT text FROM tg_outbox WHERE user_id=? AND case_id=? AND id<? AND COALESCE(media_name,'')='' AND COALESCE(text,'')<>'' "
                             "ORDER BY id DESC LIMIT 1", (int(uid), cid, int(ref[6:]))).fetchone()
            text = t["text"] if t else None
        return {"case_id": cid, "kanal": kanal, "text": text}
    return None


def _spravcovi(conn, uid, subor, popis):
    """Hlasová správa správcovi kanálom upozornení služby (ten istý bot a chat ako ostatné upozornenia) → (ok, dôvod)."""
    if ODOSLI_SPRAVCOVI_FN is not None:
        return ODOSLI_SPRAVCOVI_FN(subor, popis)
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return False, Tx("upozornenia služby sú na tomto behu vypnuté")
    from src.modules import notify, tg_kanal_api
    if not notify.enabled(conn, uid):
        return False, Tx("upozornenia služby správcovi sú vypnuté (Nastavenia)")
    token, chat = notify._token(conn, uid), notify._chat_id(conn, uid)
    if not token or not chat:
        return False, Tx("kanál upozornení správcu nie je nastavený (chýba bot alebo chat)")
    try:
        tg_kanal_api.posli_subor(token, "sendVoice", "voice", subor, params={"chat_id": chat, "caption": popis[:1000]}, nazov="skuska-hlasu.ogg", timeout=60)
    except Exception as e:   # noqa: BLE001 – text chyby z modulu API je už bez tokenu
        return False, Tx("Telegram správu neprijal ({type(e).__name__}: {str(e)[:120]})", **{"type(e).__name__": type(e).__name__, "str(e)[:120]": str(e)[:120]})
    return True, None


def _odstup(osoba_id, teraz=None):
    """Zapíše pokus a vráti 0, alebo vráti počet sekúnd, ktoré ešte treba počkať (pokus sa nezapíše)."""
    teraz = time.time() if teraz is None else teraz
    with _zamok:
        zvysok = ODSTUP_S - (teraz - _posledna.get(osoba_id, 0))
        if zvysok > 0:
            return max(1, int(zvysok + 0.999))
        _posledna[osoba_id] = teraz
        return 0


def _zapis(uid, osoba, actor, ok, komu, nazov, text):
    conn = db.get_conn()
    try:
        audit.log(conn, int(uid), actor, AUDIT_SKUSKA, osoba["id"], None, ok=ok,
                  detail=Txi("{1}: skúška hlasu „{nazov}“ {2} – {text}", nazov=nazov, text=text, **{"1": osoba['meno'], "2": Txi('správcovi', _kontext="sluzba_moduly") if komu == 'spravca' else Txi('osobe')}))
        conn.commit()
    finally:
        conn.close()


def over_skusku(conn, user_id, args):
    """Kontrola akcie pri návrhu aj vykonaní (správcu a existenciu osoby overuje akcia) → (ok, dôvod)."""
    try:
        over_vyber(args.get("hlas"))
    except ValueError as e:
        return False, str(e)
    from src.modules import hlas_odpoved as ho
    chyba = ho.nastavenie(conn)[2]
    if chyba:
        return False, chyba
    if args.get("komu") == "osoba":
        cid = _tg_pripad(conn, int(user_id), str(args.get("osoba_id") or "").strip())
        if not cid:
            return False, Tx("osoba nemá Telegram kontakt, ktorým by skúška mohla odísť – skúšku pošli sebe")
        if _caka_odpoved(conn, int(user_id), cid):
            return False, Tx("osoba práve čaká na automatickú odpoveď – skúšku jej pošli až po nej (inak by sa čakajúca odpoveď považovala za odoslanú)")
    return True, None


def text_navrhu(conn, user_id, args):
    o = komunikacia.osoba_get(conn, str(args.get("osoba_id") or "").strip()) or {}
    h = najdi(str(args.get("hlas") or "").strip())
    komu = Tx("osobe {1} na Telegram (počíta sa do jej denného limitu)", **{"1": o.get('meno', '')}) if args.get("komu") == "osoba" else Tx("správcovi (osobe nič neodíde)")
    return Tx("Skúška hlasu „{1}“ – poslať {komu}", komu=komu, **{"1": h['nazov'] if h else Tx(PREDVOLENY)}) + (f". {veta_odchadza(h)}" if h and h["text_odchadza"] else "")


def skuska(user_id, osoba_id, hlas, komu, actor):
    """Vyrobí skúšku vybraným hlasom a pošle ju správcovi alebo osobe → {ok: True, result: {…}} | {ok: False, error}. Nikdy výnimka."""
    from src.modules import hlas_odpoved as ho
    uid = int(user_id)
    if actor not in LUDIA:
        return {"ok": False, "error": Tx("skúšku hlasu spúšťa len správca z obrazovky (karta osoby)")}
    if komu not in KOMU:
        return {"ok": False, "error": Tx("komu musí byť spravca alebo osoba")}
    osoba, nazov = None, Tx(PREDVOLENY)
    try:
        conn = db.get_conn()
        try:
            osoba = komunikacia.osoba_get(conn, str(osoba_id or "").strip())
            if not osoba:
                return {"ok": False, "error": Tx("osoba neexistuje")}
            ok, err = over_skusku(conn, uid, {"osoba_id": osoba["id"], "hlas": hlas, "komu": komu})
            if not ok:
                return {"ok": False, "error": err}
            kluc = over_vyber(hlas)
            h = najdi(kluc) if kluc else None
            nazov = h["nazov"] if h else Tx(PREDVOLENY)
            cakaj = _odstup(osoba["id"])
            if cakaj:
                return {"ok": False, "error": Tx("skúška hlasu pre túto osobu sa dá opakovať najskôr o {cakaj} s", cakaj=cakaj)}
            posl = posledna_odpoved(conn, uid, osoba["id"])
            ma_text = bool(posl and posl.get("text"))
            text, zdroj = (posl["text"], Tx("posledná hlasová odpoveď osobe")) if ma_text else (
                Txi(SKUSKA_VETA), Tx("skúšobná veta – text poslednej hlasovej odpovede sa nenašiel") if posl else Tx("skúšobná veta – osoba ešte hlasovú odpoveď nedostala"))
            cid = _tg_pripad(conn, uid, osoba["id"])   # ten istý prípad, ktorý prešiel kontrolou vyššie
            v = ho.vyrob(conn, text, hlas=kluc)
            conn.commit()
        finally:
            conn.close()
        if not v["ok"]:
            _zapis(uid, osoba, actor, False, komu, nazov, Txi("hlas sa nevyrobil: ") + ho._cisty(v["dovod"], 200))
            return {"ok": False, "error": Tx("hlas sa nevyrobil: ") + v["dovod"]}
        if komu == "spravca":
            conn = db.get_conn()
            try:
                ok, dovod = _spravcovi(conn, uid, v["subor"], Txi("🔊 skúška hlasu {nazov} pre {1} – toto je test, o použití rozhoduje správca", nazov=nazov, **{"1": osoba['meno']}))
            finally:
                conn.close()
            ho._zmaz(v["subor"])
        else:
            ok, dovod = ho._odosli(uid, {"kanal": "tg", "case_id": cid}, v, ho.SLUZBA, popis=Txi(POPIS_OSOBE), hlas=False)
            if not ok:
                ho._zmaz(v["subor"])
        if not ok:
            _zapis(uid, osoba, actor, False, komu, nazov, Txi("neodoslané: ") + ho._cisty(dovod, 200))
            return {"ok": False, "error": Tx("skúška sa neodoslala: ") + str(dovod)}
        _zapis(uid, osoba, actor, True, komu, nazov, Txi("odoslané ({1} s; {zdroj})", zdroj=zdroj, **{"1": v['sekundy']}))
        return {"ok": True, "result": {"komu": komu, "hlas": nazov, "sekundy": v["sekundy"], "text": zdroj, "skratene": v["skratene"],
                                       "text_odchadza": bool(h and h["text_odchadza"])}}
    except Exception as e:   # noqa: BLE001 – skúška nesmie zhodiť obrazovku; chyba sa zapíše a vráti
        dovod = f"{type(e).__name__}: {str(e)[:150]}"
        if osoba:
            try:
                _zapis(uid, osoba, actor, False, komu, nazov, Txi("chyba: ") + dovod)
            except Exception:   # noqa: BLE001
                pass
        return {"ok": False, "error": Tx("skúška hlasu zlyhala (") + dovod + ")"}
