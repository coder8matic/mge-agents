# Volare – Monthly invoicing and VAT reporting

Monthly customer invoices in Odoo (**posted only after you confirm**), plus the monthly VAT reporting in eDavki:
**VAT records** (evidenci DDV), **DDV-O** and **RP-O (VIES)**. Volare is an **atypical VAT taxpayer** (no input VAT
deduction). Built in the same style as `../Elek3ka`: deterministic tools in `Tools/`, agent definitions as Claude Code
skills, secrets in macOS Keychain. Everything runs **locally on the Mac**.

## Skills

Start them in Claude Code with `/Volare:<skill>` or just ask ("monthly VAT reporting for Volare").

| Skill | What it does | Output |
|---|---|---|
| `monthly-invoicing` | draft customer invoices from `customers.toml`, posts after your "yes" | posted invoices in Odoo |
| **`monthly-vat`** | **the whole VAT month in one run** (see below) | records filed, DDV-O/RP-O drafts in eDavki for you to sign |
| `vat-records` | VAT records (evidenci DDV, KIR/KPR) only | `artifacts/<period>/DDV-Evidenci_<period>.zip` + `.xml` + `.xlsx` |
| `vat-report` | DDV-O only | `artifacts/<period>/DDV-O_<period>.xml` + `.xlsx` |
| `vies-report` | RP-O (VIES) only, checked against DDV-O field 12 | `artifacts/<period>/RP-O_<period>.xml` + `.xlsx` |
| `edavki-upload` | imports the DDV-O / RP-O XML into eDavki and saves drafts | drafts in eDavki |

`monthly-vat` uses the other four VAT skills' tools; they stay for running one document on its own.

## Monthly VAT reporting (`monthly-vat`)
1. **eDavki status** – Chrome opens on eDavki, you log in with your digital certificate. The skill selects Volare and
   reads what's already filed for the month and what's still open (Pregled oddaje, records sent, drafts, filed forms).
2. **Build** – VAT records ZIP, DDV-O XML and RP-O XML from Odoo, each validated against the official FURS schema and
   cross-checked (records P10 = DDV-O 12 = RP-O total).
3. **Report** – what's already done, the numbers, checks, warnings, and exactly what will be uploaded.
4. **Your "yes"** – nothing is uploaded before it.
5. **Upload** – the **VAT records are filed** (eDavki "Uvoz evidenc" has no signing step, so your "yes" covers it);
   the **DDV-O and RP-O are imported** into eDavki, compared with the report and saved as drafts.
6. **You sign and submit** the DDV-O and RP-O (Dokumenti → Osnutki → Uredi). The skill then checks eDavki again and
   logs the EDP numbers.

**Deadline** for all three: the **20th** of the following month when there's an RP-O (any supply to an EU business),
otherwise the last working day. File the records **≥ 3 working days before** it: FURS then builds a pre-filled DDV-O
from them. After the deadline you choose the late-filing option (NACIN: 1 samoprijava, 2 vloga za predložitev po roku,
3 ne bom uporabil instituta samoprijave) – the skill asks.

**Where to see it in eDavki:** DDV-O and RP-O under Dokumenti → Vloženi; the VAT records under **Vpogledi →
DDV-Evidenci → Poslani evidenci** (ID `KR-72332417-n`); open obligations under Dokumenti → **Pregled oddaje**.

## Monthly invoicing (`monthly-invoicing`)
1. **You start it** at the beginning of the month.
2. **`prepare`** creates draft invoices for the previous month from `Tools/customers.toml`. It never posts.
3. **You** check the drafts (list, or in Odoo).
4. **`post`** posts them after you type `yes` (or after your "yes" to the skill).

No AI (and no Anthropic API key) is needed for the invoices themselves: customers, products, quantities and prices are
fixed in `customers.toml`, so the code does it the same way every month. The skill is only a convenient guided run.

## Agent and tools

| Part | Where | What it is |
|---|---|---|
| **Agent definitions** | `.claude/skills/<name>/SKILL.md` | rules and steps; they decide the order and talk to you |
| **Tools** | `Tools/` | deterministic commands `python -m accounting …`; they never post, file or sign on their own |
| **Browser** | your Chrome, own profile `.edavki-chrome/` | eDavki driven step by step; you log in, you sign |

## Project structure

