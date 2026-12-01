# Elek3ka – Accounting

Automates the monthly accounting handover for **ELEK3KA SI d.o.o.** It collects every document the accounting firm
(Ekofink, Daša Marsetič) needs into monthly folders on Google Drive. Everything runs **locally on the Mac**.

## Goal
Every month the accountant gets one link to a folder that has everything:

```
Google Drive (elek3ka.si@gmail.com)
└── Accounting/2026/
    ├── 10-…/
    └── 11-November/          ← HANDOVER month (holds the documents for October)
        ├── Bills/            received invoices (suppliers → us)
        ├── Invoices/         issued invoices (us → customers, from Odoo)
        ├── Statements/       bank statements (Revolut, Gorenjska banka)
        └── Other/            receipts, PREVERI_… (uncertain, to review)
```

**Folder rule:** the folder's month is the month the documents are **handed over** to the accountant, not the
business period. October's papers are therefore in `11-November`. Existing month folders are found by their `MM-`
prefix, so older folders with Slovenian month names keep working.

## Document sources

| Type | Source | How it gets to Drive |
|---|---|---|
| **Bills** | Gmail `matic.grebenc@gmail.com` (also `matic@elek3ka.si`), `coder8matic@gmail.com` (Anthropic) | automatically every hour; the AI checks whether the PDF is an invoice to the company |
| **Invoices** | Odoo (`elek3ka.odoo.com`, JSON-2 API) | automatically at the month close |
| **Statements – Revolut** | Revolut Business: business account Main EUR (PDF + XML camt.053), savings SaveMe (PDF + CSV) | download in the browser → `~/Downloads` → the program uploads it |
| **Statements – Gorenjska banka** | Link (Halcom): statement PDF + XML camt.053, issued around the 8th | manual download → `~/Downloads` → the program uploads it |
| **Bills – banks** | Revolut Grow 35 €/month: *Billing Transaction Statement* (no invoice, VAT-exempt) · Gorenjska banka: e-invoice (`GORESI2X….zip`) | download in the browser / Link |

