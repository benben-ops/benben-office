"""Výsledky, krok 1 (19. 11. 2026): udalosti záznamu udalostí (audit_log), ktoré sa dovtedy nezapisovali a spätne sa zistiť nedajú.

Tri udalosti – všetky BEZ textu, adries a predmetov (len identifikátory a príznaky):
  navrh_vznik        vznikol (alebo bol prepísaný) návrh odpovede v Navrhnutých odpovediach (tabuľka reply_drafts)
                     target = id návrhu · detail „zdroj=<button|mailchat|assistant|preskumat|automation|…> kto=<clovek|sluzba|automatika|nezname> prepis=<0|1>“
  navrh_uprava       uložená úprava otvoreného návrhu, pri ktorej sa naozaj niečo zmenilo
                     target = id návrhu · detail „telo=<0|1> predmet=<0|1> komu=<0|1>“
  odoslanie_priznak  odišla správa (e-mail, Telegram, správa v Správach)
                     target = číslo mailu / prípad / vlákno · detail „kanal=<email|tg|chat> druh=<odpoved|preposlanie|nezname>
                     text=<bez_upravy|upravene|vlastne|nezname> navrh=<id návrhu alebo -> hlas=<0|1>“

Čo znamená príznak textu:
  bez_upravy   odišiel text uloženého návrhu tak, ako vznikol
  upravene     odišiel návrh, ktorého text človek (alebo centrála) pred odoslaním zmenil
  vlastne      odoslaný text nevychádza zo žiadneho uloženého návrhu
  nezname      nedá sa presne zistiť (návrh vznikol pred zavedením týchto udalostí, alebo volajúci neuviedol, kto odosiela) – nikdy odhad
Porovnanie textov prebieha len v pamäti; do záznamu ide iba výsledok.

Kto vykonal, hovorí stĺpec actor (ako v celom zázname udalostí); `kto` v detaile je jeho zhrnutie do troch skupín.
Žiadna funkcia tohto modulu nevyhodí výnimku – chyba zápisu sa vypíše do logu služby a odoslanie / uloženie pokračuje.
Commit robí volajúci spolu so svojou zmenou.
"""
from src.modules import audit

NAVRH_VZNIK, NAVRH_UPRAVA, ODOSLANIE = "navrh_vznik", "navrh_uprava", "odoslanie_priznak"
BEZ_UPRAVY, UPRAVENE, VLASTNE, NEZNAME = "bez_upravy", "upravene", "vlastne", "nezname"
TEXTY = (BEZ_UPRAVY, UPRAVENE, VLASTNE, NEZNAME)
ODPOVED, PREPOSLANIE = "odpoved", "preposlanie"
DRUHY = (ODPOVED, PREPOSLANIE, NEZNAME)
KANALY = ("email", "tg", "chat")
CLOVEK, SLUZBA, AUTOMATIKA = "clovek", "sluzba", "automatika"

LUDIA = ("ui", "chat", "telegram")                 # človek z obrazovky, z okna asistenta (akciu potvrdil sám), zo svojho Telegramu
SLUZBY = ("sluzba-auto",)                          # služba sama
ZDROJ_AKTER = {"button": "ui", "mailchat": "ui", "preskumat": "sluzba-auto", "automation": "automation"}   # kto návrh vyžiadal, keď ho volajúci neuvedie


def kto(actor):
    a = str(actor or "").strip().lower()
    if not a or a == NEZNAME:
        return NEZNAME
    return CLOVEK if a in LUDIA else SLUZBA if a in SLUZBY else AUTOMATIKA


def _log(co, e):
    try:
        print(f"⚠️ výsledky: udalosť {co} sa nezapísala ({type(e).__name__}: {str(e)[:100]})", flush=True)
    except Exception:   # noqa: BLE001
        pass


def _rovnaky(a, b):
    """Porovnanie dvoch textov v pamäti (konce riadkov a okrajové medzery nerozhodujú)."""
    n = lambda t: str(t or "").replace("\r\n", "\n").replace("\r", "\n").strip()   # noqa: E731
    return n(a) == n(b)


# ── vznik a úprava návrhu ────────────────────────────────────────────────────
def navrh_vznik(conn, user_id, draft_id, zdroj, actor=None, prepis=False):
    try:
        z = "".join(c for c in str(zdroj or "").lower() if c.isalnum() or c in "_-")[:30] or NEZNAME
        a = (str(actor).strip().lower() if actor else None) or ZDROJ_AKTER.get(z) or NEZNAME
        audit.log(conn, user_id, a, NAVRH_VZNIK, draft_id, None, ok=True, detail=f"zdroj={z} kto={kto(a)} prepis={1 if prepis else 0}")
    except Exception as e:   # noqa: BLE001
        _log(NAVRH_VZNIK, e)


