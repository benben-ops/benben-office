"""SMTP konektor — odoslanie odpovede / preposlanie. Provider-agnostické (STARTTLS).

Threading hlavičky (In-Reply-To/References) udržia konverzáciu vo vlákne.
Gmail SMTP-sent sa auto-uloží do Sent → žiadny APPEND (inak duplicita). Ne-Gmail účty (nameserver.sk/webglobe):
IMAP APPEND do Sent po odoslaní (src/pipeline/sent_append.py, 23. 10. 2026, fail-open).
Žiadne Google API — čistý smtplib.
"""
import mimetypes
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from src.connectors.imap_client import load_secret


def send_mail(account, to_addr, subject, body, attachments=None, in_reply_to=None, references=None, cc=None, auto=False):
    """Generický odosielač z účtu. Podporuje prílohy (forward) a ľubovoľného príjemcu.
    Vracia Message-ID odoslanej správy. NIKDY sa nevolá bez explicitného user potvrdenia.

    attachments = zoznam dictov {"path": absolútna cesta, "filename": meno, "mime_type": "application/pdf"}.
    auto = True (A11, 1. 12. 2026): odpoveď píše automat (režim Auto) → hlavička `Auto-Submitted: auto-replied` (RFC 3834), aby na ňu
    cudzie automaty neodpovedali a dva automaty si nepísali dokola.
    """
    _, pw = load_secret(account["secret_ref"])

    msg = EmailMessage()
    msg["From"] = account["email"]
    msg["To"] = to_addr
    if cc:
        msg["Cc"] = cc   # 2026-09-23 (pravidlo recenzie): kópia usera na kontrolu; send_message doručí To aj Cc
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    mid = make_msgid()
    msg["Message-ID"] = mid
    if auto:
        msg["Auto-Submitted"] = "auto-replied"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    msg.set_content(body)

    for att in (attachments or []):
        try:
            with open(att["path"], "rb") as f:
                data = f.read()
        except OSError:
            continue  # chýbajúci súbor preskočíme (forward_mail to ohlási cez count)
        ctype = att.get("mime_type") or mimetypes.guess_type(att.get("filename") or att["path"])[0] \
            or "application/octet-stream"
        maintype, _, subtype = ctype.partition("/")
        if not subtype:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(data, maintype=maintype, subtype=subtype,
                           filename=att.get("filename") or "priloha")

    ctx = ssl.create_default_context()
    smtp = account["smtp"]
    with smtplib.SMTP(smtp["host"], smtp["port"], timeout=30) as s:
        s.ehlo()
        if smtp.get("starttls", True):
            s.starttls(context=ctx)
            s.ehlo()
        s.login(account["email"], pw)
        s.send_message(msg)
    try:   # 23. 10. 2026: IMAP APPEND tej istej správy do Sent ne-Gmail účtu (nameserver.sk/webglobe neukladajú samy).
        from src.pipeline import sent_append   # fail-open: chyba APPEND nikdy nezhodí odoslanie, len audit sent_append_failed
        sent_append.append_after_send(account, msg, mid)
    except Exception:  # noqa: BLE001
        pass
    try:   # V6 F8 E1b (30. 9. 2026): záznam odoslaného mailu do hlavného vlákna Správ sledovaného prípadu (bez vplyvu na odoslanie)
        from src.modules import messages_mail
        messages_mail.record_sent_auto(account, to_addr, cc, subject, body, mid)
    except Exception:  # noqa: BLE001
        pass
    return mid


def send_reply(account, to_addr, subject, body, in_reply_to=None, references=None):
    """Plain-text odpoveď odosielateľovi (bez príloh). Tenký wrapper nad send_mail —
    zachováva pôvodné správanie vrátane In-Reply-To/References vláknenia."""
    return send_mail(account, to_addr, subject, body,
                     attachments=None, in_reply_to=in_reply_to, references=references)
