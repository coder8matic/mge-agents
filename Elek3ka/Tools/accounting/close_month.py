"""Month close: issued invoices from Odoo, summary (xlsx) on Drive, report."""
from __future__ import annotations

import io
import json
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font

from .base import DATA_DIR, log, notify
from .collect import Folders
from .google import Drive
from .odoo import Odoo

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# AI JSON keys in Drive file descriptions: new English keys, with the old Slovenian keys as fallback
AI_KEYS = {"invoice_date": "datum_racuna", "issuer": "izdajatelj", "number": "stevilka", "kind": "vrsta",
           "total": "znesek_skupaj", "vat": "ddv", "currency": "valuta"}


def _ai_from_description(description: str) -> dict:
    last = (description or "").strip().split("\n")[-1]
    if not last.startswith("{"):
        return {}
    try:
        a = json.loads(last)
    except json.JSONDecodeError:
        return {}
    return {k: a.get(k, a.get(old, "")) for k, old in AI_KEYS.items()}


def close_month(cfg: dict, year: int, month: int) -> str:
    n = cfg["drive"]
    dt = date(year, month, 1)
    drive = Drive(n["account"])
    folders = Folders(drive, cfg)
    month_id = folders.month(dt)
    warnings: list[str] = []

    # 1) Issued invoices from Odoo (names like the existing ones: INV/2026/00026 -> INV_2026_00026.pdf)
    issued = []
    try:
        odoo = Odoo(cfg)
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        inv_folder = folders.sub(dt, "invoices")
        for r in odoo.issued_invoices(dt.isoformat(), nxt.isoformat()):
            name = r["name"].replace("/", "_") + ".pdf"
            has_pdf = drive.find(inv_folder, name) is not None
            if not has_pdf:
                pdf = odoo.invoice_pdf(r["id"])
                if pdf:
                    drive.upload(inv_folder, name, pdf, "application/pdf", "Source: Odoo")
                    has_pdf = True
                else:
                    warnings.append(f"Invoice {r['name']} has no PDF in Odoo – open it, click Print, then run again.")
            # row values are accountant-facing, stay Slovenian
            issued.append([r["name"], "Dobropis" if r["move_type"] == "out_refund" else "Račun",
                           r["partner_id"][1] if r["partner_id"] else "", r["invoice_date"],
                           r["amount_untaxed"], r["amount_tax"], r["amount_total"], r["payment_state"],
                           "da" if has_pdf else "MANJKA"])
    except Exception as e:
        warnings.append(f"Odoo export failed ({e}). Export the invoices by hand to the {n['invoices']} folder.")

    # 2) Folder check
    files = {}
    for k in ("invoices", "bills", "statements", "other"):
        fid = folders.existing_sub(dt, k)
        files[k] = sorted(drive.children(fid), key=lambda f: f["name"]) if fid else []
    from .statements import has_gb, has_revolut, upload_statements
    upload_statements(cfg, folders, drive)
    if not has_revolut(drive, folders, year, month):
        warnings.append(f"Revolut statement for {month:02d}/{year} is missing (PDF + XML): Revolut Business → Statements → "
                        f"download to Downloads; the program uploads it to next month's {n['statements']} folder.")
    if not has_gb(drive, folders, year, month):
        warnings.append(f"{n['statements']} has no Gorenjska banka statement dated in {month:02d}/{year} "
                        f"(PDF + XML from Link → Downloads). If there were no transactions that month, there is none – ignore.")
    if not files["bills"]:
        warnings.append(f"The {n['bills']} folder is empty – no bills at all?")
    for f in files["other"]:
        if f["name"].startswith("PREVERI_"):
            warnings.append(f"Review: {f['name']} – if it is a company invoice, move it to {n['bills']} "
                            f"and remove PREVERI_, otherwise delete it.")

    # 3) Summary xlsx – sheet names, headers and file name are accountant-facing, stay Slovenian
    wb = Workbook()
    ws = wb.active
    ws.title = "Invoices"
    ws.append(["Številka", "Vrsta", "Kupec", "Datum", "Osnova", "DDV", "Skupaj", "Plačilo", "PDF"])
    for row in issued:
        ws.append(row)
    ws2 = wb.create_sheet("Bills")
    ws2.append(["Datum računa", "Izdajatelj", "Številka", "Vrsta", "Skupaj", "DDV", "Valuta", "Datoteka", "Povezava"])
    for f in files["bills"]:
        if not f["name"].lower().endswith(".pdf"):
            continue
        a = _ai_from_description(f.get("description", ""))
        ws2.append([a.get("invoice_date", ""), a.get("issuer", ""), a.get("number", ""), a.get("kind", ""),
                    a.get("total", ""), a.get("vat", ""), a.get("currency", ""), f["name"], f.get("webViewLink", "")])
    ws3 = wb.create_sheet("Dokumenti")
    ws3.append(["Mapa", "Datoteka", "Povezava"])
    for k, fs in files.items():
        for f in fs:
            ws3.append([n[k], f["name"], f.get("webViewLink", "")])
    ws4 = wb.create_sheet("Opozorila")
    ws4.append(["Opozorilo"])
    for w in warnings or ["No warnings."]:
        ws4.append([w])
    for s in wb.worksheets:
        for c in s[1]:
            c.font = Font(bold=True)
        s.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    xlsx_name = f"_Povzetek {year}-{month:02d}.xlsx"
    existing = drive.find(month_id, xlsx_name)
    if existing:
        drive.update(existing["id"], buf.getvalue(), XLSX)
    else:
        drive.upload(month_id, xlsx_name, buf.getvalue(), XLSX, "Automatic monthly summary")

    # 4) Report (for you)
    month_label = f"{month:02d}/{year}"
    lines = [f"Accounting folder for {month_label}", "",
             f"Invoices (Odoo): {len(issued)}",
             *[f"{n[k]}: {len(v)} files" for k, v in files.items()], "",
             "TO FIX:" if warnings else "Everything is complete – you can notify the accountant.",
             *[f"• {w}" for w in warnings], "",
             f"Folder: https://drive.google.com/drive/folders/{month_id}"]
    report = "\n".join(lines)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / f"report-{year}-{month:02d}.txt").write_text(report, encoding="utf-8")
    log.info("\n%s", report)
    notify(f"Accounting {month_label}",
           f"{len(warnings)} to fix" if warnings else "Everything ready for the accountant")
    return report
