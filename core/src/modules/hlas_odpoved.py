"""K3 – hlasová odpoveď (19. 11. 2026, plans/plan-komunikacia-nadradena-kanalom-v1-2026-11-18.md krok K3, N4; záznam
plans/plan-komunikacia-K3-hlas-implementacia-v1-2026-11-19.md).

Pravidlo služby (AI o ňom nerozhoduje): ak POSLEDNÁ správa osoby, na ktorú sa odpovedá, prišla ako hlasová správa, odpoveď ide textom AJ hlasom.
Text sa nikdy nevynecháva; hlas ide až PO úspešnom odoslaní textu a jeho zlyhanie textovú odpoveď neruší. Platí len pre osobu, ktorá má na karte
zapnuté „Posielanie príloh“ a typ prílohy „Zvuk“ v smere von (src/modules/prilohy_typy.py). Rovnako pre všetky texty osobe (odpoveď, pevné
potvrdenia, výsledok prieskumu) a pre kanály, ktoré zvuk vedia: Telegram (hlasová správa, sendVoice) a e-mail (ten istý .ogg ako príloha
krátkej nadväzujúcej odpovede). Chat v aplikácii hlasový vstup nemá a jeho prílohy zvuk neprijímajú – hlas sa tam neposiela.

  forma_telegram(m)                    forma prijatej Telegram správy: hlas | text | priloha (ukladá sa do msg_messages.meta.forma pri príjme)
  posledny_vstup(conn, uid, cid, …)    posledná správa osoby v prípade → {kanal, ref, forma, vstup}
  rozhodni(conn, uid, cid, …)          → {treba, dovod, kanal, ref, vstup, osoba_id}
  text_na_citanie(text)                → (text bez podpisu, odkazov, tabuliek a značiek; skrátené áno / nie)
  vyrob(conn, text, hlas=None)         zavolá nástroj inštalácie (nastavenia hlas.nastroj + hlas.python) → {ok, subor, rel, nazov, sekundy, …};
                                       hlas osoby z karty (src/modules/hlas_hlasy.py, 19. 11. 2026) ide nástroju ako `--hlas <kľúč>`
  po_texte(uid, cid, text, actor, …)   rozhodnutie + výroba + odoslanie kanálom prípadu cez poistku + záznam; NIKDY výnimka
  priznak(uid, name, args, res, actor) príznak `hlas: {treba, dovod, akcia}` do výsledku akcií centrály (auto_send, send_reply, tg_send, msg_send)
  over_akciu / akcia                   akcia centrály `hlas_odpoved {navrh | case_id, text}` (src/ai/actions_auto.py)
Záznam (audit, cieľ = prípad): hlas_odoslany (kanal, hlas, sekundy, znakov, skratene, vstup, otlacok, ref) / hlas_nevyrobeny (dovod) /
hlas_neodoslany (dovod). Keď sa pravidlo neuplatní (správa nebola hlasová, zvuk nie je povolený), nezapisuje sa nič.
Súbory hlasu: data/tg_media/hlas_von/ (odtiaľ smie ísť príloha do Telegramu); staršie než DNI dní sa mažú pri každej výrobe.
Nástroj je údaj inštalácie – v produkte sú obe nastavenia prázdne (= len text + záznam hlas_nevyrobeny)."""
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
import unicodedata

from src.store import db
from src.modules import audit, komunikacia, prilohy_typy
from src.i18n import Tx, Txi, Tx_

