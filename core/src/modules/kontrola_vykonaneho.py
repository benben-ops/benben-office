"""Kontrola vykonaného (27. 11. 2026, pokyn správcu Telegram 8873–8883; návrh docs/navrhy/navrh-kontrola-vykonaneho-a-zoznamy-vysledkov-v2).

Mail, ktorému AI dala druh „do“ (treba konať) alebo „wait“ (čaká sa), ostával takto označený aj vtedy, keď prácu už urobil automat.
Tento modul stav opraví: mail dostane rozhodnutie „vybavené“ s pôvodcom automat a dôvodom → štítok „✔ vybavené – auto“.

Dve cesty:
  oznac(conn, user_id, rowid, dovod)   PRIAMY ZÁPIS – volá automat vo chvíli, keď prácu dokončil (reviews.process). Jeden zápis, bez hľadania.
  skontroluj(user_id=None, okno_dni=…) POISTKA – po každom behu pošty (pipeline/run.py) prejde LEN maily prijaté v okne (predvolene 3 dni)
                                       s druhom do/wait, ktoré ešte nie sú vybavené, a hľadá dôkaz konania podľa tabuľky DOKAZY.
                                       Dôkazy sa načítajú jedným dotazom na druh dôkazu, nie dotazom na každý mail.
  auto_map(conn, user_id)              {email_id: {kto, dovod, ts}} mailov, ktorých posledné „vybavené“ zapísal automat (pre serialize.mails).

Dôkazy (DOKAZY) – zámerne úzke, aby „vybavené“ nevzniklo omylom:
  recenzia_odoslana   úspešný záznam udalostí `review_reply_sent` s cieľom = tento mail (automat recenzií odoslal návrh odpovede)
  kopia_recenzie      mail prišiel z vlastnej adresy používateľa a predmet má presný tvar, ktorý skladá reviews.build_mail
                      (kontrolná kópia návrhu, ktorý automat odoslal)
  pravidlo_auto       nad mailom úspešne dobehlo pravidlo pošty v režime AUTO (automation_runs ok, spúšťač mail:<číslo>, mail_rules.rezim = auto);
                      platí samo pre každé budúce pravidlo v režime auto, režim návrh sa neráta
Ďalší automat sa pridá jedným riadkom v DOKAZY alebo priamym volaním oznac().

Nemení: emails.ai_kind (ostáva vidno, čo povedala AI), IMAP, priečinok. Vratné akciou undone (tlačidlo „vrátiť medzi otvorené“).
Fail-open: chyba kontroly nikdy nezastaví beh pošty.
"""
import time

from src.store import db
from src.modules import audit, autoproc, mail_state, actions_done, vysledky_zapis
from src.i18n import Txi

AKTER = "automation"                 # pôvodca v zázname udalostí (rovnaký ako pri pravidlách pošty)
OKNO_DNI = 3                         # poistka prechádza len maily prijaté za posledné 3 dni (jednorazový prepočet zadá väčšie okno)
DRUHY = ("do", "wait")
NIE_AUTOMAT = tuple(vysledky_zapis.LUDIA) + ("reply",)   # človek (obrazovka, asistent, vlastný Telegram) a označenie po odoslaní odpovede


def oznac(conn, user_id, rowid, dovod, actor=AKTER):
    """Zapíše „vybavené“ pre mail (rozhodnutie done + záznam udalostí s dôvodom). Už vybavený mail nemení. → True, ak zapísal."""
    r = conn.execute("SELECT rowid, id, account_id FROM emails WHERE rowid=? AND user_id=?", (int(rowid), user_id)).fetchone()
    if not r or r["id"] in actions_done.handled_map(conn, user_id):
        return False
    mail_state.record_decision(conn, r["id"], "done", user_id)
    autoproc.on_decision(conn, user_id, r["id"], "done")
    audit.log(conn, user_id, actor, "done", r["id"], r["account_id"], ok=True, detail=str(dovod)[:300])
    return True


def auto_map(conn, user_id):
    """{email_id: {kto, dovod, ts}} – posledný úspešný záznam done/undone k mailu je „done“ a zapísal ho automat."""
    posledny = {}
    for r in conn.execute("SELECT target, actor, action, detail, ts FROM audit_log WHERE user_id=? AND ok=1 "
                          "AND action IN ('done','undone') ORDER BY id", (user_id,)):
        posledny[r["target"]] = r
    return {t: {"kto": r["actor"], "dovod": r["detail"] or "", "ts": r["ts"] or 0} for t, r in posledny.items()
            if r["action"] == "done" and str(r["actor"] or "").strip().lower() not in NIE_AUTOMAT}