```
Volare/
├── README.md                  this file
├── .claude/skills/            monthly-invoicing, monthly-vat, vat-records, vat-report, vies-report, edavki-upload
├── logs/runs.jsonl            run log (one line per run, not in git)
├── artifacts/                 not in git (financial data)
│   ├── <YYYY-MM>/             DDV-Evidenci_*.zip/.xml/.xlsx, DDV-O_*.xml/.xlsx, RP-O_*.xml/.xlsx
│   │   └── filed/             your exports of the filed documents from eDavki (XML + PDF)
│   └── edavki-screens/        screenshots the agent took in eDavki
├── .edavki-chrome/            Chrome profile for eDavki (holds your session – not in git)
└── Tools/
    ├── config.toml            settings (no secrets)
    ├── customers.toml         who is invoiced, for what, how much
    ├── requirements.txt
    ├── schemas/               official FURS schemas: DDV_O_11, VIES_KP_6, DDV_KIR_KPR_1, EDP-Common-1
    └── accounting/
        ├── __main__.py        command line (python -m accounting …)
        ├── monthly.py         prepare / drafts / post
        ├── records.py         VAT records (KIR/KPR) from Odoo tax tags → ZIP for "Uvoz evidenc"
        ├── vat.py             DDV-O from Odoo tax tags
        ├── vies.py            RP-O from Odoo tax tags
        ├── edavki.py          eDavki envelope, schema validation, .xlsx
        ├── edavki_browser.py  drives eDavki in Chrome (page, click, fill, upload, status); refuses sign/submit
        ├── odoo.py            Odoo JSON-2 API
        └── base.py            settings, Keychain, log, run log
```

## Setup (once, ~15 min)

```bash
cd ~/Claude\ Projects/test-agent/mge-agents/Volare/Tools
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

1. **Odoo:** fill in `url`, `db` in `config.toml`. Odoo → My Preferences → Account Security → **New API Key**
   (a user allowed to create and post invoices), then:
   ```bash
   .venv/bin/python -m accounting set-key odoo
   ```
   On Odoo Online the API (JSON-2) works only on the **Custom** plan. Keys last at most 3 months.
2. **Customers:** edit `customers.toml`. Customer and product names must match Odoo **exactly**.
3. **Company:** `[company]` in `config.toml`: `tax_number` (8-digit davčna številka) and `taxpayer_type`
   (`SP` = sole entrepreneur, which Volare is). Optionally `[contact]` (name, phone) – it goes into the XML; leave it
   empty if you don't want it in git.
4. **Odoo VAT setup:**
   - The Slovenian chart of accounts (`l10n_si`) must be installed: its taxes carry the tags the reports read.
   - **Atypical taxpayer:** Odoo's standard EU-acquisition and reverse-charge taxes also deduct the VAT (field 41), which
     Volare can't. Use non-deductible taxes on bills: Odoo ships "22 % EU ND S" for EU services; create the same kind
     (base tag 32 / 32a / 31, VAT tag 23 / 24a / 25 …, no tag 41) for EU goods, 9.5 % EU services and services from
     outside the EU. The reports warn and report 41 as 0 if a deducting tax was used.
   - Sales to EU businesses need the 0 % EU taxes (tags 12 + rp_a6 for services, or 12 + ir_10d in databases without
     rp_* tags) and a valid VAT number on the customer.
5. **eDavki:** Google Chrome in `/Applications`, your qualified digital certificate (e.g. SIGEN-CA) in the macOS
   Keychain, and eDavki rights to file for Volare. Nothing to configure: `edavki open` starts Chrome with its own
   profile the first time.
6. **Test:**
   ```bash
   .venv/bin/python -m accounting test
   .venv/bin/python -m accounting prepare --dry-run
   .venv/bin/python -m accounting vat-month --period 2026-10     # builds all three VAT documents for a past month
   ```

## Commands
In `Tools/`:

```bash
# Invoicing
.venv/bin/python -m accounting test                    # Odoo connection + customers.toml
.venv/bin/python -m accounting prepare --dry-run       # what would be created
.venv/bin/python -m accounting prepare                 # create drafts (previous month)
.venv/bin/python -m accounting drafts                  # list this period's drafts
.venv/bin/python -m accounting post                    # post them (asks for 'yes')

