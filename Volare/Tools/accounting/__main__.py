"""Command line: python -m accounting <command>. Every run is written to Volare/logs/runs.jsonl."""
from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys
from datetime import datetime

from .base import RUN, RUNS_LOG, TZ, customers, log, run_log, save_secret, settings, setup_log


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m accounting", description="Volare: invoicing and VAT reports (Odoo)")
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("set-key", help="store the Odoo API key in Keychain")
    k.add_argument("name", choices=["odoo"])
    sub.add_parser("test", help="check the Odoo connection and customers.toml")
    pr = sub.add_parser("prepare", help="create draft invoices for the previous month (never posts)")
    pr.add_argument("--dry-run", action="store_true", help="only show what would be created")
    dr = sub.add_parser("drafts", help="list this period's tagged drafts")
    po = sub.add_parser("post", help="post this period's tagged drafts (asks for confirmation)")
    po.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    vr = sub.add_parser("vat-report", help="DDV-O for the previous month: report (.xlsx) + eDavki XML (never files it)")
    vi = sub.add_parser("vies-report", help="RP-O (VIES) for the previous month: report (.xlsx) + eDavki XML")
    vm = sub.add_parser("vat-month", help="the whole month for eDavki: VAT records + DDV-O + RP-O, cross-checked (never files)")
    vm.add_argument("--nacin", type=int, choices=[1, 2, 3], help="VAT records filed after the deadline (see vat-records)")
    ve = sub.add_parser("vat-records", help="VAT records (evidenci DDV, KIR/KPR) for the previous month: ZIP for eDavki 'Uvoz evidenc' (never files it)")
    ve.add_argument("--nacin", type=int, choices=[1, 2, 3],
                    help="only when filed after the DDV-O deadline: 1 samoprijava, 2 vloga za predložitev po roku, 3 ne bom uporabil instituta samoprijave")
    for s in (pr, dr, po, vr, vi, ve, vm):
        s.add_argument("--period", help="YYYY-MM (default: previous month)")
        s.add_argument("--json", action="store_true")
    ed = sub.add_parser("edavki", help="drive eDavki in Chrome to import XML (never signs or submits)")
    es = ed.add_subparsers(dest="ecmd", required=True)
    es.add_parser("open", help="open Chrome on eDavki; you log in with your certificate")
    es.add_parser("page", help="show URL, numbered elements and text of the current page")
    ec = es.add_parser("click", help="click element N (or --text)")
    ec.add_argument("n", nargs="?", type=int)
    ec.add_argument("--text")
    ec.add_argument("--file-records", action="store_true",
                    help="allow the 'Uvoz evidenc' button (files the VAT records) – only after the user's yes")
    est = es.add_parser("status", help="Volare's eDavki status for a period: obligations, records sent, drafts, filed")
    est.add_argument("--period", help="YYYY-MM (default: previous month)")
    el = es.add_parser("select", help="choose VALUE in select N")
    el.add_argument("n", type=int)
    el.add_argument("value")
    ef = es.add_parser("fill", help="type VALUE into input N (or --text)")
    ef.add_argument("n", nargs="?", type=int)
    ef.add_argument("value")
    ef.add_argument("--text")
    eu = es.add_parser("upload", help="attach FILE to a file input")
    eu.add_argument("file")
    eu.add_argument("n", nargs="?", type=int)
    es.add_parser("shot", help="save a screenshot")
    lg = sub.add_parser("log", help="add the skill's final report to the run log")
    lg.add_argument("report", help="report text")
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
    if a.cmd == "set-key":
        v = _read_key(a.name)
        if not v:
            sys.exit("Empty key.")
        save_secret(a.name, v)
        print("Saved to Keychain.")
        return

    if a.cmd == "log":
        RUN["report"] = a.report
        print(f"Logged to {RUNS_LOG}")
        return

    if a.cmd == "edavki":
        from . import edavki_browser as eb
        if a.ecmd == "open":
            print(eb.open_browser())
        elif a.ecmd == "page":
            print(eb.page_info())
        elif a.ecmd == "click":
            if a.n is None and not a.text:
                sys.exit("Give an element number or --text.")
            print(eb.click(a.n, a.text, a.file_records))
        elif a.ecmd == "select":
            print(eb.select(a.n, a.value))
        elif a.ecmd == "fill":
            print(eb.fill(a.n, a.value, a.text))
        elif a.ecmd == "upload":
            print(eb.upload(a.file, a.n))
        elif a.ecmd == "status":
            from .monthly import previous_period
            per = a.period or previous_period(datetime.now(TZ).date())
            st = eb.status(str(settings()["company"]["tax_number"]), per)
            RUN.update(period=per, edavki=st)
            print(json.dumps(st, ensure_ascii=False, indent=1))
        elif a.ecmd == "shot":
            print(eb.screenshot())
        return

    from . import monthly
    from .odoo import Odoo
    cfg = settings()
    today = datetime.now(TZ).date()
    period = getattr(a, "period", None) or monthly.previous_period(today)

    if a.cmd == "test":
        _test(cfg)

    elif a.cmd == "prepare":
        results = monthly.prepare(Odoo(cfg), cfg, customers(), period, today, a.dry_run)
        rows = [r.as_dict() for r in results]
        RUN.update(period=period, dry_run=a.dry_run, results=rows)
        log.info("prepare %s%s: %s", period, " (dry run)" if a.dry_run else "", json.dumps(rows, ensure_ascii=False))
        if a.json:
            print(json.dumps({"period": period, "tag": monthly.tag(cfg, period), "results": rows},
                             ensure_ascii=False, indent=1))
        else:
            _print_results(period, results)

    elif a.cmd == "vat-report":
        from . import vat
        r = vat.compute(Odoo(cfg), cfg, period)
        files = vat.save(r, cfg)
        filled = {f: v for f, v in r.rounded.items() if v}
        RUN.update(period=period, fields=filled, f51=r.f51, f52=r.f52, warnings=r.warnings, files=files)
        if a.json:
            print(json.dumps({"period": period, "fields": filled, "exact": {f: r.values[f] for f in filled},
                              "f51": r.f51, "f52": r.f52, "warnings": r.warnings, "files": files,
                              "entries": {f: [l.__dict__ for l in ls] for f, ls in r.lines.items()}},
                             ensure_ascii=False, indent=1))
        else:
            print(f"DDV-O {period}" + ("" if filled else " – empty return (no transactions); still file it"))
            for f, v in filled.items():
                print(f"  {f:4} {vat.FIELDS[f][:60]:60} {v:>10}")
            print(f"  51   VAT liability{'':47} {r.f51:>10.2f}\n  52   VAT excess{'':50} {r.f52:>10.2f}")
            for w in r.warnings:
                print(f"⚠️  {w}")
            print(f"\nXML (validated against DDV_O_11.xsd): {files['xml']}\nReport: {files['xlsx']}")

    elif a.cmd == "vies-report":
        from . import vies
        r = vies.compute(Odoo(cfg), cfg, period)
        files = vies.save(r, cfg) if r.needed else {}
        RUN.update(period=period, needed=r.needed, totals=r.totals, rows=len(r.rows), warnings=r.warnings,
                   files=files)
        if a.json:
            print(json.dumps({"period": period, "needed": r.needed, "totals": r.totals, "field_12": r.f12,
                              "rows": [{"customer": x.customer, "country": x.country, "vat": x.vat,
                                        "amounts": x.rounded} for x in r.rows],
                              "warnings": r.warnings, "files": files}, ensure_ascii=False, indent=1))
        else:
            if not r.needed:
                print(f"RP-O {period}: no supplies to other EU countries – no RP-O needed this month.")
            for x in r.rows:
                print(f"  {x.country} {x.vat:12} {x.customer[:35]:35} " +
                      "  ".join(f"{c}={v}" for c, v in x.rounded.items() if v))
            if r.needed:
                print("  Totals: " + "  ".join(f"{k}={v}" for k, v in r.totals.items() if v))
            for w in r.warnings:
                print(f"⚠️  {w}")
            if files:
                print(f"\nXML (validated against VIES_KP_6.xsd): {files['xml']}\nReport: {files['xlsx']}")

    elif a.cmd == "vat-month":
        from . import records, vat, vies
        odoo = Odoo(cfg)
        rec = records.compute(odoo, cfg, period, a.nacin)
        ddv = vat.compute(odoo, cfg, period)
        rpo = vies.compute(odoo, cfg, period)
        files = {"records": records.save(rec, cfg), "ddv_o": vat.save(ddv, cfg),
                 "rp_o": vies.save(rpo, cfg) if rpo.needed else {}}
        p10 = round(sum(r.amounts.get("P10", 0) + r.amounts.get("P11", 0) for r in rec.kir), 2)
        rp_total = sum(rpo.totals.values())
        checks = {
            "records P10+P11 = DDV-O 12": [p10, ddv.values.get("12", 0.0), abs(p10 - ddv.values.get("12", 0.0)) < 0.01],
            "RP-O total = DDV-O 12 (whole euros)": [rp_total, ddv.rounded.get("12", 0),
                                                    abs(rp_total - ddv.rounded.get("12", 0)) <= 1 or not rpo.needed],
        }
        out = {"period": period,
               "records": {"kir": [{"entry": x.move, "date": x.doc_date, "partner": x.partner, "country": x.country,
                                    "vat": x.vat, "amounts": x.amounts} for x in rec.kir],
                           "kpr": [{"entry": x.move, "date": x.doc_date, "partner": x.partner, "amounts": x.amounts}
                                   for x in rec.kpr], "nacin": a.nacin},
               "ddv_o": {"fields": {f: v for f, v in ddv.rounded.items() if v}, "f51": ddv.f51, "f52": ddv.f52},
               "rp_o": {"needed": rpo.needed, "totals": {k: v for k, v in rpo.totals.items() if v},
                        "rows": [{"customer": x.customer, "country": x.country, "vat": x.vat, "amounts": x.rounded}
                                 for x in rpo.rows]},
               "deadline_rule": "20th of next month" if rpo.needed else "last working day of next month",
               "checks": checks, "warnings": rec.warnings + ddv.warnings + rpo.warnings, "files": files}
        RUN.update(period=period, checks=checks, warnings=out["warnings"], files=files)
        print(json.dumps(out, ensure_ascii=False, indent=1))

    elif a.cmd == "vat-records":
        from . import records
        r = records.compute(Odoo(cfg), cfg, period, a.nacin)
        files = records.save(r, cfg)
        rows = lambda lst: [{"entry": x.move, "booked": x.booked, "number": x.number, "date": x.doc_date,
                             "partner": x.partner, "country": x.country, "vat": x.vat, "amounts": x.amounts}
                            for x in lst]
        RUN.update(period=period, kir=len(r.kir), kpr=len(r.kpr), nacin=a.nacin, warnings=r.warnings, files=files)
        out = {"period": period, "nacin": a.nacin, "kir": rows(r.kir), "kpr": rows(r.kpr),
               "warnings": r.warnings, "files": files}
        print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else json.dumps(out, ensure_ascii=False, indent=1))

    elif a.cmd == "drafts":
        rows = monthly.drafts(Odoo(cfg), cfg, period)
        RUN.update(period=period, drafts=len(rows))
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            _print_drafts(period, rows)

    elif a.cmd == "post":
        odoo = Odoo(cfg)
        rows = monthly.drafts(odoo, cfg, period)
        RUN["period"] = period
        if not rows:
            sys.exit(f"No drafts tagged '{monthly.tag(cfg, period)}'.")
        if not a.json:
            _print_drafts(period, rows)
        if not a.yes:
            if not sys.stdin.isatty():
                sys.exit("Confirmation needed: run in a terminal, or add --yes after checking the drafts.")
            if input(f"\nPost these {len(rows)} invoices? Type 'yes': ").strip().lower() != "yes":
                sys.exit("Nothing posted.")
        posted = monthly.post(odoo, cfg, period, [r["id"] for r in rows])
        RUN["posted"] = posted
        log.info("posted %s: %s", period, json.dumps(posted, ensure_ascii=False))
        if a.json:
            print(json.dumps(posted, ensure_ascii=False, indent=1))
        else:
            print(f"\n✅ Posted {len(posted)} invoices: " + ", ".join(r["name"] for r in posted))


