"""IMAP konektor — pripojenie, fetch, normalizácia. Provider-agnostické.

Read-only fetch (BODY.PEEK, mailbox EXAMINE → nemení flagy).
Normalizovaný dict = kontrakt pre celý zvyšok systému.
Žiadne Google API — čistý imaplib.
"""
import email
import imaplib
import os
import re
import ssl
from datetime import datetime, timezone, timedelta
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime, getaddresses
from html import unescape
from src.connectors import html_bloky
from src.modules import automaty, overenie_odosielatela
from src.i18n import Tx, Txi

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load_secret(secret_ref):
    """Načíta App Password zo súboru. Formát: 'email apppassword' alebo len 'apppassword'.
    Heslo sa NIKDY nevracia do logov — len do IMAP/SMTP login."""
    path = secret_ref if os.path.isabs(secret_ref) else os.path.join(BASE_DIR, secret_ref)
    if not os.path.exists(path):
        raise FileNotFoundError(Tx("Secret neexistuje: {path}", path=path))
    with open(path) as f:
        tokens = f.read().strip().split()
    email_in_file = next((t for t in tokens if "@" in t), None)
    pw = "".join(t for t in tokens if t != email_in_file)
    if len(pw) < 6:
        raise ValueError(Tx("App Password musí mať aspoň 6 znakov"))
    return email_in_file, pw


def _decode(s):
    try:
        return str(make_header(decode_header(s))) if s else ""
    except Exception:
        return s or ""


def _addr_parts(header_value):
    """('Name', 'email@dom', 'dom') z 'Name <email>' formátu."""
    pairs = getaddresses([header_value or ""])
    if not pairs:
        return "", "", ""
    name, addr = pairs[0]
    name = _decode(name)
    addr = (addr or "").lower()
    domain = addr.split("@")[-1] if "@" in addr else ""
    if not name:
        name = addr.split("@")[0] if addr else ""
    return name, addr, domain


# Charset-robustné dekódovanie tela: deklarovaný → bežné SK/CZ kódovania → najmenej-�.
_CHARSET_FALLBACK = ["utf-8", "windows-1250", "iso-8859-2", "windows-1252", "iso-8859-1"]
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MID_ZAKAZANE_RE = re.compile(r'["\\\x00-\x1f\x7f]')   # O4: znaky, ktoré by v reťazci IMAP v úvodzovkách ukončili alebo zmenili argument
_NAZOV_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")   # názov prílohy: všetky riadiace znaky vrátane CR, LF a tabulátora


def _decode_bytes(payload, declared=None):
    """Bajty tela → text. Skús deklarovaný charset strict, potom bežné SK/CZ kódovania
    strict; ak nič čisto, vezmi variant s najmenej náhradnými znakmi (U+FFFD)."""
    if not payload:
        return ""
    cands, seen = [], set()
    for cs in [declared] + _CHARSET_FALLBACK:
        cs = (cs or "").strip().lower()
        if cs and cs not in seen:
            seen.add(cs)
            cands.append(cs)
    # 1) prvý charset, ktorý dekóduje BEZ chyby
    for cs in cands:
        try:
            return payload.decode(cs, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
    # 2) najmenej-� fallback
    best, best_bad = None, None
    for cs in cands:
        try:
            txt = payload.decode(cs, errors="replace")
        except LookupError:
            continue
        bad = txt.count("�")
        if best is None or bad < best_bad:
            best, best_bad = txt, bad
    return best if best is not None else payload.decode("utf-8", errors="replace")


def _clean_text(s):
    """Odstráni riadiace byty (okrem \\n, \\t) zo zdrojovo rozbitého MIME."""
    return _CTRL_RE.sub("", s or "")


# 18. 11. 2026 (Bohuslav, TG – „zobrazenie mailov je v niektorých prípadoch neštandardné"): telo sa na obrazovke vykresľuje ako
# Markdown, takže odsadený text = blok kódu a prázdne odsadené riadky zaberú celý limit znakov. Preto sa text pred uložením upratuje
# (_tidy_text), tabuľky a odkazy z HTML sa zachovajú (_html_to_text) a keď je textová časť mailu zjavne pokazená (väčšinou medzery
# alebo vypísané štýly), použije sa HTML časť (_extract_body).
_LINK_MAX = 800      # dlhší odkaz (sledovacie adresy) sa do textu nevkladá – ostane len jeho popis
_CELL = "\x1f"       # dočasná značka konca bunky tabuľky


def _tidy_text(s):
    """Upratanie textu tela: bez vypísaných štýlov, bez odsadenia riadkov, najviac jeden prázdny riadok za sebou.
    Vracia (text, nasli_sa_styly)."""
    s = (s or "").replace("\r\n", "\n").replace("\r", "\n")
    s, n = html_bloky.bez_stylov(s)   # A5 (1. 12. 2026): vypísané štýly a ich komentáre v čase úmernom dĺžke (pôvodné výrazy: html_bloky.py)
    if n:
        s = html_bloky.bez_css_komentarov(s)
    lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in s.split("\n")]
    s = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return s.strip(), bool(n)


