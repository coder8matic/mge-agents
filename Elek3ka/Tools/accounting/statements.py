"""Bank statements: from ~/Downloads to Drive.

Revolut Business: account-statement_01-Oct-2026_31-Oct-2026.{pdf,xml}, savings_monthly-statement_….{pdf,csv}
  a statement for month M goes to Accounting/YYYY/(M+1)-Month/Statements.
Gorenjska banka (Link): SI56070000001123447_08.10.2026_10_EUR.pdf + 07000-0001123447_22_0010_20261026195604.xml
  a statement dated D goes to the folder of month D (statement 08.10. → 10-October); the XML is matched to the PDF
  by sequence number.
Files in Downloads are never deleted or moved; duplicates are prevented by checking the name on Drive.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

from .base import log
from .google import Drive

MONTHS_EN = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
COPY = r"(?: \(\d+\)| \d+)?"   # Chrome "(1)", macOS " 2"

# File names as the banks produce them (matched against real downloads – do not change)
REVOLUT = re.compile(
    r"^(?P<kind>account-statement|savings_monthly-statement)"
    r"_(?P<start>\d{2}-[A-Z][a-z]{2}-\d{4})_(?P<end>\d{2}-[A-Z][a-z]{2}-\d{4})"
    + COPY + r"\.(?P<ext>pdf|xml|csv)$")
GB_PDF = re.compile(r"^(?P<iban>SI56\d{15})_(?P<d>\d{2})\.(?P<m>\d{2})\.(?P<y>\d{4})_(?P<seq>\d+)_(?P<ccy>[A-Z]{3})"
                    + COPY + r"\.pdf$")
GB_XML = re.compile(r"^(?P<account>\d{5}-\d{10})_(?P<type>\d+)_(?P<seq>\d{4})_(?P<ts>\d{14})" + COPY + r"\.xml$")

MIME = {"pdf": "application/pdf", "xml": "text/xml", "csv": "text/csv"}
DOWNLOADS = Path.home() / "Downloads"


def _date(s: str) -> date:
    d, m, y = s.split("-")
    return date(int(y), MONTHS_EN[m], int(d))


def recognise(name: str) -> tuple[str, date, date] | None:
    """Revolut: (clean name without ' (1)', start, end) or None."""
    m = REVOLUT.match(name)
    if not m:
        return None
    try:
        start, end = _date(m["start"]), _date(m["end"])
    except (KeyError, ValueError):
        return None
    return f"{m['kind']}_{m['start']}_{m['end']}.{m['ext']}", start, end


def folder_for(end: date) -> date:
    """Revolut: a statement ending in month M goes to the folder of month M+1."""
    return date(end.year + (end.month == 12), end.month % 12 + 1, 1)


def _candidates(folder: Path) -> list[tuple[str, date, Path, str]]:
    """Return (clean name, target month, path, source) for every recognised statement; the newest of any copies."""
    newest: dict[str, tuple[str, date, Path, str]] = {}
    gb_pdf_month: dict[int, date] = {}      # GB statement sequence number -> target month
    gb_xml: list[tuple[str, int, Path]] = []

    def add(name, target, p, source):
        if name not in newest or p.stat().st_mtime > newest[name][2].stat().st_mtime:
            newest[name] = (name, target, p, source)

    for p in folder.iterdir():
        if not p.is_file():
            continue
        if r := recognise(p.name):
            name, start, end = r
            if start.day != 1 or end.month != start.month:          # only full-month Revolut statements
                log.info("Statement %s is not for a full month – skipped", p.name)
                continue
            add(name, folder_for(end), p, "Revolut Business")
        elif m := GB_PDF.match(p.name):
            try:
                d = date(int(m["y"]), int(m["m"]), int(m["d"]))
            except ValueError:
                continue
            gb_pdf_month[int(m["seq"])] = d.replace(day=1)
            add(f"{m['iban']}_{m['d']}.{m['m']}.{m['y']}_{m['seq']}_{m['ccy']}.pdf", d.replace(day=1), p,
                "Gorenjska banka")
        elif m := GB_XML.match(p.name):
            gb_xml.append((f"{m['account']}_{m['type']}_{m['seq']}_{m['ts']}.xml", int(m["seq"]), p))

    for name, seq, p in gb_xml:
        if seq in gb_pdf_month:
            add(name, gb_pdf_month[seq], p, "Gorenjska banka")
        elif m := re.search(rb"<Stmt>.*?<CreDtTm>(\d{4})-(\d{2})-\d{2}", p.read_bytes()[:20000], re.S):
            add(name, date(int(m[1]), int(m[2]), 1), p, "Gorenjska banka")   # camt.053: statement date
        else:
            log.info("GB XML %s: statement date could not be determined – skipped", p.name)
    return list(newest.values())


def upload_statements(cfg: dict, folders, drive: Drive, dry_run: bool = False, folder: Path = DOWNLOADS) -> list[str]:
    uploaded = []
    if not folder.is_dir():
        return uploaded
    for name, target, p, source in sorted(_candidates(folder), key=lambda x: (x[1], x[0])):
        if dry_run:
            uploaded.append(f"{name} → {target:%Y-%m}/{cfg['drive']['statements']}")
            continue
        fid = folders.sub(target, "statements")
        if drive.find(fid, name):
            continue
        drive.upload(fid, name, p.read_bytes(), MIME[name.rsplit('.', 1)[1]],
                     f"Source: {source} ({p.name}, downloaded {datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d})")
        log.info("Statement %s uploaded to %s", name, f"{target:%Y-%m}")
        uploaded.append(name)
    return uploaded


def has_revolut(drive: Drive, folders, year: int, month: int) -> bool:
    """Whether the official Revolut statement (PDF) for the month is on Drive."""
    target = folder_for(date(year, month, 1))
    fid = folders.existing_sub(target, "statements")
    if not fid:
        return False
    prefix = f"account-statement_01-{list(MONTHS_EN)[month - 1]}-{year}_"
    return any(f["name"].startswith(prefix) and f["name"].endswith(".pdf") for f in drive.children(fid))


def has_gb(drive: Drive, folders, year: int, month: int) -> bool:
    """Whether the month folder has at least one Gorenjska banka PDF statement."""
    fid = folders.existing_sub(date(year, month, 1), "statements")
    return bool(fid) and any(GB_PDF.match(f["name"]) for f in drive.children(fid))
