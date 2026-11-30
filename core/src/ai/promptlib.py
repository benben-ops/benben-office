"""Prompt-override helper (R2).

Poradie zdrojov pre prompt:
  1. modules.config.prompts[<key>]  — admin override (uložené v DB, modul 'core' alebo daný modul)
  2. súbor src/ai/prompts/<key>.md  — vstavaný default (fallback)

Vďaka file-fallbacku je správanie identické s pôvodným kódom, kým admin nenastaví override.
"""
import json
import os

from src.store import db

PROMPT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")


def get_prompt(key, module_key="core"):
    """Vráti text promptu (override z modules.config alebo súbor). None ak nič nenájde."""
    conn = db.get_conn()
    try:
        r = conn.execute("SELECT config FROM modules WHERE key=?", (module_key,)).fetchone()
    except Exception:
        r = None
    finally:
        conn.close()
    if r and r["config"]:
        try:
            p = (json.loads(r["config"]).get("prompts") or {}).get(key)
            if p and str(p).strip():
                return p
        except (ValueError, TypeError):
            pass
    path = os.path.join(PROMPT_DIR, key if key.endswith(".md") else key + ".md")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read()
    return None
