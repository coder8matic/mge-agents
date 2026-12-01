"""Tools for the agent (monthly handover). Deterministic: they read, parse and prepare – they do not decide.

The agent (definition: Elek3ka/.claude/skills/accountant-handover/SKILL.md) calls them via `python -m accounting <command>`.
"""
from __future__ import annotations

import json
import re
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from .base import PROJECT
from .statements import DOWNLOADS

UPLOAD_DIR = PROJECT / ".nalaganje"          # files prepared for upload to Drive (Drive connector); path kept

# Debit categories that do NOT need a received invoice.
# The patterns match Slovenian bank statement text – keep them as they are.
TAX = re.compile(r"FURS|PRORA[ČC]UN|davk", re.I)
OWN = re.compile(r"ELEK3KA", re.I)                     # transfers between own accounts (Revolut ↔ GB)
NO_INVOICE = re.compile(r"prispev|ZZZS|ZPIZ|pla[čc]a", re.I)


@dataclass
class Debit:
    date: str
    amount: float
    currency: str
    payee: str
    description: str
    bank: str
    category: str      # invoice | tax | internal | payroll
    file: str


def period(month: str | None = None, today: date | None = None) -> tuple[date, date]:
    """(first, last day) of month 'YYYY-MM'; without an argument the PREVIOUS month (January → last December)."""
    if month:
        y, m = map(int, month.split("-"))
    else:
        d = today or date.today()
        y, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date(y, m, 1), date.fromordinal(nxt.toordinal() - 1)


def camt_files(folder: Path) -> list[Path]:
    """Revolut account-statement_*.xml and GB 07000-*.xml; only one of any copies (' 2', ' (1)')."""
    files = sorted(list(folder.glob("account-statement_*.xml")) + list(folder.glob("07000-*.xml")))
    unique = {}
    for p in files:
        key = re.sub(r"(?: \(\d+\)| \d+)(?=\.xml$)", "", p.name)
        unique.setdefault(key, p)
    return list(unique.values())


def debits(paths: list[Path], start: date | None = None, end: date | None = None) -> list[Debit]:
    """All debits (DBIT) from camt.053 statements, without duplicates (same entry in several files)."""
    out, seen = [], set()
    for p in paths:
        x = p.read_text(encoding="utf-8", errors="replace")
        bank = "Gorenjska banka" if "GORESI" in x or p.name.startswith("07000-") else "Revolut"
        for e in re.findall(r"<Ntry>(.*?)</Ntry>", x, re.S):
            if "<CdtDbtInd>DBIT" not in e:
                continue
            amount = float(re.search(r"<Amt[^>]*>(.*?)<", e)[1])
            currency = (re.search(r'<Amt Ccy="(\w+)"', e) or [None, "EUR"])[1]
            d = (re.search(r"<BookgDt>\s*<Dt[^>]*>(.*?)<", e, re.S) or re.search(r"<Dt>(.*?)<", e))[1][:10]
            if (start and d < start.isoformat()) or (end and d > end.isoformat()):
                continue
            name = (re.findall(r"<Cdtr>.*?<Nm>(.*?)</Nm>", e, re.S) or re.findall(r"<Nm>(.*?)</Nm>", e) or [""])[0]
            desc = " ".join(re.findall(r"<AddtlNtryInf>(.*?)<", e) + re.findall(r"<Ustrd>(.*?)<", e)).strip()
            ref = (re.search(r"<AcctSvcrRef>(.*?)<", e) or [None, ""])[1]
            key = (bank, ref or f"{d}|{amount}|{name}|{desc}")
            if key in seen:
                continue
            seen.add(key)
            text = f"{name} {desc}"
            cat = ("tax" if TAX.search(text) else "internal" if OWN.search(name)
                   else "payroll" if NO_INVOICE.search(text) else "invoice")
            out.append(Debit(d, amount, currency, name, desc, bank, cat, p.name))
    return sorted(out, key=lambda b: (b.date, b.bank))