def _html_link(adresa, popis):
    url = unescape(adresa or "").strip()
    text = re.sub(r"\s+", " ", unescape(html_bloky.bez_znaciek(popis or ""))).strip()
    if not text:
        return " "
    if not re.match(r"(?i)^(https?://|mailto:)", url) or len(url) > _LINK_MAX or text == url or "]" in text or ")" in url:
        return " " + text + " "
    return " [" + text + "](" + url + ") "


# A5 (1. 12. 2026): telo je od cudzieho odosielateľa → pred spracovaním sa oreže a bloky script/style/head/title a komentáre HTML sa
# odstraňujú jedným prechodom (src/connectors/html_bloky.py; pôvodné dva výrazy mali pri neukončenom bloku čas rastúci s druhou mocninou).
TELO_MAX_SPRACOVANIE = 500_000


def _html_to_text(html):
    text = html_bloky.bez_komentarov(html_bloky.bez_blokov(html or ""))
    text = re.sub(r"[\r\n\t]+", " ", text)                     # zalomenia zdroja HTML nie sú zalomenia textu
    text = html_bloky.odkazy(text, _html_link)
    text = re.sub(r"(?i)</(td|th)\s*>", _CELL, text)
    text = html_bloky.polozky_zoznamu(text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|table|li|ul|ol|h[1-6]|blockquote)\s*>", "\n", text)
    text = html_bloky.bez_znaciek(text)
    text = unescape(text).replace("\xa0", " ")  # dekóduj VŠETKY HTML entity (&#225;→á, &aacute;→á, &nbsp;→ …)
    rows = []
    for ln in text.split("\n"):
        if _CELL in ln:                                         # riadok tabuľky: neprázdne bunky oddelené zvislou čiarou
            ln = " | ".join(c for c in (re.sub(r"\s+", " ", c).strip() for c in ln.split(_CELL)) if c)
        rows.append(ln)
    return _tidy_text("\n".join(rows))[0]


def _extract_body(msg, max_chars):
    """Text body z email.message.Message — preferuj text/plain, fallback html→text."""
    plain, html = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if "attachment" in str(part.get("Content-Disposition", "")).lower():
                continue
            ctype = part.get_content_type()
            try:
                payload = part.get_payload(decode=True)
                if payload is None:
                    continue
                decoded = _decode_bytes(payload, part.get_content_charset())
            except Exception:
                continue
            if ctype == "text/plain" and not plain:
                plain = decoded
            elif ctype == "text/html" and not html:
                html = decoded
    else:
        try:
            payload = msg.get_payload(decode=True)
            decoded = _decode_bytes(payload, msg.get_content_charset())
        except Exception:
            decoded = ""
        if msg.get_content_type() == "text/html":
            html = decoded
        else:
            plain = decoded
    plain, html = plain[:TELO_MAX_SPRACOVANIE], html[:TELO_MAX_SPRACOVANIE]   # A5: orezanie PRED spracovaním (max_chars sa uplatní až po ňom)
    raw = plain.strip()
    body, css = _tidy_text(raw)
    if html.strip() and (not body or css or (len(raw) > 500 and len(body) < 0.6 * len(raw))):
        body = _html_to_text(html) or body                      # textová časť chýba alebo je pokazená → HTML časť
    return _clean_text(body)[:max_chars]