def _dokaz_recenzia(conn, uid, mails, od):
    odoslane = {str(r["target"]): r["ts"] for r in conn.execute(
        "SELECT target, ts FROM audit_log WHERE user_id=? AND action='review_reply_sent' AND ok=1 AND ts>=?", (uid, od))}
    return {m["rowid"]: Txi("automat recenzií odoslal návrh odpovede {kedy}", kedy=time.strftime("%d. %m. %Y %H:%M", time.localtime(odoslane[str(m["rowid"])])))
            for m in mails if str(m["rowid"]) in odoslane}


def _dokaz_kopia(conn, uid, mails, od):
    from src.modules import actions, reviews
    vlastne = {(a.get("email") or "").strip().lower() for a in (actions._accounts() or {}).values()} - {""}
    vzor = reviews.predmet_navrhu_re()
    return {m["rowid"]: Txi("kontrolná kópia návrhu, ktorý odoslal automat recenzií")
            for m in mails if (m["from_addr"] or "").strip().lower() in vlastne and vzor.match((m["subject"] or "").strip())}


def _dokaz_pravidlo_auto(conn, uid, mails, od):
    """Všeobecné pravidlo (správca 27. 11. 2026): nad mailom úspešne dobehlo pravidlo pošty v režime AUTO → práca je hotová.
    Pravidlo v režime návrh sa neráta (pripravilo len návrh). Väzba je presná: beh má spúšťač `mail:<číslo mailu>`."""
    rowids = {m["rowid"] for m in mails}
    out = {}
    for r in conn.execute(
            "SELECT r.trigger_ref, r.started, COALESCE(a.nazov, r.key) AS nazov FROM automation_runs r "
            "JOIN mail_rules m ON m.nazov = r.key AND m.user_id = r.user_id AND m.rezim = 'auto' "
            "LEFT JOIN automations a ON a.key = r.key "
            "WHERE r.user_id = ? AND r.status = 'ok' AND r.trigger_ref LIKE 'mail:%' AND CAST(strftime('%s', r.started) AS INTEGER) >= ? ORDER BY r.id", (uid, od)):
        cislo = r["trigger_ref"][5:]
        if cislo.isdigit() and int(cislo) in rowids:
            out[int(cislo)] = Txi("automatizácia „{nazov}“ úspešne dobehla {kedy}", nazov=r["nazov"], kedy=str(r["started"])[:16].replace("T", " "))
    return out


DOKAZY = (("recenzia_odoslana", _dokaz_recenzia), ("kopia_recenzie", _dokaz_kopia), ("pravidlo_auto", _dokaz_pravidlo_auto))


def skontroluj(user_id=None, okno_dni=OKNO_DNI, zapis=True):
    """Poistka po behu pošty. → {user_id: [(rowid, kľúč dôkazu, dôvod), …]}. zapis=False = len zistí, nič nezapíše."""
    od = int(time.time()) - int(okno_dni) * 86400
    out = {}
    conn = db.get_conn()
    try:
        sql = ("SELECT rowid, id, user_id, from_addr, subject FROM emails WHERE ai_kind IN ('do','wait') AND COALESCE(ts,0)>=? "
               "AND COALESCE(folder,'') NOT IN ('archived','trash')")
        par = [od]
        if user_id is not None:
            sql += " AND user_id=?"; par.append(int(user_id))
        podla = {}
        for r in conn.execute(sql, par):
            podla.setdefault(r["user_id"], []).append(r)
        for uid, rows in podla.items():
            vybavene = actions_done.handled_map(conn, uid)
            mails = [r for r in rows if r["id"] not in vybavene]
            if not mails:
                continue
            najdene = {}
            for kluc, fn in DOKAZY:
                for rowid, dovod in fn(conn, uid, mails, od).items():
                    najdene.setdefault(rowid, (kluc, dovod))
            for rowid, (kluc, dovod) in najdene.items():
                if not zapis or oznac(conn, uid, rowid, dovod):
                    out.setdefault(uid, []).append((rowid, kluc, dovod))
        if zapis:
            conn.commit()
    finally:
        conn.close()
    return out