# VAT (build only – nothing is filed)
.venv/bin/python -m accounting vat-month               # records + DDV-O + RP-O, cross-checked
.venv/bin/python -m accounting vat-records [--nacin N] # VAT records ZIP for "Uvoz evidenc"
.venv/bin/python -m accounting vat-report              # DDV-O
.venv/bin/python -m accounting vies-report             # RP-O (only if needed)
# all take --period YYYY-MM and --json

# eDavki in Chrome (used by the skills)
.venv/bin/python -m accounting edavki open             # start Chrome on eDavki; you log in
.venv/bin/python -m accounting edavki status           # Volare's obligations, records sent, drafts, filed (JSON)
.venv/bin/python -m accounting edavki page             # current page: URL, numbered elements, text
.venv/bin/python -m accounting edavki click N | --text "…"
.venv/bin/python -m accounting edavki select N "value" | fill N "value" | upload FILE [N] | shot

# Run log
.venv/bin/python -m accounting runs                    # last runs from logs/runs.jsonl
.venv/bin/python -m accounting log "report"            # add a final report to the run log
```

## Run log
`logs/runs.jsonl` gets one JSON line per command: start time, command, status (`ok` / `stopped` / `error` /
`cancelled`), duration and a result (created invoices, posted invoice numbers, the skill's report). It holds customer
names and amounts, so it is not committed to git. The detailed log is in `~/Library/Logs/mge-volare.log`.

## VAT: how the numbers are made
- **DDV-O:** every posted journal item in the month that carries a Slovenian tax tag (`11`, `23a`, `32` …) is summed into
  that field (output side 11–26 = −balance, input side 31–43 = +balance), rounded to whole euros. 51/52 are computed by
  the tool (Odoo's own 51 formula leaves out 24c). For an atypical taxpayer 41–43 are always 0, so 51 = all VAT.
  Header: tax number (`<edp:taxNumber>`).
- **RP-O:** items with tags `rp_a3`–`rp_a7` (fallback: `ir_10a`/`ir_10b`/`ir_11`/`ir_10d`) are grouped by customer (VAT
  number split into country code + number, Greece = EL). Whole, non-negative euros. Negative totals (credit notes for
  earlier months) are left out and flagged: enter them as section B corrections in eDavki. Header: VAT ID
  (`<edp:vatNumber>SI…`) – with the tax number eDavki's import fails although the schema allows it.
- **VAT records (DDV_KIR_KPR):** one KIR row (issued) and/or KPR row (received) per Odoo entry, from the same tags:
  KIR P7 = field 11, P8 = 11a, P9 = 15, **P10 = 12**, P11 = triangular, P12 = 13, P13 = 14, P14–P26 = VAT fields 21–26;
  KPR P8 = 31, P9 = 31a, P10 = 32, P11 = 32a, P12 = 34, P13 = 35, P14 = 33, P18–P21 = 41–43 (empty for Volare).
  Self-assessed VAT on a supplier bill goes to KIR, its base to KPR. Amounts with cents. The ZIP holds exactly one XML.
- Sources: FURS DDV-O and RP-O instructions, FURS atypical-taxpayer examples, eDavki schemas, FURS DDV_KIR_KPR
  technical specification (`DDV_KIR_KPR.zip`), Odoo 19 `l10n_si`.

## Safety
- **`prepare` cannot post.** Only `post` posts, and only after confirmation.
- **Idempotent:** each invoice carries the tag `AUTO <period>` in *Source Document*; a customer that already has
  a draft or posted invoice for the period is skipped, so running `prepare` twice is harmless.
- **`post` re-checks** that every invoice is still a draft customer invoice with this period's tag.
- **Exact matching:** a customer or product is used only if exactly one record has that exact name; otherwise it is
  skipped and reported.
- **Anomalies:** amounts that differ from the previous month by more than 20% are flagged (the draft is still created).
- **eDavki:** you log in; the agent never sees or stores the certificate. The browser tool **refuses** any button that
  signs or submits (podpiši, pošlji, oddaj, sign, submit, send) and the records' "Uvoz evidenc" button – the latter
  only with `--file-records`, only on the records import page, and the skill uses it only after your "yes" in that run.
  DDV-O and RP-O are only ever saved as drafts; you sign them.
- **No double filing:** the skills check eDavki (records sent, drafts, filed forms) first and leave out what exists.
- Chrome for eDavki is started through macOS (`open`), so it stays open after the agent's turn.
- Secret only in macOS Keychain (service `mge-volare`).
