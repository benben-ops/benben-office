"""Výsledky, krok 2 (20. 11. 2026): zoznam ukazovateľov a ich výpočet za JEDEN miestny deň. Len počty – nikdy obsah správ, adresy,
mená ani úryvky. Text stĺpca `detail` sa číta iba v pamäti a iba na rozbor pevných príznakov (kanal=, text=, hlas=, prepis=, n=).

  spocitaj(conn, den) → {(user_id, kľúč): hodnota}    všetci používatelia naraz; user_id 0 = veci bez vlastníka; nuly sa nevracajú
  stav(conn, uid | None) → {kľúč: počet}              dnešný stav zásob (uid = jeden používateľ, None = celá inštalácia)
  hranice(den) → (od, do)                             miestny deň ako sekundy [od, do)

Časy sú v databáze v dvoch tvaroch: celé číslo sekúnd (audit_log.ts, emails.ts, group_automation_runs.ts, ai_dopyty.ts) a text
s časovým pásmom (tasks.created_at, mail_groups.created_at, msg_messages.created_at, automation_runs.started). Oba sa porovnávajú
ako sekundy s hranicami miestneho dňa – text sa prevedie strftime('%s', stĺpec); text sa s číslom nikdy neporovnáva priamo.

Komu vec patrí, hovorí user_id riadku (aj pri udalosti, ktorú vykonal automat). Kto ju vykonal, hovorí actor:
človek = vysledky_zapis.LUDIA (obrazovka, okno asistenta, vlastný Telegram), všetko ostatné = automat.

Zdroj ukazovateľa (ZDROJ) určuje, odkedy sa počíta: „zaklad“ = od prvého dňa súhrnu (záznam udalostí a tabuľky jadra); ostatné
zdroje pribudli neskôr a počítajú sa od svojho prvého zapísaného výskytu (src/modules/vysledky.py to ukáže poznámkou „od …“).
"""
import re
from collections import Counter
from datetime import datetime, timedelta

from src.modules import case_auto, vysledky_ai, vysledky_zapis as Z
from src.i18n import Tx

LUDIA = Z.LUDIA
MAIL_AKCIE = {"mark_read": "precitane", "delete": "zmazane", "archive": "archivovane", "done": "vybavene"}   # úkon nad jedným mailom → kľúč
PO_ODPOVEDI = "reply"      # actor označenia mailu po odoslaní odpovede – nepočíta sa (odpoveď je v odoslaných, kto ju poslal, z neho nevidno)
BEZ_VLASTNIKA = 0
ZAKLAD = "zaklad"

# kľúč → (zdroj, patrí: "osoba" = číslo používateľa | "system" = vec bez vlastníka, len pohľad Systém)
UKAZOVATELE = {
    "maily_clovek": (ZAKLAD, "osoba"), "maily_automat": (ZAKLAD, "osoba"), "maily_prijate": (ZAKLAD, "osoba"),
    **{f"posta_{a}_{k}": (ZAKLAD, "osoba") for a in MAIL_AKCIE.values() for k in ("clovek", "automat")},
    "navrhy_pouzivatel": ("navrh", "osoba"), "navrhy_auto": ("auto_navrh", "osoba"),
    "navrhy_prijate": ("priznak", "osoba"), "navrhy_upravene": ("priznak", "osoba"), "navrhy_zahodene": (ZAKLAD, "osoba"),
    "odoslane_clovek": ("priznak", "osoba"), "odoslane_hlas": ("priznak", "osoba"),
    **{f"odoslane_k_{k}": ("priznak", "osoba") for k in Z.KANALY},
    "odpovede_automat": ("auto_odpoved", "osoba"),
    "pripady_clovek": (ZAKLAD, "osoba"), "pripady_automat": (ZAKLAD, "osoba"), "kroky_automat": (ZAKLAD, "osoba"),
    "ulohy_ai": (ZAKLAD, "osoba"), "ulohy_rucne": (ZAKLAD, "osoba"),
    "skupiny_automatika": ("skupiny_auto", "osoba"), "skupiny_nove": (ZAKLAD, "osoba"),
    "pravidla_posty": ("pravidla", "osoba"), "pravidla_posty_chyby": ("pravidla", "osoba"),
    "spravy_email_dnu": (ZAKLAD, "osoba"), "spravy_email_von": (ZAKLAD, "osoba"),
    "spravy_tg_dnu": (ZAKLAD, "osoba"), "spravy_tg_von": (ZAKLAD, "osoba"),
    "hlasove": ("hlas", "osoba"), "tg_chyby": (ZAKLAD, "osoba"),
    "aktivny": (ZAKLAD, "osoba"),                       # 1 = používateľ mal v ten deň aspoň jednu udalosť z obrazovky; nikdy sa nesčíta
    "poistka_povolene": ("poistka", "system"), "poistka_zamietnute": ("poistka", "system"), "poistka_systemove": ("poistka", "system"),
    "ai_dopyty": ("ai", "system"), "ai_chyby": ("ai", "system"), "ai_trvanie_ms": ("ai", "system"),
    **{f"ai_ucel_{u}": ("ai", "system") for u in vysledky_ai.UCELY},
    "rutiny_behy": ("rutiny", "system"), "rutiny_chyby": ("rutiny", "system"),
    "prihlasenia_neuspesne": (ZAKLAD, "system"),
}
AKTIVNY = "aktivny"
SPRAVY = tuple(k for k in UKAZOVATELE if k.startswith("spravy_"))     # len s prideleným modulom Správy
OSOBNE = tuple(k for k, (_z, p) in UKAZOVATELE.items() if p == "osoba" and k != AKTIVNY)
SYSTEMOVE = tuple(k for k, (_z, p) in UKAZOVATELE.items() if p == "system")
STAV_PREDPONA = "stav_"    # denný odtlačok stavu zásob v súhrne (kľúč stav_<názov>); obrazovka zatiaľ ukazuje len dnešný stav

