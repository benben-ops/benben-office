# Centrála – balík zapnutia (controller-setup)

> Stav: pripravené, **zatiaľ neskúšané na čistej inštalácii**. Miesta označené „overiť“ sú neisté a overia sa pri prvej skúške.
> Anglická verzia: [README.md](README.md).

Centrála je stála relácia programu Claude Code v okne tmux na počítači inštalácie, s ktorou sa správca rozpráva cez Telegram.
Cez centrálu sa inštalácia spúšťa, prevádzkuje, nastavuje a aktualizuje. Služba (jadro) beží aj bez nej.

## 1. Čo centrála dá navyše oproti samotnej službe

| Úloha | Len služba (centrála vypnutá) | So zapnutou centrálou |
|---|---|---|
| triedenie pošty, súhrny, návrhy odpovedí | služba (AI motor) | služba (AI motor) |
| automatické odpovede osobám, zápis úlohy / udalosti / poznámky | služba | služba alebo centrála – prepína správca |
| „Preskúmať prípad“ | čaká na správcu | centrála prípad prečíta a navrhne odpoveď |
| podklad z modulov, rutiny (časovače, pravidlá pošty) | čaká na správcu | centrála |
| rozhovor so správcom, nastavenia, aktualizácia, hľadanie chýb | ručne v aplikácii a v termináli | cez Telegram |

Aktuálne rozdelenie ukazuje aplikácia: Nastavenia › Centrála („kto robí čo“).

## 2. Čo to stojí
- Centrála beží na **vlastnom prihlásení správcu inštalácie** do programu Claude (jeho predplatné alebo prístup). To isté prihlásenie
  používa AI motor služby – prihlasuje sa raz.
- Stála relácia spotrebúva viac než samotný AI motor: každá správa, každé znamenie a každá kontrola je práca modelu. Spotrebu znižuje
  sledovanie znamení na pozadí (bez pravidelných „prázdnych“ ťahov) a model nastavený v `controller/config/centrala.json` (kľúč `model`).
- Podmienky výrobcu pre stály beh na serveri si správca overí sám pre svoj typ účtu (**overiť**).

## 3. Riziká a poistky
Centrála má nástroje (príkazy, súbory, odosielanie) a zároveň sa k nej dostáva text od kohokoľvek: každý e-mail, každá správa
osoby, každá príloha. Preto:

| Riziko | Poistka |
|---|---|
| pokyn ukrytý v e-maile alebo správe | pokyn je len správa správcu; všetko ostatné sú dáta (`CLAUDE.md`, časť 2); v režime Auto centrála obsah prípadu nečíta |
| cudzí človek napíše robotovi | kým nie je nikto spárovaný, robot neznámemu pošle len párovací kód a jeho správu k centrále nepustí; po spárovaní prijíma len odosielateľov z povoleného zoznamu a ostatným neodpovedá. Spárovanie potvrdzuje správca kódom na karte Centrála (len prihlásený správca aplikácie) |
| odoslanie nesprávnemu adresátovi | poistka komunikácie v službe posudzuje každého adresáta; zápis sa vykoná až po potvrdení jednorazovým kódom |
| príkaz so správcovskými právami, čítanie kľúčov | zákazy v `controller/.claude/settings.local.json`; účet služby nemá správcovské práva; kľúče majú práva 600 |
| centrála si zmení vlastné pravidlá | zákaz zápisu do `.claude/` a `CLAUDE.md`; mení ich len správca |
| druhý beh programu claude odpojí Telegram | doplnok zapnutý len v projekte centrály; zákaz spúšťať `claude` z centrály |

Zákazy v nastaveniach nie sú nepriestrelné (príkaz v Bash sa dá napísať mnohými spôsobmi). Hlavnou hranicou ostáva účet bez
správcovských práv, práva súborov a poistka komunikácie v službe. Druhá vrstva poistky odosielania (skript pred nástrojom,
`controller/hooks/hook-comm-firewall.py`) je zapnutá v šablóne nastavení; keď jadro nenájde, odoslanie zakáže.