def _extract_attachments(msg):
    """Prílohy + inline časti z message → list dictov (vrátane payload bytes).
    Telové časti (text/plain, text/html bez filename/CID) sa preskočia."""
    out = []
    if not msg.is_multipart():
        return out
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        ctype = part.get_content_type()
        disp = str(part.get("Content-Disposition", "")).lower()
        cid = part.get("Content-ID")
        filename = part.get_filename()
        # telové časti (bez názvu aj bez CID) nie sú prílohy
        if not filename and not cid and ctype in ("text/plain", "text/html"):
            continue
        is_attachment = "attachment" in disp
        is_inline = (not is_attachment) and ("inline" in disp or cid is not None)
        if not (is_attachment or is_inline or filename):
            continue
        try:
            payload = part.get_payload(decode=True)
        except Exception:
            payload = None
        if payload is None:
            continue
        cid_clean = (cid or "").strip().strip("<>") or None
        fname = _decode(filename) if filename else (f"inline-{cid_clean}" if cid_clean else f"inline-{ctype.replace('/', '_')}")
        fname = _NAZOV_CTRL_RE.sub("", fname) or f"inline-{ctype.replace('/', '_')}"   # O1 (30. 11. 2026): názov určuje odosielateľ – bez CR, LF a ostatných riadiacich znakov
        out.append({
            "filename": fname,
            "mime_type": ctype,
            "size_bytes": len(payload),
            "content_id": cid_clean,
            "is_inline": 1 if is_inline else 0,
            "payload": payload,
        })
    return out


def _parse_header_fields(msg, uid, folder, flags, account):
    """Spoločné header-polia z email.message.Message (bez tela). Kontrakt metadát."""
    msg_id = (msg.get("Message-ID") or f"<no-id-{account['id']}-{uid}>").strip()
    from_name, from_addr, domain = _addr_parts(msg.get("From"))
    _, to_addr, _ = _addr_parts(msg.get("To"))

    date_raw = msg.get("Date", "")
    ts = 0
    try:
        dt = parsedate_to_datetime(date_raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = int(dt.timestamp())
    except Exception:
        pass

    thread_ref = (msg.get("In-Reply-To") or msg.get("References") or "").split()
    thread_ref = thread_ref[0].strip() if thread_ref else None
    overenie, overenie_server = overenie_odosielatela.z_hlaviciek(msg, domain)   # B1 (1. 12. 2026): výsledok SPF / DKIM / DMARC od servera schránky

    return {
        "id": msg_id,
        "user_id": account.get("user_id", 1),
        "account_id": account["id"],
        "thread_ref": thread_ref,
        "from_addr": from_addr, "from_name": from_name, "domain": domain,
        "to_addr": to_addr,
        "subject": _decode(msg.get("Subject")) or Txi("(bez predmetu)"),
        "date": date_raw, "ts": ts,
        "snippet": "", "body": "",
        "folder": folder, "flags": flags, "raw_uid": int(uid),
        "unread": 0 if "\\Seen" in flags else 1,
        "automat": 1 if automaty.z_hlaviciek(msg) else 0,   # A11 (1. 12. 2026): správu poslal automat → do režimu Auto sa nepustí
        "overenie": overenie, "overenie_server": overenie_server,   # B1: pass | fail | chyba (hlavička chýba) + kto ju pripísal
    }


def parse_headers(raw_header_bytes, uid, flags, account, folder="INBOX"):
    """HEADER.FIELDS raw → metadata dict (telo prázdne → DB body_fetched=0, lazy fetch)."""
    msg = email.message_from_bytes(raw_header_bytes)
    return _parse_header_fields(msg, uid, folder, flags, account)


def connect(account):
    """IMAP_SSL pripojenie + login. Vracia (conn, email_in_file)."""
    email_in_file, pw = load_secret(account["secret_ref"])
    ctx = ssl.create_default_context()
    conn = imaplib.IMAP4_SSL(account["imap"]["host"], account["imap"]["port"], ssl_context=ctx, timeout=30)
    conn.login(account["email"], pw)
    return conn


def test_connection(account, password=None):
    """Otestuje IMAP login + SELECT INBOX bez zmeny schránky. Vracia {ok, error}.
    password override (inak sa načíta zo secret_ref). Heslo sa nikdy nevracia do výstupu."""
    try:
        if password is None:
            _, pw = load_secret(account["secret_ref"])
        else:
            pw = "".join((password or "").split())  # App Password sa zadáva s medzerami pre čitateľnosť
            if len(pw) < 6:
                return {"ok": False, "error": Tx("App Password musí mať aspoň 6 znakov")}
        ctx = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(account["imap"]["host"], int(account["imap"]["port"]), ssl_context=ctx, timeout=20)
        try:
            conn.login(account["email"], pw)
            typ, _ = conn.select("INBOX", readonly=True)
            if typ != "OK":
                return {"ok": False, "error": Tx("prihlásenie OK, ale INBOX sa neotvoril")}
            return {"ok": True}
        finally:
            _safe_logout(conn)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}