_POISTKA = {"comm_allow": "poistka_povolene", "comm_deny": "poistka_zamietnute", "comm_system": "poistka_systemove"}
_N_RE = re.compile(r"\bn=(\d+)")
_SEK = "CAST(strftime('%s', {}) AS INTEGER)"     # text s časovým pásmom → sekundy


def hranice(den):
    """Miestny deň RRRR-MM-DD → (od, do) v sekundách; deň so zmenou času má 23 alebo 25 hodín. ValueError pri zlom tvare."""
    d = datetime.strptime(str(den), "%Y-%m-%d")
    return int(d.timestamp()), int((d + timedelta(days=1)).timestamp())


def den_z_ts(ts):
    return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")


def _priznaky(detail):
    """„kanal=email druh=odpoved …“ → slovník; iný text = prázdny slovník."""
    return dict(c.split("=", 1) for c in str(detail or "").split() if "=" in c)


def _udalosti(conn, od, do, v):
    maily = {}      # (uid, mail) → vybavil ho aspoň raz človek
    posta = {}      # (uid, úkon, človek?) → množina mailov
    for r in conn.execute("SELECT user_id, actor, action, target, ok, detail FROM audit_log WHERE ts >= ? AND ts < ?", (od, do)):
        uid, actor, akcia, ok = int(r[0] or BEZ_VLASTNIKA), str(r[1] or "").strip().lower(), r[2] or "", bool(r[4])
        clovek = actor in LUDIA
        if actor == "ui" and uid:
            v[(uid, AKTIVNY)] = 1
        if akcia == "login_failed":
            v[(BEZ_VLASTNIKA, "prihlasenia_neuspesne")] += 1
        elif akcia in _POISTKA:
            v[(BEZ_VLASTNIKA, _POISTKA[akcia])] += 1
        elif akcia == "mail_rule":
            v[(uid, "pravidla_posty" if ok else "pravidla_posty_chyby")] += 1
        elif akcia == "tg_outbox_error":
            v[(uid, "tg_chyby")] += 1
        elif not ok:
            continue
        elif akcia in MAIL_AKCIE:
            if actor != PO_ODPOVEDI and r[3]:
                maily[(uid, r[3])] = maily.get((uid, r[3]), False) or clovek
                posta.setdefault((uid, MAIL_AKCIE[akcia], clovek), set()).add(r[3])
        elif akcia == "auto_draft":
            v[(uid, "navrhy_auto")] += 1
        elif akcia == Z.NAVRH_VZNIK:
            if _priznaky(r[5]).get("prepis") != "1":      # prepis otvoreného návrhu počet návrhov nezvyšuje
                v[(uid, "navrhy_pouzivatel")] += 1
        elif akcia == "draft_dismiss":
            m = _N_RE.search(str(r[5] or "")) if r[3] == "bulk" else None
            v[(uid, "navrhy_zahodene")] += int(m.group(1)) if m else 1
        elif akcia == Z.ODOSLANIE:
            p = _priznaky(r[5])
            if p.get("hlas") == "1":                      # hlasová verzia tej istej odpovede – nepočíta sa druhýkrát
                v[(uid, "odoslane_hlas")] += 1
                continue
            if p.get("kanal") in Z.KANALY:
                v[(uid, "odoslane_k_" + p["kanal"])] += 1
            if clovek:
                v[(uid, "odoslane_clovek")] += 1
            if p.get("text") == Z.BEZ_UPRAVY:
                v[(uid, "navrhy_prijate")] += 1
            elif p.get("text") == Z.UPRAVENE:
                v[(uid, "navrhy_upravene")] += 1
        elif akcia == "hlas_odoslany":
            v[(uid, "hlasove")] += 1
        elif akcia == "case_resolve":
            v[(uid, "pripady_clovek" if clovek else "pripady_automat")] += 1
        elif akcia == "case_action_done":
            if not clovek:
                v[(uid, "kroky_automat")] += 1
        elif akcia == "review_reply_sent":
            v[(uid, "odpovede_automat")] += 1
        elif akcia in case_auto.REPLY_ACTIONS and actor in case_auto.ACTORS:
            # rovnaké pravidlo ako case_auto.count_today: odpoveď cez Telegram má udalosť tg_send aj auto_reply „telegram …“ – raz
            if not (akcia == "auto_reply" and str(r[5] or "").startswith("telegram ")):
                v[(uid, "odpovede_automat")] += 1
    for (uid, _mail), clovek in maily.items():
        v[(uid, "maily_clovek" if clovek else "maily_automat")] += 1
    for (uid, ukon, clovek), mnozina in posta.items():
        v[(uid, f"posta_{ukon}_{'clovek' if clovek else 'automat'}")] += len(mnozina)


