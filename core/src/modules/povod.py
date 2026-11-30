"""Overený pôvod aktéra (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v1-2026-11-23.md, časť 3).

Zásada: človek = overený pôvod požiadavky, nie meno aktéra. Meno (`ui`, `chat`, `telegram`, `owner`) si určuje volajúci, preto
samo nič nedokazuje. Značku pôvodu nastavujú LEN vstupy, ktoré človeka naozaj overili:
  relacia    obsluha HTTP po overení relácie prehliadača (src/api/app.py, Handler._auth_user – vetva cookie; API token značku NEDOSTANE)
  telegram   príkaz Telegramu z chatu, ktorý patrí používateľovi služby (src/modules/telegram_in.py, process_update po user_for_chat)
Značka je viazaná na vlákno a požiadavku (`contextvars`): nové vlákno začína bez nej, obsluha HTTP ju pred každou požiadavkou zruší.
Vlákno, ktoré obsluha HTTP spúšťa na pozadí pre úkon človeka, ju dostane výslovne (`vlakno`); beh, ktorý ďalej koná služba sama
(stiahnutie pošty, opakovanie zápisov), ju výslovne nedostane (`bez`).
Čo značka NIE JE: zámok proti vlastnému programu – kto píše vlastný Python v tom istom procese alebo nad tou istou databázou, nastaví si ju sám
(plán v2, časť 1: zavrú to až kroky C a D). Modul nemá závislosti na zvyšku služby (dá sa načítať odkiaľkoľvek bez kruhu importov)."""
import contextvars
from contextlib import contextmanager
from src.i18n import Tx

DRUHY = ("relacia", "telegram")
_znacka = contextvars.ContextVar("v6_ludsky_povod", default=None)


def ludsky_povod(druh, user_id):
    """Nastaví značku overeného pôvodu pre toto vlákno → žetón na vrátenie (`zrus(žetón)`). Neznámy druh alebo nečíselný používateľ = ValueError."""
    if druh not in DRUHY:
        raise ValueError(Tx("neznámy druh pôvodu: {druh}", druh=druh))
    return _znacka.set((druh, int(user_id)))


def zrus(zeton=None):
    """Zruší značku (bez žetónu) alebo vráti stav pred `ludsky_povod` (so žetónom)."""
    if zeton is not None:
        try:
            _znacka.reset(zeton)
            return
        except (ValueError, RuntimeError):   # žetón z iného vlákna alebo už použitý: značka sa jednoducho zruší
            pass
    _znacka.set(None)


def aktualny():
    """(druh, user_id) alebo None."""
    return _znacka.get()


def overeny():
    return _znacka.get() is not None


def text():
    """`druh:user_id` na uloženie k položke fronty (doručenie beží v inom vlákne) alebo None."""
    z = _znacka.get()
    return f"{z[0]}:{z[1]}" if z else None


@contextmanager
def s_povodom(druh, user_id):
    zeton = ludsky_povod(druh, user_id)
    try:
        yield
    finally:
        zrus(zeton)


def vlakno(fn):
    """Obal cieľa vlákna, ktoré obsluha spúšťa na pozadí pre úkon človeka: značka z volajúceho vlákna platí aj v novom vlákne."""
    z = _znacka.get()

    def obal(*a, **kw):
        _znacka.set(z)
        return fn(*a, **kw)
    return obal


def bez(fn):
    """Obal cieľa vlákna, v ktorom ďalej koná služba sama: nové vlákno značku nemá ani vtedy, keby ju prostredie Pythonu dedilo."""
    def obal(*a, **kw):
        _znacka.set(None)
        return fn(*a, **kw)
    return obal