def _special_folders(conn):
    """Mapa special-use flag → názov folderu (rieši lokalizáciu + UTF-7).
    Napr. {'\\All': '[Gmail]/V&AWE-etky spr&AOE-vy', '\\Trash': '[Gmail]/K&APQBYQ-'}"""
    typ, data = conn.list()
    out = {}
    for line in data or []:
        s = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
        m = re.match(r'\((?P<flags>[^)]*)\)\s+"[^"]*"\s+(?P<name>"(?:[^"]*)"|\S+)$', s)
        if not m:
            continue
        flags = m.group("flags")
        name = m.group("name").strip('"')
        for flag in ("\\All", "\\Sent", "\\Trash", "\\Junk", "\\Drafts", "\\Important"):
            if flag in flags:
                out[flag] = name
    return out


# ── Archív (27. 11. 2026): nielen Gmail ─────────────────────────────────────
# Predtým sa hľadal len Gmail priečinok \\All → na bežných schránkach archivácia vždy zlyhala („archív folder (\\All) nenájdený“,
# 467 zlyhaní pravidiel odosielateľov od 14. 10. 2026). Poradie hľadania: \\All (Gmail) → special-use \\Archive → bežný názov → založenie.
_ARCHIVE_NAMES = ("archive", "archives", "archiv", "archív", "archivované", "archivovane")
ARCHIVE_NEW = "Archive"   # názov priečinka, ktorý sa založí, keď schránka žiadny archív nemá (vedľa Koša, v rovnakom mennom priestore)


def _list_folders(conn):
    """[(názov, príznaky, oddeľovač)] z LIST."""
    typ, data = conn.list()
    out = []
    for line in data or []:
        s = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
        m = re.match(r'\((?P<flags>[^)]*)\)\s+"(?P<sep>[^"]*)"\s+(?P<name>"(?:[^"]*)"|\S+)$', s)
        if m:
            out.append((m.group("name").strip('"'), m.group("flags"), m.group("sep") or "/"))
    return out


def _archive_folder(conn, create=False):
    """→ (názov archívneho priečinka | None, gmail: bool). gmail=True = \\All (archív je „všetka pošta“, správa v ňom ostáva aj po návrate).
    create=True: keď schránka archív nemá, založí priečinok ARCHIVE_NEW vedľa Koša; zlyhanie založenia = None (volajúci ohlási chybu)."""
    folders = _list_folders(conn)
    for name, flags, _ in folders:
        if "\\All" in flags:
            return name, True
    for name, flags, _ in folders:
        if "\\Archive" in flags:
            return name, False
    for name, flags, sep in folders:
        if name.split(sep)[-1].lower() in _ARCHIVE_NAMES:
            return name, False
    if not create:
        return None, False
    kos = next(((n, s) for n, f, s in folders if "\\Trash" in f), None)
    prefix = (kos[0].rsplit(kos[1], 1)[0] + kos[1]) if kos and kos[1] in kos[0] else ""
    name = prefix + ARCHIVE_NEW
    try:
        typ, _ = conn.create('"%s"' % name)
        if typ != "OK":
            return None, False
        try:
            conn.subscribe('"%s"' % name)
        except Exception:
            pass
        return name, False
    except Exception:
        return None, False


