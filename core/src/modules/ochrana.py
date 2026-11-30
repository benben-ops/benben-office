"""Ochrana dôležitých správ pred kategóriou „šum“ a pred hromadným mazaním (25. 11. 2026).

Vznik: 25. 11. 2026 hromadné „Kôš“ z obrazovky presunulo 89 správ naraz, medzi nimi správy zo školy s hviezdičkou, s odosielateľom
v prípade a s otvorenými akciami prípadu. Kategóriu „šum“ dostali preto, že všetky roly používateľa dali relevanciu „noise“
(súkromná vec nemá rolu) – triage vzal najsilnejšiu úroveň rolí aj vtedy, keď bola slabšia než priorita AI.

Chránená správa (dôvody v poradí kódov DOVODY):
  hviezdicka  emails.starred = 1 (\\Flagged)
  pripad      odosielateľ (prípad podľa e-mailu) alebo doména (prípad podľa domény) je sledovaný prípad (cases.watched=1, blocked=0)
  sledovanie  účinný verdikt sender_policy (policy.resolve – e-mail aj doména, rovnaké poradie ako triage) je watch alebo case
  akcia       otvorená vyžadovaná akcia prípadu k správe (case_actions: stav pending|accepted|modified, druh reply|task|event)
  uloha       otvorená úloha naviazaná na správu (tasks.linked_email_id, stav ≠ done)
Pre kategóriu navyše:
  konanie     AI určila ai_kind „do“ (treba konať) alebo „wait“ (čaká sa) – iné hodnoty triage nepozná (VALID_KIND = do|wait|info)

Pravidlá:
  - kategória: chránená správa alebo správa s konaním nesmie mať ai_category='noise' – dostane najmenej 'info' (kategoria()).
  - hromadné mazanie a hromadné akcie AI vynechajú chránené správy (dovody = bez „konanie“); výslovné zmazanie jednej správy ostáva.
    Aj trvalé mazanie (25. 11. 2026): hromadné „Natrvalo vymazať“ (actions_bulk purge), vyprázdnenie Koša (actions_flags.empty_trash –
    obrazovka aj akcia AI/centrály) a automatické čistenie schránok (maintenance.cleanup) chránené správy natrvalo nevymažú (veta_kos()).
  - kategória sa nevráti na šum ani pri importe stavu správ (sync._import_email_state) a pri pravidle podvodu (triage_examples).
  - zdvihni_sum() = prepočet existujúcich správ s ai_category='noise' (po hviezdičke, po zaradení do prípadu, po policy watch,
    po vzniku úlohy a v jednorazovom skripte scripts/ochrana_prepocet.py). Funkcie NEcommitujú (commit robí volajúci).
"""
from src.store import db
from src.i18n import Tx, Tx_

DOVODY = ("hviezdicka", "pripad", "sledovanie", "akcia", "uloha")
KONANIE = ("do", "wait")
SILNE_VERDIKTY = ("watch", "case")            # policy.STRENGTH ≥ watch
NAJMENEJ = "info"
VETA_KOS = Tx_("V Koši ostali chránené správy: {n} – majú hviezdičku, prípad alebo otvorenú úlohu; obnov ich alebo ich vymaž jednotlivo.")
DOVOD_TEXT = {"hviezdicka": Tx_("hviezdička"), "pripad": Tx_("prípad"), "sledovanie": Tx_("sledovaný odosielateľ"),
              "akcia": Tx_("otvorená akcia prípadu"), "uloha": Tx_("otvorená úloha"), "konanie": Tx_("AI: treba konať alebo sa čaká")}
_STLPCE = "rowid, id, from_addr, domain, starred, ai_kind, ai_category"
_DAVKA = 400


def _davky(seq):
    seq = list(seq)
    for i in range(0, len(seq), _DAVKA):
        yield seq[i:i + _DAVKA]


def _pripady(conn, user_id):
    """(adresy, domény) sledovaných prípadov usera – rovnaké pravidlo ako serialize.mails (m.case)."""
    adresy, domeny = set(), set()
    for r in conn.execute("SELECT id, kind FROM cases WHERE user_id=? AND watched=1 AND COALESCE(blocked,0)=0", (int(user_id),)):
        (adresy if (r["kind"] or "domain") == "email" else domeny).add((r["id"] or "").strip().lower())
    return adresy, domeny


def _otvorene(conn, user_id, email_ids):
    """(id správ s otvorenou akciou prípadu, id správ s otvorenou úlohou)."""
    akcie, ulohy = set(), set()
    stavy = tuple(db.CASE_ACTION_OPEN)
    for ch in _davky([i for i in email_ids if i]):
        q = ",".join("?" * len(ch))
        akcie.update(r[0] for r in conn.execute(
            f"SELECT DISTINCT email_id FROM case_actions WHERE user_id=? AND email_id IN ({q}) "
            f"AND status IN ({','.join('?' * len(stavy))}) AND kind IN ('reply','task','event')", (int(user_id), *ch, *stavy)))
        ulohy.update(r[0] for r in conn.execute(
            f"SELECT DISTINCT linked_email_id FROM tasks WHERE user_id=? AND linked_email_id IN ({q}) "
            f"AND COALESCE(status,'open') != 'done'", (int(user_id), *ch)))
    return akcie, ulohy


