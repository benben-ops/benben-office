"""Správy › Telegram: dve cesty odoslania a ich viditeľný stav (18. 11. 2026, plans/plan-telegram-vyber-cesty-odoslania-v2-2026-11-18.md).

  rozhovor – robot v profile správcu (Telegram Business): fronta tg_outbox → kanál osobného bota / most. Telegram dovolí písať len do
             rozhovoru, v ktorom kontakt napísal za posledných OKNO_H hodín (Bot API, BusinessBotRights.can_reply).
  oznam    – robot centrály (token upozornení služby) píše kontaktu pod svojím menom. Cesta je JEDNOSMERNÁ: odpoveď kontaktu robotovi sa
             k nikomu nedostane, preto sa na koniec správy vždy pridá pätička (nastavenie tg_oznam.paticka) s pokynom odpovedať správcovi
             do súkromného rozhovoru – tam odpovie robot v profile a rozhovor sa tým na OKNO_H hodín odomkne.

  stav(conn, uid, case_id)                      → stav oboch ciest pre obrazovku (zámok vidno PRED odoslaním)
  trvaly_dovod(text chyby Telegramu)            → dôvod po slovensky, ak ide o odmietnutie, ktoré opakovanie nezmení; inak None
  uzavri(conn, uid, outbox_id, stav, dovod, …)  → položka fronty končí ako „nedorucene" / „zrusene" (už sa neskúša), správa vo vlákne to ukáže
  zrus(conn, uid, case_id, outbox_id, actor)    → správca zruší čakajúcu položku z obrazovky
  oznam(conn, uid, case_id, text, actor)        → odošle oznam robotom centrály + záznam do vlákna
  meta_pre_ui(riadok msg_messages)              → {cesta, tg_stav, outbox_id} pre značky a tlačidlá vo vlákne

Uzavretá nedoručená položka = sent_at vyplnené, message_id prázdne, error s dôvodom (rovnaký tvar ako ručné zrušenie z 18. 11. 2026).
Pravidlá poistky komunikácie sú pre obe cesty rovnaké (comm_firewall.over_dorucenie)."""
import json
import os
from datetime import datetime, timedelta, timezone

from src.store import db
from src.modules import audit, comm_firewall, messages_tg, spravca
from src.i18n import Tx, Txi, Tx_, jazyk_instalacie, ZDROJOVY

U = 1
OKNO_H = 24
CAKA = Tx_("\n\n⏳ čaká na doručenie mostom")
NEDORUCENE = Tx_("\n\n⚠️ nedoručené – ")
ZRUSENE = Tx_("\n\n🚫 zrušené")
PATICKA_KEY = "tg_oznam.paticka"
CHYBA_KEY = "tg_oznam.chyba."          # + chat_id: posledné trvalé odmietnutie oznamu (prázdne = žiadne)
ROBOT_KEY = "tg_oznam.robot"          # meno robota centrály v Telegrame (bez @) – služba si ho raz zistí a uloží, aby vedela povedať, kde ho kontakt otvorí
DOVOD_NESPUSTIL = Tx_("kontakt si robota ešte nespustil")
BEZ_VPLYVU = Tx_("Bežné správy cez 👤 Telegram a e-mail to neovplyvňuje.")
_robot_skusany = False                 # zisťovanie mena robota sa v jednom behu služby skúša najviac raz
# krok 4e (23. 11. 2026): dôvody z TRVALE sa UKLADAJÚ (tg_outbox.error, telo správy, nastavenie tg_oznam.chyba.<chat>) a DOVOD_NESPUSTIL sa
# s uloženou hodnotou porovnáva → v dátach ostávajú slovenské; na obrazovku ich prekladá dovod_text()
DOVOD_OKNO_TVAR = Tx_("kontakt v rozhovore nepísal posledných {OKNO_H} hodín (pravidlo Telegramu)")
DOVOD_OKNO = DOVOD_OKNO_TVAR.replace("{OKNO_H}", str(OKNO_H))
TRVALE = (
    ("BUSINESS_PEER_USAGE_MISSING", DOVOD_OKNO),
    ("bot was blocked by the user", Tx_("kontakt robota zablokoval")),
    ("chat not found", DOVOD_NESPUSTIL),
    ("bot can't initiate conversation", DOVOD_NESPUSTIL),
    ("user is deactivated", Tx_("účet kontaktu na Telegrame je zrušený")),
    ("PEER_ID_INVALID", Tx_("Telegram kontakt nepozná (neplatné číslo rozhovoru)")),
)


def _now():
    return datetime.now(timezone.utc)