def archive(account, uid, folder="INBOX"):
    """Archivuje správu (preč z INBOXu do archívu – Gmail \\All, inde priečinok archívu; pozri _archive_folder).
    Žiadne permanentné mazanie. Vracia True pri úspechu."""
    conn = connect(account)
    try:
        target, _gmail = _archive_folder(conn, create=True)
        if not target:
            return False
        conn.select(folder)  # read-write
        dest = '"%s"' % target
        try:
            typ, _ = conn.uid("MOVE", str(uid), dest)  # RFC 6851 (Gmail podporuje)
            if typ == "OK":
                return True
        except imaplib.IMAP4.error:
            pass
        # fallback: COPY do All Mail + \Deleted + EXPUNGE z INBOXu
        conn.uid("COPY", str(uid), dest)
        conn.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)")
        conn.expunge()
        return True
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def _store_flag(account, uid, flag_name, add, folder="INBOX"):
    """UID STORE ±FLAGS (\\Seen / \\Flagged) pre jednu správu. Vracia True len ak server vrátil OK."""
    conn = connect(account)
    try:
        conn.select(folder)  # read-write
        typ, _ = conn.uid("STORE", str(uid), "+FLAGS" if add else "-FLAGS", f"({flag_name})")
        return typ == "OK"
    finally:
        _safe_logout(conn)


def set_seen(account, uid, folder="INBOX", seen=True):
    """Označí správu (podľa UID) ako prečítanú/neprečítanú. Mutuje schránku (read-write select)."""
    return _store_flag(account, uid, "\\Seen", seen, folder)


def set_flagged(account, uid, folder="INBOX", flagged=True):
    """Hviezdička: \\Flagged +/- pre jednu správu (V6 F0/F1)."""
    return _store_flag(account, uid, "\\Flagged", flagged, folder)


# ── Mazanie do Koša (univerzálne, nielen Gmail) ─────────────────────────────
_TRASH_NAMES = ("trash", "deleted", "deleted items", "deleted messages", "bin", "koš", "kos")


def _trash_folder(conn):
    """Nájde Trash/Kôš folder: SPECIAL-USE \\Trash → bežné názvy z LIST. None ak nenájdený."""
    special = _special_folders(conn)
    if special.get("\\Trash"):
        return special["\\Trash"]
    typ, data = conn.list()
    for line in data or []:
        s = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
        m = re.match(r'\((?P<flags>[^)]*)\)\s+"[^"]*"\s+(?P<name>"(?:[^"]*)"|\S+)$', s)
        if not m:
            continue
        name = m.group("name").strip('"')
        leaf = name.split("/")[-1].split(".")[-1].lower()
        if leaf in _TRASH_NAMES or name.lower() in _TRASH_NAMES:
            return name
    return None


def _move_or_delete(conn, uidset, target):
    """UID MOVE do target (Kôš); fallback COPY+\\Deleted+EXPUNGE. Bez target = permanent delete."""
    if target:
        dest = '"%s"' % target
        try:
            typ, _ = conn.uid("MOVE", uidset, dest)  # RFC 6851
            if typ == "OK":
                return True
        except imaplib.IMAP4.error:
            pass
        conn.uid("COPY", uidset, dest)
        conn.uid("STORE", uidset, "+FLAGS", "(\\Deleted)")
        conn.expunge()
        return True
    conn.uid("STORE", uidset, "+FLAGS", "(\\Deleted)")  # žiadny Kôš → štandardné zmazanie
    conn.expunge()
    return True


def delete_to_trash(account, uid, folder="INBOX"):
    """Presunie 1 správu do Koša (vratné, ak server Kôš má). Vracia True pri úspechu."""
    conn = connect(account)
    try:
        target = _trash_folder(conn)
        conn.select(folder)  # read-write
        return _move_or_delete(conn, str(uid), target)
    finally:
        _safe_logout(conn)


