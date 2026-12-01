# Security

## Supported versions

Security fixes go into the newest release only. The file `VERSION` in the installation folder says which release an installation
runs; `CHANGELOG.md` says what each release fixed. Update with `bash install/update.sh` (it moves the folder to the newest release
tag and makes a backup of the databases and the settings first).

## Reporting a vulnerability

Report a security problem privately, not in a public issue:

1. Open the public repository at https://github.com/benben-ops/benben-office in a browser.
2. Choose the tab **Security**, then **Report a vulnerability** (GitHub Security Advisories). The report is visible only to you and
   to the maintainers.

Write what you found, in which version, how to reproduce it and what an attacker gains. Do not attach real mail, passwords, keys or
data of other people; a description or made-up data is enough.

The maintainers answer in the advisory. There is no guaranteed response time. Please give them a reasonable time to fix the problem
before you publish details.

## What the product assumes

- The service listens on the local address of the machine. Public access goes only through the web server set up by
  `install/sys01-system.sh`, which the system administrator reads and runs.
- One system account holds one installation. Everything that runs under that account (the service, the AI engine, the Controller)
  can read the data of the installation; other accounts of the machine cannot (folders 700, files 600).
- The passwords of the mailboxes are stored on the machine in readable form (`core/config/secrets/`, mode 600). Use application
  passwords of the mail provider, not the main password of the mailbox. `install/uninstall.sh --purge` deletes them; cancel them at
  the provider as well.
- The backups of the database (`core/data/backups/`) are not encrypted and stay on the same disk.
- An update trusts the repository the installation was cloned from: `install/update.sh` moves the folder to the newest release tag
  and runs its code. Release tags are not signed yet.
- The permissions of the Controller (`install/controller-setup/settings.sablona.json`) are a list of allowed and denied forms of
  commands, not a sandbox. The administrator confirms everything else in Telegram and should never allow a command they have not
  seen whole.

## What leaves the computer

See the section "What leaves your computer" in `README.md`.
