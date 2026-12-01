# Changelog

## 0.19.3 - 2026-12-01
Third security release after the audit of version 0.19.0, and a change of the Auto mode.
- Sender verification - the service reads the header `Authentication-Results` written by the mail provider of the mailbox and stores
  the result with every message: verified, failed or missing. The setting `auto.overenie_odosielatela` (administrator only) has
  three states: off, record only, enforce. With enforce, the Auto mode and the review automaton answer only verified senders; a
  failed or missing verification is handed to the administrator with the reason. New installations start with enforce, updated
  installations with record only - look at the overview (`core/scripts/overenie_prehlad.py --dni 7`) before you switch. A small
  mark next to the sender shows the result in the detail of a message. Only the topmost header from the server of your own
  provider counts; a header added by the sender is ignored.
- AI fence - the fence is used whenever the AI engine may read or search files, and without the program `bwrap` all file tools are
  taken away. Inside the fence the whole home folder (SSH keys, other projects, the memory, the Telegram channel) and the whole
  folder of the service (settings, data, source) are hidden; the engine sees only the attachments of the message, its own program
  and sign-in, and the paths listed in the new setting `ai.ohrada_ponechat`. The engine is given a list of allowed tools instead
  of a list of denied ones (turn off with `ai.nastroje_zoznam = false` for an older version of the program).
- Auto mode - new setting of a person "the Controller takes over what the automaton cannot do" (off by default, changed only by
  the administrator). When it is on, a request that the automaton would hand to the administrator is taken over by the
  Controller: the person gets "I will prepare it and send it", the Controller does the work and the administrator is only
  informed. Requests to change the application, its code or settings, findings of the input shield and unverified senders stay
  with the administrator. Without a Controller the setting has no effect.
- New script `core/scripts/auto_sluby.py` lists open promises to persons (work waiting for the Controller, handed requests older
  than a day without an answer).
- Database - columns are added at the first start (`emails.overenie`, `emails.overenie_server`, `osoby.praca_centraly`).
Not verified: which providers add the verification header and under what server name (watch the overview for a week); the whole
path Controller - person on a live installation.

## 0.19.2 - 2026-12-01
Second security release after the audit of version 0.19.0 - core, installation, memory and Controller. Update is recommended.
- Synchronisation - the import accepts only columns that the table really has; the path of the synchronisation can be set and
  checked only by the administrator, and the check no longer returns the address of the remote repository.
- Assistant - every proposal shows its recipient and the real data of the action under the button; results of reading tools enter
  the prompt in a marked block, so a received message cannot pass as an instruction.
- Mail - bulk actions search by Message-ID with the same safe rule as single actions. The text of a message is cut to 500 000
  characters before processing and five slow patterns were replaced by linear processing (the worst message took over a minute,
  now well under a second).
- API keys - sending a message with an API key goes through the communication safeguard like every other sending.
- Sign-in - a locked account is no longer kept locked by attempts from addresses that did not fail before; the e-mail field is cut
  to 254 characters; a negative length of the request body is refused; a connection has a time limit of 30 seconds.
- Settings - internal keys (password reset, invitation, calendar token) cannot be written through the settings by anybody.
- Cases - a follower of a case can be added only by the owner of the case or by the administrator.
- Communication safeguard - changing a role, adding addresses of a party of a case and handing a Telegram conversation over can be
  confirmed only by a person with a verified origin; a refused confirmation is written to the audit log.
- Automatic answers carry the header `Auto-Submitted` and a message from another automaton does not enter the Auto mode; Telegram
  commands are accepted only from the private conversation; the calendar feed escapes the CR character.
- Attachments - an SVG attachment is no longer offered as an image preview. The key of Google Gemini is sent in a header, not in
  the address of the request.
- Database - two columns are added at the first start (`case_followers.owner_user_id`, `emails.automat`).
- Update - `install/update.sh` first copies the database of the core, the settings and the database of the memory to
  `core/data/backups/update/` (the newest 5 copies are kept, each with a file `RESTORE.txt` that holds the commands to put it back),
  and it moves the folder only to the newest release tag `vX.Y.Z`, never to the last commit of a branch. The signature of the tag
  is not verified yet. When a step after the download or the verification fails, the script prints the exact commands that return
  the previous version and the backup; nothing is returned automatically. `--no-pull` works as before.
- Web server - the file written by `install/sys01-system.sh` turns the administration interface of Caddy off (`admin off`), and the
  script restarts Caddy instead of reloading it. A file written by an older version of the script is rewritten after a backup at the
  next run with `--apply`.
- Removal - `install/uninstall.sh --purge` deletes also the stored passwords of the mailboxes and keys (`core/config/secrets`) and
  the list of mailboxes, and reminds you to cancel the passwords at the mail provider.
- Controller - the template of permissions denies more ways of running code given on the command line (isolated and full-path
  forms of `python3 -c`, `perl`, `xargs`, `find -exec`, `tmux run-shell`, `git --output`, `systemctl -H`) and editing of everything
  that runs without asking (`install/`, the scripts and hooks of the Controller, the scripts and code of the core, the memory,
  `.git`); the rules for `systemctl` and `update.sh` are exact forms without free arguments. Existing installations of the
  Controller keep their own settings; compare them with the template.
- Controller - `skripty/tg_ask.py` reads the text of a question from a file (`@file`) only when the file lies in the Controller
  folder (without `config/` and `.claude/`), in the temporary folder of the system, or in a folder listed in the new setting
  `tg_ask_dirs` of `controller/config/centrala.json`.
- Installation - `install/20-core.sh` narrows `core/config` and `core/logs` to mode 700 and `install/90-verify.sh` checks it and
  names files of the Controller and notes of the installation that other accounts can read. `.gitignore` covers the files written
  by the installation and by the Controller.
- Memory - four scripts of the original installation that the product never ran are no longer part of it (one of them would commit
  the content of the memory into the repository). The web console of the memory refuses requests whose `Host` header does not name
  it and escapes the text of an error. Creating the memory over an empty database no longer depends on the folder the server was
  started from.
- Documentation - new file `SECURITY.md` (how to report a vulnerability, what the product assumes) and the section "What leaves
  your computer" in `README.md` and `INSTALL.md`: the AI provider receives the content of the mail the AI works with; voice messages
  and attachments from Telegram go to Google Gemini when that is turned on.
Not verified: the web server with `admin off` on a live machine (certificate renewal, restart); the update with the download step
on a real installation; the behaviour of the new permission rules in the program Claude.

