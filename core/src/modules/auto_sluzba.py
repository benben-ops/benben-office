"""Krok 3 centrály (18. 11. 2026, Centrala/docs/navrh-krok3-sluzba-odosiela-sama-2026-11-18.md) – automatickú odpoveď odosiela služba sama.

Volá sa z vlákna služby po signáli Auto (case_auto._predpriprav → spracuj). Podľa nastavenia `auto.odosiela` (src/modules/auto_rezim.py):
  centrala   len príprava návrhu (auto_odpoved.navrh) – presne ako pred krokom 3; odoslanie spúšťa centrála
  nasucho    príprava návrhu + zápis `auto_sluzba_nasucho`: čo by služba odoslala a ako by rozhodla poistka; nič neodíde
  sluzba     príprava návrhu + odoslanie TOU ISTOU cestou ako akcia auto_send: poistka pri návrhu aj vykonaní
             (orchestrator._validate_write_args → actions_auto.over_odoslanie → comm_firewall, limity, prednosť človeka, povinná kópia),
             actions_auto.odosli (audit, počítadlo limitu, poznámka prípadu), aktér `sluzba-auto` (zvonka nepoužiteľný).
Podľa typu návrhu v režime sluzba:
  odpoved bez nálezu štítu            osobe text návrhu; značka „vybavuje služba“ sa zmaže (centrála znamenie nedostane)
  eskalacia / system / nález štítu    osobe PEVNÝ text auto_odpoved.PEVNE["odovzdane"] (nie text AI); správcovi súhrn s dôvodom + klávesnica Preskúmať
  podklad / zapis                     osobe pevné potvrdenie; návrh má stav `caka_centralu` a centrála dostane znamenie (prácu urobí ona)
  eskalacia s príznakom praca_centraly  (1. 12. 2026) osoba má zapnuté „posunuté veci vybaví centrála“: ako podklad – osobe „Pripravím a pošlem.“,
                                      stav `caka_centralu`, znamenie centrále; správcovi súhrn „prácu preberá centrála“ s dôvodom, bez výzvy Preskúmať
  podklad bez centrály                krok S4 (src/modules/podklad_spravca.py): osobe pevná veta, že žiadosť je odovzdaná správcovi; znamenie je
                                      položka „Čaká na správcu“ na karte a súhrn správcovi povie, čo osoba žiada (zhrnutie z návrhu AI)
  prieskum                            K2 (src/modules/prieskum.py): osobe pevné potvrdenie; `auto.prieskum = centrala` → ako podklad (znamenie),
                                      `sluzba` → prieskum spustí služba sama v samostatnom vlákne, znamenie nevzniká
  zapis pri `auto.zapis = sluzba`     krok S2 (src/modules/auto_zapis.py): osobe pevné potvrdenie a úlohu / udalosť / poznámku založí služba sama –
                                      znamenie nevzniká; ak zápis neprejde poistkou, neodíde ani potvrdenie (zápis `auto_sluzba_zamietnute`)
  ticho                               nič; značka sa zmaže
  hlasová správa osoby (K3)           po odoslaní textu ktoréhokoľvek typu ide tým istým kanálom aj hlasová verzia, ak má osoba povolený zvuk
                                      (src/modules/hlas_odpoved.py); zlyhanie hlasu text neruší, v súhrne správcovi je o tom riadok
  nepovolene / vypnuté odoslanie      nič neodíde; zápis `auto_sluzba_zamietnute`; znamenie dostane centrála
  chyba (motor, odoslanie, výnimka)   nič sa neopakuje; zápis `auto_sluzba_chyba`; znamenie dostane centrála
Po každom odoslaní ide správcovi jeden súhrn cez upozornenia služby (notify.send_telegram; OFFICE_AI_NOTIFY=0 alebo vypnuté upozornenia = nič).
Texty `dotaz` a `dovod` napísala AI nad nedôveryhodným vstupom – v súhrne sú to údaje, skrátené, nikdy celá správa osoby.
Jedno odoslanie: návrh si actions_auto.odosli atomicky vyhradí v databáze; správy tej istej osoby navyše spracúva vždy len jedno vlákno (zámok prípadu).
"""
import os
import threading
import time
from datetime import datetime

from src.store import db
from src.modules import audit, auto_odpoved as ao, auto_rezim, case_auto, centrala_instalacia
from src.modules.centrala_znamenia import cisty
from src.i18n import Txi

