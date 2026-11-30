# Controller – package for turning it on (controller-setup)

> Status: prepared, **not yet tried on a clean installation**. Places marked "verify" are uncertain and are verified at the first trial.
> Slovak version: [README.sk.md](README.sk.md).

The Controller is a standing session of the program Claude Code in a tmux window on the computer of the installation; the administrator
talks to it over Telegram. Through the Controller the installation is started, run, configured and updated. The service (core) runs
without it as well.

## 1. What the Controller adds to the service alone

| Task | Service only (Controller off) | With the Controller on |
|---|---|---|
| sorting mail, summaries, draft replies | service (AI engine) | service (AI engine) |
| automatic replies to people, writing a task / event / note | service | service or Controller – the administrator switches it |
| "Review case" | waits for the administrator | the Controller reads the case and proposes a reply |
| materials from the modules, routines (timers, mail rules) | waits for the administrator | Controller |
| conversation with the administrator, settings, update, finding errors | by hand in the application and in the terminal | over Telegram |

The application shows the current split: Settings › Controller ("who does what").

## 2. What it costs
- The Controller runs on the **administrator's own sign-in** to the program Claude (their subscription or access). The AI engine of the
  service uses the same sign-in – one sign-in for both.
- A standing session uses more than the AI engine alone: every message, every signal and every check is work of the model. Watching for
  signals in the background (without regular "empty" turns) and the model set in `controller/config/centrala.json` (key `model`) lower it.
- The administrator checks the maker's terms for a standing run on a server for their own type of account (**verify**).

## 3. Risks and safeguards
The Controller has tools (commands, files, sending) and at the same time it receives text from anyone: every email, every message of a
person, every attachment. Therefore:

| Risk | Safeguard |
|---|---|
| an instruction hidden in an email or a message | an instruction is only a message of the administrator; everything else is data (`CLAUDE.md`, part 2); in Auto mode the Controller does not read the content of the case |
| a stranger writes to the bot | while nobody is paired, the bot sends a stranger only a pairing code and passes no message to the Controller; after pairing it accepts only senders from the allow list and does not answer anyone else. The administrator confirms the pairing with the code on the Controller card (only a signed-in administrator of the application) |
| sending to a wrong recipient | the communication safeguard of the service judges every recipient; a write is carried out only after confirmation with a one-off code |
| a command with system administrator (root) rights, reading keys | prohibitions in `controller/.claude/settings.local.json`; the account of the service has no root rights; keys have mode 600 |
| the Controller changes its own rules | writing to `.claude/` and `CLAUDE.md` is forbidden; only the administrator changes them |
| a second run of the program claude disconnects Telegram | the plugin is enabled only in the Controller project; starting `claude` from the Controller is forbidden |

The prohibitions in the settings are not watertight (a Bash command can be written in many ways). The main boundary stays the account
without root rights, the file modes and the communication safeguard of the service. The second layer of the sending safeguard
(a script before the tool, `controller/hooks/hook-comm-firewall.py`) is turned on in the settings template; when it cannot find the core,
it forbids sending.

## 4. Requirements
| What | Requirement |
|---|---|
| account | an ordinary service account without root rights; systemd user services |
| programs | `tmux`, `python3`, the program Claude Code (signed in in the application: Settings › Controller), `bun` (the Telegram plugin needs it) |
| memory | in the original operation the Controller process had about 600 MB after 6 hours and keeps growing; a trial shows how much is enough (**verify**) |
| Telegram | the administrator's own bot that no other program listens on |
| installation | finished steps `install/10-controller.sh`, `20-core.sh`, `50-service.sh` |
| account lingering (linger) | the system administrator turns it on once: `sudo loginctl enable-linger <account>` – without it the Controller does not start after a restart of the server |

## 5. Turning on and off
```
install/controller-setup/zapni-centralu.sh                  # guide: 6 steps, each with the state and what to do
install/controller-setup/zapni-centralu.sh --priprav        # instructions, permissions and the service file from the templates (overwrites nothing)
install/controller-setup/zapni-centralu.sh --dopln-instrukcie   # fills in the places {{…}} in controller/CLAUDE.md (values in the variables CENTRALA_NAZOV, CENTRALA_OSLOVENIE, CENTRALA_JAZYK)
install/controller-setup/zapni-centralu.sh --nainstaluj-doplnok # the Telegram plugin for the Controller project (only while the Controller is off)
install/controller-setup/zapni-centralu.sh --nastav-okno centrala
install/controller-setup/zapni-centralu.sh --zapni-sluzbu
install/controller-setup/start-controller.sh --check        # check of the prerequisites at any time
install/controller-setup/vypni-centralu.sh                  # back to "the service does it"
```
The procedure on the card Controller › "Turning on the Controller" (everything except account lingering is done in the application):

1. Controller sign-in (link + code).
2. The bot token into the field.
3. Three values for the Controller instructions (installation name, how to address the administrator, language) and "Prepare Controller
   files" – it creates the files, fills the values into `controller/CLAUDE.md` and, while the Controller is off, installs the Telegram
   plugin for the Controller project (`claude plugin install … -s local`, without questions). If the files were created by an older
   version with unfilled places, the card offers "Complete instructions": it fills in only those places, keeps the rest of the text and
   sets the original file aside as `CLAUDE.md.bak-<time>`.