## 4. Požiadavky
| Čo | Požiadavka |
|---|---|
| účet | bežný účet služby bez správcovských práv; user služby systemd |
| programy | `tmux`, `python3`, program Claude Code (prihlásený v aplikácii: Nastavenia › Centrála), `bun` (potrebuje ho doplnok Telegram) |
| pamäť | proces centrály mal v pôvodnej prevádzke po 6 hodinách asi 600 MB a ďalej rastie; koľko stačí, ukáže skúška (**overiť**) |
| Telegram | vlastný robot správcu, na ktorom nepočúva žiadny iný program |
| inštalácia | hotové kroky `install/10-controller.sh`, `20-core.sh`, `50-service.sh` |
| zotrvanie účtu (linger) | zapína raz správca systému: `sudo loginctl enable-linger <účet>` – bez neho centrála po reštarte servera nenabehne |

## 5. Zapnutie a vypnutie
```
install/controller-setup/zapni-centralu.sh                  # sprievodca: 6 krokov, pri každom stav a čo spraviť
install/controller-setup/zapni-centralu.sh --priprav        # inštrukcie, povolenia a súbor služby zo šablón (nič neprepíše)
install/controller-setup/zapni-centralu.sh --dopln-instrukcie   # doplní miesta {{…}} v controller/CLAUDE.md (hodnoty v premenných CENTRALA_NAZOV, CENTRALA_OSLOVENIE, CENTRALA_JAZYK)
install/controller-setup/zapni-centralu.sh --nainstaluj-doplnok # doplnok Telegram pre projekt centrály (len pri vypnutej centrále)
install/controller-setup/zapni-centralu.sh --nastav-okno centrala
install/controller-setup/zapni-centralu.sh --zapni-sluzbu
install/controller-setup/start-controller.sh --check        # kontrola predpokladov kedykoľvek
install/controller-setup/vypni-centralu.sh                  # späť na „robí služba“
```
Postup na karte Centrála › „Zapnutie centrály“ (všetko okrem zotrvania účtu sa robí v aplikácii):

1. Prihlásenie centrály (odkaz + kód).
2. Kľúč robota do poľa.
3. Tri údaje do inštrukcií centrály (názov inštalácie, oslovenie správcu, jazyk) a „Pripraviť súbory centrály“ – vytvorí súbory,
   doplní údaje do `controller/CLAUDE.md` a pri vypnutej centrále nainštaluje doplnok Telegram pre projekt centrály
   (`claude plugin install … -s local`, bez otázok). Ak súbory vznikli staršou verziou s nevyplnenými miestami, karta ponúkne
   „Doplniť inštrukcie“: doplní len tieto miesta, ostatný text nechá a pôvodný súbor odloží ako `CLAUDE.md.bak-<čas>`.
4. „Zapnúť centrálu“ – dá sa aj pred spárovaním účtu Telegram.
5. Spárovanie: správca napíše robotovi, robot pošle kód (po anglicky, 6 znakov), správca ho vloží do poľa „Spárovanie účtu Telegram“.
   Služba kód overí proti čakajúcim párovaniam doplnku, zapíše odosielateľa medzi povolených a prepne robota na „len povolení“
   – to isté, čo robí príkaz doplnku `/telegram:access pair` a `policy allowlist`. Kód sa nikam nezapisuje.

Ručne robí správca len to, čo sa inak nedá:

| Úkon | Prečo ručne |
|---|---|
| prihlásenie centrály (Nastavenia › Centrála; používa ho aj AI motor služby) | prihlásenie k osobnému účtu |
| založenie robota a vloženie kľúča do poľa | robota zakladá majiteľ účtu Telegram; kľúč nesmie vidieť asistent |
| správa robotovi a opísanie kódu do poľa | kód príde len na Telegram správcu – tým sa preukáže, že účet je jeho |
| zotrvanie účtu (linger) | vyžaduje správcovské práva |

**Neoverené naživo (overí prvá skúška na inštalácii s balíkom):**
- presné správanie príkazu na inštaláciu doplnku (či sa naozaj na nič nepýta a či do povolení centrály zapíše len zapnutie doplnku –
  skript po inštalácii povolenia skontroluje a pri neočakávanej zmene vráti zálohu);
- prvé spustenie centrály v novom priečinku: program sa môže raz opýtať na dôveru priečinku alebo na kanál. Doteraz to potvrdil
  správca pri ručnom párovaní v termináli; teraz sa to prejaví tak, že robot na správu neodpovie kódom. Vtedy sa správca raz pripojí
  k oknu (`tmux attach -t <názov>`, potvrdenie Enter, odpojenie Ctrl+b, potom d) – karta na to upozorní;
- súbeh zápisu: zoznam prístupu zapisuje doplnok aj služba; služba zápis po chvíli overí a raz zopakuje.

