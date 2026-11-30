"""F9 (5. 10. 2026) — príznak prípadu „auto": autonómna komunikácia Claude s osobou prípadu (plans/plan-chat-office-v4.md).
Rozhodnutia správcu 5. 10. 2026: príznak má len prípad, ktorému ho správca zapne (v UI alebo akciou), chat aj e-mail, eskalácia len
pri rozhodnutí admina / neoveriteľnom fakte, limit 40 automatických odpovedí za deň (žiadne hodinové limity), 3-minútové
okno so Stop (prvé 2 týždne), riadok „odpoveď pripravil asistent" v e-mailoch.

Služba tu rieši: (1) zoznam auto prípadov (setting `cases.auto`, CSV), (2) prefix „🤖 Auto:" v upozornení na Telegram pre
centrálu + klávesnica s vypínačom, (3) počítadlo a kontrola limitu z audit_log (actor `claude-auto`), (4) P3 prednosť
človeka (posledná správa vlákna je ručná od admina), (5) P9 fallback: 60 min bez automatickej odpovede → bežné upozornenie
s tlačidlami Preskúmať. Správanie Claude (odpovedať, zapísať, súhrn adminovi) je v docs/CLAUDE-SIGNAL.md — služba kód Claude nemení.
Funkcie NEcommitujú (commit robí volajúci), okrem tick()."""
import datetime
import json
import time

from src.store import db
from src.modules import audit
from src.i18n import Tx, Txi

SETTING = "cases.auto"            # CSV id prípadov s príznakom auto (user 1 = admin)
LIMIT_KEY = "cases.auto_daily_limit"
DEFAULT_LIMIT = 40                # rozhodnutie 5. 10. 2026: 40/deň, bez hodinových limitov
ACTOR = "claude-auto"             # audit actor automatických odpovedí (msg_send / auto_reply)
ACTOR_SLUZBA = "sluzba-auto"      # krok 3 (18. 11. 2026): odpoveď odoslala služba sama (src/modules/auto_sluzba.py); zvonka sa nedá použiť
ACTORS = (ACTOR, ACTOR_SLUZBA)    # oba sa posudzujú rovnako: skupina AUTO poistky, počítadlo denného aj hodinového limitu
_IN_ACTORS = "(" + ",".join("?" * len(ACTORS)) + ")"
REPLY_ACTIONS = ("msg_send", "auto_reply", "tg_send")   # F10 (12. 10. 2026): + Telegram odpoveď cez most
_IN_ACTIONS = "(" + ",".join("?" * len(REPLY_ACTIONS)) + ")"
PENDING_PREFIX = "cases.auto_pending."   # setting <prefix><case_id> = ts signálu, kým Claude neodpovie (P9)
SLUZBA_PREFIX = "cases.auto_sluzba."     # krok 3: <prefix><case_id> = ts signálu, kým odpoveď vybavuje služba sama (centrála toto znamenie nevidí)
UPOZORNENE_PREFIX = "cases.auto_pending_upozornene."   # krok 2 centrály (18. 11. 2026): <prefix><case_id> = ts znamenia, na ktoré už išlo upozornenie
FALLBACK_SEC = 3600
SIGNAL = "🤖 Auto"


def list_auto(conn, user_id=1):
    raw = db.get_setting(conn, SETTING, user_id) or ""
    return [c.strip().lower() for c in raw.split(",") if c.strip()]


def is_auto(conn, case_id, user_id=1):
    """v3.1 (16. 11. 2026, plán v3.1 Z3): JEDEN zdroj — prípad s osobou → rozhoduje osoba (osoby.auto a aktivny);
    prípad bez osoby → členstvo v `cases.auto` ako pred K0."""
    cid = (case_id or "").strip().lower()
    o = _osoba(conn, cid, user_id)
    if o is not None:
        return bool(int(o["auto"] or 0) and int(o["aktivny"] or 0))
    return cid in list_auto(conn, user_id)


def _osoba(conn, cid, user_id):
    """Osoba prípadu (src/modules/komunikacia.py) alebo None. Staršia DB bez tabuliek → None (správa sa ako bez osoby)."""
    from src.modules import komunikacia
    try:
        return komunikacia.osoba_for_case(conn, user_id, cid)
    except Exception as e:   # chýbajúca schéma (DB pred init_db) nesmie zhodiť kontrolu
        print(f"⚠️ case_auto._osoba: {type(e).__name__}: {e}")
        return None