## 0.19.1 - 2026-11-30
Security release after a full audit of version 0.19.0. Update is recommended for every installation.
- Attachments - only PNG, JPEG, GIF and WebP images open in the browser window; every other type (SVG and HTML included) is offered
  for download as a plain file, and the answer carries a restrictive content policy. The file name set by the sender can no longer add
  headers to the answer, and an attachment with accented letters in its name downloads again.
- Mail - the text of a received or sent message and the summaries written by the AI are cleaned strictly before they are shown: no
  control attributes, styles or form elements, so a message cannot place its own controls into the application. Task check boxes inside
  such a text are shown as plain bullets. Links opened from a message no longer hand the application window to the opened page.
- Sign-in - the limit of attempts for a password reset and for accepting an invitation is counted for the address of the client only;
  a stranger can no longer turn them off for everybody.
- Mail - finding a message again by its Message-ID cannot be changed by the content of that header, and it looks only into the
  mailboxes of the user who asked. Actions over a message skip a mailbox that does not belong to the user.
- API keys - sending mail with an API key goes through the communication safeguard and is recorded as a machine, not as a person;
  sending drafts in bulk with a key is refused; a key without the write scope can no longer upload files.
- Communication safeguard - actions that move its borders (one-off permission for a recipient, turning Auto of a case on, people,
  groups, the Telegram channel, the modes of the safeguard) are carried out only when confirmed by a person: in the application or by
  a command in Telegram. An AI actor can still propose them, and can still turn Auto of a case off. A proposal can be confirmed only by
  the actor that created it or by a person.
- Controller - the template of permissions no longer allows `tmux` and `git log/diff` with free arguments without asking, and it
  denies running code given on the command line. Existing installations of the Controller keep their own settings; compare them with
  the template.
- Installation - the system script runs its embedded Python in isolated mode.
- Memory - the name of a hand-over is checked and cannot lead outside the folder of hand-overs; the files are readable by the owner only.
- Interface - text placed into attributes is escaped including quotation marks.
- Controller - the watcher of the voice queue 1.5: a record of the type "note from silence" wakes the Controller as one task, and the
  transcripts of that silent section are not attached a second time.
- Licence: AGPL-3.0 (file `LICENSE`). The installation guide gives the address of the public repository.
Not verified: the behaviour of the new permission rules in the program Claude; the attachments in a browser other than Chrome.

## 0.19.0 - 2026-11-27
New: handled by automation, the automation journal, archive on ordinary mailboxes, the MCP module.
- Mail - "handled - auto": a message that the AI marked as needing action or waiting gets the label "✔ handled - auto" with the reason
  once an automation has done the work (the review automation sent the reply draft, the message is the control copy of that draft, or a
  mail rule in the auto mode finished successfully over the message). The automation writes it at the moment it finishes, and a check after
  every mail run looks at messages from the last 3 days. The AI's own judgement is kept, and the person can put the message back among
  the open ones.
- Mail - the section "Needs reply" shows only messages from the last 30 days (setting `respond.max_age_days`, 0 = no limit). Older
  messages are not changed, they only leave the section. There is no field for the setting on the Settings screen yet.
- Mail - sorting: a mass request from a request portal needs action only when it is about what the company sells or does; the control
  copy of a message sent by an automation of the mailbox is for information only.
- Mail - archive on ordinary mailboxes (not Gmail): the archive folder is found by its mailbox attribute or by its usual name, and when
  the mailbox has none, the folder "Archive" is created next to Trash. Before, "Archive" (by hand and by rules) failed on every mailbox
  that was not Gmail. Restoring from the archive works on those mailboxes too. Not verified on a live ordinary mailbox yet.
- Results - automation journal: under the counts there is a list of what the automations and the people did, by days (today open, older
  days folded), grouped by automation, with filters (all / automation / person, errors only) and the cause of an error with addresses
  masked. A person sees message subjects only for their own mail; the administrator's view of the whole installation shows other
  people's lines without the subject. The line "No run record" says how many registered automations have not written a run yet.
- New module MCP (off after the update, administrator only): which MCP connections the installation has in its register and which the
  Controller really has available. Reads two files set by `mcp.register` and `mcp.stav`; without them the screen says the file is not
  connected. Controller script `mcp_stav.py` writes the Controller's view.
- Portal: language switch SK · EN in the header.
- Voice assistant module: the entry leads to the address behind the sign-in gate of the installation (the port of the gate is a setting of the
  module) and no longer hands a service key to the browser. The product still does not supply the voice service; the module stays off.