Revolut and Gorenjska banka don't provide official statements through an API, so a person downloads them
(or Claude through the *Claude in Chrome* extension while you're logged in). The program then recognises them by name and files them.

## Agent and tools
The project has two parts:

| Part | Where | What it is |
|---|---|---|
| **Agent definition** | `.claude/skills/accountant-handover/SKILL.md` (this folder) | role, rules, steps of the monthly handover, which tools it may call. Start it in Claude Code with `/Elek3ka:accountant-handover` (or just ask for the handover). |
| **Tools** | `Tools/` | deterministic commands `python -m accounting …` – they read, parse and prepare. They don't decide. |

The agent (Claude Code in conversation) decides the steps and asks Matic; the tools do the reliably repeatable work.
The automatic part (schedule) runs without the agent: `collect` every hour and `close-month` on the 3rd. The AI in it
only classifies a single PDF and **has no tools**.

## Monthly procedure (handover)
**Matic** starts it with `/accountant-handover` once all Invoices for the previous month are issued. The steps are in
[`SKILL.md`](.claude/skills/accountant-handover/SKILL.md): Invoices → Revolut (Chrome) → Gorenjska banka → upload →
debit check → email to Daša (after confirmation; the email itself is in Slovenian).

## Project structure

```
Elek3ka/
├── README.md                  this file
├── .claude/skills/accountant-handover/   the skill
├── logs/runs.jsonl            run log (one line per run, not in git)
└── Tools/                     TOOLS (detailed setup: Tools/SETUP.md)
    ├── config.toml            settings (no secrets)
    ├── requirements.txt
    ├── SETUP.md               installation and commands
    └── accounting/
        ├── __main__.py        command line (python -m accounting …)
        ├── tools.py           tools for the agent: debits, check, gb-einvoice
        ├── collect.py         Bills from Gmail → Drive (schedule)
        ├── ai.py              AI classification of a PDF (Claude subscription via claude -p, no tools, fixed JSON schema)
        ├── odoo.py            Odoo JSON-2 API (issued invoices, PDFs)
        ├── close_month.py     month close: Invoices, .xlsx summary, warnings (schedule)
        ├── statements.py      Statements from ~/Downloads → Drive (Revolut, Gorenjska banka)
        ├── revolut_web.py     attempt at Revolut via Playwright (triggers CAPTCHA – not used)
        ├── google.py          Gmail (read-only) and Drive
        └── base.py            settings, Keychain, log, run log, state
```

## Commands
In `Tools/`:

```bash
# automatic part
.venv/bin/python -m accounting test                  # check connections (Drive, Gmail, Claude, Odoo)
.venv/bin/python -m accounting collect               # Bills from Gmail (--dry-run = only show)
.venv/bin/python -m accounting close-month 2026-11   # month close and summary
.venv/bin/python -m accounting install-schedule      # collect every hour, close-month on the 3rd

# tools for the agent (all support --json)
.venv/bin/python -m accounting invoices                     # issued invoices from Odoo (previous month)
.venv/bin/python -m accounting statements --dry-run         # recognised statements in Downloads
.venv/bin/python -m accounting gb-einvoice                  # unpack GB e-invoices for upload
.venv/bin/python -m accounting debits                       # debits of the previous month
.venv/bin/python -m accounting check --bills bills.txt      # (--month YYYY-MM for another month)
.venv/bin/python -m accounting clean                        # delete Tools/.nalaganje

# run log (every command is written to logs/runs.jsonl)
.venv/bin/python -m accounting runs                         # latest runs
.venv/bin/python -m accounting log "report"                 # the skill's final report into the log
```

## How statements are filed
- **Revolut:** `account-statement_01-Oct-2026_31-Oct-2026.{pdf,xml}` → a statement for month M goes to folder M+1.
- **Gorenjska banka:** `SI56070000001123447_08.11.2026_11_EUR.pdf` + `07000-0001123447_22_0011_….xml` → to the folder of
  the statement date's month (issued on the 8th for the previous month); the XML is matched to the PDF by sequence number
  or by the date in the camt.053.
- Copies `" (1)"`, `" 2"` are recognised; anything already on Drive is skipped. The program never deletes files in Downloads.

## Security
- **Secrets only in macOS Keychain** (service `elek3ka-racuni`): Odoo API key, Revolut API key, Google logins.
  None are in the project files. Keys are entered with `python -m accounting set-key <name>` (hidden input).
- **The AI runs on the Claude subscription** (Claude Code `claude -p`, login with `claude auth login`) – no Anthropic API key is needed.
- **Gmail is read-only** (`gmail.readonly`) – the program can't send or delete emails.
- **The AI has no tools** – it gets one PDF and returns JSON; the code makes every decision.
- **Banks:** only a person logs in to the bank (CAPTCHA, QR, password). The `revolut-data-reader` user has read-only rights.
- **Emails on Matic's behalf** are always sent only after confirmation.

## Accountant-facing text stays Slovenian
File-name prefixes and kinds on Drive (`PREVERI_`, `dobropis`, …), the `_Povzetek YYYY-MM.xlsx` summary (sheet names
and headers) and the email to Daša stay in Slovenian, because the accountant reads them. Keychain names, the SQLite state
and launchd labels also keep their old names so existing logins, processed-email state and installed jobs keep working.

## Status (26 Nov 2026)
- ✔ 2026 Invoices from Odoo on Drive · ✔ Revolut and GB statements for October in `11-November` · ✔ statement upload from Downloads.
- ⏳ Not set up yet: Google OAuth client and logins, schedule (`install-schedule`).
- ⏳ The Revolut API key requires signed requests – so statements go through the browser for now.
- ⏳ Remove the old n8n service account's access to Drive.