def _osoba_auto(conn, cid, user_id):
    """K0 (12. 11. 2026): prípad patrí aktívnej osobe s osoby.auto = 1. Od v3.1 len pomocná (rozhoduje is_auto)."""
    o = _osoba(conn, cid, user_id)
    return bool(o and int(o["auto"] or 0) and int(o["aktivny"] or 0))


def effective_auto_cases(conn, user_id=1):
    """v3.1: prípady, pre ktoré Auto NAOZAJ platí (zoznam prípadov v UI, karta firewallu, strážca 60 min, firewall):
    kandidáti = `cases.auto` ∪ kanály aktívnych osôb s Auto (e-mail = id prípadu, Telegram = prípad kontaktu), vyfiltrovaní cez is_auto.
    Zámerne NIE cez komunikacia.case_ids (pre zdieľanú doménu vracia doménový prípad)."""
    cands = list(list_auto(conn, user_id))
    try:
        from src.modules import messages_tg
        for k in conn.execute("SELECT k.kanal, k.hodnota FROM osoba_kanaly k JOIN osoby o ON o.id = k.osoba_id "
                              "WHERE o.user_id=? AND o.auto=1 AND o.aktivny=1 ORDER BY k.rowid", (int(user_id),)).fetchall():
            if k["kanal"] == "email":
                cands.append((k["hodnota"] or "").strip().lower())
            elif k["kanal"] == "tg":
                c = messages_tg.contact_case(conn, user_id, int(k["hodnota"]))
                cands.append(((c["case_id"] or "").strip().lower()) if c else "tg:" + str(k["hodnota"]))
    except Exception as e:   # chýbajúca schéma osôb → len cases.auto
        print(f"⚠️ case_auto.effective_auto_cases: {type(e).__name__}: {e}")
    out = []
    for c in cands:
        if c and c not in out and is_auto(conn, c, user_id):
            out.append(c)
    return out


def _osoba_limit(conn, cid, user_id):
    from src.modules import komunikacia
    try:
        return komunikacia.limit_for_case(conn, user_id, cid)
    except Exception:
        return None


def has_own_limit(conn, case_id, user_id=1):
    """Prípad má vlastný denný limit (osoby.limit_den alebo cases.auto_daily_limit.<id>) → strop skupiny AUTO sa neuplatní."""
    cid = (case_id or "").strip().lower()
    return _osoba_limit(conn, cid, user_id) is not None or bool((db.get_setting(conn, LIMIT_KEY + "." + cid, user_id) or "").strip())


def set_auto(conn, user_id, case_id, on, actor="ui"):
    """Zapne/vypne príznak (len admin — overuje volajúci). Vracia aktuálny zoznam. Audit case_auto_on|off."""
    cid = (case_id or "").strip().lower()
    if not cid or " " in cid or "," in cid:   # F12 (12. 10. 2026): prípady bez e-mailu/domény (Telegram kontakt, napr. „damius") sú platné; čiarka = oddeľovač zoznamu
        raise ValueError(Tx("neplatný prípad"))
    cur = list_auto(conn, user_id)
    if on and cid not in cur:
        cur.append(cid)
    if not on and cid in cur:
        cur.remove(cid)
    db.set_settings(conn, {SETTING: ",".join(cur)}, user_id)
    if not on:
        zrus_pending(conn, cid, user_id)
    audit.log(conn, user_id, actor, "case_auto_on" if on else "case_auto_off", cid, None, ok=True, detail=f"auto={','.join(cur) or '-'}")
    try:   # K0 (12. 11. 2026): kompatibilná vrstva — prepínač prípadu prepne aj osoby.auto osoby prípadu
        from src.modules import komunikacia
        komunikacia.set_auto_for_case(conn, user_id, cid, on)
    except Exception as e:
        print(f"⚠️ case_auto.set_auto → osoby: {type(e).__name__}: {e}")
    return cur


def zrus_pending(conn, case_id, user_id=1):
    """Zruší čakajúce znamenie prípadu spolu s príznakom „upozornené“ (krok 2 centrály, 18. 11. 2026). Commit robí db.set_settings."""
    cid = (case_id or "").strip().lower()
    conn.execute("DELETE FROM settings WHERE user_id=? AND key IN (?,?)", (int(user_id), UPOZORNENE_PREFIX + cid, SLUZBA_PREFIX + cid))
    db.set_settings(conn, {PENDING_PREFIX + cid: ""}, user_id)


