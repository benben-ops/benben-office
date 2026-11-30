"""Komunikácia v2 – krok 8 (16. 11. 2026, plans/plan-komunikacia-v2-krok08-2026-11-16.md): záložka „Kanály" — boty, Telegram skupiny
a ich členovia. Komunikácia nastavenia botov LEN ČÍTA (zápis ostáva v TG bot paneli); ukladá vlastné povolenia skupiny (tabuľka
kanal_skupiny — zatiaľ informatívne, vynucovať ich bude bot od kroku 10) a osoby priradené k skupine (skupina_clenovia).

Zdroje (všetko len na čítanie):
  bot centrály  → ACCESS_JSON (povolenia pluginu): LEN politika súkromných správ a počty — čísla chatov sa nevracajú
  osobný bot    → tabuľky v6 (osoba_kanaly, msg_messages, tg_outbox), ak existujú
                  (krok 7: po zapnutí kanála vo v6 aj stav vlákna src/modules/tg_kanal.py a zoznam neznámych chatov `neznami`)
  bat_bot       → projekt bota: nastavenie `kanaly.batbot_dir` (settings usera 1), prázdne = susedný projekt `telegram`
                  (vzor archiv_prilohy.root); čítajú sa LEN `configs/bot.json` a `configs/groups.json`
BEZPEČNOSŤ: modul nikdy neotvára `.env`, `secrets.json` ani súbory s tokenmi. Z nastavení bota sa vracajú len vymenované polia
(žiadny kľúč API — ani keby v súbore bol); integrácie = len názov a zapnuté / vypnuté. Chýbajúci projekt alebo súbor = stav
„nedostupný" / „neznámy" s dôvodom, žiadna vymyslená hodnota. Telegram API sa nevolá.

  boty(conn)                 → [{id, nazov, kde, stav: bezi|nebezi|neznamy|nedostupny, dovod, model, obsluhuje, udaje{…}}]
  skupiny(conn)              → (zoznam skupín, dôvod nedostupnosti | None)
  schranky(conn)             → {spolu, ucty[{meno, pocet, spravca}]} — bez adries
  skupina_set / clen_pridaj / clen_odober → zápisy správcu s auditom (skupina_set, skupina_clen_add, skupina_clen_del; target = číslo chatu)
Krok 8b (16. 11. 2026): vlastné pravidlá skupiny (profil, model, limity, stupeň, prílohy podľa typu, kontext správy) sú v src/modules/skupiny.py.
Tabuľky vznikajú pri štarte služby (db_schema_komunikacia.ensure); bez nich čítanie funguje (predvolené hodnoty), zápis hlási chybu.
Funkcie NEcommitujú (commit robí volajúci)."""
import json
import os
import sqlite3
import subprocess

from src.store import db
from src.store.db import _now
from src.store.db_schema_komunikacia import TYPY_PRILOH
from src.modules import komunikacia, spravca
from src import i18n
from src.i18n import Tx, Txi, Tx_

ROOT_KEY = "kanaly.batbot_dir"
PROJEKT = "telegram"                # názov susedného projektu (predvolený koreň bota, ak kanaly.batbot_dir nie je nastavené)
BOT = "bat_bot"                     # kľúč bota v configs/bot.json a hodnota kanal_skupiny.bot
SLUZBA = "telegram-bot.service"
SLUZBA_LIMIT_S = 3
ACCESS_JSON = os.path.join(os.path.expanduser("~"), ".claude", "channels", "telegram", "access.json")
PRILOHY_PREDVOLENE = ("obrazok", "dokument")
POLITIKY = {"allowlist": Tx_("len povolené chaty"), "pairing": Tx_("nové chaty po spárovaní kódom"), "disabled": Tx_("súkromné správy vypnuté")}
TEXT_MAX = {"rola": 80, "poznamka": 300}
AUDIT_SET, AUDIT_ADD, AUDIT_DEL = "skupina_set", "skupina_clen_add", "skupina_clen_del"


def _json_subor(path):
    """→ (dict, None) alebo (None, dôvod). Číta len odovzdanú cestu; obsah sa pri chybe necituje."""
    if not os.path.isfile(path):
        return None, Tx("súbor {os.path.basename(path)} chýba", **{"os.path.basename(path)": os.path.basename(path)})
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return None, Tx("súbor {os.path.basename(path)} sa nedá prečítať ({type(e).__name__})", **{"os.path.basename(path)": os.path.basename(path), "type(e).__name__": type(e).__name__})
    return (d, None) if isinstance(d, dict) else (None, Tx("súbor {os.path.basename(path)} nemá očakávaný tvar", **{"os.path.basename(path)": os.path.basename(path)}))


