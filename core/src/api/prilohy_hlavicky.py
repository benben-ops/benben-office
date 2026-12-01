"""Hlavičky odpovede so súborom (bezpečnostné opravy – vlna 1, O1, 30. 11. 2026).

Typ aj názov prílohy e-mailu určuje odosielateľ, preto sa do odpovede nedostanú tak, ako prišli:
  • v okne prehliadača (`inline`) sa podá len pevný zoznam obrázkov `V_OKNE`; všetko ostatné (aj `image/svg+xml`, `text/html`) ide na
    stiahnutie (`attachment`) s typom `application/octet-stream` – cudzí súbor sa tak nikdy neotvorí ako stránka aplikácie;
  • odpoveď nesie popri bežných hlavičkách služby (`Handler._send`) aj `Content-Security-Policy: sandbox; default-src 'none'`;
  • `Content-Disposition` skladá jedna funkcia `content_disposition` (vzor z archívu dokladov): `filename="<len ASCII>"` +
    `filename*=UTF-8''<zakódovaný názov>` – názov s CR LF nevloží do odpovede hlavičku a názov s diakritikou odpoveď nezhodí.
Použitie: src/api/app.py (/api/attachment/<id>), routes_msg.py (/api/msg/attachment/<id>), routes_sent.py (/api/sent/<id>/attachment/<n>),
routes_dokumenty.py (/api/dok/<id>/<n> – len hlavička názvu; archív si drží vlastný zoznam typov do okna vrátane PDF)."""
import re
from urllib.parse import quote

V_OKNE = ("image/png", "image/jpeg", "image/gif", "image/webp")   # jediné typy príloh pošty a Správ, ktoré sa smú zobraziť v okne
TYP_NA_STIAHNUTIE = "application/octet-stream"
CSP_PRILOHA = "sandbox; default-src 'none'"
_RIADIACE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")   # CR, LF a ostatné riadiace znaky (aj C1 a oddeľovače riadkov Unicode)
_NIE_ASCII = re.compile(r"[^A-Za-z0-9._ ()-]")


def bez_riadiacich(nazov):
    """Názov súboru bez riadiacich znakov (CR, LF, NUL, …)."""
    return _RIADIACE.sub("", str(nazov or ""))


def content_disposition(nazov, v_okne=False, predvoleny="subor"):
    """Hodnota hlavičky Content-Disposition: `inline|attachment; filename="<ASCII>"; filename*=UTF-8''<názov>`.
    Výsledok je vždy čisté ASCII bez CR LF a bez úvodzovky v názve – dá sa poslať cez `send_header` s ľubovoľným názvom od odosielateľa."""
    nazov = bez_riadiacich(nazov) or predvoleny
    ascii_nazov = _NIE_ASCII.sub("_", nazov) or predvoleny
    return f"{'inline' if v_okne else 'attachment'}; filename=\"{ascii_nazov}\"; filename*=UTF-8''{quote(nazov)}"


def v_okne(mime):
    """A12 (1. 12. 2026): je to obrázok, ktorý služba podá v okne (náhľad)? Rozhranie podľa toho ponúka náhľad – SVG, BMP a iné
    `image/*` mimo zoznamu idú len na stiahnutie (predtým sa ponúkli ako náhľad a ukázal sa rozbitý obrázok)."""
    return str(mime or "").split(";", 1)[0].strip().lower() in V_OKNE


def priloha(mime, nazov, predvoleny="priloha"):
    """Príloha pošty alebo Správ → (typ odpovede, hlavičky navyše pre `Handler._send`).
    Obrázok zo zoznamu `V_OKNE` sa podá pod svojím typom v okne; všetko ostatné ako `application/octet-stream` na stiahnutie."""
    mime = str(mime or "").split(";", 1)[0].strip().lower()
    v_okne = mime in V_OKNE
    return (mime if v_okne else TYP_NA_STIAHNUTIE), [
        ("Content-Disposition", content_disposition(nazov, v_okne, predvoleny)),
        ("Content-Security-Policy", CSP_PRILOHA)]   # nosniff a ostatné bezpečnostné hlavičky dopĺňa Handler._send
