# BenBen Office

> **Status: pre-release.** This is a working copy generated automatically from a private installation.
> The installation was run from start to end on a clean machine (Ubuntu 24.04 in a container): in Slovak on 2026-11-22 (version 0.18.3)
> and in English on 2026-11-24 (version 0.18.6). Not tested yet: turning the Controller on with the real program Claude and Telegram,
> and public access (web server, certificate). See "What is ready" below and the table at the end of INSTALL.md.

BenBen Office is a self-hosted office assistant for one person or a small company. It runs on your own computer or server and is
operated together with Claude Code: you talk to the assistant, the assistant works with your mail, tasks, calendar and contacts under
rules that you set.

## Parts

| Folder | What it is |
|---|---|
| `core/` | the web application: mail, tasks, calendar, cases, and the Communication menu (people, groups, channels, permissions, an outbound firewall and an inbound shield) |
| `memory/` | long-term memory of the assistant across sessions (an MCP server with its own database) |
| `controller/` | helper scripts of the Claude Code session that operates the office |
| `install/` | installation, verification, update and removal scripts |

All parts use only the Python standard library. No packages are installed.

## Installation

Read [INSTALL.md](INSTALL.md). In short: you install Claude Code and sign in, then Claude Code reads `INSTALL.md`, analyses the
machine and performs the installation with you. Secrets are typed by you on your own machine and are never shown to the assistant.
One system account holds one installation: the service and the daily routines have fixed names, so a second installation needs
another account.

## What leaves your computer

The data of the office (mail, tasks, calendar, cases, memory) is stored on your machine. Some of it is sent out when a part of the
product works with it:

- **The AI provider receives the content of your mail.** The AI engine is the program Claude, signed in with your account at its
  provider (Anthropic). When the engine sorts new mail, writes a summary or a draft, works on a case or answers in the assistant, the
  text it works with is sent to the provider: parts of new messages, whole messages and their attachments when a draft or a case
  needs them, names and addresses of senders, notes of cases and profiles of people. The Controller (a Claude Code session) sends
  what it reads the same way. The terms of your account at the provider apply to that data. Without the AI engine (an empty command
  in `core/config/settings.json`, key `ai` > `engine`) nothing is sent and AI tasks end with an error.
- **Voice messages and attachments from Telegram go to Google Gemini, when that is turned on.** It is off by default: only when
  the administrator sets a file with a Gemini API key (setting `media.gemini_env_file`) does the service send voice messages and files
  that people send through Telegram to that service of Google to turn them into text.
- **Telegram.** Everything the office sends to and receives from Telegram (notices, questions with buttons, messages of people in
  the Telegram channel) passes through the servers of Telegram.
- **Mail providers.** Mail is read from and sent through the mailboxes you connect (IMAP and SMTP of your provider).
- **Version check.** The daily machine scan asks two fixed public addresses (the public registries of the programs Claude and bun)
  for their newest version; the request carries no data of the office and the check can be turned off (`stroj.overenie_verzii`).

Nothing else is sent anywhere: the product has no telemetry and no account at its authors. How to report a security problem:
[SECURITY.md](SECURITY.md).

## What is ready

| Area | State |
|---|---|
| Core, memory and controller code | generated, compiles, passes the privacy gate |
| Core tests in this copy | run with `python3 core/tests/run_tests.py`; tests that need an existing installation are skipped with a reason |
| Installation scripts | machine analysis, system script (check mode), core, settings, memory, controller settings, administrator password, modules, user service, timers, verification, update, removal - tested on a clean machine (Ubuntu 24.04 in a container; Slovak 2026-11-22, English 2026-11-24; update from 0.18.6 to 0.18.7 in English 2026-11-25) |
| Controller instructions, permissions and service | scripted (`install/controller-setup/`, card Settings > Controller); prepared on a clean machine, turning on with the real program Claude and Telegram not tested |
| Mailboxes during the installation | not scripted yet |
| Public access (web server, certificate, firewall) | written in `install/sys01-system.sh`; check mode tested, the run with a real certificate not tested |
| Documentation | this file, INSTALL.md and ADDING-A-MODULE.md; the application is in Slovak and English - the English version is not complete yet (see "Language") |
| Licence | GNU Affero General Public License v3.0 (AGPL-3.0-only) - full text in `LICENSE`. Copyright (C) 2026 the BenBen Office authors. |

## Language

The installation chooses its language in the questionnaire: Slovak (the default) or English. It sets the screens, the notices of the
service, the texts the AI writes for people, the first filling of the database and the Controller instructions; each person can still
switch SK / EN for themselves. The instructions for the AI engine and the machine scan files stay Slovak, and so do the instruction files of the communication profiles. Some texts of the application are not translated yet
and show in Slovak in an English installation. Code comments are mostly Slovak.

A new module or text is always created in both languages at once: see [ADDING-A-MODULE.md](ADDING-A-MODULE.md).