def _cas(iso):
    try:
        d = datetime.fromisoformat(iso)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def dovod_text(dovod):
    """Uložený dôvod (slovenské znenie z TRVALE) na výpis v jazyku požiadavky; iný text (chyba Telegramu, vlastný text) ostáva, ako je."""
    if dovod == DOVOD_OKNO:
        return Tx(DOVOD_OKNO_TVAR, OKNO_H=OKNO_H)
    return Tx(dovod) if dovod and any(dovod == d for _znak, d in TRVALE) else dovod


def telo_na_vypis(telo):
    """Telo záznamu Telegramu na obrazovku (krok 7 angličtiny, 23. 11. 2026): dôvod za značkou „⚠️ nedoručené – “ v jazyku požiadavky.
    Značka sama ostáva slovenská (obrazovka ju v texte hľadá a prekladá), údaje sa nemenia. V slovenčine vráti vstup bez zmeny."""
    from src import i18n
    if i18n.jazyk() == i18n.ZDROJOVY or not isinstance(telo, str) or NEDORUCENE not in telo:
        return telo
    zaciatok, _znacka, dovod = telo.rpartition(NEDORUCENE)
    return zaciatok + NEDORUCENE + dovod_text(dovod)


def trvaly_dovod(text):
    t = str(text or "").lower()
    for znak, dovod in TRVALE:
        if znak.lower() in t:
            return dovod
    return None


def robot(conn, uid=U):
    """Meno robota centrály v Telegrame (bez @) alebo "". Keď ho služba ešte nepozná, raz sa naň spýta Telegramu (getMe) a uloží ho.
    Nikdy nevyhodí výnimku; v skúšobnej inštancii (OFFICE_AI_NOTIFY=0) sa nepýta."""
    global _robot_skusany
    meno = (db.get_setting(conn, ROBOT_KEY, uid) or "").strip().lstrip("@")
    if meno or _robot_skusany or os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return meno
    _robot_skusany = True
    try:
        from src.modules import notify
        from src.modules import tg_kanal_api as api
        token = notify._token(conn, uid)
        if token:
            meno = str((api.call(token, "getMe", timeout=5) or {}).get("username") or "").strip().lstrip("@")   # HARDCODED: 5 s, obrazovka nesmie čakať dlho
            if meno:
                db.set_settings(conn, {ROBOT_KEY: meno}, uid)
    except Exception:   # noqa: BLE001 – meno robota je len pomôcka do vety na obrazovke
        meno = ""
    return meno


def rada_oznamu(conn, uid, chyba):
    """Veta k zámku oznamu: čo má kontakt spraviť (len pri nespustenom robotovi) a že bežných správ sa zámok netýka."""
    if not chyba:
        return ""
    if chyba != DOVOD_NESPUSTIL:
        return Tx(BEZ_VPLYVU)
    r = robot(conn, uid)
    kde = Tx("robota centrály @{r} (odkaz t.me/{r})", r=r) if r else Tx("robota centrály (rozhovor, z ktorého ti chodia upozornenia služby)")
    return Tx("Kontakt si v Telegrame otvorí {kde} a stlačí Štart – potom oznamy pôjdu. {BEZ_VPLYVU}", kde=kde, BEZ_VPLYVU=Tx(BEZ_VPLYVU))


def paticka(conn, uid=U):
    """Text pridaný na koniec každého oznamu robota; značky {spravca} / {spravcovi} … sa nahradia menom z nastavení inštalácie.
    Krok 9 angličtiny: predvolená veta programu (db.TG_PATICKA) ide v inej než slovenskej inštalácii v jazyku inštalácie s menom správcu
    bez pádu (auto_odpoved.meno_spravcu); vlastná veta inštalácie je údaj a nemení sa. V slovenskej inštalácii znak po znaku ako doteraz."""
    t = (db.get_setting(conn, PATICKA_KEY, uid) or "").strip()
    if t == db.TG_PATICKA and jazyk_instalacie() != ZDROJOVY:
        from src.modules import auto_odpoved   # noqa: E402 – až pri použití (auto_odpoved načíta veľa modulov služby)
        return Txi(db.TG_PATICKA, spravcovi=auto_odpoved.meno_spravcu("DAT"))
    return spravca.dopln(t)


def _posledna_prijata(conn, chat_id):
    r = conn.execute("SELECT MAX(created_at) FROM msg_messages WHERE kind='telegram' AND direction='in' AND ext_ref LIKE ?",
                     (f"{messages_tg.PREFIX}{int(chat_id)}:%",)).fetchone()
    return _cas(r[0]) if r and r[0] else None