def navrh_uprava(conn, user_id, draft_id, stary, novy, actor="ui"):
    """stary / novy = (komu, predmet, telo) pred uložením a po ňom; udalosť vznikne, len keď sa niečo zmenilo."""
    try:
        komu = str(stary[0] or "").strip().lower() != str(novy[0] or "").strip().lower()
        predmet = str(stary[1] or "").strip() != str(novy[1] or "").strip()
        telo = not _rovnaky(stary[2], novy[2])
        if komu or predmet or telo:
            audit.log(conn, user_id, actor or NEZNAME, NAVRH_UPRAVA, draft_id, None, ok=True, detail=f"telo={int(telo)} predmet={int(predmet)} komu={int(komu)}")
    except Exception as e:   # noqa: BLE001
        _log(NAVRH_UPRAVA, e)


def stav_navrhu(conn, user_id, draft_id):
    """bez_upravy | upravene | nezname podľa udalostí návrhu: úprava textu po poslednom vzniku (prepise) = upravene; známy vznik bez
    úpravy = bez_upravy; návrh bez udalosti vzniku (vznikol pred zavedením) a bez zaznamenanej úpravy = nezname."""
    try:
        v = conn.execute("SELECT MAX(id) FROM audit_log WHERE user_id=? AND action=? AND target=?", (user_id, NAVRH_VZNIK, str(draft_id))).fetchone()[0]
        u = conn.execute("SELECT 1 FROM audit_log WHERE user_id=? AND action=? AND target=? AND id>? AND detail LIKE 'telo=1 %' LIMIT 1",
                         (user_id, NAVRH_UPRAVA, str(draft_id), v or 0)).fetchone()
        return UPRAVENE if u else BEZ_UPRAVY if v else NEZNAME
    except Exception as e:   # noqa: BLE001
        _log("stav návrhu", e)
        return NEZNAME


def text_odpovede(conn, user_id, email_id, body, actor):
    """Príznak textu odpovede odosielanej mimo priečinka Navrhnuté → (príznak, id návrhu | None). Volať PRED uzavretím návrhov mailu.
    K mailu nie je otvorený návrh → vlastne. Odosielaný text = text otvoreného návrhu → stav návrhu. Text sa líši: z obrazovky (actor ui)
    sa odpoveď dá odoslať len z poľa, ktoré naplnil práve vytvorený návrh → upravene; neuvedený odosielateľ → nezname; ostatní
    (asistent, centrála, automatika) píšu vlastný text → vlastne."""
    try:
        d = conn.execute("SELECT id, body FROM reply_drafts WHERE user_id=? AND email_id=? AND status='draft' ORDER BY created_ts DESC, rowid DESC LIMIT 1",
                         (user_id, email_id)).fetchone()
        if not d:
            return VLASTNE, None
        if _rovnaky(d["body"], body):
            return stav_navrhu(conn, user_id, d["id"]), d["id"]
        a = str(actor or "").strip().lower()
        if a == "ui":
            return UPRAVENE, d["id"]
        return (NEZNAME, d["id"]) if not a else (VLASTNE, None)
    except Exception as e:   # noqa: BLE001
        _log("príznak textu", e)
        return NEZNAME, None


# ── odoslanie ────────────────────────────────────────────────────────────────
def odoslanie(conn, user_id, actor, kanal, druh, text, target, navrh=None, hlas=False):
    try:
        nid = "".join(c for c in str(navrh or "") if c.isalnum() or c in "_-")[:60] or "-"   # identifikátor môže prísť v argumentoch akcie
        audit.log(conn, user_id, (str(actor).strip().lower() if actor else None) or NEZNAME, ODOSLANIE, target, None, ok=True,
                  detail=f"kanal={kanal if kanal in KANALY else NEZNAME} druh={druh if druh in DRUHY else NEZNAME} "
                         f"text={text if text in TEXTY else NEZNAME} navrh={nid} hlas={1 if hlas else 0}")
    except Exception as e:   # noqa: BLE001
        _log(ODOSLANIE, e)


def z_navrhu(priznak):
    """Príznak odovzdaný cez argumenty akcie (`_navrh`: {"id", "text"}) → (text, id návrhu); bez príznaku (vlastne, None)."""
    if isinstance(priznak, dict) and priznak.get("text") in TEXTY:
        return priznak["text"], priznak.get("id")
    return VLASTNE, None