def daily_limit(conn, user_id=1, case_id=None):
    """Denný limit automatických odpovedí: K0 osoby.limit_den osoby prípadu → F12 per prípad cases.auto_daily_limit.<case_id> (napr. žiak Damius 150)
    → cases.auto_daily_limit (40)."""
    try:
        if case_id:
            lim = _osoba_limit(conn, str(case_id).strip().lower(), user_id)
            if lim is not None:
                return lim
            v = (db.get_setting(conn, LIMIT_KEY + "." + str(case_id).strip().lower(), user_id) or "").strip()
            if v:
                return int(v)
        return int(db.get_setting(conn, LIMIT_KEY, user_id) or DEFAULT_LIMIT)
    except ValueError:
        return DEFAULT_LIMIT


def _midnight_ts():
    d = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def count_today(conn, case_id, user_id=1):
    # F12 (12. 10. 2026): Telegram odpoveď sa loguje ako tg_send (počíta sa) a potom ešte case_auto_log auto_reply „telegram …" — nepočítať dvakrát
    row = conn.execute("SELECT COUNT(*) FROM audit_log WHERE user_id=? AND actor IN " + _IN_ACTORS + " AND target=? AND ts>=? AND action IN " + _IN_ACTIONS
                       + " AND NOT (action='auto_reply' AND detail LIKE 'telegram %')",
                       (int(user_id), *ACTORS, case_id, _midnight_ts(), *REPLY_ACTIONS)).fetchone()
    return int(row[0] if row else 0)


def human_replied(conn, case_id, user_id=1):
    """P3: posledná správa vo vláknach prípadu (hlavné aj tematické) je ručná chatová správa admina (nie Claude, nie e-mail) → Claude mlčí."""
    m = conn.execute("SELECT m.sender_user_id, m.kind, m.meta FROM msg_messages m JOIN msg_threads t ON t.id=m.thread_id "
                     "WHERE t.case_id=? AND t.case_owner_user_id=? AND m.deleted_at IS NULL ORDER BY m.id DESC LIMIT 1",
                     (case_id, int(user_id))).fetchone()
    if not m or int(m["sender_user_id"] or 0) != int(user_id):
        return False
    if m["kind"] == "telegram":   # F10: odchádzajúca Telegram správa = ručná len ak ju poslal admin z UI alebo sám v chate (meta.actor ui|owner)
        try:
            return str((json.loads(m["meta"] or "{}") or {}).get("actor", "")) in ("ui", "owner", "chat")
        except ValueError:
            return False
    return m["kind"] not in ("email", "claude", "system")   # kind 'text' = ručná správa


def count_effective(conn, case_id, user_id=1):
    """v3.1 (Z4): počet dnešných automatických odpovedí, ktorý sa porovnáva s limitom — prípad s osobou → JEDNO počítadlo osoby
    naprieč jej prípadmi a kanálmi (komunikacia.count_today); prípad bez osoby → počítadlo prípadu."""
    cid = (case_id or "").strip().lower()
    o = _osoba(conn, cid, user_id)
    if o is not None:
        from src.modules import komunikacia
        return komunikacia.count_today(conn, user_id, o["id"])
    return count_today(conn, cid, user_id)


HOD_OKNO_SEC = 3600   # Komunikácia v2 krok 6: okno hodinového limitu osoby (osoby.limit_hod; bez hodnoty sa hodinový limit neuplatňuje)


def count_hour(conn, osoba_id, user_id=1):
    """Krok 6: počet automatických odpovedí osoby za posledných 60 min naprieč jej prípadmi a kanálmi — rovnaké pravidlá počítania
    ako count_today / komunikacia.count_today (Telegram odpoveď sa nepočíta dvakrát), len iné časové okno."""
    from src.modules import komunikacia
    n = 0
    for r in conn.execute("SELECT target, COUNT(*) AS n FROM audit_log WHERE user_id=? AND actor IN " + _IN_ACTORS + " AND ts>=? AND action IN " + _IN_ACTIONS
                          + " AND NOT (action='auto_reply' AND detail LIKE 'telegram %') GROUP BY target",
                          (int(user_id), *ACTORS, int(time.time()) - HOD_OKNO_SEC, *REPLY_ACTIONS)).fetchall():
        cid = (r["target"] or "").strip().lower()
        o = komunikacia.osoba_for_case(conn, user_id, cid) if cid else None
        if o and o["id"] == osoba_id:
            n += int(r["n"])
    return n


