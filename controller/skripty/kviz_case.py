#!/usr/bin/env python3
"""kviz_case.py v1 (27. 10. 2026, pokyn Bohuslava TG „sprav to tak ako Damius") — vstupný kvíz AI-video (kviz-v2 JSON) vedený CENTRÁLOU
cez prípad v office.local (režim service + auto, ako Damius): otázky sa posielajú kontaktu cez `claude_case.py act tg_send` + confirm
(V6_ACTOR=claude-auto), odpovede prichádzajú signálom AUTO <prípad> (auto_watch) a centrála zavolá `odpoved`.
Bez tlačidiel (most ich kontaktu neposiela) – odpoveď = písmeno / „hotovo" / „preskočiť" / text. Pravidlá toku = kviz JSON `pravidla_toku`
(limit čaká na „hotovo", prázdne „hotovo" pri povinnej otázke zopakuje otázku).

Použitie (cwd ľubovoľné):
  python3 kviz_case.py <stav.json> start                 # pošle úvod + súhlas S0 (vytvorí stav)
  python3 kviz_case.py <stav.json> odpoved '<text>'      # zapíše odpoveď kontaktu, pošle ďalšiu otázku / výsledok
  python3 kviz_case.py <stav.json> stav                  # vypíše stav
Stav: {case_id, kviz, faza: S0|otazky|koniec|odmietnute, aktualna_tema, aktualna_otazka, aktualne_id, odpovede{}, rozpracovane{}, caka_ine, log[]}
"""
import json
import os
import subprocess
import sys
import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402 – cesty a predvolené hodnoty sú v config/centrala.json (17. 11. 2026)
V6 = nastavenia.daj("v6_dir")
CLAUDE_CASE = os.path.join(V6, "scripts", "claude_case.py")
KVIZ_BOT = nastavenia.daj("kviz_bot_dir")
DEFAULT_KVIZ = nastavenia.daj("kviz_default_json")
PRESKOCIT = ("preskočiť", "preskocit", "skip", "-")
HOTOVO = ("hotovo", "✅ hotovo", "done")


def now():
    return datetime.datetime.now().isoformat(timespec="minutes")


def load(p):
    return json.load(open(p, encoding="utf-8"))


