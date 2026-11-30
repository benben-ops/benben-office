"""Centrála – jeden jasný stav navrchu karty (19. 11. 2026). Len skladá text z údajov, ktoré karta už má; nič nečíta zo systému,
nič nemení a nič nespúšťa (jediné čítanie navyše: či súbor prihlásenia existuje – cez centrala_zapnutie, obsah sa nečíta).

  zhrnutie(instalacia, zapnutie, okno, prihlasene=None, motor_na_kluci=False) → {poloha, ton: ok | pozor | neviem, stit, veta, dalej, vysvetlenie}
      instalacia = centrala_instalacia.prehlad(), zapnutie = centrala_zapnutie.stav(), okno = centrala.okno()
  uprav_poistky(zapnutie)   v režime „mimo balíka“ nahradí varovanie o zákazoch vecnou vetou (zákazy sa tam spravujú inde)
  dopln(d)                  volá cesta /api/centrala: doplní d["zhrnutie"] a upraví poistky; nikdy výnimka

Polohy: bezi | bezi_caka_sparovanie | nebezi | nezname (zapnutá cez balík) · pripravena | nezapnuta (balík je, centrála nie) · mimo_bezi | mimo_nebezi |
mimo_nezname (spustená mimo balíka) · bez_balika | balik_nepouzitelny | balik_chyba_zapnuta · nezistene.
Texty sú pre správcu: bez názvov nastavení a bez názvov programov okien.
"""
from src.modules import ai_motor_platba, centrala_zapnutie as cz
from src.i18n import Tx, Txn, Tx_

VYSVETLENIE = (Tx_("AI motor spúšťa služba na jednotlivé úlohy; centrála je stály asistent správcu s vlastným robotom na Telegrame. "
               "Prihlásenie majú spoločné."))
# Krok S5 (19. 11. 2026): keď AI motor beží na kľúči API, prihlásenie spoločné nie je – namiesto viet o spoločnom prihlásení platia pravdivé.
# Krok 4c (23. 11. 2026): veta sa vyberá PRED prekladom (predtým sa kus slovenského textu nahrádzal v hotovej vete – v angličtine by sa nenašiel).
VYSVETLENIE_NA_KLUCI = Tx_("AI motor spúšťa služba na jednotlivé úlohy; centrála je stály asistent správcu s vlastným robotom na Telegrame.")
KROK = {"program": Tx_("prihlásenie a programy"), "robot": "robot", "subory": Tx_("príprava"), "doplnok": Tx_("doplnok Telegram")}   # krátke názvy krokov, bez ktorých sa centrála nedá zapnúť
SPARUJ = Tx_("Napíšte robotovi centrály v Telegrame ľubovoľnú správu – pošle vám kód. Kód vložte nižšie do poľa „Spárovanie účtu Telegram“.")
MIMO_VETA = Tx_("; odtiaľto sa nezapína ani nevypína.")
MIMO_ZAKAZY = Tx_("zákazy tejto centrály sa spravujú mimo balíka zapnutia a odtiaľto sa nečítajú")
STIT = {"ok": Tx_("beží"), "pozor": Tx_("nebeží"), "neviem": Tx_("nezapnutá")}


def _pocet(n):
    """Slovenský tvar: zostáva 1 krok / zostávajú 2–4 kroky / zostáva 5 krokov."""
    return Txn(n, "Zostáva 1 krok" if n == 1 else "Zostávajú {n} kroky" if 2 <= n <= 4 else "Zostáva {n} krokov", n=n)


def _out(poloha, ton, veta, dalej="", stit=None):
    return {"poloha": poloha, "ton": ton, "stit": stit or Tx(STIT[ton]), "veta": veta, "dalej": dalej, "vysvetlenie": Tx(VYSVETLENIE)}


def _mimo(stav_okna):
    if stav_okna == "bezi":
        return _out("mimo_bezi", "ok", Tx("Centrála beží – spustená mimo balíka zapnutia") + Tx(MIMO_VETA))
    if stav_okna == "nebezi":
        return _out("mimo_nebezi", "pozor", Tx("Centrála je zapnutá mimo balíka zapnutia, ale jej okno nebeží") + Tx(MIMO_VETA),
                    Tx("Spustite ju tak, ako sa na tomto počítači spúšťa bežne."))
    return _out("mimo_nezname", "neviem", Tx("Centrála je zapnutá mimo balíka zapnutia; či jej okno beží, sa nedá zistiť") + Tx(MIMO_VETA), stit=Tx("neznáme"))