def _limit_hod(conn, cid, user_id):
    """(limit za hodinu osoby prípadu, počet za posledných 60 min) alebo (None, None) — bez osoby, bez hodnoty alebo nad DB bez stĺpca."""
    o = _osoba(conn, cid, user_id)
    lh = (o or {}).get("limit_hod")
    if not isinstance(lh, int) or lh < 1:
        return None, None
    return lh, count_hour(conn, o["id"], user_id)


def check(conn, case_id, user_id=1):
    """Pre Claude pred automatickou odpoveďou: {allowed, reason, auto, count_today, limit, human_replied}
    (+ limit_hod, count_hod, ak má osoba prípadu hodinový limit — krok 6)."""
    cid = (case_id or "").strip().lower()
    auto = is_auto(conn, cid, user_id)
    n, lim = count_effective(conn, cid, user_id), daily_limit(conn, user_id, cid)
    hr = human_replied(conn, cid, user_id)
    lh, nh = _limit_hod(conn, cid, user_id)
    allowed, reason = True, "ok"
    if not auto:
        allowed, reason = False, Tx("prípad nemá príznak auto")
    elif n >= lim:
        allowed, reason = False, Tx("denný limit {lim} vyčerpaný ({n})", lim=lim, n=n)
    elif lh is not None and nh >= lh:
        allowed, reason = False, Tx("hodinový limit osoby {lh} vyčerpaný ({nh} za posledných 60 min)", lh=lh, nh=nh)
    elif hr:
        allowed, reason = False, Tx("admin už odpovedal ručne (prednosť človeka)")
    return {"allowed": allowed, "reason": reason, "auto": auto, "count_today": n, "limit": lim, "human_replied": hr,
            **({"limit_hod": lh, "count_hod": nh} if lh is not None else {}),
            "osoba": osoba_riadok(conn, cid, user_id)}   # K1 (12. 11. 2026): riadok karty osoby (len informácia, limity nemení)


def log_reply(conn, user_id, case_id, channel, ref, summary="", actor=ACTOR, uvolni=True):
    """Zápis automatickej odpovede (e-mail — msg_send má vlastný audit s actor claude-auto). Zruší pending (P9).
    Krok 3: `actor` = claude-auto (centrála) alebo sluzba-auto (služba sama); `uvolni=False` znamenie neruší (o znamení rozhoduje auto_sluzba)."""
    cid = (case_id or "").strip().lower()
    if actor not in ACTORS:
        raise ValueError(Tx("automatickú odpoveď zapisuje len automatický aktér"))
    audit.log(conn, user_id, actor, "auto_reply", cid, None, ok=True, detail=f"{channel} {ref} {summary}"[:500])
    if uvolni:
        zrus_pending(conn, cid, user_id)
    # F13 (14. 10. 2026, TG): Auto odpoveď pokrýva všetky dovtedy navrhnuté akcie prípadu → done (ručná odpoveď
    # z UI ich uzatvára v cases.py, Auto odpoveď cez centrálu ich nechávala „pending" — 8 Helkiných akcií 13. 10.)
    conn.execute(
        "UPDATE case_actions SET status='done', note=COALESCE(note,'') || ' [auto odpoveď ' || ? || ']', updated_at=? "
        "WHERE user_id=? AND case_id=? AND status='pending'",
        (f"{channel} {ref}"[:120], db._now(), int(user_id), cid))
    conn.commit()
    return count_today(conn, cid, user_id)