# ── Output ──

ICON = {"created": "✅", "would_create": "➕", "exists": "⏭️", "skipped": "⚠️", "error": "❌"}


def _print_results(period: str, results) -> None:
    print(f"Period {period}\n")
    for r in results:
        amount = f"{r.amount_untaxed:10.2f}" if r.amount_untaxed is not None else " " * 10
        print(f"{ICON.get(r.status, '?')} {r.customer[:35]:35} {amount}  {r.status:12} {r.invoice} {r.note}")
    total = sum(r.amount_untaxed or 0 for r in results if r.status in ("created", "would_create"))
    print(f"\nNew, excl. VAT: {total:.2f}")


def _print_drafts(period: str, rows: list[dict]) -> None:
    print(f"Drafts for {period}:")
    for r in rows:
        partner = r["partner_id"][1] if r["partner_id"] else "?"
        print(f"  id {r['id']:6} {partner[:35]:35} {r['amount_untaxed']:10.2f} excl. VAT  "
              f"{r['amount_total']:10.2f} incl. VAT  {r['invoice_date']}")


def _runs(n: int) -> None:
    if not RUNS_LOG.exists():
        print("No runs logged yet.")
        return
    for line in RUNS_LOG.read_text(encoding="utf-8").splitlines()[-n:]:
        e = json.loads(line)
        detail = e.get("error") or e.get("message") or (e.get("result") or {}).get("report", "")
        print(f"{e['start']}  {e['status']:9} {e['duration_s']:6}s  {' '.join(e['command'])[:50]:50} {detail[:80]}")


# ── Setup helpers ──

def _read_key(name: str) -> str:
    """Hidden input in a terminal; without one (e.g. '!' in Claude Code) a macOS dialog."""
    if sys.stdin.isatty():
        return getpass.getpass(f"Paste the {name} API key (hidden): ").strip()
    script = (f'text returned of (display dialog "Paste the {name} API key:" default answer "" '
              f'with hidden answer with title "Volare" buttons {{"Cancel", "Save"}} default button "Save")')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("Cancelled.")
    return r.stdout.strip()


def _test(cfg: dict) -> None:
    from .odoo import Odoo
    try:
        o = Odoo(cfg)
        n = o.call("account.move", "search_count", domain=[["move_type", "=", "out_invoice"]])
        print(f"✅ Odoo API: login OK (uid {o.uid}), customer invoices: {n}")
    except Exception as e:
        sys.exit(f"❌ Odoo API: {e}")
    cs = customers()
    RUN.update(customers=len(cs))
    print(f"✅ customers.toml: {len(cs)} customers, {sum(len(c['items']) for c in cs)} line items")
    print("Next: python -m accounting prepare --dry-run")


if __name__ == "__main__":
    main()