# Supplier (as in the statement) -> extra tokens in the names of its invoices (matching data – keep)
ALIASES = {
    "anthropic": ["anthropic", "qccothuk", "9bf0758d", "claude"],
    "gorenjska": ["goresi2x", "gorenjska"],
    "revolut business fee": ["revolut", "grow-plan"],
    "ekofink": ["ekofink"],
    "a1 slovenija": ["a1"],
}
IGNORED_WORDS = {"d.o.o", "doo", "sub", "fee", "plan", "the", "and", "matic", "grebenc", "business", "revolut", "banka"}


def _tokens(b: Debit) -> list[str]:
    text = f"{b.payee} {b.description}".lower()
    tokens = [t for k, v in ALIASES.items() if k in text for t in v]
    if not any(k in text for k in ALIASES):
        tokens += [w for w in re.findall(r"[a-zčšž0-9]{3,}", text) if w not in IGNORED_WORDS and not w.isdigit()][:4]
    tokens += re.findall(r"\d{6,}", b.description)   # references, e.g. A1 "SI12 2610015098134" -> 2610015098134
    return tokens


def check(debit_list: list[Debit], bills: list[str]) -> list[dict]:
    """Find a bill for every debit of category 'invoice'.

    bills: lines "name" or "name<TAB>text" (text = an excerpt of the PDF content, e.g. from the Drive connector);
    matched by amount and/or supplier/reference in the name or text.
    """
    rows = []
    for v in bills:
        name, _, text = v.partition("\t")
        rows.append((name, f"{name} {text}".lower()))
    out = []
    for b in debit_list:
        if b.category != "invoice":
            continue
        a = f"{b.amount:.2f}"
        amounts = {a, a.replace(".", ",")}
        tokens = _tokens(b)
        by_amount = {n for n, t in rows if any(x in t for x in amounts)}
        by_name = {n for n, t in rows if any(re.search(rf"(?<![a-z0-9]){re.escape(o)}", t) for o in tokens)}
        both = by_amount & by_name
        out.append({**asdict(b), "bill": sorted(both or by_name or by_amount),
                    "match": "amount+supplier" if both else "supplier" if by_name
                    else "amount" if by_amount else "MISSING"})
    return out


def gb_einvoice(folder: Path = DOWNLOADS, out_dir: Path = UPLOAD_DIR, days: int = 14) -> list[dict]:
    """Unpack Gorenjska banka e-invoices (GORESI2X*.zip, downloaded in the last `days` days) into out_dir/<id>/
    and read number, date and amount from the eSLOG."""
    cutoff = time.time() - days * 86400
    out = []
    for z in sorted(p for p in folder.glob("GORESI2X*.zip") if p.stat().st_mtime >= cutoff):
        target = out_dir / z.stem.split(" ")[0].split("(")[0]
        with zipfile.ZipFile(z) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            target.mkdir(parents=True, exist_ok=True)
            for n in names:                       # base names only – no paths from the archive
                (target / Path(n).name).write_bytes(zf.read(n))
            eslog = next((zf.read(n).decode("utf-8", "replace") for n in names if "eslog" in n.lower()), "")
        dates = dict(re.findall(r"<D_2005>(\d+)</D_2005>\s*<D_2380>(.*?)<", eslog))
        amounts = dict(re.findall(r"<D_5025>(\d+)</D_5025>\s*<D_5004>(.*?)<", eslog))
        out.append({"zip": z.name, "folder": str(target), "files": sorted(p.name for p in target.iterdir()),
                    "number": (re.findall(r"<D_1004>(.*?)<", eslog) or [""])[0],
                    "invoice_date": dates.get("137", ""), "period_end": dates.get("35", ""),
                    "due_date": dates.get("13", ""), "amount": amounts.get("9", "")})
    return out


def clean(out_dir: Path = UPLOAD_DIR) -> None:
    shutil.rmtree(out_dir, ignore_errors=True)


def output(data, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=1, default=str))
        return
    for v in data:
        print(" | ".join(str(x) if not isinstance(x, list) else ", ".join(x) or "-" for x in v.values()))