def mark_pending(conn, case_id, user_id=1):
    """Po odoslaní signálu centrále: zapamätať čas (P9 fallback). Nezapisuje, ak už pending beží (séria správ = 1 okno)."""
    cid = (case_id or "").strip().lower()
    caka = (db.get_setting(conn, PENDING_PREFIX + cid, user_id) or "").strip()
    if PREDPRIPRAVA and not caka and _odosiela_sluzba(conn):
        # krok 3 (18. 11. 2026): odpoveď vybaví služba sama → znamenie pre centrálu zatiaľ NEVZNIKÁ (len značka „vybavuje služba“);
        # centrále ho odovzdá auto_sluzba pri podklade / zápise alebo pri zamietnutí a chybe, inak tick() po SLUZBA_MAX_SEC
        if not (db.get_setting(conn, SLUZBA_PREFIX + cid, user_id) or "").strip():
            db.set_settings(conn, {SLUZBA_PREFIX + cid: str(int(time.time()))}, user_id)
    elif not caka:
        db.set_settings(conn, {PENDING_PREFIX + cid: str(int(time.time()))}, user_id)
    if PREDPRIPRAVA:   # krok 1b (16. 11. 2026): návrh odpovede pripraví služba sama, centrála si ho len vyzdvihne (auto_draft cakat)
        import threading
        threading.Thread(target=_predpriprav, args=(cid, int(user_id)), daemon=True).start()


SLUZBA_MAX_SEC = 600        # krok 3: značka „vybavuje služba“ staršia než toto (vlákno služby nedobehlo, reštart) → znamenie dostane centrála


def _odosiela_sluzba(conn):
    from src.modules import auto_rezim
    return auto_rezim.rezim(conn)[0] == auto_rezim.SLUZBA


def odovzdaj_centrale(conn, case_id, user_id=1, ts=None):
    """Krok 3: značka „vybavuje služba“ → znamenie pre centrálu (cases.auto_pending). `ts` = čas znamenia (bez neho čas značky, inak teraz).
    Ak znamenie už čaká, nemení sa. Commit robí db.set_settings."""
    cid = (case_id or "").strip().lower()
    raw = (db.get_setting(conn, SLUZBA_PREFIX + cid, user_id) or "").strip()
    conn.execute("DELETE FROM settings WHERE user_id=? AND key=?", (int(user_id), SLUZBA_PREFIX + cid))
    if ts is not None or not (db.get_setting(conn, PENDING_PREFIX + cid, user_id) or "").strip():
        if ts is not None:
            conn.execute("DELETE FROM settings WHERE user_id=? AND key=?", (int(user_id), UPOZORNENE_PREFIX + cid))
        db.set_settings(conn, {PENDING_PREFIX + cid: str(int(ts if ts is not None else (raw if raw.isdigit() else time.time())))}, user_id)
    else:
        conn.commit()


PREDPRIPRAVA = False        # True nastaví len bežiaca služba (src/api/app.py pri štarte); testy a skripty motor nespúšťajú
PREDPRIPRAVA_ODKLAD = 5     # sekundy: počkať na zápis (commit) prichádzajúcej správy volajúcim


def odklad_navrhu(case_id, user_id):
    """Krok 6: o koľko sekúnd neskôr vlákno pripraví návrh — oneskorenie_s osoby prípadu, najmenej PREDPRIPRAVA_ODKLAD.
    Bez osoby, bez hodnoty, nad DB bez stĺpca alebo pri chybe = PREDPRIPRAVA_ODKLAD (správanie ako pred krokom 6)."""
    try:
        conn = db.get_conn()
        try:
            s = (_osoba(conn, case_id, user_id) or {}).get("oneskorenie_s")
        finally:
            conn.close()
        return max(PREDPRIPRAVA_ODKLAD, s) if isinstance(s, int) and 0 <= s <= 3600 else PREDPRIPRAVA_ODKLAD
    except Exception as e:   # noqa: BLE001 — vlákno nesmie zhodiť službu
        print(f"⚠️ auto návrh {case_id} (odklad): {type(e).__name__}: {e}", flush=True)
        return PREDPRIPRAVA_ODKLAD


def _predpriprav(case_id, user_id):
    """Vlákno služby: po signáli Auto pripraví návrh odpovede (auto_odpoved.navrh — AI motor bez nástrojov) do tabuľky auto_navrhy.
    Krok 6: odklad = oneskorenie osoby (odklad_navrhu); ak medzitým odpovedal človek, navrh() cez case_auto.check motor nespustí."""
    time.sleep(odklad_navrhu(case_id, user_id))
    try:   # krok 3 (18. 11. 2026): podľa nastavenia auto.odosiela návrh pripraví aj odošle služba sama (auto_sluzba); režim centrala = ako doteraz
        from src.modules import auto_sluzba
        auto_sluzba.spracuj(case_id, user_id)
    except Exception as e:   # noqa: BLE001 — vlákno nesmie zhodiť službu
        print(f"⚠️ auto návrh {case_id}: {type(e).__name__}: {e}", flush=True)