def stav(conn, uid, case_id, teraz=None):
    """Stav ciest pre vlákno prípadu → None (prípad bez Telegram kontaktu) alebo
    {chat_id, rozhovor: {stav: otvorene|zamknute|bez_spojenia, do, dovod}, oznam: {stav: funguje|neoverene|neda_sa, dovod, paticka},
     cakajuce: [{outbox_id, msg_id, chyba}]}."""
    cid = (case_id or "").strip().lower()
    chat = messages_tg.chat_for_case(conn, uid, cid)
    if not chat:
        return None
    teraz = teraz or _now()
    prijata = _posledna_prijata(conn, chat)
    odm = conn.execute("SELECT MAX(sent_at) FROM tg_outbox WHERE user_id=? AND chat_id=? AND message_id IS NULL AND error LIKE 'NEDORUČENÉ:%'",
                       (int(uid), chat)).fetchone()[0]
    odmietnute = _cas(odm) if odm else None
    kanal = (db.get_setting(conn, "tg_kanal.enabled", U) or "0").strip() == "1"
    if kanal and not (db.get_setting(conn, "tg_kanal.bc", U) or "").strip():
        roz = {"stav": "bez_spojenia", "do": None, "dovod": Tx("robot v profile nie je spojený s účtom (Telegram Business)")}
    elif prijata and teraz - prijata < timedelta(hours=OKNO_H) and not (odmietnute and odmietnute > prijata):
        roz = {"stav": "otvorene", "do": (prijata + timedelta(hours=OKNO_H)).isoformat(), "dovod": ""}
    else:
        roz = {"stav": "zamknute", "do": None,
               "dovod": dovod_text(DOVOD_OKNO) if prijata else Tx("kontakt do rozhovoru ešte nenapísal (pravidlo Telegramu: 24 hodín od jeho správy)")}
    chyba = (db.get_setting(conn, CHYBA_KEY + str(chat), uid) or "").strip()
    bol = conn.execute("SELECT 1 FROM msg_messages WHERE kind='telegram' AND direction='out' AND (ext_ref LIKE ? OR ext_ref LIKE ?) "
                       "AND COALESCE(json_extract(meta, '$.actor'), '') != 'tg-most' LIMIT 1",
                       (f"tgout:{chat}:%", f"tgsys:{chat}:%")).fetchone()
    ozn = {"stav": "neda_sa" if chyba else "funguje" if bol else "neoverene", "dovod": dovod_text(chyba), "paticka": paticka(conn, uid),
           "rada": rada_oznamu(conn, uid, chyba)}
    cak = [{"outbox_id": r["id"], "msg_id": r["msg_id"], "chyba": r["error"] or ""} for r in conn.execute(
        "SELECT id, msg_id, error FROM tg_outbox WHERE user_id=? AND case_id=? AND sent_at IS NULL ORDER BY id", (int(uid), cid))]
    return {"chat_id": chat, "rozhovor": roz, "oznam": ozn, "cakajuce": cak}


def uzavri(conn, uid, outbox_id, stav_p, dovod, actor="tg-kanal"):
    """Položka fronty sa už nebude skúšať: stav_p = 'nedorucene' (Telegram odmietol natrvalo) | 'zrusene' (zrušil správca)."""
    r = conn.execute("SELECT id, msg_id, case_id, sent_at FROM tg_outbox WHERE id=? AND user_id=?", (int(outbox_id), int(uid))).fetchone()
    if not r:
        raise ValueError(Tx("položka fronty nenájdená"))
    if r["sent_at"]:
        raise ValueError(Tx("položka fronty je už vybavená"))
    zrusene = stav_p == "zrusene"
    dovod = str(dovod or "").strip()[:200]
    now = _now().isoformat()
    conn.execute("UPDATE tg_outbox SET sent_at=?, message_id=NULL, error=? WHERE id=?",
                 (now, ((Tx_("ZRUŠENÉ: ") if zrusene else Tx_("NEDORUČENÉ: ")) + dovod)[:300], r["id"]))
    if r["msg_id"]:
        conn.execute("UPDATE msg_messages SET body=REPLACE(body, ?, ?), meta=json_set(COALESCE(meta,'{}'), '$.tg_stav', ?, '$.tg_dovod', ?) WHERE id=?",
                     (CAKA, ZRUSENE if zrusene else NEDORUCENE + dovod, "zrusene" if zrusene else "nedorucene", dovod, r["msg_id"]))
    audit.log(conn, uid, actor, "tg_outbox_zrusene" if zrusene else "tg_outbox_nedorucene", r["case_id"], None, ok=zrusene,
              detail=f"outbox={r['id']} {dovod}")
    return {"id": r["id"], "stav": "zrusene" if zrusene else "nedorucene", "dovod": dovod}