def _balik(ma, stav_okna, zapnutie, prihlasene, na_kluci=False):
    riadky = {r.get("id"): r for r in zapnutie.get("riadky") or []}
    zotrvanie = "" if (riadky.get("zotrvanie") or {}).get("splnene") else \
        Tx("Zotrvanie účtu ešte nie je zapnuté – bez neho centrála po reštarte servera nenabehne (jeden príkaz správcu systému, nižšie).")
    sparovane = (zapnutie.get("sparovanie") or {}).get("hotove", True)      # údaj chýba (staršia služba) = nič netvrdíme
    if ma:
        if stav_okna == "bezi" and not sparovane:
            return _out("bezi_caka_sparovanie", "pozor", Tx("Centrála beží, ale ešte nie je spárovaná s vaším účtom Telegram – vaše správy zatiaľ neprijíma."),
                        (Tx(SPARUJ) + " " + zotrvanie).strip(), stit=Tx("čaká na spárovanie"))
        if stav_okna == "bezi":
            return _out("bezi", "ok", Tx("Centrála beží."), zotrvanie)
        if stav_okna == "nebezi":
            return _out("nebezi", "pozor", Tx("Centrála je zapnutá, ale jej okno nebeží."),
                        Tx("Stlačte nižšie „Zapnúť centrálu“ – okno sa spustí znova. Ak sa to nepodarí, výsledok úkonu povie prečo."))
        return _out("nezname", "neviem", Tx("Centrála je zapnutá; či jej okno beží, sa nedá zistiť."), Tx("Stlačte „Obnoviť“; ak stav ostane neznámy, "
                    "skontrolujte, či je na počítači program, v ktorom okno centrály beží."), stit=Tx("neznáme"))
    chyba = [i for i in KROK if not (zapnutie.get("doplnok_pripraveny", (riadky.get(i) or {}).get("splnene")) if i == "doplnok" else (riadky.get(i) or {}).get("splnene"))]
    if not chyba:
        potom = "" if sparovane else Tx("Po zapnutí ešte spárujete svoj účet Telegram kódom, ktorý vám pošle robot (pole nižšie).")
        return _out("pripravena", "neviem", Tx("Všetko je pripravené. Centrálu môžete zapnúť."), (potom + " " + zotrvanie).strip(), stit=Tx("pripravená"))
    program = "program" in chyba
    if not program:
        prihl = Tx("Prihlásenie je hotové.") if na_kluci else Tx("Prihlásenie je hotové (používa ho aj AI motor).")
    elif prihlasene is True:
        prihl = (Tx("Prihlásenie je hotové, chýba však potrebný program.") if na_kluci
                 else Tx("Prihlásenie je hotové (používa ho aj AI motor), chýba však potrebný program."))
    elif prihlasene is False:
        prihl = Tx("Prihlásenie ešte chýba.") if na_kluci else Tx("Prihlásenie ešte chýba (to isté prihlásenie používa aj AI motor).")
    else:
        prihl = Tx("Prihlásenie alebo potrebný program ešte chýba.")
    return _out("nezapnuta", "neviem", Tx("Centrála ešte nie je zapnutá. {prihl} {_pocet(len(chyba))}: {1}.", prihl=prihl, **{"_pocet(len(chyba))": _pocet(len(chyba)), "1": ', '.join(KROK[i] if i == "robot" else Tx(KROK[i]) for i in chyba)}),
                Tx("Kroky sú rozpísané nižšie v časti „Zapnutie centrály“. Dovtedy robí úlohy kancelárie služba."))


def zhrnutie(instalacia, zapnutie, okno, prihlasene=None, motor_na_kluci=False):
    z = _zhrnutie(instalacia, zapnutie, okno, prihlasene, bool(motor_na_kluci))
    if motor_na_kluci:                                  # centrála používa vždy prihlásenie účtom; kľúč API sa jej netýka
        z["vysvetlenie"] = Tx(VYSVETLENIE_NA_KLUCI) + " " + Tx(ai_motor_platba.CENTRALA_VETA)
    return z