def _tabulky(conn, od, do, v):
    h = (od, do)
    for uid, n in conn.execute("SELECT user_id, COUNT(*) FROM emails WHERE ts >= ? AND ts < ? GROUP BY user_id", h):
        v[(int(uid or 0), "maily_prijate")] += n
    c = _SEK.format("created_at")
    for uid, zdroj, n in conn.execute(f"SELECT user_id, source, COUNT(*) FROM tasks WHERE {c} >= ? AND {c} < ? GROUP BY user_id, source", h):
        v[(int(uid or 0), "ulohy_ai" if zdroj == "ai" else "ulohy_rucne")] += n
    for uid, n in conn.execute(f"SELECT user_id, COUNT(*) FROM mail_groups WHERE {c} >= ? AND {c} < ? GROUP BY user_id", h):
        v[(int(uid or 0), "skupiny_nove")] += n
    for uid, n in conn.execute("SELECT user_id, SUM(applied) FROM group_automation_runs WHERE ts >= ? AND ts < ? AND mode = 'on' "
                               "AND undo_of IS NULL GROUP BY user_id", h):
        v[(int(uid or 0), "skupiny_automatika")] += int(n or 0)
    c = _SEK.format("m.created_at")     # správa patrí vlastníkovi vlákna (nie odosielateľovi) – počíta sa raz
    for uid, druh, smer, n in conn.execute(
            f"SELECT COALESCE(t.case_owner_user_id, t.created_by), m.kind, m.direction, COUNT(*) FROM msg_messages m "
            f"JOIN msg_threads t ON t.id = m.thread_id WHERE {c} >= ? AND {c} < ? AND m.kind IN ('email', 'telegram') "
            f"AND m.direction IN ('in', 'out') GROUP BY 1, 2, 3", h):
        v[(int(uid or 0), f"spravy_{'email' if druh == 'email' else 'tg'}_{'dnu' if smer == 'in' else 'von'}")] += n
    c = _SEK.format("started")
    for stav_behu, n in conn.execute(f"SELECT status, COUNT(*) FROM automation_runs WHERE {c} >= ? AND {c} < ? GROUP BY status", h):
        v[(BEZ_VLASTNIKA, "rutiny_behy")] += n
        if stav_behu == "error":
            v[(BEZ_VLASTNIKA, "rutiny_chyby")] += n
    for ucel, vysledok, n, ms in conn.execute("SELECT ucel, vysledok, COUNT(*), SUM(trvanie_ms) FROM ai_dopyty WHERE ts >= ? AND ts < ? "
                                              "GROUP BY ucel, vysledok", h):
        v[(BEZ_VLASTNIKA, "ai_dopyty")] += n
        v[(BEZ_VLASTNIKA, "ai_trvanie_ms")] += int(ms or 0)
        v[(BEZ_VLASTNIKA, "ai_ucel_" + (ucel if ucel in vysledky_ai.UCELY else "ine"))] += n
        if vysledok != "ok":
            v[(BEZ_VLASTNIKA, "ai_chyby")] += n


