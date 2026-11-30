"""Komunikácia v2 – krok 7 (16. 11. 2026, plans/plan-komunikacia-v2-krok07-NAVRH-2026-11-16.md H2, §4): spracovanie jednej prijatej
správy osobného bota (Telegram Business). Volá ho vlákno príjmu (src/modules/tg_kanal.py); samo nič nespúšťa a AI nevolá.

  sprava(conn, token, m, vlastnik_id) → "prijate" | "vlastnik" | "nezname" | "duplikat" | "ine"
     kontakt so známym chatom (účastník prípadu tg:<chat_id>) → text + príloha podľa povolení osoby → messages_tg.record_in
                                    (štít vstupu nad celým textom vrátane prepisu, upozornenie / Auto ako pri moste)
     správca v chate známeho kontaktu → record_in(from_owner=True) = prednosť človeka
     NEZNÁMY chat (bez prípadu), osoba s vypnutým príjmom → text sa NEUKLADÁ, médiá sa NESŤAHUJÚ; do tabuľky tg_neznami ide len
                                    číslo chatu, meno z Telegramu, časy a počet; správca dostane upozornenie najviac raz za 24 h na chat
     vlastné odpovede kanála (sender_business_bot), skupiny a iné → len počítadlo
  upozorni(text) → upozornenie správcovi botom centrály (notify.send_telegram); OFFICE_AI_NOTIFY=0 = nič sa neposiela
Prílohy (smer dnu): hlavný prepínač osoby `media_prijem` a tabuľka typov (prilohy_typy); nepovolený typ sa NESTIAHNE a zásah ide do
štítu (druh typ-prilohy, bez názvu a obsahu súboru). Najviac 20 MB (hranica Bot API). Prepis hlasu / obsah prílohy: media_gemini.
K3 (19. 11. 2026): pri každej prijatej správe osoby sa do údajov správy uloží forma vstupu (hlas | text | priloha) – src/modules/hlas_odpoved.py.
Funkcie NEcommitujú (commit robí vlákno po každej správe)."""
import os
import re
from datetime import datetime, timedelta, timezone

from src.modules import audit, hlas_odpoved, komunikacia, media_gemini, messages_tg, notify, prilohy_typy, spravca, stit
from src.modules import tg_kanal_api as api
from src.i18n import Txi, Tx_

U = 1                       # správca (vlastník prípadov a nastavení kanála – ako telegram_in.ADMIN_USER_ID)
ACTOR = "tg-kanal"
TEXT_MAX = 8000             # hranica textu akcie tg_in (orchestrator_v6)
UPOZORNENIE_H = 24
_DOKUMENT_MIME = ("application/pdf", "application/msword", "application/vnd.", "text/")
_pamat = {}                 # náhrada tabuľky tg_neznami, kým nevznikne pri štarte služby: chat_id → [počet, čas upozornenia]


def upozorni(text):
    """Upozornenie správcovi (bot centrály). Chyba odoslania nesmie zhodiť príjem."""
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return False
    try:
        return bool(notify.send_telegram(text, user_id=U))
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ tg_kanal upozornenie: {type(e).__name__}: {api._maska(e)}", flush=True)
        return False


def _cisty(text, n):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()[:n]


def _meno(od):
    return _cisty(" ".join(x for x in (od.get("first_name"), od.get("last_name")) if x) or od.get("username") or "", 60)


def _cas(m):
    try:
        return datetime.fromtimestamp(int(m["date"]), timezone.utc).isoformat()
    except (KeyError, TypeError, ValueError, OSError):
        return None


def _typ_dokumentu(mime):
    mime = str(mime or "").lower()
    if mime.startswith("image/"):
        return "obrazok"
    if mime.startswith("audio/"):
        return "zvuk"
    if mime.startswith("video/"):
        return "video"
    return "dokument" if mime.startswith(_DOKUMENT_MIME) else "ostatne"


def _medium(m):
    """Príloha správy → {file_id, typ, prepis: voice|file|None, mime, size, nazov} alebo None (správa bez prílohy, ktorú kanál preberá)."""
    def polozka(o, typ, prepis, mime, nazov=None):
        return {"file_id": o.get("file_id"), "typ": typ, "prepis": prepis, "mime": mime, "size": int(o.get("file_size") or 0), "nazov": nazov}
    if isinstance(m.get("voice"), dict):
        return polozka(m["voice"], "zvuk", "voice", "audio/ogg")
    if isinstance(m.get("audio"), dict):
        return polozka(m["audio"], "zvuk", "voice", str(m["audio"].get("mime_type") or "audio/mpeg").lower())
    if isinstance(m.get("photo"), list) and m["photo"]:
        return polozka(m["photo"][-1], "obrazok", "file", "image/jpeg")
    for k in ("video", "video_note", "animation"):
        if isinstance(m.get(k), dict):
            return polozka(m[k], "video", None, "video/mp4")
    if isinstance(m.get("document"), dict):
        mime = str(m["document"].get("mime_type") or "application/octet-stream").lower()
        return polozka(m["document"], _typ_dokumentu(mime), "file", mime, m["document"].get("file_name"))
    return None


