"""Jazyk výstupov AI (angličtina krok 7, 23. 11. 2026) – v akom jazyku má AI písať texty pre človeka.

Rozhodnutie správcu (plán jazykovej vrstvy v1, rozhodnutie č. 3): AI píše v jazyku podľa nastavenia inštalácie `ai.jazyk_vystupov`
(sk | en; prázdne = jazyk inštalácie `ui.language`); návrh odpovede kontaktu v jazyku došlej správy, ak pokyny prípadu neurčia inak;
POKYNY pre AI ostávajú slovenské. Tento modul je jediné miesto, kde sa o jazyku výstupu rozhoduje:

    from src.ai import jazyk_vystupov
    jazyk_vystupov.pokyn("draft", sablona)      PEVNÝ kus pokynu (šablóna, konštanta) pre miesto volania „draft“

- Slovenský výstup: funkcia vráti vstup NEZMENENÝ – zložený pokyn je znak po znaku ten istý ako pred krokom 7
  (stráži tests/test_jazyk_vystupov_ai.py: porovnanie zloženého pokynu všetkých miest volania pred a po).
- Iný jazyk: v kuse sa nahradia slovenské určenia jazyka („po slovensky“ → „po anglicky (in English)“) a na koniec kusu sa pripojí veta,
  ktorá jazyk výstupu určuje tam, kde ho pokyn dnes neurčuje vôbec. Pokyn ostáva slovenský, mení sa len to, čo žiada o jazyku výstupu.
- Funkcia sa volá LEN nad pevným textom programu – PRED vložením údajov (text e-mailu, správy osoby, otázka). Údaje sa nikdy neprepisujú.
- Šablóna, ktorú si správca prepísal (modules.config.prompts) a slovenské určenie jazyka v nej nie je: nič sa nenahradí, veta o jazyku
  výstupu sa pripojí aj tak.

Miesta volania (kľúč = miesto): tabuľka MIESTA. Zoznam s dôkazom zhody: example-org-AI-local/sessions/2026-11-23-anglictina-krok7-….md.
"""
from src import i18n

KLUC_NASTAVENIA = "ai.jazyk_vystupov"     # nastavenie inštalácie (db.APP_DEFAULTS / config/local-defaults.json): sk | en; prázdne = jazyk inštalácie

# Ako sa jazyk volá v slovenskom pokyne: (príslovka, 1. pád, názov v jazyku samom – AI ho rozpozná aj v slovenskej vete)
NAZOV = {"en": ("po anglicky", "angličtina", "in English")}


def kod():
    """Jazyk výstupov AI: nastavenie ai.jazyk_vystupov, ak je to jazyk programu; inak jazyk inštalácie."""
    try:
        from src.store import db
        k = str(db.APP_DEFAULTS.get(KLUC_NASTAVENIA) or "").strip().lower()
    except Exception:                         # noqa: BLE001 – bez nastavení služby platí jazyk inštalácie
        k = ""
    return k if k in i18n.JAZYKY else i18n.jazyk_instalacie()


