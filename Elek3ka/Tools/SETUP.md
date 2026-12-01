# Elek3ka – Accounting: Bills, Invoices, Statements (local on the Mac)

Terms: **Bills** = received invoices (suppliers → us), **Invoices** = issued invoices (us → customers, from Odoo), **Statements** = bank statements.

Everything runs on your Mac. Secrets (API keys, Google logins) are in **macOS Keychain**, not in files.
Run the commands in the `Tools/` folder:

```bash
cd ~/Claude\ Projects/test-agent/mge-agents/Elek3ka/Tools
.venv/bin/python -m accounting <command>
```

## What it does
- **Every hour** (`collect`): checks new emails with PDFs in `matic.grebenc@gmail.com` and `coder8matic@gmail.com` (read-only).
  For each PDF the AI decides whether it is a **bill** (received invoice) **issued to ELEK3KA SI d.o.o.**:
  - a company bill or credit note → `Accounting/2026/MM-Month/Bills/2026-11-05_A1_Slovenija_2611014657270_32.90EUR.pdf` (+ eSLOG XML)
  - a payment receipt for the company → `Other/`
  - uncertain → `Other/PREVERI_…` (you review it)
  - private or not an invoice → nothing
- **On the 3rd at 07:00** (`close-month`): Invoices (issued invoices) from Odoo → `Invoices/`, `_Povzetek YYYY-MM.xlsx`, and a macOS notification listing what is missing.
- **Revolut statements** (`Statements`): Revolut doesn't provide the official PDF/XML through the API, so a person downloads them once a month:
  Revolut Business → *Statements* → month → **PDF** and **Excel/XML (camt.053)** → save to `~/Downloads`.
  Every hour the program finds them by name (`account-statement_01-Oct-2026_…`, `savings_monthly-statement_…`) and uploads them to
  the **next** month's `Statements/` folder (October statement → `11-November/Statements`). By hand: `python -m accounting statements`.
- **Gorenjska banka** (`Statements`): save the statement (PDF + XML) from Link to `~/Downloads`. The program recognises it by name
  (`SI56070000001123447_08.11.2026_11_EUR.pdf`, `07000-0001123447_22_0011_….xml`) and uploads it to the folder of the
  **statement date's** month (statement 08.11. → `11-November/Statements`). It matches the XML to the PDF by sequence number, so download both.

## Setup (once, ~30 min)

### 1. Google OAuth client (Google Cloud Console)
1. https://console.cloud.google.com → new project `elek3ka-accounting` (or an existing one).
2. **APIs & Services → Library**: enable **Gmail API** and **Google Drive API**.
3. **OAuth consent screen**: type *External*, name `Elek3ka računi`, your email.
   Then **Publishing status → Publish app** (*In production*). In *Testing* mode logins expire after 7 days.
   The app doesn't need verification; at login you'll see the warning "Google hasn't verified this app" → *Advanced* → *Continue*.
4. **Credentials → Create credentials → OAuth client ID → Desktop app** → download the JSON.
5. Store it in Keychain and delete the file:
   ```bash
   .venv/bin/python -m accounting google-client ~/Downloads/client_secret_XXXX.json
   rm ~/Downloads/client_secret_XXXX.json
   ```

### 2. Logins (a browser opens each time – pick the right account)
```bash
.venv/bin/python -m accounting login elek3ka.si@gmail.com     # Drive (writes to Accounting)
.venv/bin/python -m accounting login matic.grebenc@gmail.com  # Gmail, read-only
.venv/bin/python -m accounting login coder8matic@gmail.com    # Gmail, read-only
```

### 3. API key and Claude
```bash
.venv/bin/python -m accounting set-key odoo-elek3ka  # Odoo → My Profile → Security → New API Key
```

The AI runs on your Claude **subscription** (Pro/Max) through Claude Code, not on an API key. Claude Code must be installed
and logged in with the subscription (`claude auth login`; check with `claude auth status` → `"authMethod": "claude.ai"`).
Don't set `ANTHROPIC_API_KEY` – the program removes it from the environment just in case. Classification uses the same limits
as your interactive Claude Code use; to use fewer, set `model = "claude-haiku-5-5"` in `config.toml`.
On Odoo Online the Odoo API works only on the *Custom* plan. Without it, collection works normally, and `close-month` reports that you need to export the Invoices by hand.

### 4. Test
```bash
.venv/bin/python -m accounting test                        # check all connections
.venv/bin/python -m accounting collect --days 30 --dry-run # show decisions for the last 30 days, uploads NOTHING
.venv/bin/python -m accounting collect --days 30           # for real
.venv/bin/python -m accounting close-month 2026-11         # summary for November
```

### 5. Automatic runs
```bash
.venv/bin/python -m accounting install-schedule    # remove with: remove-schedule
```
On the first automatic run macOS may ask whether Python may access Keychain → **Always Allow**.
If the Mac is off or asleep, the run happens when it wakes up.

Log: `~/Library/Logs/elek3ka-accounting.log` · Run log: `Elek3ka/logs/runs.jsonl` · State (processed emails): `~/Library/Application Support/elek3ka-accounting/stanje.sqlite`

## Security
- Gmail: **read-only** (`gmail.readonly`) – the script can't send, delete or label emails.
- Drive: access only for the `elek3ka.si@gmail.com` account; uploads only to the `Accounting` folder.
- The AI (Claude through the **subscription**: Claude Code `claude -p`, no Anthropic API key) gets one PDF and basic email details, **has no tools** and returns only JSON with a fixed schema.
  The code makes every decision (where, what name). The worst outcome of a malicious email is a wrong classification.
- Secrets are only in macOS Keychain (service `elek3ka-racuni`); `config.toml` has none.
- Revoking access: myaccount.google.com → Security → Third-party connections → *Elek3ka računi*; revoke the API key in Odoo; log Claude out with `claude auth logout`.