def spocitaj(conn, den):
    """Všetky ukazovatele za jeden miestny deň. → {(user_id, kľúč): hodnota > 0}; kľúče sú vždy zo zoznamu UKAZOVATELE."""
    od, do = hranice(den)
    v = Counter()
    _udalosti(conn, od, do, v)
    _tabulky(conn, od, do, v)
    return {k: int(n) for k, n in v.items() if n and k[1] in UKAZOVATELE}


_STAV = (   # (kľúč, tabuľka, podmienka) – dnešný stav; všetky tabuľky majú stĺpec user_id
    ("schranky", "accounts", "1=1"),
    ("skupiny", "mail_groups", "COALESCE(hidden, 0) = 0"),
    ("skupiny_auto_zapnute", "group_automations", "mode = 'on'"),
    ("skupiny_auto_skusobne", "group_automations", "mode = 'preview'"),
    ("pripady_spolu", "cases", "1=1"),
    ("pripady_otvorene", "cases", "COALESCE(state, '') != 'resolved'"),
    ("pripady_vyriesene", "cases", "state = 'resolved'"),
    ("pripady_sledovane", "cases", "watched = 1 AND COALESCE(state, '') != 'resolved'"),
    ("sledovane_domeny", "cases", "watched = 1 AND COALESCE(state, '') != 'resolved' AND kind = 'domain'"),
    ("sledovane_adresy", "cases", "watched = 1 AND COALESCE(state, '') != 'resolved' AND kind = 'email'"),
    ("ulohy_otvorene", "tasks", "status = 'open'"),
    ("ulohy_dokoncene", "tasks", "status = 'done'"),
    ("ulohy_ai", "tasks", "source = 'ai'"),
    ("ulohy_rucne", "tasks", "COALESCE(source, '') != 'ai'"),
)
STAV_KLUCE = tuple(k for k, _t, _p in _STAV)
STAV_SYSTEM = ("rutiny_zapnute", "pouzivatelia")      # veci bez vlastníka – len pohľad Systém


def stav(conn, uid):
    """Dnešný stav zásob. uid = číslo používateľa → len jeho riadky; None → celá inštalácia + veci bez vlastníka."""
    if uid is not None and (isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0):
        raise ValueError(Tx("stav: používateľ musí byť kladné číslo alebo None pre celú inštaláciu"))
    out = {}
    for kluc, tabulka, podmienka in _STAV:
        if uid is None:
            out[kluc] = conn.execute(f"SELECT COUNT(*) FROM {tabulka} WHERE {podmienka}").fetchone()[0]
        else:
            out[kluc] = conn.execute(f"SELECT COUNT(*) FROM {tabulka} WHERE user_id = ? AND {podmienka}", (uid,)).fetchone()[0]
    if uid is None:
        out["rutiny_zapnute"] = conn.execute("SELECT COUNT(*) FROM automations WHERE zapnuta = 1").fetchone()[0]
        out["pouzivatelia"] = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    return out


def stav_vsetkych(conn):
    """Stav zásob po používateľoch pre denný odtlačok. → {(user_id, kľúč): počet > 0}"""
    out = {}
    for kluc, tabulka, podmienka in _STAV:
        for uid, n in conn.execute(f"SELECT user_id, COUNT(*) FROM {tabulka} WHERE {podmienka} GROUP BY user_id"):
            if n and uid:
                out[(int(uid), STAV_PREDPONA + kluc)] = int(n)
    return out