def _caka_praca(conn, cid, user_id):
    from src.modules import auto_odpoved
    try:
        return auto_odpoved._tabulka(conn) and auto_odpoved.caka_centralu(conn, int(user_id), cid) is not None
    except Exception as e:   # noqa: BLE001 — staršia databáza: znamenie sa posúdi ako pred krokom 3
        print(f"⚠️ case_auto._caka_praca: {type(e).__name__}: {e}")
        return False


def clear_pending_if_replied(conn, case_id, user_id=1):
    """Znamenie sa uvoľní, keď po jeho vzniku odišla osobe prípadu odpoveď: automatická (audit aktéra claude-auto) alebo – od kroku 2
    centrály (18. 11. 2026) – ručná, t. j. centrála po súhlase správcu (aktér claude) či správca sám (centrala_znamenia.rucna_odpoved).
    Ručná odpoveď sa do limitu automatických odpovedí neráta (count_today číta len aktéra claude-auto)."""
    cid = (case_id or "").strip().lower()
    raw = (db.get_setting(conn, PENDING_PREFIX + cid, user_id) or "").strip()
    if not raw:
        return False
    if _caka_praca(conn, cid, user_id):   # krok 3: potvrdenie poslala služba, prácu (podklad / zápis) ešte centrála neprevzala → znamenie ostáva
        return False
    row = conn.execute("SELECT 1 FROM audit_log WHERE user_id=? AND actor IN " + _IN_ACTORS + " AND target=? AND ts>=? AND action IN " + _IN_ACTIONS + " LIMIT 1",
                       (int(user_id), *ACTORS, cid, int(raw), *REPLY_ACTIONS)).fetchone()
    if row:
        zrus_pending(conn, cid, user_id)
        return True
    from src.modules import centrala_znamenia
    kanal = centrala_znamenia.rucna_odpoved(conn, cid, user_id, int(raw))
    if kanal:
        audit.log(conn, user_id, "system", centrala_znamenia.AUDIT_UVOLNENE, cid, None, ok=True, detail=Txi("ručná odpoveď ({kanal}) po vzniku znamenia", kanal=kanal))
        zrus_pending(conn, cid, user_id)
        return True
    return False


def short(case_id):
    c = (case_id or "").strip()
    return (c.split("@", 1)[0] if "@" in c else c)[:18]


