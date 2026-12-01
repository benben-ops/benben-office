"""F12b (12. 10. 2026): prepis médií z Telegramu (hlas → text, príloha → obsah) cez Gemini pre most na office-server, ktorý nemá kľúč.
Kľúč GEMINI_API_KEY číta LEN tento modul zo súboru .env (setting media.gemini_env_file; default example-social/.env) —
nikdy sa neloguje ani nevracia. Súbory sa ukladajú do data/tg_inbox/<chat_id>/ (retencia TG_INBOX_DAYS, čistí sa pri každom volaní).
Rozhodnutie Bohuslava (TG): „vyrieš to zatiaľ bez kľúča – audio na office local"."""
import base64
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from src.store import db
from src.i18n import Tx

ENV_FILE_DEFAULT = db.APP_DEFAULTS.get("media_gemini.env_file") or ""   # súbor s kľúčom je údaj inštalácie
MODEL_DEFAULT = "gemini-3.8-flash"   # 12. 10. 2026: gemini-2.5-flash už pre nových používateľov nie je (HTTP 404 „use gemini-3.8-flash")
INBOX_DIR = Path(__file__).resolve().parents[2] / "data" / "tg_inbox"
TG_INBOX_DAYS = 7
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT_S = 90
MIME_OK = {"audio/ogg", "audio/mpeg", "audio/mp4", "audio/x-m4a", "audio/wav", "image/jpeg", "image/png", "image/webp", "application/pdf", "text/plain"}
PROMPT = {
    "voice": "Prepíš doslovne túto hlasovú správu (slovenčina, prípadne jazyk, ktorým sa hovorí). Vráť IBA čistý prepis bez komentára; ak je nezrozumiteľná, vráť [nezrozumiteľné].",
    "file": ("Toto je príloha od žiaka (úloha, zadanie, poznámky, fotka). Prepíš PRESNE všetok text a čísla, ktoré sú v nej (vzorce a zadania doslovne, "
             "tabuľky po riadkoch); ak je to obrázok bez textu, opíš stručne, čo je na ňom. Vráť IBA obsah ako ČISTÝ TEXT: žiadne LaTeX, žiadne $, "
             "žiadne HTML (&nbsp;), žiadny Markdown; matematiku píš bežnými znakmi (napr. 7 − (−3) · 2 = 13, 8 : (−4) = −2). Bez komentára a bez riešenia úloh."),
}


def clean(text):
    """Odstráni zvyšky LaTeX/HTML z prepisu (TG: v upozornení boli &nbsp; a $…\\cdot…$)."""
    import re
    t = text.replace("&nbsp;", " ").replace("\\cdot", "·").replace("\\times", "·").replace("\\div", ":").replace("\\underline", "")
    t = re.sub(r"\$\$?", "", t)
    t = re.sub(r"[{}]", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _key(conn):
    env = (db.get_setting(conn, "media.gemini_env_file", 1) or "").strip() or ENV_FILE_DEFAULT
    try:
        for line in open(env, encoding="utf-8"):
            line = line.strip()
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        return None
    return None


def available(conn):
    return bool(_key(conn))


def cleanup(days=TG_INBOX_DAYS):
    n = 0
    if not INBOX_DIR.is_dir():
        return 0
    for p in INBOX_DIR.rglob("*"):
        try:
            if p.is_file() and time.time() - p.stat().st_mtime > days * 86400:
                p.unlink(); n += 1
        except OSError:
            pass
    return n

def pokyn_prepisu(kind):
    """Pokyn prepisu v jazyku výstupov AI (krok 7, 23. 11. 2026); slovensky znak po znaku PROMPT[kind] ako doteraz."""
    from src.ai import jazyk_vystupov
    k = kind if kind in PROMPT else "file"
    return jazyk_vystupov.pokyn("prepis_hlasu" if k == "voice" else "prepis_prilohy", PROMPT[k])


def save(chat_id, message_id, mime, data):
    ext = {"audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/wav": ".wav", "image/jpeg": ".jpg", "image/png": ".png",
           "image/webp": ".webp", "application/pdf": ".pdf", "text/plain": ".txt"}.get(mime, ".bin")
    d = INBOX_DIR / str(int(chat_id)); d.mkdir(parents=True, exist_ok=True, mode=0o700)
    p = d / f"{int(message_id)}{ext}"
    p.write_bytes(data); os.chmod(p, 0o600)
    return p


def transcribe(conn, kind, mime, data):
    """kind voice|file → text (Gemini inline data). ValueError pri chýbajúcom kľúči/nepodporovanom type; RuntimeError pri chybe API."""
    key = _key(conn)
    if not key:
        raise ValueError(Tx("Gemini kľúč nie je dostupný (media.gemini_env_file)"))
    if mime not in MIME_OK:
        raise ValueError(Tx("nepodporovaný typ {mime}", mime=mime))
    if len(data) > MAX_BYTES:
        raise ValueError(Tx("súbor presahuje 20 MB"))
    model = (db.get_setting(conn, "media.gemini_model", 1) or "").strip() or MODEL_DEFAULT
    body = {"contents": [{"parts": [{"text": pokyn_prepisu(kind)}, {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}]}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 4096}}
    # 1. 12. 2026 (nález auditu A3 N4): kľúč ide v hlavičke x-goog-api-key, nie v adrese – adresa sa dostáva do záznamov a chybových hlásení
    req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            res = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini HTTP {e.code}: {e.read()[:200].decode(errors='replace')}") from None
    try:
        return clean("".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"]))
    except (KeyError, IndexError):
        raise RuntimeError(Tx("Gemini bez textu: {str(res)[:200]}", **{"str(res)[:200]": str(res)[:200]})) from None