# Texty pre AI v slovenčine so zástupnými miestami {po} („po anglicky (in English)“) a {jazyk} („angličtina“).
_V_JAZYKU_SPRAVY = "v jazyku e-mailu, na ktorý sa odpovedá; ak sa jeho jazyk nedá určiť, {po}"
MIESTA = {
    # kľúč: (náhrady [(slovenské určenie jazyka, znenie pre iný jazyk)], veta pripojená na koniec kusu pre iný jazyk)
    "triage": ([("1 stručná slovenská veta", "1 stručná veta {po}"), ("1 krátka slovenská veta", "1 krátka veta {po}")],
               "\n\nJazyk výstupu: texty `verdict`, `analysis` a `reason` píš {po}; kódy (`priority`, `kind`, `level`, id rolí) nemeň.\n"),
    "case": ([], "\n\nJazyk výstupu: texty `summary`, `recommendation` a `verdict` píš {po}; kódy (`action`, `recommendation_action`, `id`) nemeň.\n"),
    "event": ([], "\n\nJazyk výstupu: `summary` píš {po}; `location` nechaj tak, ako je v e-maile.\n"),
    "draft": ([("v mene používateľa (slovenčina).", "v mene používateľa – " + _V_JAZYKU_SPRAVY + "."),
               ("- Slovenčina, prirodzený tón, oslovenie podľa odosielateľa, podpis „S pozdravom,\"",
                "- Píš " + _V_JAZYKU_SPRAVY + ". Prirodzený tón, oslovenie podľa odosielateľa, podpis v jazyku odpovede – po anglicky „Kind regards,\"")], ""),
    "mail_chat": ([("KONKRÉTNY e-mail (slovenčina).", "KONKRÉTNY e-mail. Odpovedáš {po}."),
                   ("- Odpovedaj po slovensky,", "- Odpovedaj {po},"),
                   ("\"text odpovede po slovensky\"", "\"text odpovede " + _V_JAZYKU_SPRAVY + "\"")], ""),
    "mail_chat_otazka": ([("Odpovedz po slovensky,", "Odpovedz {po},")], ""),
    "rozhovor": ([("(slovensky, môže byť viacriadkový, bez JSON)", "(píš {po}; môže byť viacriadkový, bez JSON)")],
                 "\n- Text odpovede na e-mail (`body` v save_draft / send_reply) píš " + _V_JAZYKU_SPRAVY + "."),
    "prehlad": ([("(slovensky, 4–6 viet, ", "(píš {po}; 4–6 viet, ")], ""),
    "auto_odpoved": ([], " Jazyk: ak pokyny prípadu ani profil jazyk neurčujú, text a podpis píš v jazyku nových správ osoby, a ak sa nedá určiť, {po}; "
                         "dotaz, dovod, podklad a zapis_text píš {po}; predpísané slová na začiatku dovodu ponechaj doslova."),
    "preskumat": ([], "\nJazyk: ak pokyny prípadu ani profil jazyk neurčujú, text píš v jazyku správ osoby, a ak sa nedá určiť, {po}; dotaz a dovod píš {po}."),
    "prieskum": ([("výsledok po slovensky. ", "výsledok {po}. ")], ""),
    "recenzia": ([("slovenskú verejnú odpoveď na recenziu ", "verejnú odpoveď v jazyku recenzie (ak sa jej jazyk nedá určiť, {po}) na recenziu ")], ""),
    "aktualizacie": ([("Napíš po slovensky zrozumiteľné zhrnutie", "Napíš {po} zrozumiteľné zhrnutie")], ""),
    "ekonomika_rozbor": ([], " Texty `summary` a `notes` píš {po}."),
    "ekonomika_rozhovor": ([("Odpovedz po slovensky,", "Odpovedz {po},")], ""),
    "prepis_hlasu": ([("(slovenčina, prípadne jazyk, ktorým sa hovorí)", "({jazyk}, prípadne jazyk, ktorým sa hovorí)")], ""),
    "prepis_prilohy": ([], " Opis obrázka bez textu píš {po}; prepisovaný text neprekladaj."),
}
# Miesta volania AI, kde výstup nie je text pre človeka – jazyk sa neurčuje (pre úplnosť zoznamu a test):
BEZ_JAZYKA = {"hladanie": "výstup = hľadané výrazy (pole reťazcov), nie text pre človeka",
              "skuska": "skúška motora – jedno slovo OK"}


def _dosad(text, k):
    po, jazyk, vlastny = NAZOV[k]
    return text.replace("{po}", "%s (%s)" % (po, vlastny)).replace("{jazyk}", jazyk)


def pokyn(kluc, text):
    """Pevný kus pokynu pre AI na mieste `kluc` v jazyku výstupov AI. Slovensky vráti `text` nezmenený (ten istý objekt)."""
    k = kod()
    if k == i18n.ZDROJOVY or not isinstance(text, str):
        return text
    nahrady, veta = MIESTA[kluc]
    for sk, ine in nahrady:
        text = text.replace(sk, _dosad(ine, k))
    return text + _dosad(veta, k)