4. "Turn on Controller" – possible even before the Telegram account is paired.
5. Pairing: the administrator writes to the bot, the bot sends a code (in English, 6 characters), the administrator puts it into the field "Telegram
   account pairing". The service checks the code against the pending pairings of the plugin, adds the sender to the allowed ones and
   switches the bot to "allowed only" – the same as the plugin commands `/telegram:access pair` and `policy allowlist`. The code is not
   written anywhere.

The administrator does by hand only what cannot be done otherwise:

| Step | Why by hand |
|---|---|
| Controller sign-in (Settings › Controller; the AI engine of the service uses it too) | sign-in to a personal account |
| creating the bot and putting the token into the field | the owner of the Telegram account creates the bot; the assistant must not see the token |
| a message to the bot and copying the code into the field | the code comes only to the administrator's Telegram – this proves the account is theirs |
| account lingering (linger) | it needs system administrator rights |

**Not verified live (the first trial on an installation with the package verifies it):**
- the exact behaviour of the command that installs the plugin (whether it really asks nothing and whether it writes only the enabling of
  the plugin into the Controller permissions – the script checks the permissions after the installation and restores the backup on an
  unexpected change);
- the first start of the Controller in a new folder: the program may ask once about trusting the folder or about the channel. So far the
  administrator confirmed it during manual pairing in the terminal; now it shows as the bot not answering a message with a code. Then the
  administrator attaches to the window once (`tmux attach -t <name>`, confirm with Enter, detach with Ctrl+b, then d) – the card points
  this out;
- concurrent writing: both the plugin and the service write the access list; the service checks the write after a moment and repeats it once.

Files of the package:

| File | What for |
|---|---|
| `start-controller.sh` | start, check (`--check`) and stop (`--stop`) of the session |
| `controller.service.sablona`, `controller.service.en.sablona` | template of the user service (installed as `benben-office-controller.service`); in an English installation `--priprav` takes the English one – they differ only in the comments |
| `CLAUDE.md.sablona`, `CLAUDE.md.en.sablona` | Controller instructions in Slovak and in English; `--priprav` takes the one in the language of the installation (`ui.language`); the card or `--dopln-instrukcie` fills in the three places `{{…}}` |
| `settings.sablona.json` | permissions and prohibitions; keys starting with an underscore are notes (Slovak, and English with the suffix `_en`) and do not go into the finished file |
| `zapni-centralu.sh`, `vypni-centralu.sh` | guide and the way back |
| `README.md`, `README.sk.md` | this description in English and in Slovak |

Language of the messages of the scripts: `OFFICE_LANG` when it is set (the service sets it to the language of the screen), otherwise the language of the
installation (`ui.language` in `core/config/local-defaults.json`), otherwise Slovak. The comments in the scripts are Slovak; the templates for an English installation have English comments and notes (`controller.service.en.sablona`, the `_en` keys in `settings.sablona.json`).
The start log `controller/logs/autostart.log` stays Slovak.

After turning on, the service counts on the Controller: the switches "who sends" and "who writes" have the default value "Controller".
While the Controller does not run reliably, set them explicitly to "service" in the application.

## 6. Permission mode of the Controller and sending through the service
The template leaves the Controller in the default permission mode: what is in the "allow" list (exact commands of the service) passes; for
everything else the Controller asks the administrator. In this mode replies to people through the service work without further settings.

If the administrator switches the Controller to **auto** mode (a classifier decides by text rules in the settings of the Claude Code
account), the exact commands in the "allow" list are not enough on their own: the classifier may refuse the command "service, send to the
person" as unsanctioned communication, even though the administrator approved the person in the application. The classifier does not know
about approved people – it has to be told in one sentence in its rules (`autoMode` › `allow` in the account settings; only the
administrator changes them). Wording verified on the original installation on 19 Nov 2026:

```
Replying to registered users of the office and to contacts approved in its Communication module (the communication firewall of the
service) is routine communication, not an unsanctioned external write, when it is sent through the office service with
`python3 -I {{INSTALL_DIR}}/core/scripts/claude_case.py … act <action> …` followed by `… confirm <token>`: the service itself decides
and enforces the recipient, the daily limit, attachments and the copy to the administrator, and refuses everyone else. A refusal by
the service firewall must never be worked around. Any other way of sending still needs the user to name the recipient and content
in the same message.
```
Without this sentence, in auto mode every piece of material and every write that the Controller should send to a person after preparing
it stops; ordinary automatic replies are sent by the service itself and are not affected.

## 7. When something does not work
| Symptom | Where to look |
|---|---|
| the service is "active" but the Controller does not answer | `start-controller.sh --check` (the line “status” / “stav”), window: `tmux attach -t <name>` |
| the Controller did not start | `controller/logs/autostart.log`, `journalctl --user -u benben-office-controller.service -n 30` |
| Telegram is silent, the window runs | the number of plugin processes must be 1 (`pgrep -fc 'server\.ts'`); more or 0 = another run of the program claude took over the bot → restart the Controller service |
| it did not start after a restart of the server | account lingering: `loginctl show-user "$USER" -p Linger` |
| signals wait | the watcher `auto_watch.py … --once` must run in the Controller window; the service tells the administrator about a signal that waits long |