def osoba_riadok(conn, case_id, user_id=1):
    """K1 KOMUNIKÁCIA (12. 11. 2026): 1 riadok karty osoby prípadu (komunikacia.signal_riadok) — `osoba: <meno> · <rola> · profil … ·
    prístup: … · dnes N/limit · kanál …` alebo „osoba: neznáma → bez AI odpovede, Pridať osobu". Staršia DB bez tabuliek → „osoba: ?"."""
    from src.modules import komunikacia
    try:
        return komunikacia.signal_riadok(conn, user_id, (case_id or "").strip().lower())
    except Exception as e:   # noqa: BLE001 — signál sa nesmie stratiť
        return Txi("osoba: ? ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})


def signal_text(case_id, text, conn=None, user_id=1):
    """Prefix pre upozornenie: centrála pri „🤖 Auto:" koná bez „ok" (postup centrály pre signály).
    K1: s `conn` sa za prvý riadok vloží riadok karty osoby (osoba_riadok); bez conn pôvodný tvar (kompatibilita)."""
    head = f"{SIGNAL}: {case_id}"
    if conn is not None:
        head += "\n" + osoba_riadok(conn, case_id, user_id)
    return f"{head}\n{text}"


def keyboard(case_id):
    """Klávesnica pri auto signáli: vypínač + Preskúmať (ručný zásah)."""
    s = short(case_id)
    return {"keyboard": [[{"text": Txi("⏸ Vypni auto {s}", s=s)}, {"text": f"🔎 {s}"}], [{"text": Txi("📋 Všetky otvorené prípady")}]],
            "one_time_keyboard": False, "resize_keyboard": True, "input_field_placeholder": Txi("auto beží pre {case_id}", case_id=case_id)}


def tick(user_id=1, send_fn=None, upozorni_fn=None):
    """Scheduler (každých 5 min): P9 — pending signál starší než 60 min bez automatickej odpovede → bežné upozornenie
    s tlačidlami Preskúmať (Helka nesmie ostať bez odozvy). Vlastné spojenie + commit. Vracia počet fallbackov.
    Krok 2 centrály (18. 11. 2026): znamenie mladšie než 60 min, ale staršie než `centrala.upozornit_min` → jedno upozornenie
    správcovi (centrala_znamenia.upozorni; `upozorni_fn` nahrádza odoslanie v testoch). Do počtu fallbackov sa neráta."""
    from src.modules import notify, centrala_znamenia
    conn = db.get_conn()
    n = 0
    try:
        for r in conn.execute("SELECT key, value FROM settings WHERE user_id=? AND value<>'' AND key LIKE ?",
                              (int(user_id), SLUZBA_PREFIX + "%")).fetchall():   # krok 3: služba odpoveď nevybavila včas → znamenie centrále
            # čakacia doba = oneskorenie odpovede osoby (karta osoby) + SLUZBA_MAX_SEC na prípravu a odoslanie
            if not str(r["value"]).strip().isdigit() or time.time() - int(r["value"]) > SLUZBA_MAX_SEC + odklad_navrhu(r["key"][len(SLUZBA_PREFIX):], user_id):
                odovzdaj_centrale(conn, r["key"][len(SLUZBA_PREFIX):], user_id)
                audit.log(conn, user_id, "system", "auto_sluzba_chyba", r["key"][len(SLUZBA_PREFIX):], None, ok=False,
                          detail=Txi("služba odpoveď nevybavila do {SLUZBA_MAX_SEC // 60} min – znamenie odovzdané centrále", **{"SLUZBA_MAX_SEC // 60": SLUZBA_MAX_SEC // 60}))
        try:   # 19. 11. 2026: ochranná kontrola zamietla centrále odoslanie osobe → riadok v zázname prípadu (src/modules/centrala_zamietnutia.py)
            from src.modules import centrala_zamietnutia
            centrala_zamietnutia.zapis(conn, user_id)
        except Exception as e:  # noqa: BLE001 – záznam o zamietnutí nesmie zastaviť kontrolu znamení
            print(f"  ⚠️ zamietnutia ochrannej kontroly: {type(e).__name__}: {e}")
        for cid in effective_auto_cases(conn, user_id):   # v3.1: to, čo naozaj platí (osoba / cases.auto)
            if clear_pending_if_replied(conn, cid, user_id):
                continue
            raw = (db.get_setting(conn, PENDING_PREFIX + cid, user_id) or "").strip()
            from src.modules import podklad_spravca   # krok S4: práca odovzdaná správcovi (inštalácia bez centrály) čaká, kým ju neuzavrie na karte
            if raw and time.time() - int(raw) > FALLBACK_SEC and not podklad_spravca.drzi(conn, cid, user_id):
                text = Txi("⚠️ Auto odpoveď pre {cid} neodišla do 60 min (centrála nebeží alebo eskalovala) — prevezmi cez Preskúmať.", cid=cid)
                fn = send_fn or (lambda t: notify.send_telegram(t, user_id, conn, reply_markup=notify.claude_keyboard(cid, conn, user_id)))
                fn(text)
                audit.log(conn, user_id, "system", "auto_fallback", cid, None, ok=True, detail=Txi("60 min bez auto odpovede"))
                zrus_pending(conn, cid, user_id)
                n += 1
            elif raw:
                centrala_znamenia.upozorni(conn, user_id, cid, raw, upozorni_fn)
        conn.commit()
        return n
    finally:
        conn.close()


_LAST_TICK = [0.0]


def scheduler_tick(interval=300):
    if time.time() - _LAST_TICK[0] < interval:
        return 0
    _LAST_TICK[0] = time.time()
    try:   # K2 (18. 11. 2026): čakajúce prieskumy na internete (rad prác služby) – po reštarte služby alebo zadané iným procesom
        from src.modules import prieskum
        prieskum.tick()
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ prieskum tick: {type(e).__name__}: {e}")
    try:
        return tick()
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ case_auto tick: {type(e).__name__}: {e}")
        return 0