def _zasah(conn, case_id, chat_id, mid):
    try:
        stit.zaznamenaj(conn, U, "tg", case_id, [prilohy_typy.NALEZ_TYP], f"tg:{chat_id}:{mid}")
    except Exception as e:   # noqa: BLE001 — štít nesmie zhodiť príjem
        print(f"⚠️ tg_kanal štít: {type(e).__name__}: {e}", flush=True)


ZNACKA_PREPISU = Tx_("🎤 [hlasová správa – prepis]\n")
ZNACKA_OBSAHU = Tx_("📎 [príloha: {nazov_typu} – obsah]\n")


def _typ_i(typ):
    """Názov typu prílohy v jazyku inštalácie (tabuľka prilohy_typy.NAZVY je slovenská; „video“ je v oboch jazykoch rovnaké)."""
    nazov = prilohy_typy.NAZVY[typ]
    return nazov if typ == "video" else Txi(nazov)


def _priloha(conn, token, med, chat_id, mid, osoba, case_id):
    """Príloha → poznámka do textu správy (prepis / obsah / dôvod, prečo sa neprevzala). Kontakt bez osoby = bez obmedzenia (ako pri moste)."""
    nazov_typu = prilohy_typy.NAZVY[med["typ"]]      # slovenský názov – ide do značky obsahu prílohy (v dátach vždy slovenská)
    nazov_i = _typ_i(med["typ"])                     # názov do poznámky v tele správy (jazyk inštalácie)
    pov = None
    if osoba:
        if not int(komunikacia.opravnenia(conn, osoba).get("media_prijem") or 0):
            _zasah(conn, case_id, chat_id, mid)
            return Txi("[príloha nie je pre túto osobu povolená (príjem príloh je vypnutý) – nestiahnutá]")
        pov = prilohy_typy.povolenia(conn, osoba["id"])["dnu"]
        if not pov[med["typ"]]["povolene"]:
            _zasah(conn, case_id, chat_id, mid)
            return Txi("[príloha typu {nazov_typu} nie je pre osobu povolená – nestiahnutá]", nazov_typu=nazov_i)
    if not med["file_id"] or med["size"] > media_gemini.MAX_BYTES:
        return Txi("[príloha je väčšia než 20 MB – nedá sa prevziať]")
    try:
        data, _cesta = api.stiahni(token, med["file_id"], media_gemini.MAX_BYTES)
    except api.Konflikt:
        raise
    except api.ApiChyba as e:
        print(f"⚠️ tg_kanal príloha: {e}", flush=True)
        return Txi("[prílohu sa nepodarilo stiahnuť]")
    media_gemini.cleanup()
    p = media_gemini.save(chat_id, mid, med["mime"], data)
    skut = prilohy_typy.typ_suboru(str(p), med["nazov"] or p.name)
    if pov is not None and skut != med["typ"] and not pov[skut]["povolene"]:   # obsah je iného typu, než správa uvádzala, a ten typ povolený nie je
        try:
            p.unlink()
        except OSError:
            pass
        _zasah(conn, case_id, chat_id, mid)
        return Txi("[príloha typu {prilohy_typy.NAZVY[skut]} nie je pre osobu povolená – neuložená]", **{"prilohy_typy.NAZVY[skut]": _typ_i(skut)})
    audit.log(conn, U, ACTOR, "tg_media", str(chat_id), None, ok=True, detail=f"{med['typ']} {med['mime']} {len(data)} B")
    if med["prepis"] and med["mime"] in media_gemini.MIME_OK:
        try:
            text = media_gemini.transcribe(conn, med["prepis"], med["mime"], data)
            # značky prepisu a obsahu prílohy sa v tele správy hľadajú (hlas_odpoved.ZNACKA_PREPISU, ui/messages.js) → vždy slovenské, preklad pri výpise
            return (ZNACKA_PREPISU if med["prepis"] == "voice" else ZNACKA_OBSAHU.replace("{nazov_typu}", nazov_typu)) + text
        except (ValueError, RuntimeError) as e:
            print(f"⚠️ tg_kanal prepis: {type(e).__name__}: {api._maska(e)}", flush=True)
            return Txi("[príloha typu {nazov_typu} je uložená, jej obsah sa nepodarilo prečítať]", nazov_typu=nazov_i)
    return Txi("[príloha typu {nazov_typu} je uložená]", nazov_typu=nazov_i)