KEY_NASTROJ, KEY_PYTHON = "hlas.nastroj", "hlas.python"
FORMA_HLAS, FORMA_TEXT, FORMA_PRILOHA = "hlas", "text", "priloha"
FORMY = (FORMA_TEXT, FORMA_HLAS, FORMA_PRILOHA)
ZNACKA_PREPISU = Tx_("🎤 [hlasová správa – prepis]")   # text, ktorým príjem označuje prepis (tg_kanal_prijem); tu len pre staré záznamy bez meta.forma
KANALY = ("tg", "email")                 # kanály, ktoré hlasovú odpoveď vedia poslať
MAX_ZNAKOV = 1800                        # pod hranicou nástroja (2000 znakov po očistení)
ZAVER = Tx_("Celé znenie je v texte správy.")
STROP_S = 120                            # časový strop jedného volania nástroja
PRIECINOK = "data/tg_media/hlas_von"     # vzhľadom na priečinok aplikácie; musí ležať v messages_tg.MEDIA_DIRS
DNI = 7                                  # ako dlho ostávajú vyrobené súbory na disku
POPIS_TG = Tx_("🔊 Hlasová verzia odpovede")
TEXT_EMAIL = Tx_("Hlasová verzia predošlej odpovede je v prílohe.")
NAZOV_PRILOHY = "hlasova-odpoved.ogg"
EMAIL_TEXT_MAX = 80                      # e-mail so zvukovou prílohou a najviac toľkými znakmi textu = hlasová správa
ZVUK_PRIPONY = (".ogg", ".oga", ".opus", ".mp3", ".m4a", ".wav", ".aac", ".amr")
AUDIT_ODOSLANY, AUDIT_NEVYROBENY, AUDIT_NEODOSLANY = "hlas_odoslany", "hlas_nevyrobeny", "hlas_neodoslany"
AKTERI = ("claude-auto", "claude", "sluzba-auto")   # centrála (režim AUTO, po súhlase správcu) a služba sama
SLUZBA = "sluzba-auto"

_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_MD_ODKAZ = re.compile(r"\[([^\]]*)\]\((?:[^)]*)\)")
_VETA = re.compile(r"(?<=[.!?…])\s+")


# ── forma vstupu ─────────────────────────────────────────────────────────────
def forma_telegram(m):
    """Prijatá správa Bot API → hlas (hlasová správa; zvukový súbor bez sprievodného textu) | priloha | text."""
    if isinstance(m.get("voice"), dict):
        return FORMA_HLAS
    text = str(m.get("text") or m.get("caption") or "").strip()
    if isinstance(m.get("audio"), dict) and not text:
        return FORMA_HLAS
    if any(m.get(k) for k in ("audio", "photo", "video", "video_note", "animation", "document")):
        return FORMA_PRILOHA
    return FORMA_TEXT