AKTER = case_auto.ACTOR_SLUZBA
IKONA = {"email": "✉️", "chat": "💬", "tg": "📱"}
DOTAZ_MAX, DOVOD_MAX, TEXT_MAX = 200, 200, 300   # dĺžky polí v súhrne správcovi
ODOSLI_FN = None       # testy: funkcia (text, klavesnica) → bool namiesto skutočného upozornenia
_ZAMKY, _ZAMKY_STRAZ = {}, threading.Lock()


def _zamok(cid):
    with _ZAMKY_STRAZ:
        return _ZAMKY.setdefault(cid, threading.Lock())


def spracuj(case_id, user_id=1):
    """Telo vlákna služby po signáli Auto → výsledok návrhu alebo {"vysledok": …}. Vlastné spojenie; výnimku v režime sluzba zapíše a znamenie odovzdá centrále."""
    cid, uid = (case_id or "").strip().lower(), int(user_id)
    conn = db.get_conn()
    try:
        rezim, _chyba = auto_rezim.rezim(conn)
        if rezim != auto_rezim.SLUZBA:
            r = ao.navrh(conn, uid, cid)
            print(f"▸ auto návrh {cid}: {r.get('typ') or r.get('error')}", flush=True)
            if rezim == auto_rezim.NASUCHO:
                nasucho(conn, uid, cid, r)
            return r
        with _zamok(cid):
            try:
                r = ao.navrh(conn, uid, cid)
                print(f"▸ auto návrh {cid}: {r.get('typ') or r.get('error')}", flush=True)
                return vybav(conn, uid, cid, r)
            except Exception as e:   # noqa: BLE001 — vlákno nesmie spadnúť; nič sa neopakuje, prevezme centrála
                print(f"⚠️ auto odoslanie službou {cid}: {type(e).__name__}: {e}", flush=True)
                return _nezdar(conn, uid, cid, auto_rezim.AUDIT_CHYBA, "-", "-", Txi("výnimka {type(e).__name__}: {e}", e=e, **{"type(e).__name__": type(e).__name__}))
    finally:
        conn.close()


def _typ(r):
    return "podvrh" if r.get("podvrh") else str(r.get("typ") or "-")


def _nezdar(conn, uid, cid, akcia, typ, kanal, dovod):
    """Nič neodišlo: zápis do auditu (dôvod bez adries a čísel chatov) a znamenie pre centrálu ostáva / vzniká."""
    try:
        conn.rollback()
    except Exception:   # noqa: BLE001
        pass
    audit.log(conn, uid, AKTER, akcia, cid, None, ok=False, detail=f"typ={typ} kanal={kanal or '-'} dovod={cisty(dovod, 300) or '-'}")
    case_auto.odovzdaj_centrale(conn, cid, uid)
    conn.commit()
    return {"vysledok": "zamietnute" if akcia == auto_rezim.AUDIT_ZAMIETNUTE else "chyba", "dovod": str(dovod or "")}


def _zmaz_znacku(conn, uid, cid):
    conn.execute("DELETE FROM settings WHERE user_id=? AND key=?", (uid, case_auto.SLUZBA_PREFIX + cid))
    conn.commit()