def _tabulka(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _jedno(conn, sql, args=()):
    """Jedna hodnota alebo None, ak tabuľka / stĺpec neexistuje (žiadna vymyslená hodnota)."""
    try:
        r = conn.execute(sql, args).fetchone()
    except sqlite3.Error:
        return None
    return r[0] if r else None


def kratke(chat_id):
    """Číslo chatu pre zoznam: len posledné 4 číslice."""
    return "…" + str(chat_id)[-4:]


# ── bat_bot: koreň projektu a súbory nastavení ───────────────────────────────
def koren(conn):
    """→ (cesta, None) alebo (None, dôvod). Koreň = nastavenie alebo susedný projekt; musí obsahovať zložku configs."""
    raw = (db.get_setting(conn, ROOT_KEY, 1) or "").strip()
    r = raw or os.path.join(os.path.dirname(db.BASE_DIR), PROJEKT)
    if not os.path.isdir(os.path.join(r, "configs")):
        # krok 4d (23. 11. 2026): dve celé vety namiesto vety s vloženým úlomkom („nastavenie “ / „projekt “ v registri neboli)
        return None, (Tx("projekt bota nie je dostupný (nastavenie {kluc} — chýba zložka configs)", kluc=ROOT_KEY) if raw
                      else Tx("projekt bota nie je dostupný (projekt {projekt} — chýba zložka configs)", projekt=PROJEKT))
    return os.path.realpath(r), None


def _groups(conn):
    """Obsah configs/groups.json → ({chat_id: nastavenia}, None) alebo ({}, dôvod)."""
    r, dovod = koren(conn)
    if not r:
        return {}, dovod
    d, dovod = _json_subor(os.path.join(r, "configs", "groups.json"))
    if d is None:
        return {}, dovod
    return {str(k): v for k, v in d.items() if isinstance(v, dict)}, None


def _sluzba_stav():
    """Stav user služby bota → (stav, dôvod). Len dotaz `is-active` s časovým limitom; v testoch sa nahrádza."""
    try:
        out = subprocess.run(["systemctl", "--user", "is-active", SLUZBA], capture_output=True, text=True, timeout=SLUZBA_LIMIT_S).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        return "neznamy", Tx("stav služby sa nepodarilo zistiť ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})
    if out == "active":
        return "bezi", ""
    if out in ("inactive", "failed", "deactivating"):
        return "nebezi", Tx("služba bota je zastavená") if out != "failed" else Tx("služba bota skončila chybou")
    return "neznamy", Tx("služba bota sa spúšťa alebo jej stav nie je jednoznačný") if out else Tx("služba bota nie je na tomto počítači známa")


def _centrala():
    b = {"id": "centrala", "nazov": Tx("Bot centrály"), "kde": Tx("tento počítač – asistent v Claude Code"), "model": None,
         "obsluhuje": Tx("súkromné správy správcu a povolených chatov"), "stav": "neznamy",
         "dovod": Tx("či bot práve beží, sa z aplikácie nezisťuje"), "udaje": {}}
    d, dovod = _json_subor(ACCESS_JSON)
    if d is None:
        b["dovod"] = Tx("povolenia bota sa nedajú načítať – ") + dovod
        return b
    pol = d.get("dmPolicy")
    b["udaje"] = {"politika": (Tx(POLITIKY[pol]) if pol in POLITIKY else Tx("iná ({pol})", pol=pol)) if isinstance(pol, str) and pol else None,
                  "chaty": len(d["allowFrom"]) if isinstance(d.get("allowFrom"), list) else None,
                  "skupiny": len(d["groups"]) if isinstance(d.get("groups"), (dict, list)) else None}
    return b


def _osobny(conn):
    b = {"id": "osobny", "nazov": Tx("Osobný bot (Telegram Business)"), "kde": Tx("most na druhom stroji"), "model": None,
         "obsluhuje": Tx("súkromné rozhovory osôb s kanálom Telegram"), "stav": "neznamy",
         "dovod": Tx("beží na inom stroji – jeho stav sa odtiaľto nezisťuje"),
         "udaje": {"osoby": _jedno(conn, "SELECT COUNT(DISTINCT osoba_id) FROM osoba_kanaly WHERE kanal='tg'"),
                   "posledna_prijata": _jedno(conn, "SELECT MAX(created_at) FROM msg_messages WHERE kind='telegram' AND direction='in'"),
                   "vo_fronte": _jedno(conn, "SELECT COUNT(*) FROM tg_outbox WHERE sent_at IS NULL")}}
    # Komunikácia v2 krok 7 (16. 11. 2026): po zapnutí kanála osobného bota vo v6 (tg_kanal.enabled = 1) beží bot na tomto PC — stav z vlákna
    from src.modules import tg_kanal
    if not tg_kanal.zapnuty(conn):
        return b
    st = tg_kanal.status()
    if not st["vlakno"]:            # mimo procesu služby (napr. skript): stav, ktorý služba zapisuje do nastavení
        st = {"dovod": None, "posledna_chyba": None, "bot": None, "spojenie": None, **(tg_kanal.stav_sluzby(conn) or {})}
        st["vlakno"] = bool(st.get("zije"))
    b["kde"] = Tx("tento počítač – služba {spravca.NAZOV}", **{"spravca.NAZOV": spravca.NAZOV})
    b["stav"] = "bezi" if st.get("stav") == "bezi" and st["vlakno"] else "nebezi"
    # krok 7: dôvod a spojenie sú uložené v jazyku inštalácie – čitateľovi s iným jazykom sa preložia zo zdroja (slovensky bez zmeny)
    b["dovod"] = "" if b["stav"] == "bezi" else (i18n.pre_citatela(st["dovod"]) or st["posledna_chyba"] or Tx("vlákno kanála nebeží (reštart služby)"))
    b["udaje"].update(meno_bota=st["bot"], spojenie=i18n.pre_citatela(st["spojenie"]),
                      neznami=_jedno(conn, "SELECT COUNT(*) FROM tg_neznami"))
    return b


def neznami(conn, limit=50):
    """Krok 7: neznáme chaty osobného bota (text správ sa neukladá) → [{chat_id, chat_kratke, meno, prva, posledna, pocet}], najnovšie prvé."""
    if not _tabulka(conn, "tg_neznami"):
        return []
    return [{"chat_id": str(r["chat_id"]), "chat_kratke": kratke(r["chat_id"]), "meno": r["meno"] or "", "prva": r["prva"], "posledna": r["posledna"],
             "pocet": int(r["pocet"] or 0)}
            for r in conn.execute("SELECT chat_id, meno, prva, posledna, pocet FROM tg_neznami WHERE chat_id NOT IN "
                                  "(SELECT CAST(hodnota AS INTEGER) FROM osoba_kanaly WHERE kanal='tg') ORDER BY posledna DESC LIMIT ?", (int(limit),))]


def _batbot(conn):
    b = {"id": BOT, "nazov": "bat_bot", "kde": Tx("tento počítač – samostatná služba"), "model": None, "obsluhuje": Tx("Telegram skupiny"),
         "stav": "nedostupny", "dovod": "", "udaje": {}}
    r, dovod = koren(conn)
    d, dovod = _json_subor(os.path.join(r, "configs", "bot.json")) if r else (None, dovod)
    bot = ((d or {}).get("bots") or {}).get(BOT) if d is not None else None
    if not isinstance(bot, dict):
        b["dovod"] = dovod or Tx("v nastaveniach bota chýba časť bat_bot")
        return b
    tg, cm = bot.get("telegram") or {}, bot.get("claude_model") or {}
    ops = tg.get("operator_ids")
    b["nazov"] = bot.get("display_name") or b["nazov"]
    b["model"] = cm.get("model") or None
    b["udaje"] = {"meno_bota": tg.get("bot_username") or None, "rezim_povoleni": cm.get("default_permission_mode") or None,
                  "nastroje": cm.get("default_allowed_tools"), "operatori": len(ops) if isinstance(ops, list) else None,
                  "skupiny": len(_groups(conn)[0])}
    b["stav"], b["dovod"] = _sluzba_stav()
    return b


def boty(conn):
    return [_centrala(), _osobny(conn), _batbot(conn)]


# ── skupiny ──────────────────────────────────────────────────────────────────
def _typy(csv):
    """CSV typov príloh → zoradený zoznam bez opakovaní; neznámy typ = ValueError."""
    typy = [t.strip().lower() for t in str(csv or "").split(",") if t.strip()]
    for t in typy:
        if t not in TYPY_PRILOH:
            raise ValueError(Tx("neznámy typ prílohy '{t}' (povolené: {1})", t=t, **{"1": ', '.join(TYPY_PRILOH)}))
    return [t for t in TYPY_PRILOH if t in typy]


def _komunikacia_skupiny(conn, chat_id):
    """Súhrn povolení skupiny; chýbajúci riadok alebo tabuľka = predvolené. Typy príloh von sú od kroku 8b v tabuľke skupina_prilohy
    (stĺpec prilohy_von sa nepoužíva); úplné pravidlá skupiny = skupiny.pravidla_skupiny."""
    r = conn.execute("SELECT povolene, poznamka FROM kanal_skupiny WHERE chat_id=?", (chat_id,)).fetchone() if _tabulka(conn, "kanal_skupiny") else None
    pv = {x["typ"]: int(x["povolene"] or 0) for x in conn.execute("SELECT typ, povolene FROM skupina_prilohy WHERE chat_id=? AND smer='von'", (chat_id,))} \
        if _tabulka(conn, "skupina_prilohy") else {}
    return {"povolene": int(r["povolene"]) if r else 1, "prilohy_von": [t for t in TYPY_PRILOH if pv.get(t, t in PRILOHY_PREDVOLENE)],
            "prilohy_predvolene": not pv, "poznamka": (r["poznamka"] or "") if r else "", "ulozene": bool(r)}


def _clenovia(conn, chat_id):
    if not _tabulka(conn, "skupina_clenovia"):
        return []
    return [{"osoba_id": r["osoba_id"], "meno": r["meno"] or Tx("(osoba už neexistuje)"), "rola": r["rola"] or "", "poznamka": r["poznamka"] or ""}
            for r in conn.execute("SELECT c.osoba_id, c.rola, c.poznamka, o.meno FROM skupina_clenovia c LEFT JOIN osoby o ON o.id = c.osoba_id "
                                  "WHERE c.chat_id=? ORDER BY o.meno COLLATE NOCASE", (chat_id,))]


def _skupina(conn, chat_id, g):
    kviz, integ, spustac = g.get("kviz"), g.get("api_integrations"), g.get("trigger")
    return {"chat_id": chat_id, "chat_kratke": kratke(chat_id), "bot": BOT, "nazov": str(g.get("name") or "")[:120],
            "osobnost": str(g.get("system") or "")[:80], "spustac": [str(s)[:40] for s in spustac] if isinstance(spustac, list) else [],
            "rezim_povoleni": g.get("permission_mode") or None, "nastroje": g.get("allowed_tools") if isinstance(g.get("allowed_tools"), str) else None,
            "kontext": bool(g.get("context_file")), "temy": bool(g.get("topics_mode")),
            "kviz": {"zapnuty": bool(kviz.get("enabled")), "verzia": kviz.get("verzia") or None,
                     "ziadosti": kviz.get("join_requests") or g.get("join_requests") or None} if isinstance(kviz, dict) else None,
            # integrácie: LEN názov a zapnuté / vypnuté — kľúče, ich časti ani ďalšie polia sa nevracajú
            "integracie": [{"nazov": str(n)[:60], "zapnuta": bool(isinstance(v, dict) and v.get("enabled"))} for n, v in integ.items()]
                          if isinstance(integ, dict) else [],
            "komunikacia": _komunikacia_skupiny(conn, chat_id), "clenovia": _clenovia(conn, chat_id)}


def skupiny(conn):
    """→ (zoznam skupín bota zoradený podľa názvu, dôvod nedostupnosti | None)."""
    gs, dovod = _groups(conn)
    return sorted((_skupina(conn, cid, g) for cid, g in gs.items()), key=lambda s: s["nazov"].lower()), dovod


def skupina_alebo_chyba(conn, chat_id):
    """Skupina musí existovať v nastaveniach bota → (chat_id, nastavenia) alebo ValueError s dôvodom."""
    cid = str(chat_id if chat_id is not None else "").strip()
    gs, dovod = _groups(conn)
    if dovod:
        raise ValueError(Tx("skupiny bota sa nedajú načítať – ") + dovod)
    if cid not in gs:
        raise ValueError(Tx("skupina s týmto číslom chatu nie je v nastaveniach bota"))
    return cid, gs[cid]


def schranky(conn):
    """Počet schránok podľa účtu — bez adries."""
    rows = conn.execute("SELECT u.name AS meno, u.role AS rola, COUNT(a.id) AS pocet FROM accounts a JOIN users u ON u.id = a.user_id "
                        "GROUP BY u.id ORDER BY u.name COLLATE NOCASE").fetchall()
    return {"spolu": sum(int(r["pocet"]) for r in rows),
            "ucty": [{"meno": r["meno"] or "", "pocet": int(r["pocet"]), "spravca": (r["rola"] or "") == "admin"} for r in rows]}


# ── zápisy správcu ───────────────────────────────────────────────────────────
def _text(v, pole):
    v = str(v or "").strip()
    if len(v) > TEXT_MAX[pole]:
        raise ValueError(Tx("{1} môže mať najviac {TEXT_MAX[pole]} znakov", **{"1": Tx('rola v skupine') if pole == 'rola' else Tx('poznámka'), "TEXT_MAX[pole]": TEXT_MAX[pole]}))
    return v


def _zapis_mozny(conn, name):
    if not _tabulka(conn, name):
        raise ValueError(Tx("tabuľka kanálov chýba — vznikne pri štarte služby (reštart služby)"))


def skupina_set(conn, admin_uid, chat_id, actor, povolene=None, prilohy_von=None, poznamka=None, **polia):
    """Akcia skupina_set: pravidlá skupiny (mení len uvedené polia) + audit. Od kroku 8b zápis robí skupiny.skupina_nastav (aj nové polia)."""
    from src.modules import skupiny
    return skupiny.skupina_nastav(conn, admin_uid, chat_id, actor, povolene=povolene, prilohy_von=prilohy_von, poznamka=poznamka, **polia)


def clen_pridaj(conn, admin_uid, chat_id, osoba_id, actor, rola=None, poznamka=None):
    """Akcia skupina_clen_add: priradí existujúcu osobu k skupine (už priradenej osobe upraví rolu / poznámku) + audit."""
    from src.modules import audit
    cid, g = skupina_alebo_chyba(conn, chat_id)
    _zapis_mozny(conn, "skupina_clenovia")
    o = komunikacia._osoba_or_error(conn, osoba_id)
    r = conn.execute("SELECT rola, poznamka FROM skupina_clenovia WHERE chat_id=? AND osoba_id=?", (cid, o["id"])).fetchone()
    nr = _text(rola, "rola") if rola is not None else ((r["rola"] or "") if r else "")
    npz = _text(poznamka, "poznamka") if poznamka is not None else ((r["poznamka"] or "") if r else "")
    zmenene = not r or (r["rola"] or "") != nr or (r["poznamka"] or "") != npz
    if zmenene:
        conn.execute("INSERT INTO skupina_clenovia(chat_id, osoba_id, rola, poznamka, created_at) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(chat_id, osoba_id) DO UPDATE SET rola=excluded.rola, poznamka=excluded.poznamka", (cid, o["id"], nr or None, npz or None, _now()))
        audit.log(conn, admin_uid, actor, AUDIT_ADD, cid, None, ok=True,
                  detail=Txi("{1}: {2} {3}, rola {4}", **{"1": str(g.get('name') or '')[:120], "2": o['meno'], "3": Txi('upravený') if r else Txi('pridaný'), "4": nr or '-'}))
    return {"chat_id": cid, "osoba_id": o["id"], "meno": o["meno"], "rola": nr, "poznamka": npz, "zmenene": zmenene}


def clen_odober(conn, admin_uid, chat_id, osoba_id, actor):
    """Akcia skupina_clen_del: zruší priradenie osoby k skupine + audit. Skupina nemusí už byť v nastaveniach bota (upratanie po zrušenej skupine)."""
    from src.modules import audit
    cid, oid = str(chat_id if chat_id is not None else "").strip(), str(osoba_id or "").strip()
    _zapis_mozny(conn, "skupina_clenovia")
    if not conn.execute("DELETE FROM skupina_clenovia WHERE chat_id=? AND osoba_id=?", (cid, oid)).rowcount:
        raise ValueError(Tx("osoba nie je k tejto skupine priradená"))
    o = komunikacia.osoba_get(conn, oid)
    audit.log(conn, admin_uid, actor, AUDIT_DEL, cid, None, ok=True,
              detail=Txi("{1}: {2} odobraný", **{"1": str((_groups(conn)[0].get(cid) or {}).get('name') or '')[:120] or kratke(cid), "2": (o or {}).get('meno') or oid}))
    return {"chat_id": cid, "osoba_id": oid, "zmenene": True}