def _meta(raw):
    try:
        d = json.loads(raw or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def _vstup_tg(conn, uid, cid):
    r = conn.execute("SELECT x.id, x.body, x.meta FROM msg_messages x JOIN msg_threads t ON t.id=x.thread_id "
                     "WHERE t.case_owner_user_id=? AND t.case_id=? AND x.kind='telegram' AND x.direction='in' AND x.deleted_at IS NULL "
                     "ORDER BY x.id DESC LIMIT 1", (int(uid), cid)).fetchone()
    if not r:
        return FORMA_TEXT, None
    forma = _meta(r["meta"]).get("forma")
    if forma not in FORMY:   # záznam spred K3 alebo z mosta bez údaja: jediný údaj je označenie prepisu na začiatku riadka textu
        forma = FORMA_HLAS if any(x.startswith(ZNACKA_PREPISU) for x in str(r["body"] or "").splitlines()) else FORMA_TEXT
    return forma, f"msg:{r['id']}"


def _vstup_mail(conn, uid, rowid):
    """E-mail so zvukovou prílohou a (takmer) bez textu = hlasová správa. Rozhoduje sa len z príloh, ktoré sú už stiahnuté (tabuľka attachments)."""
    try:
        e = conn.execute("SELECT id, body, snippet FROM emails WHERE rowid=? AND user_id=?", (int(rowid), int(uid))).fetchone()
    except (TypeError, ValueError):
        e = None
    if not e:
        return FORMA_TEXT, None
    prilohy = [a for a in db.get_attachments(conn, e["id"], int(uid)) if not int(a["is_inline"] or 0)]
    zvuk = [a for a in prilohy if str(a["mime_type"] or "").lower().startswith("audio/")
            or os.path.splitext(str(a["filename"] or ""))[1].lower() in ZVUK_PRIPONY]
    text = re.sub(r"\s+", "", str(e["body"] or e["snippet"] or ""))
    forma = FORMA_HLAS if zvuk and len(text) <= EMAIL_TEXT_MAX else (FORMA_PRILOHA if prilohy else FORMA_TEXT)
    return forma, f"mail:{int(rowid)}"


def posledny_vstup(conn, user_id, case_id, kanal=None, ref=None):
    """Posledná správa osoby v prípade → {kanal, ref, forma, vstup, text_odisiel}. Bez `kanal` sa kanál a odkaz berú z časovej osi prípadu
    (auto_odpoved.casova_os – tá istá, z ktorej sa píše návrh). text_odisiel = po tejto správe je v časovej osi naša odpoveď."""
    uid, cid = int(user_id), str(case_id or "").strip().lower()
    from src.modules import auto_odpoved as ao
    os_ = ao.casova_os(conn, uid, cid)
    posl = max([i for i, x in enumerate(os_) if x["smer"] == "in"], default=-1)
    if not kanal:
        if posl < 0:
            return {"kanal": None, "ref": None, "forma": FORMA_TEXT, "vstup": None, "text_odisiel": False}
        kanal, ref = os_[posl]["kanal"], os_[posl]["ref"]
    if kanal == "tg":
        forma, vstup = _vstup_tg(conn, uid, cid)
    elif kanal == "email":
        forma, vstup = _vstup_mail(conn, uid, ref)
    else:
        forma, vstup = FORMA_TEXT, None
    return {"kanal": kanal, "ref": ref, "forma": forma, "vstup": vstup,
            "text_odisiel": posl >= 0 and any(x["smer"] in ("out", "my") for x in os_[posl + 1:])}


def rozhodni(conn, user_id, case_id, kanal=None, ref=None):
    """Má ísť k textu aj hlas? → {treba, dovod, kanal, ref, vstup, osoba_id}. Jedno rozhodnutie pre službu aj centrálu a pre všetky kanály."""
    uid, cid = int(user_id), str(case_id or "").strip().lower()
    v = posledny_vstup(conn, uid, cid, kanal, ref)
    out = {"treba": False, "kanal": v["kanal"], "ref": v["ref"], "vstup": v["vstup"], "text_odisiel": v["text_odisiel"], "osoba_id": None}
    if v["forma"] != FORMA_HLAS:
        return {**out, "dovod": Tx("posledná správa osoby nebola hlasová")}
    if v["kanal"] not in KANALY:
        return {**out, "dovod": Tx("kanál {1} hlasovú správu neposiela", **{"1": v['kanal']})}
    o = komunikacia.osoba_for_case(conn, uid, cid)
    if not o:
        return {**out, "dovod": Tx("prípad nemá osobu (karta osoby)")}
    out["osoba_id"] = o["id"]
    if not int(komunikacia.opravnenia(conn, o).get("media_odoslanie") or 0):
        return {**out, "dovod": Tx("osoba má vypnuté posielanie príloh (karta osoby)")}
    if not prilohy_typy.povolenia(conn, o["id"])["von"]["zvuk"]["povolene"]:
        return {**out, "dovod": Tx("osoba nemá povolený typ prílohy Zvuk v smere von (karta osoby)")}
    return {**out, "treba": True, "dovod": Tx("posledná správa osoby bola hlasová a zvuk má povolený")}


# ── text na prečítanie ───────────────────────────────────────────────────────
def _bez_znaciek(s):
    """Obrázkové znaky (emoji), značky formátovania a riadiace znaky preč – čítačka by ich vyslovila alebo sa na nich zasekla."""
    s = "".join(c for c in s if unicodedata.category(c) not in ("So", "Sk", "Cs", "Co", "Cn", "Cf") and c not in "️‍")
    return re.sub(r"[*_#`>~|⟪⟫]+", " ", s)


def text_na_citanie(text, max_znakov=MAX_ZNAKOV):
    """Text odpovede → (text na prečítanie, skrátené). Preč ide všetko od riadku asistenta / oddeľovača podpisu, bloky kódu, tabuľky, odkazy
    a značky. Dlhší text sa skráti na úvodné CELÉ vety + veta ZAVER (nie useknutie v strede vety)."""
    from src.modules import auto_odpoved as ao
    t = str(text or "").replace("\r", "")
    for hranica in (*(x for r in ao.riadky_asistenta() for x in (r, r.split(",")[0])), "\n-- \n", "\n--\n"):   # podpis a riadok asistenta sa nečítajú
        if hranica in t:
            t = t.split(hranica, 1)[0]
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    riadky = []
    for r in t.split("\n"):
        r = r.strip()
        if not r or r.count("|") >= 2 or re.fullmatch(r"[-=*_·•\s]{3,}", r):   # tabuľka, oddeľovacia čiara
            continue
        mal_odkaz = bool(_URL.search(r) or _MD_ODKAZ.search(r))
        r = _URL.sub(" ", _MD_ODKAZ.sub(r"\1", r))
        r = re.sub(r"^\s*(?:[-–•*]+|\d+[.)])\s+", "", _bez_znaciek(r))
        r = re.sub(r"\s+([,.;:!?…])", r"\1", " ".join(r.split())).strip(" -–:")
        if not r or (mal_odkaz and len(re.findall(r"[^\W\d_]", r)) < 15):   # riadok, z ktorého po odstránení odkazu nič neostalo
            continue
        riadky.append(r if r[-1] in ".!?…:;," else r + ".")
    cisty = " ".join(riadky).strip()
    if len(cisty) <= max_znakov:
        return cisty, False
    zaver = Txi(ZAVER)                                   # veta, ktorú hlas dopovie osobe → jazyk inštalácie
    volne, von = max_znakov - len(zaver) - 1, []
    for veta in _VETA.split(cisty):
        if len(" ".join(von + [veta])) > volne:
            break
        von.append(veta)
    if not von:   # už prvá veta je dlhšia než hranica: reže sa na hranici slova, nikdy v strede slova
        prva = cisty[:max(1, volne - 1)]
        von = [(prva[:prva.rfind(" ")] if " " in prva else prva).rstrip(" ,;:-–") + "…"]
    return " ".join(von) + " " + zaver, True


# ── výroba hlasu ─────────────────────────────────────────────────────────────
def priecinok():
    return os.path.realpath(os.path.join(db.BASE_DIR, PRIECINOK))


def subor(nazov):
    """Názov vyrobeného súboru → skutočná cesta v priečinku hlasu | None (cudzia cesta, iná prípona, súbor neexistuje)."""
    nazov = str(nazov or "")
    p = os.path.realpath(os.path.join(priecinok(), nazov))
    if nazov != os.path.basename(nazov) or not nazov.endswith(".ogg") or not p.startswith(priecinok() + os.sep) or not os.path.isfile(p):
        return None
    return p


def nastavenie(conn):
    """(nástroj, interpreter, None) | (None, None, dôvod). Obe hodnoty sú nastavenie inštalácie; prázdne = hlas sa nevyrába."""
    nastroj = str(db.get_setting(conn, KEY_NASTROJ, 1) or "").strip()
    python = str(db.get_setting(conn, KEY_PYTHON, 1) or "").strip()
    if not nastroj or not python:
        return None, None, Tx("výroba hlasu nie je nastavená (nastavenia {KEY_NASTROJ} a {KEY_PYTHON})", KEY_NASTROJ=KEY_NASTROJ, KEY_PYTHON=KEY_PYTHON)
    for cesta, co in ((nastroj, Tx("nástroj na výrobu hlasu")), (python, Tx("interpreter nástroja"))):
        if not os.path.isabs(cesta) or not os.path.isfile(cesta):
            return None, None, Tx("{co} neexistuje ({os.path.basename(cesta)})", co=co, **{"os.path.basename(cesta)": os.path.basename(cesta)})
    return nastroj, python, None


def _uprac():
    """Vyrobené súbory staršie než DNI dní preč (priečinok nesmie rásť bez hranice)."""
    d = priecinok()
    if not os.path.isdir(d):
        return 0
    n = 0
    for meno in os.listdir(d):
        p = os.path.join(d, meno)
        try:
            if meno.endswith(".ogg") and os.path.isfile(p) and time.time() - os.path.getmtime(p) > DNI * 86400:
                os.unlink(p)
                n += 1
        except OSError:
            pass
    return n


def _prostredie():
    """Prostredie volania nástroja: knižnice nástroja sú v používateľskom priečinku – nič, čo by ho vyplo alebo podstrčilo iné moduly."""
    return {k: v for k, v in os.environ.items() if k not in ("PYTHONNOUSERSITE", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")}


def vyrob(conn, text, hlas=None):
    """Text odpovede → súbor OGG/Opus v priečinku hlasu. → {ok: True, subor, rel, nazov, sekundy, velkost, znakov, skratene} | {ok: False, dovod}.
    Nikdy výnimka. Nástroj sa volá ako samostatný proces (bez prepínačov -I / -s), text ide štandardným vstupom, čas je obmedzený STROP_S.
    `hlas` = kľúč zo zoznamu hlasov inštalácie (src/modules/hlas_hlasy.py) → nástroj dostane `--hlas <kľúč>`; bez neho rozhoduje nástroj
    (predvolený hlas inštalácie). Hlas mimo zoznamu sa nepoužije a nenahradí iným."""
    try:
        nastroj, python, chyba = nastavenie(conn)
        if chyba:
            return {"ok": False, "dovod": chyba}
        if hlas is not None:
            from src.modules import hlas_hlasy
            if not hlas_hlasy.platny_kluc(hlas) or not hlas_hlasy.najdi(hlas):
                return {"ok": False, "dovod": Tx("hlas nie je v zozname hlasov inštalácie (nastavenie hlas.hlasy)")}
        cisty, skratene = text_na_citanie(text)
        if len(re.findall(r"[^\W\d_]", cisty)) < 2:
            return {"ok": False, "dovod": Tx("po očistení neostal text na prečítanie")}
        d = priecinok()
        os.makedirs(d, mode=0o700, exist_ok=True)
        _uprac()
        nazov = f"hlas-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}.ogg"
        cesta = os.path.join(d, nazov)
        try:
            p = subprocess.run([python, nastroj, "-", "--von", cesta, "--json", *(["--hlas", hlas] if hlas else [])], input=cisty, capture_output=True, text=True,
                               timeout=STROP_S, cwd=os.path.dirname(nastroj), env=_prostredie())
        except subprocess.TimeoutExpired:
            _zmaz(cesta)
            return {"ok": False, "dovod": Tx("nástroj neodpovedal do {STROP_S} s", STROP_S=STROP_S)}
        except OSError as e:
            return {"ok": False, "dovod": Tx("nástroj sa nedal spustiť ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})}
        if p.returncode != 0:
            _zmaz(cesta)
            riadok = next((x.strip() for x in reversed((p.stderr or "").splitlines()) if x.strip()), "")
            return {"ok": False, "dovod": Tx("nástroj skončil s kódom {p.returncode}: {1}", **{"p.returncode": p.returncode, "1": riadok[:200] or Tx('bez hlásenia')})}
        if not os.path.isfile(cesta) or not os.path.getsize(cesta) or prilohy_typy.typ_suboru(cesta) != "zvuk":
            _zmaz(cesta)
            return {"ok": False, "dovod": Tx("nástroj nevyrobil platný zvukový súbor")}
        os.chmod(cesta, 0o600)
        udaje = next((x for x in (_json(r) for r in reversed((p.stdout or "").splitlines())) if x), {})
        try:
            sekundy = round(float(udaje.get("sekundy") or 0), 1)
        except (TypeError, ValueError):
            sekundy = 0.0
        return {"ok": True, "subor": cesta, "rel": os.path.relpath(cesta, os.path.realpath(db.BASE_DIR)), "nazov": nazov, "sekundy": sekundy,
                "velkost": os.path.getsize(cesta), "znakov": len(cisty), "skratene": skratene}
    except Exception as e:   # noqa: BLE001 – výroba hlasu nesmie nikdy zhodiť odpoveď
        return {"ok": False, "dovod": Tx("výroba hlasu zlyhala ({type(e).__name__}: {str(e)[:120]})", **{"type(e).__name__": type(e).__name__, "str(e)[:120]": str(e)[:120]})}


def _json(riadok):
    try:
        d = json.loads(riadok)
        return d if isinstance(d, dict) else None
    except (TypeError, ValueError):
        return None


def _zmaz(cesta):
    try:
        os.unlink(cesta)
    except OSError:
        pass


# ── odoslanie ────────────────────────────────────────────────────────────────
def _odosli(uid, r, v, actor, popis=None, hlas=True):
    """Vyrobený hlas kanálom prípadu TOU ISTOU akciou a poistkou ako každá iná príloha (tg_send s prílohou / send_reply s prílohou;
    kontrola pri návrhu aj vykonaní: poistka komunikácie, posielanie príloh, typ a veľkosť podľa karty osoby) → (True, ref) | (False, dôvod).
    `popis` a `hlas=False` používa skúška hlasu z karty osoby (hlas_hlasy.skuska): samostatná správa, ktorá sa do denného limitu počíta."""
    from src.ai import orchestrator as orch
    from src.modules import auto_odpoved as ao
    cid = r["case_id"]
    popis = Txi(POPIS_TG) if popis is None else popis    # popis správy odchádza osobe → jazyk inštalácie (krok 4c: predvolená hodnota sa prekladá až tu)
    if r["kanal"] == "tg":
        conn = db.get_conn()
        try:
            if (db.get_setting(conn, "tg_kanal.enabled", 1) or "0").strip() != "1":
                return False, Tx("kanál osobného bota je vypnutý – hlasovú správu vie doručiť len on")
        finally:
            conn.close()
        akcia, uargs, navyse = "tg_send", {"case_id": cid, "text": popis, "media": v["rel"]}, ({"_hlas": True} if hlas else {})
    elif r["kanal"] == "email":
        akcia, navyse = "send_reply", {"_vybavene": False, **({"_hlas": True} if hlas else {})}   # _hlas: príznak odoslania (Výsledky krok 1); stav mailu určila textová odpoveď – príloha s hlasom ho nemení
        uargs = {"rowid": int(r["ref"]), "body": Txi(TEXT_EMAIL) + "\n\n" + ao.riadok_asistent(), "attach": [{"hlas": v["nazov"]}]}
    else:
        return False, Tx("kanál {1} hlasovú správu neposiela", **{"1": r['kanal']})
    conn = db.get_conn()
    try:
        for stage in ("navrh", "vykonanie"):
            ok, err = orch._validate_write_args(akcia, uargs, conn, uid, actor=actor, stage=stage)
            if not ok:
                conn.commit()
                return False, err
        conn.commit()
    finally:
        conn.close()
    spec = orch.ALLOWED_ACTIONS[akcia]
    args = {**uargs, **navyse}
    res = spec["exec"](uid, args, actor) if spec.get("actor_arg") else spec["exec"](uid, args)
    if not (isinstance(res, dict) and res.get("ok")):
        return False, (res or {}).get("error") or Tx("odoslanie zlyhalo")
    return True, (f"tgout:{(res.get('result') or {}).get('outbox_id')}" if r["kanal"] == "tg" else str(res.get("message_id")))


def _cisty(v, n=300):
    if isinstance(v, (int, float)) and not isinstance(v, bool):   # číslo 0 je údaj (napr. skratene=0), nie chýbajúca hodnota
        return str(v)
    return " ".join(str(v or "").split())[:n] or "-"


def _zaznam(uid, cid, actor, akcia, ok, **polia):
    conn = db.get_conn()
    try:
        audit.log(conn, int(uid), actor, akcia, cid, None, ok=ok, detail=" ".join(f"{k}={_cisty(x)}" for k, x in polia.items()) + " ")
        conn.commit()
    finally:
        conn.close()


def _uz_odoslany(conn, uid, cid, vstup, otlacok):
    return conn.execute("SELECT 1 FROM audit_log WHERE user_id=? AND action=? AND target=? AND detail LIKE ? AND detail LIKE ? LIMIT 1",
                        (int(uid), AUDIT_ODOSLANY, cid, f"% vstup={vstup} %", f"% otlacok={otlacok} %")).fetchone() is not None


def po_texte(user_id, case_id, text, actor, kanal=None, ref=None, navrh=None, over_text=False):
    """Volá sa PO úspešnom odoslaní textu osobe: rozhodnutie → výroba → odoslanie kanálom prípadu → záznam.
    → {stav: netreba | odoslany | nevyrobeny | neodoslany, dovod, kanal, sekundy?, ref?}. Nikdy výnimka – text už odišiel a nesmie sa nič pokaziť.
    over_text=True (akcia centrály): navyše sa overí, že textová odpoveď po správe osoby naozaj odišla."""
    uid, cid = int(user_id), str(case_id or "").strip().lower()
    try:
        conn = db.get_conn()
        try:
            r = rozhodni(conn, uid, cid, kanal, ref)
            otlacok = hashlib.sha1(str(text or "").encode("utf-8")).hexdigest()[:10]
            if r["treba"] and over_text and not r["text_odisiel"]:
                r = {**r, "treba": False, "dovod": Tx("textová odpoveď na hlasovú správu ešte neodišla – hlas sa posiela až po texte")}
            if r["treba"] and _uz_odoslany(conn, uid, cid, r["vstup"], otlacok):
                r = {**r, "treba": False, "dovod": Tx("hlas k tomuto textu a tejto správe osoby už odišiel")}
            if not r["treba"]:
                return {"stav": "netreba", "dovod": r["dovod"], "kanal": r["kanal"]}
            from src.modules import hlas_hlasy   # hlas podľa osoby (19. 11. 2026): výber z karty osoby; hlas mimo zoznamu = len text + záznam
            h = hlas_hlasy.hlas_osoby(conn, r["osoba_id"])
            v = {"ok": False, "dovod": h["chyba"]} if h["chyba"] else vyrob(conn, text, hlas=h["kluc"])
        finally:
            conn.close()
        spolocne = {"kanal": r["kanal"], "navrh": navrh or "-", "vstup": r["vstup"], "hlas": h["kluc"] or "predvoleny"}
        if not v["ok"]:
            _zaznam(uid, cid, actor, AUDIT_NEVYROBENY, False, **spolocne, dovod=v["dovod"])
            return {"stav": "nevyrobeny", "dovod": v["dovod"], "kanal": r["kanal"]}
        ok, ref_alebo_dovod = _odosli(uid, {**r, "case_id": cid}, v, actor)
        if not ok:
            _zmaz(v["subor"])
            _zaznam(uid, cid, actor, AUDIT_NEODOSLANY, False, **spolocne, dovod=ref_alebo_dovod)
            return {"stav": "neodoslany", "dovod": str(ref_alebo_dovod), "kanal": r["kanal"]}
        _zaznam(uid, cid, actor, AUDIT_ODOSLANY, True, **spolocne, sekundy=v["sekundy"], znakov=v["znakov"], skratene=int(v["skratene"]),
                otlacok=otlacok, ref=ref_alebo_dovod)
        return {"stav": "odoslany", "dovod": "", "kanal": r["kanal"], "sekundy": v["sekundy"], "skratene": v["skratene"], "ref": str(ref_alebo_dovod)}
    except Exception as e:   # noqa: BLE001 – hlas je doplnok; chyba sa zapíše a text ostáva odoslaný
        dovod = Tx("výnimka {type(e).__name__}: {str(e)[:150]}", **{"type(e).__name__": type(e).__name__, "str(e)[:150]": str(e)[:150]})
        print(f"⚠️ hlasová odpoveď {cid}: {dovod}", flush=True)
        try:
            _zaznam(uid, cid, actor, AUDIT_NEODOSLANY, False, kanal=kanal or "-", navrh=navrh or "-", dovod=dovod)
        except Exception:   # noqa: BLE001
            pass
        return {"stav": "neodoslany", "dovod": dovod, "kanal": kanal}


# ── cesta centrály: príznak vo výsledku akcie + akcia hlas_odpoved ───────────
def priznak(user_id, name, args, res, actor):
    """Po potvrdenej akcii odoslania (orchestrator.confirm_action) → {treba, dovod[, akcia, args]} | None (akcia sa hlasu netýka).
    Centrála pri `treba: true` zavolá akciu hlas_odpoved s uvedenými argumentmi (postup centrály pre signály)."""
    if name not in ("auto_send", "send_reply", "tg_send", "msg_send") or actor == SLUZBA or not isinstance(res, dict):
        return None
    try:
        if name == "msg_send":
            return {"treba": False, "dovod": Tx("chat v aplikácii hlasové správy neposiela")}
        uid = int(user_id)
        conn = db.get_conn()
        try:
            if name == "auto_send":
                if res.get("uz_odoslane"):
                    return {"treba": False, "dovod": Tx("text osobe odoslala služba – hlas k nemu rieši služba")}
                n = conn.execute("SELECT case_id, kanal, ref FROM auto_navrhy WHERE id=? AND user_id=?", (str(res.get("navrh") or ""), uid)).fetchone()
                if not n:
                    return {"treba": False, "dovod": Tx("návrh sa nenašiel")}
                r, ciel = rozhodni(conn, uid, n["case_id"], n["kanal"], n["ref"]), {"navrh": res.get("navrh"), "text": res.get("text") or ""}
            elif name == "tg_send":
                if (args.get("media") or "").strip():
                    return None   # správa s prílohou (aj samotná hlasová správa) – hlas sa k nej nepridáva
                r, ciel = rozhodni(conn, uid, args.get("case_id"), "tg"), {"case_id": args.get("case_id"), "text": args.get("text") or ""}
            else:
                e = conn.execute("SELECT from_addr FROM emails WHERE rowid=? AND user_id=?", (int(args.get("rowid")), uid)).fetchone()
                komu = (args.get("to_addr") or "").strip().lower()
                if not e or (komu and komu != (e["from_addr"] or "").strip().lower()):
                    return {"treba": False, "dovod": Tx("odpoveď išla inému príjemcovi než osobe")}
                cid = komunikacia.case_id_for_kanal(conn, uid, "email", e["from_addr"])
                if not cid:
                    return {"treba": False, "dovod": Tx("odosielateľ nemá prípad")}
                r, ciel = rozhodni(conn, uid, cid, "email", args.get("rowid")), {"case_id": cid, "text": args.get("body") or ""}
        finally:
            conn.close()
        return {"treba": r["treba"], "dovod": r["dovod"], **({"akcia": "hlas_odpoved", "args": ciel} if r["treba"] else {})}
    except Exception as e:   # noqa: BLE001 – príznak nesmie pokaziť výsledok akcie, ktorá už prebehla
        return {"treba": False, "dovod": Tx("posúdenie hlasu zlyhalo ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})}


def _ciel(conn, user_id, args, actor):
    """Argumenty akcie hlas_odpoved → (case_id, kanal, ref, text, navrh). ValueError = akcia sa nedá vykonať."""
    uid, token, cid = int(user_id), str(args.get("navrh") or "").strip(), str(args.get("case_id") or "").strip().lower()
    text = str(args.get("text") or "").strip()
    if bool(token) == bool(cid):
        raise ValueError(Tx("uveď práve jedno: navrh (token návrhu) alebo case_id (prípad)"))
    if token:
        from src.ai import actions_auto
        n = conn.execute("SELECT * FROM auto_navrhy WHERE id=? AND user_id=?", (token, uid)).fetchone()
        if not n:
            raise ValueError(Tx("návrh neexistuje"))
        if not n["odoslane"]:
            raise ValueError(Tx("text návrhu ešte neodišiel – najprv auto_send, hlas ide až po texte"))
        if text and actor == "claude-auto":
            raise ValueError(Tx("režim AUTO (claude-auto) nesmie meniť text návrhu – hlas číta text, ktorý odišiel"))
        if not text and actions_auto.treba_spravcu(n):
            raise ValueError(Tx("pri eskalácii, systémovej požiadavke a náleze štítu uveď text, ktorý osobe naozaj odišiel"))
        return n["case_id"], n["kanal"], n["ref"], text or (n["text"] or ""), token
    if not text:
        raise ValueError(Tx("pri case_id je povinný text – presne ten, ktorý osobe odišiel (bez podpisu)"))
    return cid, None, None, text, None


def over_akciu(conn, user_id, args, actor, stage):
    """Poistka akcie hlas_odpoved pri návrhu aj vykonaní → (ok, dôvod). Kanálová poistka (adresát, prílohy, typ a veľkosť) beží pri odoslaní
    nad skutočným súborom – tu sa overí pravidlo (hlas dnu + povolený zvuk), že text už odišiel a že výroba hlasu je nastavená."""
    if actor not in AKTERI:
        return False, Tx("hlas_odpoved je len pre centrálu (actor claude-auto alebo claude)")
    try:
        cid, kanal, ref, _text, _navrh = _ciel(conn, user_id, args, actor)
    except ValueError as e:
        return False, str(e)
    r = rozhodni(conn, user_id, cid, kanal, ref)
    if not r["treba"]:
        return False, Tx("hlas sa neposiela: ") + r["dovod"]
    if not r["text_odisiel"]:
        return False, Tx("textová odpoveď na hlasovú správu ešte neodišla – hlas sa posiela až po texte")
    from src.modules import hlas_hlasy
    chyba = nastavenie(conn)[2] or hlas_hlasy.hlas_osoby(conn, r["osoba_id"])["chyba"]
    return (False, chyba) if chyba else (True, None)


def akcia(user_id, args, actor):
    """Vykonanie akcie hlas_odpoved (po potvrdení tokenom) → {ok, stav, kanal, sekundy, ref} | {ok: False, error}."""
    conn = db.get_conn()
    try:
        cid, kanal, ref, text, navrh = _ciel(conn, user_id, args, actor)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()
    r = po_texte(user_id, cid, text, actor, kanal=kanal, ref=ref, navrh=navrh, over_text=True)
    if r["stav"] != "odoslany":
        return {"ok": False, "error": Tx("hlas {1}: {2}", **{"1": r['stav'], "2": r['dovod']})}
    return {"ok": True, "case_id": cid, **r}


def stav_pre_kartu(conn):
    """Údaj pre kartu osoby v prehliadači: pravidlo platí (služba ho vie) a či je výroba hlasu v inštalácii nastavená."""
    chyba = nastavenie(conn)[2]
    return {"pravidlo": True, "nastaveny": not chyba, "dovod": chyba or ""}
