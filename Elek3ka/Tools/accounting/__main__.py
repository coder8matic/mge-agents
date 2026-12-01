"""Command line: python -m accounting <command>. Every run is written to Elek3ka/logs/runs.jsonl."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import plistlib
import subprocess
import sys
from datetime import date
from pathlib import Path

from .base import LOG_FILE, PROJECT, RUN, RUNS_LOG, run_log, save_secret, settings, setup_log

# launchd labels are kept for compatibility (remove-schedule must find already installed jobs)
JOBS = {
    "si.elek3ka.accounting.zberi": {"args": ["collect"], "StartInterval": 3600},
    "si.elek3ka.accounting.zakljuci": {"args": ["close-month"], "StartCalendarInterval": {"Day": 3, "Hour": 7, "Minute": 0}},
}


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m accounting", description="Elek3ka – accounting (Bills, Invoices, Statements)")
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("set-key", help="store an API key in Keychain")
    k.add_argument("name", choices=["odoo-elek3ka", "revolut"])
    g = sub.add_parser("google-client", help="store the Google OAuth client (client_secret.json) in Keychain")
    g.add_argument("path")
    lo = sub.add_parser("login", help="log in to a Google account (opens the browser)")
    lo.add_argument("account")
    sub.add_parser("test", help="check all connections")
    oi = sub.add_parser("odoo-invoices", help="export PDFs of issued invoices from Odoo to a local folder")
    oi.add_argument("start", help="YYYY-MM (inclusive)")
    oi.add_argument("end", help="YYYY-MM (inclusive)")
    oi.add_argument("out_dir", help="local folder for the PDFs")
    c = sub.add_parser("collect", help="collect new bills from Gmail to Drive")
    c.add_argument("--days", type=int, help="how many days back (default from config.toml)")
    c.add_argument("--dry-run", action="store_true", help="only show what would happen (uploads nothing)")
    st = sub.add_parser("statements", help="upload bank statements from ~/Downloads to Drive")
    st.add_argument("--dry-run", action="store_true")
    sub.add_parser("revolut-record", help="open Revolut in the browser, log in and record the downloads")
    # --- tools for the agent (monthly handover) ---
    # Period: the PREVIOUS month by default; --month YYYY-MM or --from/--to for another period.
    inv = sub.add_parser("invoices", help="issued invoices (Odoo) for the previous month (or --month) and expected PDF names")
    inv.add_argument("--month", help="YYYY-MM (default: previous month)")
    inv.add_argument("--json", action="store_true")
    de = sub.add_parser("debits", help="debits from camt.053 XML statements for the previous month (default: all XML in ~/Downloads)")
    ch = sub.add_parser("check", help="debits ↔ Bills for the previous month: which have no received invoice")
    ch.add_argument("--bills", type=Path, required=True, help="file with bill names (name or name<TAB>text)")
    for s in (de, ch):
        s.add_argument("paths", nargs="*", type=Path)
        s.add_argument("--month", help="YYYY-MM (default: previous month)")
        s.add_argument("--from", dest="date_from", type=date.fromisoformat, help="instead of --month")
        s.add_argument("--to", dest="date_to", type=date.fromisoformat, help="instead of --month")
        s.add_argument("--json", action="store_true")
    ge = sub.add_parser("gb-einvoice", help="unpack Gorenjska banka e-invoices (GORESI2X*.zip) for upload")
    ge.add_argument("--days", type=int, default=14, help="only zips downloaded in the last N days (default 14)")
    ge.add_argument("--json", action="store_true")
    sub.add_parser("clean", help="delete the prepared upload files (.nalaganje)")
    cm = sub.add_parser("close-month", help="month close (default: previous month)")
    cm.add_argument("month", nargs="?", help="YYYY-MM")
    sub.add_parser("install-schedule", help="automatic runs (launchd): collect every hour, close-month on the 3rd")
    sub.add_parser("remove-schedule")
    lg = sub.add_parser("log", help="add the skill's final report to the run log")
    lg.add_argument("report")
    rn = sub.add_parser("runs", help="show the last runs from the run log")
    rn.add_argument("-n", type=int, default=20)
    a = p.parse_args()

    setup_log()
    if a.cmd == "runs":          # reading the log is not itself logged
        _runs(a.n)
        return
    with run_log(sys.argv[1:] if a.cmd != "log" else ["log"]):
        _run(a)


def _run(a: argparse.Namespace) -> None:
    cfg = settings()

    if a.cmd == "log":
        RUN["report"] = a.report
        print(f"Logged to {RUNS_LOG}")

    elif a.cmd == "set-key":
        v = _read_key(a.name)
        if not v:
            sys.exit("Empty key.")
        save_secret(a.name, v)
        print("Saved to Keychain.")

    elif a.cmd == "google-client":
        from .google import CLIENT_SECRET
        data = json.loads(Path(a.path).read_text())
        if "installed" not in data:
            sys.exit("This is not an OAuth client of type 'Desktop app' (the 'installed' key is missing).")
        save_secret(CLIENT_SECRET, json.dumps(data))
        print(f"Saved to Keychain. You can delete {a.path} now.")

    elif a.cmd == "login":
        from .google import DRIVE_SCOPES, GMAIL_SCOPES, login
        gmails = {x["account"].lower() for x in cfg["gmail"]}
        if a.account.lower() == cfg["drive"]["account"].lower():
            login(a.account, DRIVE_SCOPES)
        elif a.account.lower() in gmails:
            login(a.account, GMAIL_SCOPES)
        else:
            sys.exit(f"{a.account} is not in config.toml (drive.account or [[gmail]]).")

    elif a.cmd == "test":
        _test(cfg)

    elif a.cmd == "odoo-invoices":
        _odoo_invoices(cfg, a.start, a.end, Path(a.out_dir))

    elif a.cmd == "collect":
        from .collect import collect
        RUN["counts"] = collect(cfg, a.days, a.dry_run)

    elif a.cmd == "statements":
        from .collect import Folders
        from .google import Drive
        from .statements import upload_statements
        d = Drive(cfg["drive"]["account"])
        r = upload_statements(cfg, Folders(d, cfg), d, a.dry_run)
        RUN["statements"] = r
        print("\n".join(r) or "No new statements in ~/Downloads.")

    elif a.cmd == "revolut-record":
        from .revolut_web import record
        record()

    elif a.cmd == "invoices":
        from datetime import timedelta
        from .odoo import Odoo
        from .tools import output, period
        start, end = period(a.month)
        print(f"# Invoices {start:%Y-%m}", file=sys.stderr)
        output([{"pdf": r["name"].replace("/", "_") + ".pdf", "date": r["invoice_date"],
                 "customer": r["partner_id"][1] if r["partner_id"] else "", "total": r["amount_total"],
                 "payment": r["payment_state"]}
                for r in Odoo(cfg).issued_invoices(start.isoformat(), (end + timedelta(days=1)).isoformat())], a.json)

    elif a.cmd in ("debits", "check"):
        from dataclasses import asdict
        from .statements import DOWNLOADS
        from .tools import camt_files, check, debits, output, period
        start, end = period(a.month)
        start, end = a.date_from or start, a.date_to or end
        print(f"# Period {start} – {end}", file=sys.stderr)
        b = debits(a.paths or camt_files(DOWNLOADS), start, end)
        if a.cmd == "debits":
            output([asdict(x) for x in b], a.json)
        else:
            bills = [v.strip() for v in a.bills.read_text(encoding="utf-8").splitlines() if v.strip()]
            rows = check(b, bills)
            RUN["missing"] = sum(r["match"] == "MISSING" for r in rows)
            output(rows, a.json)

    elif a.cmd == "gb-einvoice":
        from .tools import gb_einvoice, output
        output(gb_einvoice(days=a.days), a.json)

    elif a.cmd == "clean":
        from .tools import clean
        clean()
        print("Prepared files deleted.")

    elif a.cmd == "close-month":
        from .close_month import close_month
        if a.month:
            year, month = map(int, a.month.split("-"))
        else:
            d = date.today()
            year, month = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
        print(close_month(cfg, year, month))

    elif a.cmd == "install-schedule":
        _install_schedule()

    elif a.cmd == "remove-schedule":
        for name in JOBS:
            path = Path.home() / "Library" / "LaunchAgents" / f"{name}.plist"
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(path)], capture_output=True)
            path.unlink(missing_ok=True)
        print("Schedule removed.")


def _runs(n: int) -> None:
    if not RUNS_LOG.exists():
        print("No runs logged yet.")
        return
    for line in RUNS_LOG.read_text(encoding="utf-8").splitlines()[-n:]:
        e = json.loads(line)
        detail = e.get("error") or e.get("message") or (e.get("result") or {}).get("report", "")
        print(f"{e['start']}  {e.get('trigger', ''):8} {e['status']:9} {e['duration_s']:6}s  "
              f"{' '.join(e['command'])[:45]:45} {str(detail)[:80]}")


def _read_key(name: str) -> str:
    """Hidden input in a terminal; without one (e.g. '!' in Claude Code) a macOS dialog with hidden input."""
    if sys.stdin.isatty():
        return getpass.getpass(f"Paste the {name} API key (hidden): ").strip()
    script = (f'text returned of (display dialog "Paste the {name} API key:" default answer "" '
              f'with hidden answer with title "Elek3ka accounting" buttons {{"Cancel", "Save"}} default button "Save")')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("Input cancelled.")
    return r.stdout.strip()


def _odoo_invoices(cfg: dict, start: str, end: str, out_dir: Path) -> None:
    from .odoo import Odoo
    o = Odoo(cfg)
    ly, lm = map(int, end.split("-"))
    stop = f"{ly + (lm == 12)}-{lm % 12 + 1:02d}-01"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in o.issued_invoices(f"{start}-01", stop):
        name = r["name"].replace("/", "_") + ".pdf"
        pdf = o.invoice_pdf(r["id"])
        if pdf:
            (out_dir / name).write_bytes(pdf)
        rows.append({"file": name, "number": r["name"], "date": r["invoice_date"],
                     "customer": r["partner_id"][1] if r["partner_id"] else "",
                     "total": r["amount_total"], "pdf": bool(pdf)})
        print(f"{'✅' if pdf else '❌ no PDF'} {r['invoice_date']} {r['name']} {r['amount_total']}")
    (out_dir / "list.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    RUN["exported"] = len(rows)
    print(f"\n{len(rows)} invoices, PDF: {sum(r['pdf'] for r in rows)} → {out_dir}")


def _test(cfg: dict) -> None:
    from .google import Drive, Gmail
    ok = True

    def check(label, fn):
        nonlocal ok
        try:
            print(f"✅ {label}: {fn()}")
        except Exception as e:
            ok = False
            print(f"❌ {label}: {e}")

    check(f"Drive ({cfg['drive']['account']})",
          lambda: "folder '" + Drive(cfg["drive"]["account"]).check_access(cfg["drive"]["root_id"]) + "'")
    for g in cfg["gmail"]:
        check(f"Gmail ({g['account']})",
              lambda g=g: f"{len(Gmail(g['account']).search(g['query'] + ' newer_than:30d', 50))} emails in 30 days")

    def claude_check():
        from .ai import claude_cli, claude_env
        r = subprocess.run([claude_cli(), "auth", "status"], capture_output=True, text=True, env=claude_env())
        st = json.loads(r.stdout or "{}")
        if not st.get("loggedIn"):
            raise RuntimeError("not logged in – run: claude auth login")
        if st.get("authMethod") != "claude.ai":
            raise RuntimeError(f"login is not a subscription (authMethod={st.get('authMethod')})")
        return "subscription (claude.ai)"
    check("Claude", claude_check)

    def odoo_check():
        from .odoo import Odoo
        o = Odoo(cfg)
        return f"login OK, issued invoices: {o.call('account.move', 'search_count', domain=[['move_type', '=', 'out_invoice']])}"
    check("Odoo API", odoo_check)
    print("\nAll connections work." if ok else "\nSomething is not working – see above.")


def _install_schedule() -> None:
    folder = Path.home() / "Library" / "LaunchAgents"
    folder.mkdir(parents=True, exist_ok=True)
    for name, job in JOBS.items():
        plist = {
            "Label": name,
            "ProgramArguments": [sys.executable, "-m", "accounting", *job["args"]],
            "WorkingDirectory": str(PROJECT),
            "StandardOutPath": str(LOG_FILE.with_suffix(".launchd.log")),
            "StandardErrorPath": str(LOG_FILE.with_suffix(".launchd.log")),
            "ProcessType": "Background",
        }
        plist.update({k: v for k, v in job.items() if k != "args"})
        path = folder / f"{name}.plist"
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(path)], capture_output=True)
        with open(path, "wb") as f:
            plistlib.dump(plist, f)
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], capture_output=True, text=True)
        print(f"{'✅' if r.returncode == 0 else '❌'} {name} {r.stderr.strip()}")
    print(f"Log: {LOG_FILE}")


if __name__ == "__main__":
    main()
