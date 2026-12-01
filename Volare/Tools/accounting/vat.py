"""DDV-O (Obračun DDV) for an atypical taxpayer, from Odoo tax tags.

How the numbers are made (Odoo 19, l10n_si): every posted journal item carries tax tags named after the DDV-O
field ("11", "23a", "32" …). Field value = sum of the item balances with that tag in the period:
output side (11–26) is −Σbalance, input side (31–43) is +Σbalance. Fields 51/52 are computed here, not taken
from Odoo (Odoo's own 51 formula leaves out 24c).

Atypical taxpayer ("atipični davčni zavezanec", VAT ID only under art. 78(3)/(4) ZDDV-1):
no input VAT deduction, so 41–43 are always 0 and 51 = all self-assessed VAT. Sources: FURS DDV-O instructions
(ddv_o.n.docx) and FURS atypical-taxpayer examples.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .edavki import REPORTS, envelope, period_bounds, sub, whole_euros, write_xlsx, write_xml
from .odoo import Odoo

NS = "http://edavki.durs.si/Documents/Schemas/DDV_O_11.xsd"
RATES = {"v_ddv": "22.00", "n_ddv": "9.50", "z_ddv": "5.00"}   # higher, lower, reduced (DDV_O_11 order: n, v, z)

# DDV-O fields in schema order, with a short description.
FIELDS = {
    "11": "Supplies taxable in SI (base)",
    "11a": "Supplies in SI where the recipient accounts for VAT (base)",
    "12": "Supplies of goods and services to other EU member states (base)",
    "13": "Distance sales (base)",
    "14": "Supplies with installation in another EU member state (base)",
    "15": "Exempt supplies without deduction (base)",
    "21": "VAT 22 % on supplies",
    "22": "VAT 9.5 % on supplies",
    "22a": "VAT 5 % on supplies",
    "23": "VAT 22 % on goods acquired from the EU",
    "23a": "VAT 22 % on services received from the EU",
    "24": "VAT 9.5 % on goods acquired from the EU",
    "24a": "VAT 9.5 % on services received from the EU",
    "24b": "VAT 5 % on goods acquired from the EU",
    "24c": "VAT 5 % on services received from the EU",
    "25": "VAT 22 % self-assessed as recipient (e.g. services from outside the EU)",
    "25a": "VAT 9.5 % self-assessed as recipient",
    "25b": "VAT 5 % self-assessed as recipient",
    "26": "VAT self-assessed on imports",
    "31": "Taxed purchases incl. services from outside the EU (base)",
    "31a": "Domestic purchases where we account for VAT (base)",
    "32": "Goods acquired from the EU (base)",
    "32a": "Services received from the EU (base)",
    "33": "Exempt purchases (base)",
    "34": "Real estate purchases (value)",
    "35": "Other fixed assets (value)",
    "41": "Input VAT deduction 22 %",
    "42": "Input VAT deduction 9.5 %",
    "42a": "Input VAT deduction 5 %",
    "43": "8 % flat-rate compensation",
}
OUTPUT_SIDE = [f for f in FIELDS if f[0] in "12"]                 # 11–26: −Σbalance
OUTPUT_VAT = ["21", "22", "22a", "23", "23a", "24", "24a", "24b", "24c", "25", "25a", "25b", "26"]
DEDUCTION = ["41", "42", "42a", "43"]
# What an atypical taxpayer can legitimately have (FURS instructions): EU goods, EU services received,
# services from outside the EU, and supplies of services to other EU countries (field 12, also on RP-O).
ATYPICAL_ALLOWED = {"12", "23", "24", "24b", "23a", "24a", "24c", "25", "25a", "25b", "31", "32", "32a"}


@dataclass
class Line:
    move: str
    date: str
    partner: str
    label: str
    amount: float


@dataclass
class VatReport:
    period: str
    values: dict[str, float]                 # exact amounts from Odoo
    rounded: dict[str, int]                  # whole euros as filed
    f51: int
    f52: int
    lines: dict[str, list[Line]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def tagged_lines(odoo: Odoo, cfg: dict, period: str, tag_names: set[str]) -> tuple[dict[int, str], list[dict]]:
    """Posted journal items in the period carrying any of the given SI tax tags. Returns (tag id → name, items)."""
    tags = odoo.call("account.account.tag", "search_read",
                     domain=[["applicability", "=", "taxes"], ["country_id.code", "=", "SI"],
                             ["name", "in", sorted(tag_names)]],
                     fields=["id", "name"])
    tag_map = {t["id"]: t["name"] for t in tags}
    if not tag_map:
        raise RuntimeError("No Slovenian tax tags found in Odoo – is the l10n_si chart of accounts installed?")
    start, end = period_bounds(period)
    domain = [["parent_state", "=", "posted"], ["date", ">=", start], ["date", "<=", end],
              ["tax_tag_ids", "in", list(tag_map)]]
    if cfg["odoo"].get("company_id"):
        domain.append(["company_id", "=", cfg["odoo"]["company_id"]])
    items = odoo.call("account.move.line", "search_read", domain=domain,
                      fields=["move_id", "move_name", "date", "partner_id", "name", "balance", "tax_tag_ids"], order="date, id")
    return tag_map, items


def compute(odoo: Odoo, cfg: dict, period: str) -> VatReport:
    tag_map, items = tagged_lines(odoo, cfg, period, set(FIELDS))
    values = {f: 0.0 for f in FIELDS}
    lines: dict[str, list[Line]] = {}
    for it in items:
        for tid in it["tax_tag_ids"]:
            f = tag_map.get(tid)
            if f not in values:
                continue
            amount = -it["balance"] if f in OUTPUT_SIDE else it["balance"]
            values[f] += amount
            lines.setdefault(f, []).append(Line(it["move_name"] or "", it["date"],
                                                it["partner_id"][1] if it["partner_id"] else "",
                                                it["name"] or "", round(amount, 2)))
    values = {f: round(v, 2) for f, v in values.items()}

    warnings = []
    atypical = cfg["vat"].get("atypical", True)
    if atypical:
        for f in DEDUCTION:
            if values[f]:
                warnings.append(f"Odoo has {values[f]:.2f} in field {f} (input VAT deduction). An atypical taxpayer "
                                f"can't deduct VAT, so {f} is reported as 0. Fix the tax in Odoo so it doesn't deduct.")
                values[f] = 0.0
        for f, v in values.items():
            if v and f not in ATYPICAL_ALLOWED and f not in DEDUCTION:
                warnings.append(f"Field {f} ({FIELDS[f]}) has {v:.2f}, which an atypical taxpayer normally doesn't "
                                f"use. Check the invoices behind it.")
    for f, v in values.items():
        if v < 0:
            warnings.append(f"Field {f} is negative ({v:.2f}), e.g. from credit notes. Check whether a correction "
                            f"of an earlier period is needed instead.")

    rounded = {f: whole_euros(v) for f, v in values.items()}
    out = sum(rounded[f] for f in OUTPUT_VAT)
    ded = sum(rounded[f] for f in DEDUCTION)
    f51, f52 = max(0, out - ded), max(0, ded - out)

    # Cross-checks between bases and VAT (22 % / 9.5 % / 5 %), tolerance 1 EUR per rounding.
    for base, vats in (("32", {"23": 22, "24": 9.5, "24b": 5}), ("32a", {"23a": 22, "24a": 9.5, "24c": 5}),
                       ("31", {"25": 22, "25a": 9.5, "25b": 5})):
        if base == "31" and not atypical:
            continue          # for a regular taxpayer 31 also holds ordinary domestic purchases
        vat_total = sum(values[v] for v in vats)
        if values[base] and not vat_total:
            warnings.append(f"Field {base} has a base of {values[base]:.2f} but no VAT in {', '.join(vats)}. "
                            f"Check that the reverse-charge tax was used (exempt cases, e.g. '-EX' suppliers, are fine).")
        if vat_total and vat_total > values[base] * 0.22 + 1:
            warnings.append(f"VAT in {', '.join(vats)} ({vat_total:.2f}) is more than 22 % of base {base} "
                            f"({values[base]:.2f}). Check the taxes.")
    return VatReport(period, values, rounded, f51, f52, lines, warnings)


def to_xml(r: VatReport, cfg: dict):
    root, body = envelope(NS, cfg, attachment_list=False)
    d = sub(body, NS, "DDV-O")
    for k in ("n_ddv", "v_ddv", "z_ddv"):
        sub(d, NS, k, RATES[k])
    start, end = period_bounds(r.period)
    sub(d, NS, "taxPeriodStart", start)
    sub(d, NS, "taxPeriodEnd", end)
    sub(d, NS, "selfReport", False)
    sub(d, NS, "depositAfterDeadline", False)
    c = cfg.get("contact", {})
    if c.get("name"):
        sub(d, NS, "contactPersonFullName", c["name"])
    if c.get("phone"):
        sub(d, NS, "contactPersonPhoneNumber", c["phone"])
    sub(d, NS, "f03", False)        # "I calculate a deduction proportion" – no
    sub(d, NS, "f04", False)        # "I request a refund of the excess" – no (an atypical taxpayer has no excess)
    for f in FIELDS:
        sub(d, NS, f"f{f}", r.rounded[f])
    sub(d, NS, "f51", f"{r.f51:.2f}")
    sub(d, NS, "f52", f"{r.f52:.2f}")
    return root


def save(r: VatReport, cfg: dict) -> dict:
    xml = write_xml(to_xml(r, cfg), "DDV_O_11.xsd", REPORTS / r.period / f"DDV-O_{r.period}.xml")
    summary = [["Field", "Description", "Amount (Odoo)", "Filed (EUR)"]]
    summary += [[f, FIELDS[f], r.values[f], r.rounded[f]] for f in FIELDS]
    summary += [["51", "VAT liability", None, r.f51], ["52", "VAT excess", None, r.f52]]
    detail = [["Field", "Entry", "Date", "Partner", "Label", "Amount"]]
    detail += [[f, l.move, l.date, l.partner, l.label, l.amount] for f in FIELDS for l in r.lines.get(f, [])]
    sheets = {"DDV-O": summary, "Entries": detail}
    if r.warnings:
        sheets["Warnings"] = [["Warning"]] + [[w] for w in r.warnings]
    xlsx = write_xlsx(REPORTS / r.period / f"DDV-O_{r.period}.xlsx", sheets)
    return {"xml": str(xml), "xlsx": str(xlsx)}