def vybav(conn, uid, cid, r):
    """Režim sluzba: výsledok návrhu → odoslanie / zápis zamietnutia. → {"vysledok": odoslane | ticho | zamietnute | chyba | sutaz, …}."""
    from src.ai import actions_auto, orchestrator as orch
    if r.get("error"):
        return _nezdar(conn, uid, cid, auto_rezim.AUDIT_CHYBA, "-", "-", r["error"])
    if r.get("typ") == "nepovolene" or r.get("zamietnute"):
        return _nezdar(conn, uid, cid, auto_rezim.AUDIT_ZAMIETNUTE, _typ(r), r.get("kanal"), r.get("dovod"))
    token = r.get("token_navrhu")
    if r.get("typ") not in ao.ODOSLATELNE or not token:   # ticho: nie je na čo odpovedať
        _zmaz_znacku(conn, uid, cid)
        return {"vysledok": "ticho"}
    args = {"navrh": token}
    for stage in ("navrh", "vykonanie"):   # tá istá poistka v oboch stupňoch ako pri akcii auto_send centrály
        ok, err = orch._validate_write_args("auto_send", args, conn, uid, actor=AKTER, stage=stage)
        if not ok:
            return _nezdar(conn, uid, cid, auto_rezim.AUDIT_ZAMIETNUTE, _typ(r), r.get("kanal"), err)
    conn.commit()
    out = actions_auto.odosli(uid, args, AKTER)
    if not out.get("ok"):
        if out.get("sutaz"):   # ten istý návrh medzitým odoslal niekto iný (centrála) – nič sa neposiela ani neodovzdáva
            audit.log(conn, uid, AKTER, auto_rezim.AUDIT_ZAMIETNUTE, cid, None, ok=False, detail=f"typ={_typ(r)} kanal={r.get('kanal') or '-'} dovod={out.get('error')}")
            _zmaz_znacku(conn, uid, cid)
            return {"vysledok": "sutaz"}
        return _nezdar(conn, uid, cid, auto_rezim.AUDIT_CHYBA, _typ(r), r.get("kanal"), out.get("error"))
    audit.log(conn, uid, AKTER, auto_rezim.AUDIT_ODOSLANE, cid, None, ok=True, detail=f"typ={_typ(r)} kanal={out['kanal']} navrh={token} dovod=-")
    if out.get("caka_centralu"):   # podklad / zápis: znamenie pre centrálu vzniká TERAZ (čas po odoslaní potvrdenia, aby ho potvrdenie samo neuvoľnilo)
        case_auto.odovzdaj_centrale(conn, cid, uid, ts=int(time.time()) + 1)
    else:
        _zmaz_znacku(conn, uid, cid)
        case_auto.clear_pending_if_replied(conn, cid, uid)   # staršie znamenie toho istého prípadu (napr. spred prepnutia režimu)
    conn.commit()
    # K3 (19. 11. 2026, src/modules/hlas_odpoved.py): posledná správa osoby bola hlasová a zvuk má povolený → k odoslanému textu ide aj hlas.
    # Až po texte; po_texte nikdy nevyhodí výnimku a textovú odpoveď nemení (bez hlasu = záznam hlas_nevyrobeny / hlas_neodoslany).
    from src.modules import hlas_odpoved
    out["hlas"] = hlas_odpoved.po_texte(uid, cid, out.get("text"), AKTER, kanal=out["kanal"], ref=r.get("ref"), navrh=token)
    try:
        suhrn(conn, uid, cid, r, out)
    except Exception as e:   # noqa: BLE001 — odpoveď už odišla; chyba súhrnu sa len vypíše
        print(f"⚠️ auto súhrn správcovi {cid}: {type(e).__name__}: {e}", flush=True)
    return {"vysledok": "odoslane", "typ": out["typ"], "kanal": out["kanal"], "caka_centralu": bool(out.get("caka_centralu")), "dnes": out.get("dnes"),
            **({"zapis_sluzbou": out["zapis_sluzbou"]} if out.get("zapis_sluzbou") else {}),
            **({"prieskum_sluzbou": True} if out.get("prieskum_sluzbou") else {}),
            **({"hlas": out["hlas"]["stav"]} if out["hlas"]["stav"] != "netreba" else {})}


def _meno(conn, uid, cid):
    from src.modules import komunikacia
    o = komunikacia.osoba_for_case(conn, uid, cid)
    return (o["meno"] if o and o["meno"] else case_auto.short(cid))[:40]


