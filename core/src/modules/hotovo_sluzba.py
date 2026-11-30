"""„✅ Hotovo: <názov>“ bez centrály (19. 11. 2026, krok S4 plánu „centrála na serveri“ – inštalácia bez centrály).

Ranná a poobedná správa (src/modules/denne_kontroly.py) má pod sebou tlačidlá „✅ Hotovo: <názov úlohy, najviac 28 znakov>“. Stlačenie
pošle ten text ako bežnú správu správcu robotovi. Kto ju dostane:
  inštalácia S centrálou    robota drží doplnok centrály → text spracuje centrála; služba ho nedostane – bez zmeny
  inštalácia BEZ centrály   robota drží služba (src/modules/telegram_in.py, nastavenie notify.poll_enabled) → text spracuje služba tu
Pravidlo: práve 1 otvorená úloha odosielateľa, ktorej názov začína textom z tlačidla → uzavrie sa + krátke potvrdenie. Viac zhôd alebo
žiadna → otázka / oznam a nič sa nemení. Ak text nie je skrátený (nekončí „…“) a práve jedna úloha má presne tento názov, platí tá.
Názov úlohy je údaj na porovnanie – nič sa podľa neho nespúšťa. Správu od cudzieho odosielateľa sem telegram_in vôbec nepustí
(neznámy chat = bez odpovede + záznam telegram_denied).

  spracuj(conn, user_id, text) → text odpovede | None (nie je to tlačidlo Hotovo alebo inštalácia centrálu má)
"""
from src.modules import audit, centrala_instalacia, denne_kontroly
from src import i18n
from src.i18n import Txi

PREFIX = denne_kontroly.TLACIDLO_PREFIX.strip()   # „✅ Hotovo:“ – slovenské znenie predpony
AUDIT = "hotovo_sluzba"
ACTOR = "telegram"
VYPIS_MAX, NAZOV_MAX = 5, 80


def _norm(s):
    return " ".join(str(s or "").split()).casefold()


def zhody(conn, user_id, hladany):
    """→ (otvorené úlohy, ktorých názov začína hľadaným textom, bol text skrátený?)."""
    h = " ".join(str(hladany or "").split())
    skratene = h.endswith("…")
    h = _norm(h.rstrip("…"))
    if not h:
        return [], skratene
    rows = conn.execute("SELECT id, title FROM tasks WHERE user_id=? AND status='open' ORDER BY created_at, id", (int(user_id),)).fetchall()
    najdene = [r for r in rows if _norm(r["title"]).startswith(h)]
    if len(najdene) > 1 and not skratene:
        presne = [r for r in najdene if _norm(r["title"]) == h]
        if len(presne) == 1:
            return presne, skratene
    return najdene, skratene


def prefixy():
    """Predpona tlačidla vo všetkých jazykoch programu, slovenská prvá (krok 4e, 23. 11. 2026): tlačidlo sa posiela v jazyku inštalácie,
    ale klávesnica staršej správy v chate ostáva – rozpoznať treba obe znenia aj po zmene jazyka inštalácie."""
    von = [PREFIX]
    for kod in i18n.JAZYKY:
        with i18n.v_jazyku(kod):
            p = i18n.Tx(denne_kontroly.TLACIDLO_PREFIX).strip()
        if p and p not in von:
            von.append(p)
    return von


def spracuj(conn, user_id, text):
    t = str(text or "").strip()
    predpona = next((p for p in prefixy() if t.startswith(p)), None)
    if predpona is None or centrala_instalacia.ma():
        return None
    hladany = t[len(predpona):].strip()
    if not hladany.rstrip("…").strip():
        return Txi("Za „✅ Hotovo:“ chýba názov úlohy. Nič som nezmenil.")
    najdene, _skratene = zhody(conn, user_id, hladany)
    if not najdene:
        return Txi("Otvorenú úlohu, ktorej názov začína týmto textom, som nenašiel. Nič som nezmenil.")
    if len(najdene) > 1:
        vypis = "\n".join("• " + " ".join(str(r["title"] or "").split())[:NAZOV_MAX] for r in najdene[:VYPIS_MAX])
        return (Txi("Tomuto textu zodpovedá viac otvorených úloh ({len(najdene)}):\n{vypis}\nNič som nezmenil. Ktorú mám uzavrieť? Napíšte „✅ Hotovo: “ a celý názov úlohy, alebo ju uzavrite v aplikácii.", vypis=vypis, **{"len(najdene)": len(najdene)}))
    from src.modules import actions_tasks
    u = najdene[0]
    res = actions_tasks.set_task_status(u["id"], int(user_id), "done")   # tá istá funkcia ako tlačidlo v aplikácii (vlastné spojenie)
    if not res.get("ok"):
        return Txi("Úlohu sa nepodarilo uzavrieť: {1}. Nič som nezmenil.", **{"1": str(res.get('error') or Txi('neznáma chyba'))[:120]})
    audit.log(conn, int(user_id), ACTOR, AUDIT, str(u["id"]), None, ok=True, detail=Txi("úloha uzavretá tlačidlom Hotovo z dennej správy"), commit=True)
    return Txi("✅ Úloha je uzavretá: ") + " ".join(str(u["title"] or "").split())[:NAZOV_MAX]