class PermanentError(Exception):
    """Trvalé zlyhanie (napr. chýba archívny priečinok) — retry nemá zmysel, do pending_writes sa nedáva."""


def _bulk_apply(uids, fn):
    """Dávkovo (500) vykoná fn(uidset_str); pri chybe dávky skúsi každý UID samostatne.
    Vracia (applied:set[int], failed:{uid: error_str}). Len UID s OK od servera sú v applied."""
    applied, failed = set(), {}
    for chunk in _chunked(sorted(set(int(u) for u in uids)), 500):
        try:
            if fn(",".join(map(str, chunk))):
                applied.update(chunk)
                continue
            err = Tx("server nevrátil OK")
        except PermanentError as e:
            for u in chunk:
                failed[u] = f"permanent: {e}"
            continue
        except (imaplib.IMAP4.error, OSError) as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
        if len(chunk) == 1:
            failed[chunk[0]] = err
            continue
        for u in chunk:   # dávka zlyhala → izoluj chybný UID
            try:
                if fn(str(u)):
                    applied.add(u)
                else:
                    failed[u] = Tx("server nevrátil OK")
            except PermanentError as e:
                failed[u] = f"permanent: {e}"
            except (imaplib.IMAP4.error, OSError) as e:
                failed[u] = f"{type(e).__name__}: {str(e)[:120]}"
    return applied, failed


def bulk_store_detail(account, uids, flag_name, add=True, folder="INBOX"):
    """Hromadný UID STORE ±flag_name jedným spojením → (applied, failed)."""
    if not uids:
        return set(), {}
    conn = connect(account)
    try:
        conn.select(folder)  # read-write
        mode = "+FLAGS" if add else "-FLAGS"

        def _fn(uidset):
            typ, _ = conn.uid("STORE", uidset, mode, f"({flag_name})")
            return typ == "OK"
        return _bulk_apply(uids, _fn)
    finally:
        _safe_logout(conn)


def bulk_delete_detail(account, uids, folder="INBOX"):
    """Hromadný presun do Koša jedným spojením → (applied, failed)."""
    if not uids:
        return set(), {}
    conn = connect(account)
    try:
        target = _trash_folder(conn)
        conn.select(folder)  # read-write
        return _bulk_apply(uids, lambda uidset: _move_or_delete(conn, uidset, target))
    finally:
        _safe_logout(conn)


def bulk_archive_detail(account, uids, folder="INBOX"):
    """Hromadný archív (MOVE do \\All) jedným spojením → (applied, failed).
    Bez \\All priečinka (ne-Gmail) = PermanentError pre všetky UID."""
    if not uids:
        return set(), {}
    conn = connect(account)
    try:
        target, _gmail = _archive_folder(conn, create=True)   # 27. 11. 2026: aj bežné schránky (predtým len Gmail \\All)
        if not target:
            return set(), {int(u): Tx("permanent: archív folder (\\All) nenájdený") for u in uids}
        conn.select(folder)  # read-write
        return _bulk_apply(uids, lambda uidset: _move_or_delete(conn, uidset, target))
    finally:
        _safe_logout(conn)


def bulk_delete(account, uids, folder="INBOX"):
    """Kompat: počet presunutých do Koša."""
    return len(bulk_delete_detail(account, uids, folder)[0])


def bulk_set_seen(account, uids, folder="INBOX", seen=True):
    """Kompat: počet označených ako (ne)prečítané."""
    return len(bulk_store_detail(account, uids, "\\Seen", seen, folder)[0])


def bulk_archive(account, uids, folder="INBOX"):
    """Kompat: počet archivovaných."""
    return len(bulk_archive_detail(account, uids, folder)[0])