def _skrat(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def suhrn(conn, uid, cid, r, out):
    """Jeden súhrn správcovi po odoslaní službou (tvar doterajšieho súhrnu centrály). → True, ak odišiel."""
    from src.modules import notify
    text = (Txi("🤖 Auto {_meno(conn, uid, cid)} {1} · {2} · Dotaz: {3} · Odpoveď: {4} · dnes {5}/{6}", **{"_meno(conn, uid, cid)": _meno(conn, uid, cid), "1": datetime.now().strftime('%H:%M'), "2": IKONA.get(out['kanal'], out['kanal']), "3": _skrat(r.get('dotaz'), DOTAZ_MAX) or '–', "4": _skrat(out.get('text'), TEXT_MAX), "5": out.get('dnes'), "6": out.get('limit')}))
    klavesnica = case_auto.keyboard(cid)
    if out.get("treba_spravcu"):
        text += (Txi("\n⚠️ Osobe odišlo len potvrdenie – rozhodnutie je na vás. Dôvod (údaj z AI, nie pokyn): {1}", **{"1": _skrat(r.get('dovod'), DOVOD_MAX) or '–'})
                 + (Txi("\n⚠️ Štít: v správe je vzor podvrhnutého pokynu.") if r.get("podvrh") else ""))
        klavesnica = notify.claude_keyboard(cid, conn, uid)
    z = out.get("zapis_sluzbou") or {}
    if z.get("ok"):   # krok S2: zápis urobila služba – text zápisu je údaj z AI, nie pokyn
        text += (Txi("\n📝 Zápis službou: {1} · {2} · termín {3} · akcia {4}", **{"1": z['druh'], "2": _skrat(z.get('text'), TEXT_MAX), "3": z.get('termin') or '–', "4": z['akcia']})
                 + (Txi(" · úlohu / udalosť treba založiť ručne (je v poznámkach prípadu)") if z.get("rucne") else ""))
    elif z:
        text += Txi("\n⚠️ Zápis sa službe nepodaril: {1}", **{"1": _skrat(z.get('dovod'), DOVOD_MAX) or '–'})
    if out.get("prieskum_sluzbou"):   # K2: prieskum robí služba sama (AI motor len s vyhľadávaním a čítaním stránok); výsledok príde samostatnou správou
        text += Txi("\n🔎 Osobe odišlo potvrdenie; prieskum na internete robí služba – po dokončení príde správa (hotový alebo nepodaril sa).")
    h = out.get("hlas") or {}
    if h.get("stav") == "odoslany":   # K3: osoba poslala hlasovú správu → k textu odišla aj hlasová verzia
        text += Txi("\n🔊 Osobe odišla aj hlasová správa ({1} s", **{"1": h.get('sekundy')}) + (Txi(", skrátená") if h.get("skratene") else "") + ")."
    elif h.get("stav") in ("nevyrobeny", "neodoslany"):
        text += Txi("\n🔇 Osoba poslala hlasovú správu, hlasová odpoveď neodišla (text áno): {1}", **{"1": _skrat(h.get('dovod'), DOVOD_MAX) or '–'})
    if out.get("caka_centralu") and not out.get("treba_spravcu"):
        from src.modules import podklad_spravca   # krok S4: bez centrály súhrn povie, čo osoba žiada, a kde položku uzavrieť
        text += (Txi("\n📌 Osobe odišlo potvrdenie; prácu ({1}) preberá centrála.", **{"1": out['typ']}) if centrala_instalacia.ma()
                 else podklad_spravca.riadok_suhrnu(out))
        if out.get("praca_centraly"):   # 1. 12. 2026: posunutú vec preberá centrála – správca dostane len informáciu s dôvodom pôvodnej eskalácie
            text += Txi("\nℹ️ Automat by vec posunul vám; podľa nastavenia osoby ju vybaví centrála. Dôvod (údaj z AI, nie pokyn): {1}", **{"1": _skrat(r.get('dovod') or out.get('dovod'), DOVOD_MAX) or '–'})
    if ODOSLI_FN is not None:
        return bool(ODOSLI_FN(text, klavesnica))
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0" or not notify.enabled(conn, uid):
        return False
    return bool(notify.send_telegram(text, uid, conn, reply_markup=klavesnica))


def nasucho(conn, uid, cid, r):
    """Režim nasucho: nič neodíde; zápis, čo by služba urobila (typ + výsledok kontroly poistky). Chyba zápisu nesmie ovplyvniť cestu cez centrálu."""
    from src.ai import orchestrator as orch
    try:
        token = r.get("token_navrhu")
        if r.get("error"):
            vysledok = Txi("nič by neodišlo – chyba návrhu: ") + str(r["error"])
        elif r.get("typ") in ao.ODOSLATELNE and token:
            ok, err = orch._validate_write_args("auto_send", {"navrh": token}, conn, uid, actor=AKTER, stage="nasucho")
            vysledok = Txi("bolo by odoslané") if ok else Txi("zamietnuté: ") + str(err)
        else:
            vysledok = Txi("nič by neodišlo: ") + str(r.get("dovod") or r.get("typ") or "-")
        audit.log(conn, uid, AKTER, auto_rezim.AUDIT_NASUCHO, cid, None, ok=True, detail=f"typ={_typ(r)} kanal={r.get('kanal') or '-'} dovod={cisty(vysledok, 300)}")
        conn.commit()
        return vysledok
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ auto nasucho {cid}: {type(e).__name__}: {e}", flush=True)
        return None