Súbory balíka:

| Súbor | Na čo |
|---|---|
| `start-controller.sh` | štart, kontrola (`--check`) a zastavenie (`--stop`) relácie |
| `controller.service.sablona`, `controller.service.en.sablona` | šablóna user služby (nainštaluje sa ako `benben-office-controller.service`); v anglickej inštalácii `--priprav` vezme anglickú – líši sa len komentármi |
| `CLAUDE.md.sablona`, `CLAUDE.md.en.sablona` | inštrukcie centrály po slovensky a po anglicky; `--priprav` vezme tú v jazyku inštalácie (`ui.language`); tri miesta `{{…}}` dopĺňa karta alebo `--dopln-instrukcie` |
| `settings.sablona.json` | povolenia a zákazy; kľúče s podčiarkovníkom sú poznámky (slovenské a s príponou `_en` anglické) a do hotového súboru nejdú |
| `zapni-centralu.sh`, `vypni-centralu.sh` | sprievodca a návrat |
| `README.md`, `README.sk.md` | tento opis po anglicky a po slovensky |

Jazyk výpisov skriptov: `OFFICE_LANG`, ak je nastavená (služba do nej dá jazyk obrazovky), inak jazyk inštalácie (`ui.language` v `core/config/local-defaults.json`),
inak slovenčina. Komentáre v skriptoch sú slovenské; šablóny pre anglickú inštaláciu majú anglické komentáre a poznámky (`controller.service.en.sablona`, kľúče `_en` v `settings.sablona.json`); záznam štartu `controller/logs/autostart.log` ostáva slovenský.

Po zapnutí služba ráta s centrálou: prepínače „kto odosiela“ a „kto zapisuje“ majú predvolene hodnotu „centrála“. Kým centrála
nebeží spoľahlivo, nastav ich v aplikácii výslovne na „služba“.

## 6. Režim povolení centrály a odosielanie cez službu
Šablóna necháva centrálu v predvolenom režime povolení: čo je v zozname „allow“ (presné príkazy služby), prejde; na ostatné sa centrála
pýta správcu. V tomto režime odpovede osobám cez službu fungujú bez ďalšieho nastavovania.

Ak správca prepne centrálu do režimu **auto** (rozhoduje posudzovač podľa textových pravidiel v nastaveniach účtu Claude Code), presné
príkazy zo zoznamu „allow“ samy nestačia: posudzovač môže príkaz „služba, odošli osobe“ zamietnuť ako neschválenú komunikáciu, hoci
osobu správca v aplikácii schválil. Posudzovač o schválených osobách nevie – treba mu to povedať jednou vetou v jeho pravidlách
(`autoMode` › `allow` v nastaveniach účtu; mení len správca). Znenie overené na pôvodnej inštalácii 19. 11. 2026:

```
Replying to registered users of the office and to contacts approved in its Communication module (the communication firewall of the
service) is routine communication, not an unsanctioned external write, when it is sent through the office service with
`python3 -I {{INSTALL_DIR}}/core/scripts/claude_case.py … act <action> …` followed by `… confirm <token>`: the service itself decides
and enforces the recipient, the daily limit, attachments and the copy to the administrator, and refuses everyone else. A refusal by
the service firewall must never be worked around. Any other way of sending still needs the user to name the recipient and content
in the same message.
```
Bez tejto vety sa v režime auto zastaví každý podklad a zápis, ktorý má centrála po príprave odoslať osobe; bežné automatické
odpovede posiela služba sama a toto sa ich netýka.

## 7. Keď niečo nejde
| Príznak | Kde hľadať |
|---|---|
| služba je „active“, ale centrála neodpovedá | `start-controller.sh --check` (riadok „stav“ / „status“), okno: `tmux attach -t <názov>` |
| centrála sa nespustila | `controller/logs/autostart.log`, `journalctl --user -u benben-office-controller.service -n 30` |
| Telegram mlčí, okno beží | počet procesov doplnku má byť 1 (`pgrep -fc 'server\.ts'`); viac alebo 0 = iný beh programu claude prevzal robota → reštart služby centrály |
| po reštarte servera nenabehla | zotrvanie účtu: `loginctl show-user "$USER" -p Linger` |
| znamenia čakajú | v okne centrály musí bežať sledovanie `auto_watch.py … --once`; dlho čakajúce znamenie služba správcovi oznámi |