def empty_trash(account):
    """NATRVALO vyprázdni Kôš účtu (Gmail Trash → „Empty now"). NEZVRATNÉ. Vracia počet zmazaných.
    Operuje priamo nad Trash priečinkom (UID v Koši != pôvodné INBOX UID), preto select Koša + ALL."""
    conn = connect(account)
    try:
        target = _trash_folder(conn)
        if not target:
            return 0
        conn.select('"%s"' % target)  # read-write Kôš
        typ, data = conn.uid("SEARCH", None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return 0
        uids = [u.decode() if isinstance(u, bytes) else u for u in data[0].split()]
        if not uids:
            return 0
        for chunk in _chunked(uids, 500):
            try:
                conn.uid("STORE", ",".join(map(str, chunk)), "+FLAGS", "(\\Deleted)")
            except imaplib.IMAP4.error:
                continue
        conn.expunge()
        return len(uids)
    finally:
        _safe_logout(conn)


# ── Windowed incremental sync primitíva ─────────────────────────────────────
META_FIELDS = "(FLAGS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM TO SUBJECT DATE REFERENCES IN-REPLY-TO AUTO-SUBMITTED PRECEDENCE AUTHENTICATION-RESULTS)])"   # A11 (1. 12. 2026): + hlavičky automatov; B1: + výsledok overenia odosielateľa


def _safe_logout(conn):
    try:
        conn.logout()
    except Exception:
        pass


def _date_imap(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%d-%b-%Y")


def _chunked(seq, n):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _search(conn, *criteria):
    typ, data = conn.uid("SEARCH", None, *criteria)
    if typ != "OK" or not data or not data[0]:
        return []
    return [int(x) for x in data[0].split()]


def _uid_flags(meta_line):
    """(uid:int, flags:str) z FETCH response riadku."""
    s = meta_line.decode("ascii", "replace") if isinstance(meta_line, (bytes, bytearray)) else str(meta_line)
    mu = re.search(r"UID (\d+)", s)
    mf = re.search(r"FLAGS \(([^)]*)\)", s)
    return (int(mu.group(1)) if mu else 0), (mf.group(1) if mf else "")


def open_inbox(account, folder="INBOX"):
    """Otvorí read-only spojenie na folder (jeden login pre celý sync)."""
    conn = connect(account)
    conn.select(folder, readonly=True)
    return conn


def search_window(conn, window_days, folder="INBOX"):
    """UID-set okna: SINCE <window> ∪ UNSEEN (neprečítané vždy). + UIDVALIDITY, max_uid."""
    uidv = conn.untagged_responses.get("UIDVALIDITY")
    uidvalidity = int(uidv[0]) if uidv else None
    win = _search(conn, "SINCE", _date_imap(window_days))
    unseen = _search(conn, "UNSEEN")
    current = set(win) | set(unseen)
    window_start_ts = int((datetime.now(timezone.utc) - timedelta(days=window_days)).timestamp())
    return {
        "current_uids": current, "unseen": set(unseen),
        "uidvalidity": uidvalidity, "max_uid": max(current) if current else 0,
        "window_start_ts": window_start_ts,
        "win_count": len(win), "unseen_count": len(unseen),
    }


def fetch_flags(conn, uids):
    """Lacný FLAGS-only fetch → {uid: flags_str}. Pre obojsmerný resync read/unread."""
    out = {}
    for chunk in _chunked(sorted(uids), 1000):
        if not chunk:
            continue
        typ, data = conn.uid("FETCH", ",".join(map(str, chunk)), "(FLAGS)")
        if typ != "OK" or not data:
            continue
        for line in data:
            if line is None:
                continue
            uid, flags = _uid_flags(line if not isinstance(line, tuple) else line[0])
            if uid:
                out[uid] = flags
    return out


def fetch_attachment_flags(conn, uids):
    """Lacný BODYSTRUCTURE fetch (neťahá telá) → {uid: má_reálnu_prílohu(bool)}.
    Heuristika: disposition "attachment" v štruktúre = paperclip (inline obrázky sa nerátajú)."""
    out = {}
    for chunk in _chunked(sorted(uids), 200):
        if not chunk:
            continue
        typ, data = conn.uid("FETCH", ",".join(map(str, chunk)), "(BODYSTRUCTURE)")
        if typ != "OK" or not data:
            continue
        for line in data:
            if line is None:
                continue
            raw = line[0] if isinstance(line, tuple) else line
            s = raw.decode("ascii", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
            mu = re.search(r"UID (\d+)", s)
            if not mu:
                continue
            out[int(mu.group(1))] = '"attachment"' in s.lower()
    return out


def fetch_metas(conn, uids, account, folder="INBOX"):
    """Bulk header+flags fetch → list metadata dictov (telá NIE). Chunkované (B4)."""
    out = []
    for chunk in _chunked(sorted(uids), 300):
        if not chunk:
            continue
        typ, data = conn.uid("FETCH", ",".join(map(str, chunk)), META_FIELDS)
        if typ != "OK" or not data:
            continue
        for part in data:
            if not isinstance(part, tuple) or part[1] is None:
                continue
            uid, flags = _uid_flags(part[0])
            out.append(parse_headers(part[1], uid, flags, account, folder))
    return out


def fetch_bodies(conn, uids, account, settings, folder="INBOX"):
    """Stiahne telá pre dané UID → {uid: (body, snippet)}. Lazy / pred-triage."""
    out = {}
    mx = settings["sync"]["fetch_body_max_chars"]
    sn = settings["sync"]["snippet_chars"]
    for chunk in _chunked(sorted(uids), 40):
        if not chunk:
            continue
        typ, data = conn.uid("FETCH", ",".join(map(str, chunk)), "(BODY.PEEK[])")
        if typ != "OK" or not data:
            continue
        for part in data:
            if not isinstance(part, tuple) or part[1] is None:
                continue
            uid, _ = _uid_flags(part[0])
            msg = email.message_from_bytes(part[1])
            body = _extract_body(msg, mx)
            snippet = re.sub(r"\s+", " ", body)[:sn]
            out[uid] = (body, snippet)
    return out


def fetch_body_one(account, uid, settings, folder="INBOX"):
    """Lazy: telo jednej správy (vlastné spojenie). Vracia (body, snippet) alebo None."""
    conn = open_inbox(account, folder)
    try:
        return fetch_bodies(conn, [int(uid)], account, settings, folder).get(int(uid))
    finally:
        _safe_logout(conn)


def fetch_full_one(account, uid, settings, folder="INBOX"):
    """Lazy: telo + prílohy jednej správy jedným BODY.PEEK[] fetchom (vlastné spojenie).
    Vracia dict {body, snippet, attachments:[...]} alebo None."""
    conn = open_inbox(account, folder)
    try:
        mx = settings["sync"]["fetch_body_max_chars"]
        sn = settings["sync"]["snippet_chars"]
        typ, data = conn.uid("FETCH", str(int(uid)), "(BODY.PEEK[])")
        if typ != "OK" or not data:
            return None
        for part in data:
            if not isinstance(part, tuple) or part[1] is None:
                continue
            msg = email.message_from_bytes(part[1])
            body = _extract_body(msg, mx)
            snippet = re.sub(r"\s+", " ", body)[:sn]
            return {"body": body, "snippet": snippet, "attachments": _extract_attachments(msg)}
        return None
    finally:
        _safe_logout(conn)


def find_uid_by_message_id(account, message_id, folder="INBOX"):
    """Self-heal: nájde UID správy podľa RFC822 Message-ID (UID SEARCH HEADER, read-only,
    vlastné spojenie). Vracia int UID alebo None. Overené na Gmail aj Websupport IMAP.
    O4 (30. 11. 2026): Message-ID je hlavička od odosielateľa a imaplib argumenty do úvodzoviek neobaľuje (IMAP4._command ich len
    spojí medzerou) → hodnota s úvodzovkou, spätnou lomkou alebo riadiacim znakom (CR, LF, …) sa odmietne (None, bez spojenia),
    ostatné ide ako jeden reťazec v úvodzovkách – podmienky hľadania sa z nej zmeniť nedajú."""
    mid = str(message_id or "")
    if not mid or _MID_ZAKAZANE_RE.search(mid):
        return None
    conn = open_inbox(account, folder)
    try:
        typ, data = conn.uid("SEARCH", None, "HEADER", "Message-ID", '"%s"' % mid)
        if typ != "OK" or not data or not data[0]:
            return None
        uids = data[0].split()
        return int(uids[-1]) if uids else None
    except (OSError, imaplib.IMAP4.error, ValueError):
        return None
    finally:
        _safe_logout(conn)