def zrus(conn, uid, case_id, outbox_id, actor="ui"):
    cid = (case_id or "").strip().lower()
    r = conn.execute("SELECT case_id FROM tg_outbox WHERE id=? AND user_id=?", (int(outbox_id), int(uid))).fetchone()
    if not r or r["case_id"] != cid:
        raise ValueError(Tx("položka fronty nepatrí tomuto prípadu"))
    return uzavri(conn, uid, outbox_id, "zrusene", Txi("zrušil správca"), actor)


def oznam(conn, uid, case_id, text, actor="ui"):
    """Oznam robota centrály kontaktu prípadu (text + pätička). → {chat_id, thread_id, msg_id, message_id}.
    ValueError = neodoslané (dôvod po slovensky); trvalé odmietnutie sa zapamätá pre stav cesty."""
    from src.modules import notify
    from src.modules import tg_kanal_api as api
    cid = (case_id or "").strip().lower()
    text = (text or "").strip()
    if not text:
        raise ValueError(Tx("prázdna správa"))
    chat = messages_tg.chat_for_case(conn, uid, cid)
    if not chat:
        raise ValueError(Tx("prípad nemá Telegram kontakt (účastník s adresou tg:<chat_id>)"))
    pat = paticka(conn, uid)
    if not pat:
        raise ValueError(Tx("chýba pätička oznamu (nastavenie {PATICKA_KEY}) – bez nej sa oznam neposiela", PATICKA_KEY=PATICKA_KEY))
    cely = text + "\n\n" + pat
    if len(cely) > 4000:
        raise ValueError(Tx("správa je dlhšia ako 4000 znakov (limit Telegramu)"))
    ok, dovod = comm_firewall.over_dorucenie(conn, uid, chat, actor, None)
    if not ok:
        conn.commit()
        raise ValueError(Tx("poistka komunikácie: ") + dovod)
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":   # skúšobná inštancia / testy: skutočným kontaktom sa nič neposiela
        raise ValueError(Tx("odosielanie robotom je v tejto inštancii vypnuté (OFFICE_AI_NOTIFY=0)"))
    token = notify._token(conn, uid)
    if not token:
        raise ValueError(Tx("robot centrály nemá token (nastavenie notify.telegram_token_file)"))
    try:
        res = api.call(token, "sendMessage", {"chat_id": chat, "text": cely, "disable_web_page_preview": "true"})
    except api.ApiChyba as e:
        d = trvaly_dovod(str(e))
        if d:
            db.set_settings(conn, {CHYBA_KEY + str(chat): d}, uid)
        audit.log(conn, uid, actor, "tg_oznam", cid, None, ok=False, detail=f"chat={chat} {api._maska(e)}", commit=True)
        raise ValueError(Tx("oznam nedoručený: ") + (dovod_text(d) if d else api._maska(e))) from None
    mid = (res or {}).get("message_id")
    db.set_settings(conn, {CHYBA_KEY + str(chat): ""}, uid)
    msg_id = messages_tg.record_sent(conn, uid, chat, cely, message_id=mid, label=Txi("📣 oznam robota"), actor=actor,
                                     sender_label=None if actor.startswith("claude") else spravca.autor())
    conn.execute("UPDATE msg_messages SET meta=json_set(COALESCE(meta,'{}'), '$.cesta', 'oznam') WHERE id=?", (msg_id,))
    tid = conn.execute("SELECT thread_id FROM msg_messages WHERE id=?", (msg_id,)).fetchone()["thread_id"]
    conn.execute("UPDATE msg_members SET last_read_msg_id=MAX(last_read_msg_id, ?) WHERE thread_id=? AND user_id=?", (msg_id, tid, int(uid)))
    audit.log(conn, uid, actor, "tg_oznam", cid, None, ok=True, detail=f"chat={chat} message_id={mid} len={len(text)}")
    return {"chat_id": chat, "thread_id": tid, "msg_id": msg_id, "message_id": mid}


def meta_pre_ui(m):
    """Údaje správy Telegramu pre obrazovku: cesta (rozhovor | oznam) pri odoslaných, stav (caka | nedorucene | zrusene), outbox_id."""
    try:
        meta = json.loads(m["meta"] or "{}") or {}
    except (TypeError, ValueError):
        meta = {}
    if m["direction"] != "out":
        return {}
    ext = m["ext_ref"] or ""
    mimo_fronty = ext.startswith("tgsys:") or (ext.startswith("tgout:") and ext.count(":") == 2)
    cesta = meta.get("cesta") or ("oznam" if mimo_fronty and meta.get("actor") != "tg-most" else "rozhovor")
    body = m["body"] or ""
    st = meta.get("tg_stav") or ("caka" if body.endswith(CAKA.strip()) else None)
    return {"cesta": cesta, "tg_stav": st, "outbox_id": meta.get("outbox_id")}