def save(p, s):
    tmp = p + ".tmp"
    json.dump(s, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def v6_act(name, args, confirm=True):
    """claude_case.py act <name> '<json>' → pri WRITE akcii proposal → confirm. Vráti dict výsledku; výnimka pri chybe (žiadny tichý fallback)."""
    env = dict(os.environ, V6_ACTOR="claude-auto")
    r = subprocess.run([sys.executable, CLAUDE_CASE, "act", name, json.dumps(args, ensure_ascii=False)], capture_output=True, text=True, cwd=V6, env=env, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"{name} zlyhalo rc={r.returncode}: {(r.stderr or r.stdout)[-400:]}")
    out = json.loads(r.stdout)
    prop = (out.get("result") or {}).get("proposal") or out.get("proposal")
    if prop and confirm:
        tok = prop.get("token")
        r2 = subprocess.run([sys.executable, CLAUDE_CASE, "confirm", tok], capture_output=True, text=True, cwd=V6, env=env, timeout=60)
        if r2.returncode != 0:
            raise RuntimeError(f"confirm {name} zlyhalo rc={r2.returncode}: {(r2.stderr or r2.stdout)[-400:]}")
        return json.loads(r2.stdout)
    return out


def posli(s, text):
    """Pošle text kontaktu prípadu (tg_send + confirm) a zapíše do logu stavu."""
    res = v6_act("tg_send", {"case_id": s["case_id"], "text": text[:4000]})
    s.setdefault("log", []).append({"ts": now(), "smer": "out", "text": text[:200], "res": str(res)[:160]})
    return res


def otazky(kviz):
    return [(ti, qi, q) for ti, t in enumerate(kviz["temy"]) for qi, q in enumerate(t["otazky"])]


def text_otazky(kviz, ti, qi):
    t = kviz["temy"][ti]; q = t["otazky"][qi]
    n_all = sum(len(x["otazky"]) for x in kviz["temy"]); n_pred = sum(len(x["otazky"]) for x in kviz["temy"][:ti]) + qi + 1
    typ = "jedna možnosť" if q["typ"] == "jedna" else ("najviac %s možnosti" % q["max"] if q.get("max") else "viac možností")
    povinna = q.get("povinna", True)
    r = []
    if qi == 0:
        r += [f"📚 Téma {ti + 1} z {len(kviz['temy'])} – {t['nazov']}" + (f": {t['uvod_temy']}" if t.get("uvod_temy") else ""), ""]
    r += [f"❓ Otázka {n_pred}/{n_all}: {q['text']}", f"({typ}{'' if povinna else ', nepovinná'})", ""]
    for o in q.get("moznosti", []):
        r.append(f"{o['k']})  {o['t']}")
    if q.get("moznosti"):
        r.append("")
        r.append("Napíšte písmeno" + (", po výbere „hotovo“" if q["typ"] != "jedna" else "") + "; „iné“ = vlastná odpoveď" + ("; „preskočiť“, ak nechcete odpovedať" if not povinna else "") + ".")
    else:
        r.append("Napíšte odpoveď, pošlite odkaz, prepošlite video alebo pošlite screenshot/fotku" + ("; „preskočiť“, ak nemáte" if not povinna else "") + ".")
    return "\n".join(r)


def posli_otazku(s, kviz, ti, qi):
    q = kviz["temy"][ti]["otazky"][qi]
    s.update({"faza": "otazky", "aktualna_tema": ti, "aktualna_otazka": qi, "aktualne_id": q["id"], "caka_ine": False})
    s.setdefault("rozpracovane", {}).setdefault(q["id"], [])
    posli(s, text_otazky(kviz, ti, qi))


def dalsia(s, kviz):
    ti, qi = s["aktualna_tema"], s["aktualna_otazka"] + 1
    if qi >= len(kviz["temy"][ti]["otazky"]):
        ti, qi = ti + 1, 0
    if ti >= len(kviz["temy"]):
        return None
    return ti, qi


def vyhodnot(s, kviz):
    """Matica v2 (kviz-bot/vyhodnotenie_v2.py) → text pre kontakt + markdown pre Bohuslava."""
    sys.path.insert(0, KVIZ_BOT)
    import vyhodnotenie_v2 as V  # noqa: E402
    kv = V.nacitaj_kviz(s["kviz"]) if hasattr(V, "nacitaj_kviz") else kviz
    m = {q["id"]: q for _, _, q in otazky(kv)}
    od = {}
    for qid, roz in s["odpovede"].items():
        q = m[qid]
        if not q.get("moznosti"):
            od[qid] = {"preskocene": True} if not roz else {"text": " ".join(roz).replace("iné: ", ""), "odkazy": [], "prilohy": [], "kategoria": None}
        else:
            vyber = [x for x in roz if len(x) == 1]; ine = [x[5:] for x in roz if x.startswith("iné: ")]
            od[qid] = {"preskocene": True} if not roz else {"vyber": vyber, "ine": ine[0] if ine else None}
    p = V.profil(kv, od)
    stav = {"meno": s.get("meno", s["case_id"]), "chat_id": s.get("chat_id", "-"), "zaciatok": s.get("zaciatok"), "koniec": now(), "suhlas": {"S0": s.get("S0")}, "odpovede": od}
    return V.text_pre_pouzivatela(kv, p), V.md_pre_bohuslava(kv, stav, p), p


def dokonci(sp):
    """Po spracovaní prijatej správy: zmazať signál cases.auto_pending.<prípad> (služba ho nastavila) + audit case_auto_log."""
    s = load(sp)
    try:
        sys.path.insert(0, V6); os.chdir(V6)
        from src.store import db as _db
        conn = _db.get_conn(); _db.set_settings(conn, {f"cases.auto_pending.{s['case_id']}": ""}, 1); conn.commit(); conn.close()
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ auto_pending nezmazané: {e!r}")
    try:
        v6_act("case_auto_log", {"case_id": s["case_id"], "channel": "telegram", "ref": f"kviz:{s.get('aktualne_id')}", "summary": f"kvíz {s.get('faza')} {s.get('aktualne_id')} – odpoveď spracovaná, ďalšia otázka odoslaná"})
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ case_auto_log zlyhal: {e!r}")


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sp, cmd = sys.argv[1], sys.argv[2]
    if cmd == "start":
        case_id = sys.argv[3] if len(sys.argv) > 3 else nastavenia.daj("kviz_default_case")
        kviz_path = sys.argv[4] if len(sys.argv) > 4 else DEFAULT_KVIZ
        s = {"case_id": case_id, "kviz": kviz_path, "meno": case_id, "faza": "S0", "zaciatok": now(), "odpovede": {}, "rozpracovane": {}, "caka_ine": False, "log": []}
        kviz = load(kviz_path)
        u = kviz["uvod"]; su = u["suhlas"]
        txt = u["text"] + "\n\n🔒 " + su["text"] + "\n" + "\n".join(f"{o['k']})  {o['t']}" for o in su["moznosti"]) + "\n\nNapíšte a alebo b."
        posli(s, txt); save(sp, s); print("start: S0 odoslané", case_id); return
    s = load(sp); kviz = load(s["kviz"])
    if cmd == "stav":
        print(json.dumps({k: s[k] for k in s if k != "log"}, ensure_ascii=False, indent=1)); return
    if cmd != "odpoved":
        sys.exit("neznámy príkaz")
    txt = sys.argv[3].strip(); low = txt.lower().strip("./ ")
    import re as _re
    if s["faza"] == "otazky" and _re.fullmatch(r"[a-e](\s*[,;]?\s*[a-e])+", low):   # viac písmen v jednej správe = úplná odpoveď
        os.environ["KVIZ_NO_DOKONCI"] = "1"   # deti nerobia dokonci(), urobí ho rodič raz
        letters = _re.findall(r"[a-e]", low); q0 = kviz["temy"][s["aktualna_tema"]]["otazky"][s["aktualna_otazka"]]
        seq = letters[:q0["max"]] if q0.get("max") else letters
        if q0["typ"] == "jedna": seq = letters[:1]
        for L in seq:
            subprocess.run([sys.executable, __file__, sp, "odpoved", L], check=False)
        if q0["typ"] != "jedna":
            subprocess.run([sys.executable, __file__, sp, "odpoved", "hotovo"], check=False)
        print("viac písmen v jednej správe:", seq); dokonci(sp); return
    if s["faza"] == "S0":
        if low.startswith("a") or low.startswith("áno") or low.startswith("ano") or low.startswith("súhlas"):
            s["S0"] = "a"; s["S0_ts"] = now(); posli_otazku(s, kviz, 0, 0); save(sp, s); print("S0=a → A1 odoslaná"); return
        if low.startswith("b") or low.startswith("nie"):
            s["S0"] = "b"; s["faza"] = "odmietnute"; posli(s, "Rozumiem, ďakujem. Odpovede neukladáme. Ak si to rozmyslíte, napíšte „kvíz“."); save(sp, s); print("S0=b → koniec"); return
        posli(s, "Prosím, napíšte a (súhlasím) alebo b (ukončiť)."); save(sp, s); print("S0 zopakované"); return
    if s["faza"] != "otazky":
        print("kvíz nie je v otázkach (faza=%s) – nič sa neposiela" % s["faza"]); return
    ti, qi, qid = s["aktualna_tema"], s["aktualna_otazka"], s["aktualne_id"]
    q = kviz["temy"][ti]["otazky"][qi]; roz = s["rozpracovane"].setdefault(qid, [])
    opts = [o["k"] for o in q.get("moznosti", [])]; povinna = q.get("povinna", True); hotovo = False
    if low in HOTOVO:
        if not roz and povinna and opts:
            posli(s, "Zatiaľ ste nezvolili žiadnu možnosť. " + text_otazky(kviz, ti, qi)); save(sp, s); print("hotovo naprázdno → zopakované"); return
        hotovo = True
    elif low in PRESKOCIT:
        if povinna:
            posli(s, "Táto otázka je povinná – prosím, zvoľte možnosť alebo napíšte „iné“ a vlastnú odpoveď."); save(sp, s); print("preskočiť pri povinnej → zopakované"); return
        roz = []; hotovo = True
    elif low in ("iné", "ine"):
        s["caka_ine"] = True; posli(s, "Napíšte, prosím, vlastnú odpoveď jednou správou."); save(sp, s); print("čaká iné"); return
    elif len(low) == 1 and opts and low in opts:
        if q["typ"] == "jedna":
            roz = [low]; hotovo = True
        elif q.get("max") and low not in roz and len(roz) >= q["max"]:
            posli(s, f"Už máte {q['max']} možnosti ({', '.join(roz)}) – napíšte „hotovo“, alebo zmeňte výber (napr. „namiesto {roz[0]} dajte {low}“)."); save(sp, s); print("limit"); return
        else:
            if low not in roz: roz.append(low)
            s["rozpracovane"][qid] = roz; save(sp, s); print("priebežne", qid, roz); return
    elif low.startswith("namiesto ") and " dajte " in low and opts:
        a, b = low[len("namiesto "):].split(" dajte ", 1); a, b = a.strip(), b.strip()
        if a in roz and b in opts:
            roz[roz.index(a)] = b
        s["rozpracovane"][qid] = roz; save(sp, s); print("zmenené", qid, roz); return
    else:
        roz.append("iné: " + txt); s["caka_ine"] = False
        if q["typ"] == "jedna" or not opts:
            hotovo = True
    s["rozpracovane"][qid] = roz
    if not hotovo:
        save(sp, s); print("priebežne", qid, roz); return
    s["odpovede"][qid] = roz; s["caka_ine"] = False
    nxt = dalsia(s, kviz)
    if nxt:
        posli_otazku(s, kviz, *nxt); save(sp, s); print("uložené", qid, roz, "→", s["aktualne_id"]); return
    s["faza"] = "koniec"; s["koniec"] = now(); save(sp, s)
    txt_u, md, p = vyhodnot(s, kviz)
    out_md = os.path.splitext(sp)[0] + "-vysledok.md"
    open(out_md, "w", encoding="utf-8").write(md)
    posli(s, txt_u); s["vysledok"] = {"md": out_md, "typ": p.get("typ"), "ciel": p.get("ciel"), "uroven": p.get("uroven"), "rezim": p.get("rezim"), "nr": p.get("nr")}
    save(sp, s); print("KONIEC – výsledok odoslaný, md:", out_md)


if __name__ == "__main__":
    main()
    if len(sys.argv) > 2 and sys.argv[2] == "odpoved" and not os.environ.get("KVIZ_NO_DOKONCI"):
        os.environ["KVIZ_NO_DOKONCI"] = "1"; dokonci(sys.argv[1])
