# MGE Agents

Monthly accounting work, done with **skills and tools only**. There's no server, Docker, database or bot:
everything runs locally on the Mac.

| Project | What it does | Output |
|---|---|---|
| [`Elek3ka/`](Elek3ka/README.md) | Collects bills, invoices and bank statements for ELEK3KA SI's accountant | Monthly folder on Google Drive + email to the accountant |
| [`Volare/`](Volare/README.md) | Monthly customer invoicing in Odoo + monthly VAT reporting in eDavki (VAT records, DDV-O, RP-O) for an atypical VAT taxpayer | Invoices posted after your "yes"; after your "yes" the VAT records are filed and DDV-O/RP-O saved as drafts you sign |

## The pattern
Every project keeps its own skills, tools and run log in its own folder:

```
<Project>/
├── .claude/skills/<name>/SKILL.md   the agents: role, rules, steps, which tools they may call
├── Tools/                           deterministic commands: python -m <package> … (all support --json)
│   ├── config.toml                  settings, no secrets
│   └── <package>/
└── logs/runs.jsonl                  run log: one line per run (not in git)
```

- **Tools do the work** (read, check, create). They behave the same every time and can be run by hand without AI.
- **The skill decides the steps** and talks to you. Claude Code lists a project's skills with the folder in front
  (`Volare:vat-report`): start one with `/<Project>:<skill-name>`, or just ask ("VAT report for Volare").
- **Anything you can't undo needs your "yes"**: posting invoices, sending email, filing in eDavki. Signing tax
  returns is always yours: the agent fills eDavki in your Chrome (you log in with your certificate) and stops before signing.
- **Every run is logged.** Each tool command writes one JSON line to `<Project>/logs/runs.jsonl`
  (start, command, status, duration, result), and the skill adds its final report with `python -m <package> log "…"`.
  Show recent runs with `python -m <package> runs` (same commands in both projects).

## AI and secrets
- **Claude runs on your subscription** (Pro/Max), never on an Anthropic API key. Skills run in Claude Code;
  Elek3ka's PDF sorting calls Claude Code headless (`claude -p`) with no tools. Log in once with `claude auth login`
  and don't set `ANTHROPIC_API_KEY`.
- **Volare's invoicing uses no AI** at all: customers, products and prices are fixed in `customers.toml`.
- **Other secrets** (Odoo, Google, Revolut) live only in macOS Keychain. The eDavki certificate stays in your Keychain/Chrome;
  the agent never handles it.

## Using it
Open Claude Code in `mge-agents` and type the skill name (or describe the task):

| Project | Skill | Tools |
|---|---|---|
| Elek3ka | `/Elek3ka:accountant-handover` | `cd Elek3ka/Tools && .venv/bin/python -m accounting …` |
| Volare | `/Volare:monthly-invoicing`, **`/Volare:monthly-vat`** (whole VAT month); single steps: `vat-records`, `vat-report`, `vies-report`, `edavki-upload` | `cd Volare/Tools && .venv/bin/python -m accounting …` |

Setup for each project is in its own README.

## Notes
- `Elek3ka/` is a copy of `~/Claude Projects/Elek3ka`. Its scheduled jobs (`install-schedule`) are installed from
  wherever you last ran that command, so use one copy and remove the other's schedule.
- Everything is in English. Only accountant-facing text in Elek3ka (Drive file-name prefixes, the `_Povzetek` summary,
  the email to the accountant) and customer-facing invoice text in Volare stay Slovenian.