def dovody_riadkov(conn, user_id, rows, konanie=False):
    """{rowid: [kódy dôvodov]} len pre chránené riadky. rows = riadky emails so stĺpcami rowid, id, from_addr, domain, starred
    (+ ai_kind pri konanie=True). konanie=True pridá dôvod „konanie“ (len pre pravidlo kategórie)."""
    from src.modules import policy, roles as roles_mod
    rows = list(rows or ())
    if not rows:
        return {}
    adresy, domeny = _pripady(conn, user_id)
    akcie, ulohy = _otvorene(conn, user_id, [r["id"] for r in rows])
    roly = roles_mod.role_ids_for_user(conn, user_id)
    verdikty, out = {}, {}
    for r in rows:
        adr = (r["from_addr"] or "").strip().lower()
        dom = (r["domain"] or "").strip().lower() or (adr.split("@", 1)[1] if "@" in adr else "")
        d = []
        if r["starred"]:
            d.append("hviezdicka")
        if (adr and adr in adresy) or (dom and dom in domeny):
            d.append("pripad")
        if (adr, dom) not in verdikty:
            verdikty[(adr, dom)] = policy.resolve(conn, user_id, adr, dom, roly)[0] if (adr or dom) else None
        if verdikty[(adr, dom)] in SILNE_VERDIKTY:
            d.append("sledovanie")
        if r["id"] in akcie:
            d.append("akcia")
        if r["id"] in ulohy:
            d.append("uloha")
        if konanie and (r["ai_kind"] or "") in KONANIE:
            d.append("konanie")
        if d:
            out[r["rowid"]] = d
    return out


def chranene(conn, user_id, rowids):
    """{rowid: [dôvody]} chránených správ zo zoznamu rowid (len správy usera; bez „konanie“) – hromadné mazanie a akcie AI."""
    rows = []
    for ch in _davky(int(x) for x in (rowids or ())):
        q = ",".join("?" * len(ch))
        rows += conn.execute(f"SELECT {_STLPCE} FROM emails WHERE user_id=? AND rowid IN ({q})", (int(user_id), *ch)).fetchall()
    return dovody_riadkov(conn, user_id, rows)


def kategoria(kategoria_ai, kind, dovody):
    """Výsledná kategória: 'noise' pri chránenej správe alebo pri konaní (ai_kind do|wait) → 'info'; inak bez zmeny."""
    if kategoria_ai == "noise" and (dovody or (kind or "") in KONANIE):
        return NAJMENEJ
    return kategoria_ai


def kategoria_mailu(conn, user_id, rowid, kategoria_ai, kind):
    """kategoria() pre jeden uložený mail (triage – ešte pred zápisom výsledku AI)."""
    if kategoria_ai != "noise":
        return kategoria_ai
    if (kind or "") in KONANIE:
        return NAJMENEJ
    return kategoria(kategoria_ai, kind, chranene(conn, user_id, [rowid]).get(int(rowid)))


def zdvihni_sum(conn, user_id, where_sql="1=1", params=(), zapis=True):
    """Prepočet: správy usera s ai_category='noise' (a podmienkou where_sql), ktoré podľa pravidla šum mať nesmú → 'info'.
    → [(rowid, [dôvody])]; zapis=False = len výpis (nič nemení). Bez commitu."""
    rows = conn.execute(f"SELECT {_STLPCE} FROM emails WHERE user_id=? AND ai_category='noise' AND ({where_sql})",
                        (int(user_id), *params)).fetchall()
    zmeny = sorted(dovody_riadkov(conn, user_id, rows, konanie=True).items())
    if zapis:
        for ch in _davky(rid for rid, _ in zmeny):
            q = ",".join("?" * len(ch))
            conn.execute(f"UPDATE emails SET ai_category=? WHERE user_id=? AND ai_category='noise' AND rowid IN ({q})",
                         (NAJMENEJ, int(user_id), *ch))
    return zmeny


def zdvihni_kluc(conn, kluc, user_id, scope="me"):
    """Po policy watch/case (set_policy): prepočet správ s kľúčom email:<adresa> | domain:<doména>. scope me → user;
    all → všetci používatelia; role:<id> → používatelia s rolou. → počet zmenených."""
    typ, _, val = (kluc or "").partition(":")
    if typ not in ("email", "domain") or not val:
        return 0
    if scope == "me":
        users = [int(user_id)]
    elif scope == "all":
        users = [r[0] for r in conn.execute("SELECT id FROM users")]
    else:
        users = [r[0] for r in conn.execute("SELECT user_id FROM user_roles WHERE role_id=?", (scope.partition(":")[2],))]
    pole = "lower(from_addr)" if typ == "email" else "lower(domain)"
    return sum(len(zdvihni_sum(conn, u, f"{pole}=?", (val.lower(),))) for u in users)


def zdvihni_pripad(conn, user_id, case_id, kind=None):
    """Po zaradení do prípadu (watch_case, hviezdička): prepočet správ odosielateľa alebo domény prípadu. → počet zmenených."""
    cid = (case_id or "").strip().lower()
    if not cid:
        return 0
    kind = kind or ("email" if "@" in cid else "domain")
    pole = "lower(from_addr)" if kind == "email" else "lower(domain)"
    return len(zdvihni_sum(conn, user_id, f"{pole}=?", (cid,)))


def zdvihni_mail(conn, user_id, email_id):
    """Po vzniku úlohy alebo akcie k správe (emails.id): prepočet jednej správy. → počet zmenených."""
    return len(zdvihni_sum(conn, user_id, "id=?", (email_id,)))


def veta_kos(n):
    """Výsledok trvalého mazania (hromadné „Natrvalo vymazať“, vyprázdnenie Koša), keď chránené správy ostali v Koši (jazyk požiadavky)."""
    return Tx(VETA_KOS, n=n)


def popis(dovody):
    """Dôvody ako text pre človeka (jazyk požiadavky)."""
    return ", ".join(Tx(DOVOD_TEXT[d]) for d in dovody if d in DOVOD_TEXT)