- Confirming a record proposed in a voice call is logged with the actor "hlas".
- Controller: `chyby_automatizacii.py` - a read-only scan of the errors of all automations (runs with an error or a warning, failed
  actions from the event log, failed user services) with the path of the core taken from the Controller settings; the signal protocol
  has the new parts 12 (scan of automation errors, fix only after the administrator's consent) and 13 (view of MCP connections).
  `hlas_watch.py` 1.4: transcripts do not wake the Controller, a handed-over file is marked as done.
- Known: translations of the new texts had one reading; the rule for request portals was not verified on a real request.

## 0.18.13 - 2026-11-25
- Reports are for the administrator only. A person without the administrator role no longer sees "Reports" in the menu, the Reports view
  (also by a direct link) says that only the administrator sees it, and the "Morning summary" block in Settings is not shown. The service
  answers every address under `/api/reports/` with 403 to anyone who is not the administrator (before, the overview, the preview and the
  history were given to every signed-in person - the summary holds the name of the machine, the state of disks and backups and counts
  of cases and actions).
- Settings: for a person who is not the administrator the screen no longer calls the administrator addresses (modules, users, AI engine),
  so the browser console has no refused requests.
- Verified in a browser with a test account without the administrator role (Slovak and English, full view and mobile): no Reports in
  the menu, no refused requests. Not verified in a browser: the administrator's view (covered by tests only).
- Known and not changed: the module Automation shows the state of report sections to everyone who has that module assigned.

## 0.18.12 - 2026-11-25
Fixes from the repeated test of 0.18.11 (update of the English installation from 0.18.7) and open points.
- Protected messages (star, watched case or sender, open case action or task) are never deleted permanently in bulk: "Delete
  permanently" and "Empty Trash" (screen and the AI or Controller action) leave them in Trash and say how many stayed; when all
  selected messages are protected, the screen asks a second time. The automatic mailbox cleaning does not delete them either.
- Importing the state of messages and the impersonation rule no longer give a protected message, or one that needs action or is
  waiting, the category "noise".
- Automation: the routine "Database backup" has its name in the language of the signed-in person also on an updated installation
  (the key of the routine was wrong in 0.18.8; the older key still works).
- Controller: the action `watch_sender` takes an optional `title` - the name of the case (at most 120 characters), also for an existing
  case. `auto_watch.py` refuses an unknown option instead of silently starting to watch. The signal protocol names the new actions
  `trash_open` and `restore_mail`.
- Tests: tests that need the installation's database or settings are listed in `tests/bez-instalacie.txt`; tests that need `node` are
  skipped without it; a single test started in a fresh copy keeps its temporary data in memory as the whole suite does.
- Correction to 0.18.8: the result of a routine on the Automation screen is translated from Slovak stored lines into English; lines
  stored in English (on an English installation) are shown as stored to a Slovak reader.
- Not verified: emptying Trash and the mailbox cleaning with protected messages on a real mail server (tested with a substitute);
  the temporary folder of tests in a copy without `tests/fixtures`.

## 0.18.11 - 2026-11-25
- Cases: the new "＋ New case" button (full view and mobile) creates a watched case for an address, `@domain` or a domain even before any
  message has arrived, and adds the sender rule `watch`. Public mail domains are refused as a domain case (enter the whole address);
  an existing case is not duplicated, only watched again. Messages that already came from the address or domain belong to the case at
  once and are no longer noise.
- Cases: an optional case name (for example the name of the person) is shown as the title of the card, with the address or domain below
  it; watching, "Resolved" and the AI analysis no longer overwrite it.
- Verified in a browser with a test account: the button, the form in Slovak and English, an empty and a refused input, creating a case,
  creating it again, the mobile form.

## 0.18.10 - 2026-11-25
- Fixed: the service did not serve the new screen file `hladanie.js` (it was missing in the list of served files), so the search across
  all folders and the "Open" / "Open all" links in Cases added in 0.18.9 did nothing. A test now checks that every script of the page is
  served by the service.

## 0.18.9 - 2026-11-25
- Protected messages: a message with a star, in a watched case, from a watched sender, with an open case action or an unfinished task
  is protected. A protected message, and any message for which the AI decided "to do" or "waiting", is no longer categorised as noise
  (triage, sender rules without AI, a star, case or task added later). One-off recalculation of older messages:
  `scripts/ochrana_prepocet.py` (dry run by default, `--zapis` to write; make a backup first).
- Bulk "Trash" and the AI bulk actions (delete a group, approve recommended, process by AI proposal) skip protected messages and say
  how many stayed in place. When every manually selected message is protected, a second confirmation can move them anyway. Deleting a
  single message works as before.
- "Restore to Inbox" button in the opened message in Trash and Archive (full view and mobile); the mobile mail has Trash and Archive views.
- Controller actions `trash_open` (list of Trash or Archive) and `restore_mail` (restore by ids or by sender/domain, with a proposal,
  confirmation and audit). Nothing is sent, the communication safeguard is not involved.
- Search across all folders: the search box at the top searches everything the person can see and shows the result in sections
  (Inbox, Awaiting reply, Drafted replies, Sent mail, Messages, Archive, Trash), 50 per section with "Show more". `@domain` matches the
  domain of the sender or the recipient, a full address matches the sender or the recipient. A message appears in one section only.
  The result has no bulk selection because it mixes folders.
- Cases: "Open" next to each of the latest messages opens exactly that email (also in Archive or Trash); "Open all" runs the search
  across all folders for the case (`@domain` or the address). The mobile case detail lists the latest emails and links to that search
  in the full view.
- Known limits: permanent deletion and emptying of Trash do not check protection; the mobile mail has no search.
- Not verified: the new screens in a browser (tested by the test suite and by calls of the service).

## 0.18.8 - 2026-11-25
Fixes from the repeated test of 0.18.7 (update of a clean English installation and a new English installation).
- Hardware & System: the AI summary of the update analysis is written in both languages in one AI call; the screen shows it in the
  language of the signed-in person without the note. Older analyses, or an answer with only one language, keep the note. The saved file
  and the Telegram message stay in the language of the AI output.
- Automation: the names of the built-in routines (Database backup, Mailbox cleaning, Machine scan) are shown in the language of the
  signed-in person when the saved name is the installer default, also on installations updated from an older version; names chosen by
  the administrator are kept. The result of the machine scan and of the update analysis (and the saved lines of the backup and mailbox
  cleaning) is shown as a sentence in the language of the signed-in person.
- Installer: an update changes the routine names that an older installer wrote in the other language; names chosen by the administrator stay.
- `uninstall.sh` removes the core service and the timers only when they belong to this installation folder; units of another folder are
  kept and named. One system account holds one installation (stated in `README.md` and `INSTALL.md`).
- Service: the remaining start lines (communication migration, sessions, test mode, log rotation, Telegram poll, personal bot channel)
  are in the language of the installation.
- Controller package: the communication hook answers in the language of the installation also without `OFFICE_CORE_DIR` (it finds the
  installation it belongs to); what it allows or denies does not change. `auto_watch.py --help` prints the usage instead of an error.
- `claude_case.py actions`: every action has a short description, also the read actions.
- Tests remove their temporary folder in memory (`/dev/shm`) at the end of the process, also with `python3 -m unittest discover` and
  when stopped; a folder of a running parallel run is not touched.
- Documentation: `INSTALL.md` says that the update from 0.18.6 to 0.18.7 was tested; the update with the download step and from older
  versions is not.
- Correction to 0.18.7: not all start lines of the service were translated there (fixed in 0.18.8), and the result of the last run on
  the Automation screen is stored in the language of the installation when it is written, not in the language of the screen (0.18.8
  translates it when shown).
- Not verified: whether the AI keeps the two language marks in a real answer (tests use a substitute; without the marks the earlier
  behaviour with the note applies), the screens in a browser, the installer changes with a real systemd, switching the Controller on at
  a clean machine.

## 0.18.7 - 2026-11-25
Fixes from the test of a clean English installation of 0.18.6.
- Installer: module names, routine names and the machine screen in the installer output follow the language of the installation;
  `--language sk` on an English installation says that it is not written; `uninstall.sh` also removes the Controller service and its files;
  the Controller settings leave optional paths empty.
- Controller package: the communication hook answers in the language of the installation and without a personal name; the watcher
  `auto_watch.py` writes its messages for people in the language of the installation (the lines `AUTO`, `PRESKUMAT`, `SIGNAL`, `ERR`
  are unchanged) and keeps its postponement file private (mode 600).
- `claude_case.py`: the list of actions and the help are in the language of the installation; `confirm` ends with exit code 1 when the
  action was not carried out.
- Controller instructions: the name of the installation is taken from the installation name first, then from the organisation name.
- Controller card: truthful texts about switching the Controller on and about who installs which program.
- Service: start lines in the language of the installation; `settings.example.json` has English notes next to the Slovak ones.
- Automation: the result of the last run (backup, mailbox cleanup) is shown in the language of the screen; the tile is called "Automation".
- Mobile: the chip of open actions and the transcript marks in the message preview are translated.
- `preskumat_clear.py` says that nothing was waiting instead of "cleared" when there was nothing to clear.
- Documentation: `README.md`, `INSTALL.md` and `ADDING-A-MODULE.md` describe the state verified by the test; comments in the code no longer
  point to documents that are not part of the product.
- Not verified: switching the Controller on at a clean machine (needs the Claude program and bun in the test account).

## 0.18.6 - 2026-11-24
- Calendar in the list of allowed actions: `events_open` (read, a date range; without a start date from today), `create_event_manual`
  (an event without a link to an email, also over several days with `date_end`), `update_event_manual` and `delete_event_manual` - each
  write through a proposal and confirmation, bound to the owner, with audit and the actor (`event_create`, `event_update`, `event_delete`).
  Without a time the event starts at 09:00, without an end time it lasts 60 minutes. Nothing is sent, so the communication safeguard is not
  involved. The Controller no longer needs direct database access for calendar events.
- Documentation: `ADDING-A-MODULE.md` - how to add a module or a text in Slovak and English at once (which translation function, own
  dictionary files `sluzba_vlastne_<key>.json` / `ui_vlastne_<key>.json`, checks before use); link from `README.md`.
- Controller package: a new general signal protocol written for the product, in Slovak (`controller/docs/CLAUDE-SIGNAL.md`) and English
  (`controller/docs/CLAUDE-SIGNAL.en.md`, same structure). It replaces the record of the original installation (its paths, scripts, routines
  and timers, which the product does not have) and describes only what the product has: the three signals of the watcher (`AUTO`, `PRESKUMAT`,
  `SIGNAL`), `auto_watch.py --once` and postponing, `claude_case.py` with `act` + `confirm` and the actors `claude` / `claude-auto`, Auto mode
  with `auto_draft` / `auto_send` and its limits, Review case, the daily-check buttons, the sending safeguard and what to do on a refusal.
  The Slovak and English Controller instructions (`CLAUDE.md.sablona`, `CLAUDE.md.en.sablona`) point to the file in their language.
- Controller package: three records of the original installation are no longer part of the product (`controller/docs/obnova-po-restarte-office-pc.md`,
  `controller/docs/telegram/DELEGACIA-SABLONA-v3.md`, `controller/docs/telegram/plugin-inline-buttons-patch-2026-09-30.md`). Starting and
  restoring the Controller is described in `install/controller-setup` (instructions part "After start", README part "When something does not work");
  the Telegram plugin change for inline answer buttons stays as the script `controller/skripty/sys01_plugin_inline_buttons.sh`.
  An update removes the three files from an installation (`git pull`).
- Hardware & System: the update analysis is shown in the language of the signed-in person. The analysis now stores its data and the
  sentences are composed when shown; the stored file and the Telegram message stay in the language of the installation. The AI summary is
  free text and is not translated - a short note says in which language it was written when it differs from the screen. Older analyses are
  shown as they were stored.
- Calendar: an event lasting several days is shown on every day it covers (month grid of the full view and the agenda on mobile, also across
  a week and a month boundary); the start time is shown on the first day only. An event ending exactly at midnight belongs to the previous day.
- Messages: the delivery mark in the thread list is complete and in the language of the screen (full view, mobile and the floating window);
  before, the stored preview cut it off.
- Known limits: a `SIGNAL` line (routine of a module) has no general procedure – the Controller reports it to the administrator and postpones it.
  `controller/skripty/hlas_watch.py` and `hlas_poznamka.py` need a voice service the product does not supply.

## 0.18.5 - 2026-11-24
- Language: the application is in Slovak and English. The installation chooses its language in the questionnaire (`language = sk | en`), and each
  person can switch SK / EN for themselves (sign-in page, Settings, "More" on mobile); the choice is kept on the device and with the account.
  The sign-in, the Portal, the full and the mobile view, the answers and errors of the service, the module and tile names, the Hardware & System
  module, the reports, Telegram notices, daily checks, emails of the service and the stored texts follow the chosen language. Missing translations
  show as `[Slovak text]` - nothing is replaced silently.
- Language: texts that are stored or sent to other people (audit, case events, Telegram, emails, notices) go in the language of the installation;
  texts the program recognises things by (states, keywords, markers in the data) and the machine scan files stay Slovak and are translated when shown.
- Language: the AI writes its texts for people in the language of the installation (new setting `ai.jazyk_vystupov`, empty = the installation
  language); a reply proposal follows the language of the incoming message. The instructions for the AI engine stay Slovak.
- Installer: `20-core.sh --language en` writes `ui.language` before the database is created, so the first filling (communication profiles,
  register of automations) is English; `25-settings.sh` writes `ui.language` and `ai.jazyk_vystupov` from the questionnaire (missing keys only).
  An update never changes the language.
- Controller package: all messages of `zapni-centralu.sh`, `start-controller.sh` and `vypni-centralu.sh` in Slovak and English, English
  Controller instructions (`CLAUDE.md.en.sablona`), English README (Slovak as `README.sk.md`), English comments in the service template
  (`controller.service.en.sablona`) and English notes in `settings.sablona.json` for an English installation - the finished files of a Slovak
  installation are unchanged. The core passes the screen language to the package scripts on the card "Turning on the Controller".
- Hardware & System: `PROFIL.md` is written again in the language of the installation at the first scan after the language is set (the
  profile from step C1 is written before the language is chosen); the data files stay Slovak.
- Safeguard: verified origin of the actor - a human actor name (screen, chat, Telegram, owner) counts only with an origin mark bound to the
  request; a name without it is judged like the AI and recorded (`comm_povod`). Mode `comm.povod_rezim` = `zapisuj` (default, the decision does
  not change) or `vynucuj`; switch and latest records in Communication › Safeguard. `scripts/claude_case.py` accepts only the actors `claude`
  and `claude-auto`.
- Sessions: the session key can be stored in the database as a SHA-256 fingerprint (`auth.session_hash`, off by default; `scripts/relacie_odtlacky.py`
  converts the existing sessions and turns it on in one transaction - restart the gate and the tiles first).
- Tasks in the list of allowed actions: `tasks_open` (read) and `create_task_manual`, `update_task`, `set_task_status` (proposal and confirmation,
  audit with the actor) - the Controller no longer needs direct database access for its tasks.
- Reviews: with no address for reviews (`reviews.to_addr`) the review rule ends at once (before, every mail run sent the administrator a message and called the AI).
- Hardware & System: in a product installation the tasks of the screen point to `install/sys01-system.sh` instead of single commands.
- Core: the old table `rola_pristup` and the column `osoby.rola` are no longer written (the schema is unchanged, no migration).
- New tests of both languages; `scripts/i18n_kontrola.py` checks that every wrapped text has a translation.
- Documentation: `README.md` part "Language"; `INSTALL.md` - the `language` answer, step C6; `machine/CLAUDE.md` - language of the machine files.
- The one-off script `scripts/f19_groups_auto_seed.py` (first filling of the groups of the original installation) is no longer part of the product.
- Known limits: the instructions for the AI engine, the instruction files of the communication profiles, `controller/docs/` and code comments
  are Slovak; the bridge script for AI clients (`scripts/v6_mcp.py`) answers in Slovak. Data written before the switch to English stay in the language they were written in.

## 0.18.4 - 2026-11-22
- Installer: `20-core.sh --check-start` on a running core only asks it and no longer starts a second server or says it stopped one.
- Installer: `55-timers.sh --enable` ends a new installation with one machine scan, so the screen "Hardvér a systém" shows the service, the timers and the port right away instead of the scan taken before the installation. A scan that fails does not stop the installation.
- Installer: the units of the five daily routines set `UMask=0077` - database backups and the logs of the routines are readable only by the account of the office.
- Installer: `01-analyze.sh` run again on a finished installation says that the port is used by the core of this installation instead of "IN USE - choose another port"; a foreign program on the port is still reported as in use.
- Installer: `25-settings.sh` narrows the file of the questionnaire answers to mode 600; the guide creates the answers and the installation log with mode 600.
- Installer: `uninstall.sh --purge` also deletes the compiled Python files (`__pycache__`).
- Automation: on a new installation the two review routines are written turned off until an address for reviews (`reviews.to_addr`) is set; their texts no longer name a mailbox. Existing entries are not changed.
- Hardware and system: the program bun is described truthfully - it is installed into the home folder of the account, not by the system administrator; the task has no command and points to the guide.
- Core: the start line of the service and the note in `settings.example.json` no longer advise to change the address the service listens on.
- Installation guide: steps without a command are marked truthfully (mailboxes, communication, check of the memory), exact commands of the checks, which script reads which answer, the tested state of 0.18.3.

## 0.18.3 - 2026-11-22
- Installer: new script `install/sys01-system.sh` - the only script for the system administrator. Without a switch it only checks and prints the exact commands; with `--apply` under the administrator it turns on lingering, installs the missing programs (tmux, unzip, git) and, for public access, sets up the web server Caddy with the certificate and the firewall rules for ports 80 and 443. It stops before any change when the public name does not point to the machine, the ports are taken or the web server already has a foreign configuration.
- Installation guide: parts C3, C6 and C11 lead to this script; a paragraph about DNS before the certificate.
- `update.sh` waits until the core listens again before the machine scan, so the scan no longer reports "the port does not listen" right after the update.

## 0.18.2 - 2026-11-22
- Installer: new step `install/25-settings.sh` - the answers of the questionnaire (name of the installation, organisation, public address, companies of Dokumenty) are written into the installation settings; the card Settings > AI engine and the offer of the mobile view are turned on. Only missing keys are written, with a backup.
- Questionnaire: two ways of access (this machine only, public name with a certificate); new questions for the name of the installation, the public name and the companies.
- Installer: `20-core.sh` finds the program Claude and writes it as the command of the AI engine (model family `sonnet`); `01-analyze.sh` and `90-verify.sh` say whether the program is there.
- Installer: the old command `npx ...` written by clean installations up to 0.18.1 is replaced by the found program Claude when npx is not on the machine (with a backup); any other written command is never changed.
- AI engine: a missing command is a clear error ("the AI engine is not set") instead of a silent attempt through npx.
- Installer: the service unit sets `UMask=0077` - files the service creates (the register of Dokumenty, attachments, logs) are readable only by its account. `update.sh` writes the unit again and makes the existing files in `core/data` and `core/logs` private, so running installations get it too.
- Installer: `55-timers.sh` appends the missing own timers to an existing list of watched timers (`stroj.jednotky` > `casovace`); names already listed, also foreign ones, are kept. A backup of the settings never overwrites an older backup from the same second.
- Core: the built-in defaults no longer carry the name of the original installation - `auth.allowed_origins` is `127.0.0.1,localhost` and the default path of `tg_kanal.token_file` is `~/.config/office/osobny-bot.token`. Installations that set these keys are not affected.
- "Hardvér a systém": programs installed into the account (bun) are found also by the daily scan from the timer.

## 0.18.1 - 2026-11-20
- Installer: new step `install/45-modules.sh` - the basic modules (Automatizácia, Výsledky, Projekty, Dokumenty) are turned on and granted to the administrators during installation; a module the administrator turns off later stays off. An update leaves the modules as they are.
- Installation guide: administrator account and modules before the daily routines, five timers listed, the port is asked in the questionnaire, the lingering step with the exact command.
- `01-analyze.sh`: no false "port in use" right after the core was stopped. `90-verify.sh`: with a running core it asks the service itself.
- `uninstall.sh --purge` also removes the backups of the installation settings, the controller settings, the answers and the log of the installation and the timer stamps.
- "Výsledky": details of the modules with charts for 90 days; optional breakdown by people for the administrator (switch "vysledky.rozpad_po_ludoch", off by default; when on, every user is told so on their screen).
- "Hardvér a systém": plain sentence when the AI engine is not installed on the machine.
- Tests no longer write into the data of the installed service (action log, attachments), clean their temporary data from memory and skip the two tests that need the program node when it is missing.

## 0.18.0 - 2026-11-20
- "Hardvér a systém": button "Analyzuj aktualizácie" - analysis of the pending system updates and their impact. Nothing is installed: the list of pending packages is read and the upgrade is only simulated. Fixed rules sort the packages (security fixes, kernel and base libraries -> restart of the machine, programs the office stands on, removed or held packages, the rest) and give the verdict; the AI engine adds a plain-language summary from package names and versions only. Result on the screen, kept as history (last 30), optionally sent to the administrator.
- "Hardvér a systém": daily check of newer versions of the programs over the internet (after the daily scan; a plain request without any data about the installation; switch "stroj.overenie_verzii", written as on by the installer).
- "Hardvér a systém": estimate of when the disk fills up (from the daily scans), the largest folders of the installation, weekly verification of the last database backup (read only, integrity check; timer on Sunday 04:30), summary of the regular tasks with a link to "Automatizácia".
- "Hardvér a systém": validity of the web certificate (only with a public https address; orange within 14 days, red within 3) and charts for 14 and 90 days (free space, available memory, load).
- Messages: clearer sentence when a notice by the controller robot cannot be sent, with the advice where the contact opens the robot; ordinary messages are not affected.
- Module "Ekonomika" is a signpost: tiles to the external application of the economy (the same link as the Portal tile) and to "Dokumenty".
- New service tests.

## 0.17.1 - 2026-11-20
- Fix: module "Výsledky" in the mobile view - the four numbers of a card (today, 7 days, 30 days, total) ran together into one string; they are now in four columns, each under its label.
- Fix: the daily mailbox cleaning unit no longer ends as failed when no mailbox has cleaning turned on (exit code 2 of the script is the normal state after installation). Run install/55-timers.sh --enable to rewrite the unit.
- Service tests of the machine and results modules pass also in the product copy.

## 0.17.0 - 2026-11-20
- One version number: the version is kept in the source of the service and the product takes it over at build time.
- New module "Hardvér a systém" (Portal tile, administrator only, full and mobile view): the machine, processor, memory, disks, load, services and timers of the office, last backup, versions of the programs, pending system updates, changes on the machine, a "what to do" list with commands (shown, never run), validity of the sign-in. Read only; "Skenovať teraz" button.
- Daily machine scan by a timer (05:45) and a scan after an update; the first step of the installation analyses the machine and stores its profile (machine/ folder). State shown on the Portal tile.
- Immediate notice to the administrator when the daily scan finds a red state (the same thing at most once a day, at most 3 a day; switch "stroj.upozornenia", written as on by the installer).
- Reports: sections come from the installation settings; "Zálohy" and "Stav počítača" read the same machine scan as the tile.
- New module "Výsledky" (Portal tile, full and mobile view): what the office did - "Moje" for every user with the module assigned, "Systém" for the administrator only. Counts only, never content, addresses or names. Daily summary by a script (scripts/vysledky_den.py), filled back to the first day of the event record. The module is off after installation.
- Recording for "Výsledky": AI requests (purpose, duration, result), creation of a reply draft, whether a reply was sent unchanged or edited.
- Voice of replies per person: list of voices in the installation settings with the provider in brackets and a note when the text leaves the computer; two test buttons on the person card.
- Mobile view: one floating Portal button on every screen.
- A refusal of the auto-mode reviewer is written to the case of the person.
- New service tests.

## 0.16.1 - 2026-11-19
- Fix: a module screen opened from a Portal tile (Projekty, Dokumenty, Automatizácia) sometimes stayed on the message "the file did not load" because the list of modules arrived before the script of the screen; the screen is now drawn again once the whole page is loaded.
- Module "Projekty": one-sentence description of every project - a field in the form of own records (one line, at most 160 characters), shown under the name in the list (full and mobile view) and in the detail; the search also looks into it. A register file may carry the description, and an optional read-only file of descriptions can be attached in the installation settings.
- Module "Projekty": projects with the same name show their key in the list so they can be told apart.
- New service tests.

## 0.16.0 - 2026-11-19
- New module "Projekty" in the core (Portal tile, menu item, mobile screen): the projects of the installation, their state and purpose, and one sentence about the state of the controller.
- Own records: the administrator creates, edits and archives projects on the screen (nothing is deleted; an archived project can be restored). Inputs are checked - too long texts and control characters are refused, the project key is unique.
- Optional read-only register file (path in the installation settings); only the key, name, state, purpose and routines are shown from it. Optional link to a detailed panel.
- Rights: everyone with the module assigned reads, only the administrator writes. Changes are written to the record (names of changed fields only).
- The module is off after installation like "Dokumenty"; the administrator turns it on in Settings > Modules.
- New service tests.

## 0.15.9 - 2026-11-19
- Mobile view, AI engine screen: buttons and the key field placed directly in the detail column no longer stretch to the full height of the screen (the key field was not visible).
- AI engine card: the state of a stored key no longer repeats the word "uložený".

## 0.15.8 - 2026-11-19
- AI engine - way of payment on the screen (Settings > AI engine, mobile: Viac > AI motor): the card says whether the engine runs on the account sign-in (subscription: fixed price with a usage limit) or on an API key (pay per use). The administrator can store an API key (file with rights 600 readable by the service only; never shown, returned or logged) and switch with a second tap.
- The key is handed only to the AI engine subprocess through its environment. With the sign-in selected, the key variable is explicitly not passed. A selected key that is missing, has wrong rights or a wrong shape stops the engine with a clear error - there is no silent fallback to the sign-in.
- "Skúška motora" tells which way it ran on. The change of the way of payment is written to the record (without the key).
- Controller card: when the engine runs on an API key, the texts no longer claim a shared sign-in (the controller always uses the account sign-in).
- An API key exported in the environment of the service is no longer used; store it through the card.
- INSTALL.md: choosing the way of payment. New service tests.

## 0.15.7 - 2026-11-19
- Turning the controller on needs no terminal: the Controller card fills the controller instructions from three fields (installation name, how to address the administrator, language); "Pripraviť" writes them, and "Doplniť inštrukcie" completes a file created by an older version (backup first, the rest of the text is kept). Values are checked - multi-line text and special characters are refused.
- The Telegram plugin is installed by "Pripraviť" or by its own button (`zapni-centralu.sh --nainstaluj-doplnok`, only while the controller is off; the permission file of the controller is checked afterwards).
- Pairing from the card: the controller can be turned on before pairing ("running, not paired yet"); the administrator writes to the bot, receives a code and enters it on the card. Until then the bot only sends the code to an unknown sender and the message never reaches the controller; after pairing the bot accepts allowed senders only. The code and the account number are never returned or logged.
- The guard "the plugin accepts allowed senders only" is evaluated from the real content of the access list (only counts are shown).
- The lingering instruction is shown only when lingering is off or cannot be determined.
- README of the controller setup package and INSTALL.md describe the new procedure. New service tests.

## 0.15.6 - 2026-11-19
- Controller has its own item in the left menu, a tile on the Portal and an item under "Viac" in the mobile view (administrator only). Settings keep only a row with a button leading there.
- Controller card: one sentence about the state on top (running / not turned on yet and how many steps remain, counted from the real state), followed by "Zapnutie centrály". Technical names of settings were removed from the card.
- The card explains the difference in one sentence: the AI engine is started by the service for single tasks; the controller is a standing assistant of the administrator with its own Telegram bot. The sign-in is shared.
- New service tests (controller card).

## 0.15.5 - 2026-11-19
- Installation without a controller, "Investigate a case": the service lets the AI engine (no tools) prepare a reply draft into Proposed replies and notifies the administrator; nothing is sent without the administrator's click. When the draft cannot be prepared, an item "Waiting for the administrator" with the reason appears. New switch on the Controller card (`auto.preskumat`; empty = follows the installation).
- Installation without a controller, material from modules: the person gets a sentence that the request was handed over to the administrator (instead of a promise nobody would keep); an item with the summary waits on the Controller card until the administrator closes it.
- "Done: <task>" from the morning message is handled by the service where it receives the administrator's Telegram messages (one match closes the task; otherwise a question).
- Installations with a controller behave as before.
- Controller setup package README: permission mode of the controller and the sentence for the auto-mode judge about replies sent through the service.
- New service tests (installation without a controller).

## 0.15.4 - 2026-11-19
- Automation suggestions: a collapsed card "Návrhy (N)" above the mail list (mobile view and the Triage screen) offers at most three suggestions at a time - for mail groups (from the history of the user's own decisions) and for unknown senders. Yes / No / Later; nothing is done without confirmation, and "Yes" for a group turns on the trial mode only.
- Mobile view, Groups: a "suggestion" mark in the list and a card "Automation of the group" in the detail - recommendation with reasons and numbers, Try without effect, Turn on (with confirmation), Not wanted, Turn off.
- New read-only route `GET /api/navrhy` (joined list of suggestions; a group suggestion is listed from 40 % confidence).
- INSTALL.md: turning on the standing controller from the application (Settings > Controller) described for the administrator of a new installation.
- New service tests (suggestions).

## 0.15.3 - 2026-11-19
- `install/55-timers.sh` turns the Automation module on and grants it to every administrator, so the administrator sees the routines of the installation right away. Nothing is taken away from anyone.
- Routines on the Automation screen have readable names ("Záloha databázy", "Čistenie schránok") taken from the installation settings (third item of an `automatizacia` > `logy` entry); a name changed by the administrator is kept.
- Settings: the mail fetch interval card is now called "Automatické sťahovanie pošty" so it is not confused with the Automation module.

## 0.15.2 - 2026-11-19
- `install/55-timers.sh` also lists both daily routines (database backup, mailbox cleaning) in the installation settings, so the Automation screen shows their last run and warns when a run is overdue. Existing settings are never changed; the settings file is backed up before writing. The core must be restarted once to read them.

## 0.15.1 - 2026-11-19
- Second layer of the communication guard for the controller: `controller/hooks/hook-comm-firewall.py` runs before a Telegram reply and before a send command through the service and asks the rules of the service; when it cannot find the core, sending is refused. Turned on in the permission template of the controller project (path of the core passed as `OFFICE_CORE_DIR`).
- Daily routines as user timers: new step `install/55-timers.sh` - database backup (03:15, copies kept 14 days) and mailbox cleaning (06:30, only where the administrator turned maintenance on). `uninstall.sh` removes them.
- `50-service.sh`, `55-timers.sh` and `90-verify.sh` report whether the account has lingering turned on (start after a restart of the machine) and what to do when it is off.
- Controller card: programs installed into the home folder of the account (for example `bun`) are found even when the service does not have them in its PATH.
- The start script of the original installation was removed from the controller part; the controller is started by `install/controller-setup/start-controller.sh`.

## 0.15.0 - 2026-11-19
- Voice reply: a person who wrote by a voice message gets the reply as text and as a voice message made from the same text (Telegram channel). The voice is produced by a local tool set in the installation settings (`hlas.nastroj`, `hlas.python`); without it nothing changes. Limits and audit apply; a long text is shortened for the voice. "Audio out" on the person card must be allowed.
- Controller from the screen: Settings > Controller has a new part "Turning the controller on" - six status rows, sign-in of the controller directly on the card (link + code; the same sign-in is used by the AI engine), the bot key entered in a field (stored in a file with mode 600, never shown or logged), actions Prepare / Turn on / Turn off, and safety warnings. The same part in the mobile view.
- Controller setup package `install/controller-setup/`: start script for a tmux session, user service template, instruction and permission templates for the controller project, guided turning on and off. Not yet tested on a live installation.
- An installation where the controller is started outside the package shows the status only.
- New service tests (voice reply, turning the controller on).

## 0.14.0 - 2026-11-19
- Communication above channels: the AI tool ceiling on a person's card ("AI tools for this person") now applies to that person on every route - the "Ask AI" window, automatic replies by e-mail, Telegram and chat. A person without an account has web tools off.
- New reply type "research": a person with web tools allowed can ask for research on the internet; they get a fixed confirmation and the research is done by the controller session, or - on installations without one - by the service itself with web search and page reading only. Guards: 2 researches per person per day, the assignment is cleaned of names, e-mails, phone numbers and long numbers, the result is marked as research from public sources with a list of links, every step is audited.
- More reply profiles per person: one main profile plus up to two additional ones (allowed topics add up, safety prohibitions of all profiles always apply, tone and length follow the main profile). New profile "Business adviser - market research".
- Person card and person list show additional profiles; the Profiles tab shows how many persons use a profile as an additional one.
- New service tests (research, more profiles).

## 0.13.0 - 2026-11-18
- Installation without a controller session: the service detects it from the installation settings (`centrala.tmux_session` empty) and by default sends automatic replies itself; the Controller card says so and shows who does what (service / waiting for the administrator).
- Writing a task, event or case note requested by a person can be done by the service itself (new setting `auto.zapis`: controller / service; same communication guard, audited, no double writing). Without a controller the service is the only choice.
- `auto.odosiela` and `auto.zapis` left empty follow the installation (with a controller: controller; without: service).
- New service tests for installations without a controller.

## 0.12.0 - 2026-11-18
- Mobile view: new screens Messages (thread list, thread as a conversation, writing by chat or Telegram with the same two routes, lock and delivery states as the full view), Groups (mail groups, their messages, mark all read / done) and Settings (signed-in user, Portal and start page, Controller card for the administrator).
- Messages open from "More" and from a button with the unread count in the top bar of every mobile screen; the floating messages window is hidden in the mobile view.
- Case detail on mobile: "Open thread in Messages".
- New service tests for the mobile messages and groups logic.

## 0.11.0 - 2026-11-18
- Mobile view: new screens Tasks (groups by due date, tick off with undo, new task, edit, done list), Calendar (14-day agenda with events and tasks that have a due date, read-only) and Cases (list, detail with summary, open actions, recent messages, "Investigate", resolve / reopen).
- Bottom bar: Mail, Replies, Tasks, Cases, More; Calendar is the first item under More and opens from its Portal tile on a narrow display.
- Actions that are easy to trigger by mistake on a touch screen ask for a second tap.
- New service tests for the mobile task and agenda logic.

## 0.10.0 - 2026-11-18
- Portal is now a page of its own (`/portal`): a header with the installation name, the signed-in user and sign-out, and the tiles. It is no longer a screen inside the mail application.
- First opening of the application in a browser tab goes to the user's start page; without a chosen start page it goes to the Portal. Tiles open the parts of the application directly; on a narrow display they open the mobile screens where they exist.
- The "Portal" button in the top bar (full and mobile view) leads to the Portal page. Module descriptions on tiles are shortened to one sentence.

## 0.9.0 - 2026-11-18
- New core module "Documents": an archive of documents with search, filters (company, year, type, requested by, state), detail with files and notes, a permanent link to each document, adding documents with file upload, notes, editing and marking as archived. Nothing is deleted.
- The archive location is a setting (`archiv.root`); without it the module keeps its own archive inside the application data. Companies and document types come from the installation settings (`dokumenty.firmy`, `dokumenty.typy`).
- The module is granted to users like other modules and appears on the Portal by itself. Writing is allowed to the administrator or the author of the document.
- New service tests for the module.

## 0.8.0 - 2026-11-18
- Portal: a home page of installed modules inside the core application. Tiles show the parts of the application, the modules granted to the signed-in user and external applications from the installation list `portal.dlazdice` (full address, or a port on the same machine; optionally limited to users with a given module).
- A "Portal" button in the top bar of every screen (full and mobile view) and a Portal item at the top of the menu.
- Start page after sign-in is chosen by each user on the Portal (star on a tile); without a choice the Portal is shown. A link to a specific place always takes precedence.
- New service tests for the Portal.

## 0.7.0 - 2026-11-18
- Messages, Telegram: two sending routes in a case thread. "Private chat" (the bot connected to the administrator's account) shows a lock before sending when the contact has not written in the last 24 hours; "Bot notice" is sent by the controller bot under its own name and always ends with a footer asking the contact to reply in the private chat (setting `tg_oznam.paticka`).
- A message refused by Telegram for good (contact silent for 24 hours, bot blocked, bot never started) is shown as "not delivered" with the reason at once and is not retried; it can be re-sent as a bot notice or by e-mail. A waiting message can be cancelled.
- Every sent Telegram message in the thread is marked with its route. Switching the route no longer clears the text being written.
- Installation name and address are settings: `instalacia.nazov` (default: the product name) and `server.app_base` (falls back to `server.public_base`). Notification and e-mail texts no longer contain a fixed name or address; without an address no link is added.
- Reply drafts: attachments also in the draft shown directly in the message detail. Sent mail is loaded right after sending; the "Synchronise" button was removed from the top bar.
- New service tests for the Telegram routes.

## 0.6.1 - 2026-11-18
- Mobile view: floating buttons added by a gateway (portal link) and the Messages button move to the top bar and no longer cover the bottom menu.
- Message text: broken plain-text parts (long runs of spaces, printed style sheets, indented blocks) are cleaned up; when the plain-text part is unusable, the HTML part is used, keeping table rows and links. One-off script `scripts/prepocitaj_tela.py` re-reads stored messages.
- Reply drafts: attachments can be added (from the original message or uploaded from the computer) and removed.
- The "AI analyse economy" button is no longer offered in the message detail (the module itself is unchanged).
- New service tests for message text and draft attachments.

## 0.6.0 - 2026-11-18
- Automatic replies can be sent by the service itself: new setting `auto.odosiela` (controller / service / dry run), switch on the Controller card (administrator only, audited).
- Service mode: the same communication guard at both stages, limits and human-first rule as before; escalations send a fixed short text to the person and a summary with the reason to the administrator; document and record requests are confirmed by the service and handed to the controller.
- New internal actor for service sends (not usable from outside); a prepared reply can be sent exactly once.
- Controller procedure v6; new service tests.

## 0.5.2 - 2026-11-18
- AI engine screen: safe "status only" mode on a machine where the controller session runs (no engine program is started to read the status; sign-in and sign-out are refused there). Full mode elsewhere.
- Version read without running the program; last engine run shown from the audit log.

## 0.5.1 - 2026-11-18
- Controller card: the administrator can cancel a waiting signal (two taps, audited).
- A waiting automatic-reply signal is released as soon as the person gets a manual reply.
- One notice to the administrator when an automatic reply has been waiting longer than `centrala.upozornit_min` minutes (default 10, 0 = off).
- New service tests for signals.

## 0.5.0 - 2026-11-18
- Settings: new first card "Controller" for the administrator (read-only): what the controller session is, whether it runs, waiting signals and their age, prepared automatic reply drafts, permission coverage of the service actions, recent denials, log, documentation list. Empty when the installation has no controller configured.
- New installation settings `centrala.*` (empty by default).
- New service tests for the controller card.

## 0.4.0 - 2026-11-17
- Reply flows: a message shows its real state before the AI verdict (answered / done / draft not sent) in the full and the mobile view.
- Full view: lists and counters redraw after every action in the message window (send, read, archive, task, event).
- One open draft per message: "Prepare a reply" rewrites the open draft, sending a reply closes it (no second e-mail).
- Mobile view, Replies: four tabs (To answer / Drafts / Waiting / Done), "Open the draft", "Back to To answer"; "Draft a reply" also in the message detail.
- New service tests for reply flows.

## 0.3.3 - 2026-11-17
- Mobile view, Replies: clear label of where a draft came from, short send confirmation.

## 0.3.2 - 2026-11-17
- Mobile view, Replies: "Draft a reply" asks the AI engine for a reply draft; the draft is saved under Drafts and nothing is sent until the user confirms.

## 0.3.1 - 2026-11-17
- Mobile view: the whole page scrolls (pull-to-refresh works), header stays on top, navigation at the bottom; "Reload the app" under More.

## 0.3.0 - 2026-11-17
- AI engine section (administrator): status of the Claude program, sign-in with a link and a code, engine test, sign-out - in Settings and in the mobile view under More. Enabled by the installation setting `ai.motor_ui` = "1".

## 0.2.1 - 2026-11-17
- Full version: the side menu always has an item that returns to the mobile view.

## 0.2.0 - 2026-11-17
- Mobile view (step 2): Replies screen - To answer / Drafts / Waiting in one screen; actions Done, Send, Edit, Discard. Mail and Replies share one message list, detail and actions.

## 0.1.0 - 2026-11-17
First recorded version.
- Core (mail, tasks, calendar, cases), memory server and controller scripts, generated from the source installation with private data removed.
- Installation scripts: analyze, controller, core, memory, admin, service, verify, update, uninstall.
- Tests: temporary test data in memory when available; test server mode (own port, no scheduler, no channels).
- Password reset link uses the installation's public address (`server.public_base`).
- Narrow screens: header wraps, main column uses the full width.
- Mobile view (step 1): `/m` with bottom navigation and Mail (list, read / archive / delete, message detail). Offered on narrow screens when `ui.mobile_offer` is "1".
- Neutral product logo and icon.