def _zhrnutie(instalacia, zapnutie, okno, prihlasene=None, na_kluci=False):
    ma = bool((instalacia or {}).get("ma")) if isinstance(instalacia, dict) and "ma" in instalacia else None
    stav_okna = (okno or {}).get("stav") if isinstance(okno, dict) else None
    rezim = (zapnutie or {}).get("rezim") if isinstance(zapnutie, dict) else None
    if rezim == cz.MIMO:
        return _mimo(stav_okna)
    if rezim == cz.BALIK and ma is not None:
        return _balik(ma, stav_okna, zapnutie, prihlasene, na_kluci)
    if rezim == cz.CHYBA and ma is False:
        if getattr(zapnutie.get("veta"), "kod", None) == "bez_balika" or "nie je" in str(zapnutie.get("veta") or "") or zapnutie.get("veta") == Tx(cz.BEZ_BALIKA):     # príčina „balík tu nie je“ v jazyku požiadavky
            return _out("bez_balika", "neviem", Tx("Táto inštalácia zatiaľ centrálu nemá a balík na jej zapnutie tu nie je."),
                        Tx("Úlohy kancelárie robí služba. Centrála sa dá zapnúť až po doplnení balíka zapnutia do inštalácie."), stit=Tx("nemá"))
        return _out("balik_nepouzitelny", "neviem", Tx("Táto inštalácia zatiaľ centrálu nemá a balík na jej zapnutie sa tu nedá použiť."),
                    Tx("Dôvod: ") + str(zapnutie.get("veta") or Tx("neznámy")) + Tx(". Úlohy kancelárie robí služba."), stit=Tx("nemá"))
    if rezim == cz.CHYBA and ma:
        beh = {"bezi": ("ok", Tx("Centrála beží")), "nebezi": ("pozor", Tx("Centrála je zapnutá, ale jej okno nebeží"))}.get(stav_okna, ("neviem", Tx("Centrála je zapnutá; či jej okno beží, sa nedá zistiť")))
        return _out("balik_chyba_zapnuta", beh[0], beh[1] + Tx(". Balík zapnutia sa tu nedá použiť, preto sa odtiaľto nezapína ani nevypína."),
                    stit=None if stav_okna in ("bezi", "nebezi") else Tx("neznáme"))
    if ma is False:
        return _out("nezistene", "neviem", Tx("Táto inštalácia zatiaľ centrálu nemá. Či sa dá zapnúť, sa nepodarilo zistiť."), Tx("Úlohy kancelárie robí služba."), stit=Tx("nemá"))
    return _out("nezistene", "neviem", Tx("Stav centrály sa nepodarilo zistiť."), Tx("Stlačte „Obnoviť“."), stit=Tx("neznáme"))


def uprav_poistky(zapnutie):
    """Mimo balíka sa súbor zákazov balíka nečíta – „žiadny zákaz“ by bolo zavádzajúce varovanie. S balíkom upozornenie ostáva."""
    if not isinstance(zapnutie, dict) or zapnutie.get("rezim") != cz.MIMO:
        return zapnutie
    for p in zapnutie.get("poistky") or []:
        if p.get("id") == "povolenia" and p.get("stav") != "ok":
            p["stav"], p["text"] = "info", Tx(MIMO_ZAKAZY)
    return zapnutie


def dopln(d):
    """Doplní do prehľadu karty pole `zhrnutie` (a vecný text poistky mimo balíka). Chyba = pole s textom chyby, karta sa nakreslí aj tak."""
    try:
        z = uprav_poistky(d.get("zapnutie"))
        d["zhrnutie"] = zhrnutie(d.get("instalacia"), z, (d.get("stav") or {}).get("okno"), cz._neprazdny(cz.cesty()["prihlasenie"]),
                                 ai_motor_platba.na_kluci())
    except Exception as e:   # noqa: BLE001 – zhrnutie je len text; jeho chyba nesmie zhodiť kartu
        d["zhrnutie"] = {"chyba": type(e).__name__}
    return d