def _tabulka(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tg_neznami'").fetchone() is not None


def _neznamy(conn, chat_id, meno, dovod=None):
    """Chat bez prípadu / osoba s vypnutým príjmom: len počítadlo + upozornenie správcovi najviac raz za 24 h. Text správy sa neukladá."""
    teraz = datetime.now(timezone.utc)
    hranica = (teraz - timedelta(hours=UPOZORNENIE_H)).isoformat()
    if _tabulka(conn):
        r = conn.execute("SELECT pocet, upozornene FROM tg_neznami WHERE chat_id=?", (int(chat_id),)).fetchone()
        pocet = int(r["pocet"] if r else 0) + 1
        conn.execute("INSERT INTO tg_neznami(chat_id, meno, prva, posledna, pocet) VALUES (?,?,?,?,1) "
                     "ON CONFLICT(chat_id) DO UPDATE SET meno=excluded.meno, posledna=excluded.posledna, pocet=pocet+1",
                     (int(chat_id), meno or None, teraz.isoformat(), teraz.isoformat()))
        naposledy = (r["upozornene"] if r else None) or ""
    else:
        z = _pamat.setdefault(int(chat_id), [0, ""])
        z[0] += 1
        pocet, naposledy = z[0], z[1]
    if naposledy > hranica:
        return False
    kratke = "…" + str(chat_id)[-4:]
    text = (Txi("Telegram správa sa neuložila – {dovod}: {1} ({kratke}), správ: {pocet}.", dovod=dovod, kratke=kratke, pocet=pocet, **{"1": meno or Txi('bez mena')}) if dovod else
            Txi("Neznámy Telegram chat: {1} ({kratke}), správ: {pocet} – založiť osobu? ({spravca.NAZOV} → Komunikácia → Kanály)", kratke=kratke, pocet=pocet, **{"1": meno or Txi('bez mena'), "spravca.NAZOV": spravca.NAZOV}))
    upozorni(text)
    if _tabulka(conn):
        conn.execute("UPDATE tg_neznami SET upozornene=? WHERE chat_id=?", (teraz.isoformat(), int(chat_id)))
    else:
        _pamat[int(chat_id)][1] = teraz.isoformat()
    return True


def sprava(conn, token, m, vlastnik_id=None):
    """Jedna správa `business_message` → čo sa s ňou stalo (viď hlavičku modulu)."""
    chat, od = m.get("chat") or {}, m.get("from") or {}
    if chat.get("type") != "private" or not chat.get("id") or not m.get("message_id") or m.get("sender_business_bot"):
        return "ine"
    chat_id, mid = int(chat["id"]), int(m["message_id"])
    pripad = messages_tg.contact_case(conn, U, chat_id)
    if od.get("id") != chat_id:                       # v súkromnom chate: kto nie je kontakt, je majiteľ účtu (správca)
        if vlastnik_id and od.get("id") != vlastnik_id:
            return "ine"
        if not pripad:
            return "ine"                              # správca v neznámom chate: nič sa nezapisuje
        text = str(m.get("text") or m.get("caption") or "").strip()[:TEXT_MAX] or Txi("[správa bez textu]")
        r = messages_tg.record_in(conn, U, chat_id, mid, text, ts=_cas(m), from_owner=True)
        return "duplikat" if r.get("duplicate") else "vlastnik"
    meno = _meno(od)
    if not pripad:
        o = komunikacia.osoba_by_kanal(conn, "tg", chat_id)
        _neznamy(conn, chat_id, o["meno"] if o else meno, Txi("osoba nemá prípad s týmto Telegram kontaktom") if o else None)
        return "nezname"
    osoba = komunikacia.osoba_by_kanal(conn, "tg", chat_id)
    if osoba and not int(komunikacia.opravnenia(conn, osoba).get("prijem") or 0):
        _neznamy(conn, chat_id, osoba["meno"], Txi("osoba má vypnutý príjem"))
        return "nezname"
    if conn.execute("SELECT 1 FROM msg_messages WHERE ext_ref=?", (f"{messages_tg.PREFIX}{chat_id}:{mid}",)).fetchone():
        return "duplikat"                             # pred sťahovaním prílohy — tá istá správa sa nespracuje dvakrát
    casti = [str(m.get("text") or m.get("caption") or "").strip()]
    med = _medium(m)
    if med:
        casti.append(_priloha(conn, token, med, chat_id, mid, osoba, pripad["case_id"]))
    text = "\n".join(c for c in casti if c)[:TEXT_MAX] or Txi("[správa bez textu alebo typu, ktorý kanál nespracúva]")
    # K3 (19. 11. 2026): forma vstupu (hlas | text | priloha) ide do údajov správy – podľa nej služba k textovej odpovedi pridá hlasovú
    messages_tg.record_in(conn, U, chat_id, mid, text, ts=_cas(m), sender_name=meno or None, forma=hlas_odpoved.forma_telegram(m))
    return "prijate"
