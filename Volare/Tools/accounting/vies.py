"""RP-O (Rekapitulacijsko poročilo, eDavki form VIES_KP) from Odoo tax tags.

Odoo 19 (l10n_si) tags the 0 % intra-EU sale taxes with "12" plus one RP-O column tag:
rp_a3 goods, rp_a4 goods after customs procedures 42/63, rp_a5 triangular, rp_a6 services, rp_a7 call-off stock.
Some l10n_si versions have no rp_* tags; their EU taxes carry only the book-of-issued-invoices (KIR) column tags
(ir_10a goods, ir_10b customs procedures 42/43, ir_11 triangular, ir_10d services), which are used as a fallback.
Grouping those journal items by customer gives section A. Amounts are whole, non-negative euros (VIES_KP_6.xsd).
Monthly, due by the 20th of the following month, only for months with such supplies (or corrections).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .edavki import REPORTS, envelope, period_bounds, sub, whole_euros, write_xlsx, write_xml
from .odoo import Odoo
from .vat import tagged_lines

NS = "http://edavki.durs.si/Documents/Schemas/VIES_KP_6.xsd"
COLUMNS = {"rp_a3": "A3", "rp_a4": "A4", "rp_a5": "A5", "rp_a6": "A6", "rp_a7": "A7"}
KIR_COLUMNS = {"ir_10a": "A3", "ir_10b": "A4", "ir_11": "A5", "ir_10d": "A6"}   # fallback when no rp_* tag
COLUMN_NAMES = {"A3": "Goods", "A4": "Goods after customs procedures 42/63", "A5": "Triangular supplies",
                "A6": "Services", "A7": "Call-off stock"}
TOTALS = {"A3": "A13", "A4": "A14", "A5": "A15", "A6": "A16", "A7": "A17"}
EU = {"AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "ES", "FI", "FR", "HR", "HU", "IE", "IT", "LT", "LU",
      "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SK", "XI"}       # VIES codes: Greece = EL, Northern Ireland = XI


@dataclass
class Row:
    customer: str
    country: str
    vat: str
    amounts: dict[str, float]                       # column → exact amount
    entries: list[tuple] = field(default_factory=list)

    @property
    def rounded(self) -> dict[str, int]:
        return {c: whole_euros(v) for c, v in self.amounts.items()}


@dataclass
class ViesReport:
    period: str
    rows: list[Row]
    totals: dict[str, int]
    f12: float
    warnings: list[str] = field(default_factory=list)

    @property
    def needed(self) -> bool:
        return bool(self.rows)


def split_vat(vat: str | None, country: str | None) -> tuple[str, str] | None:
    """'ATU12345678' → ('AT', 'U12345678'). Greece 'GR…' → 'EL'."""
    v = re.sub(r"[^A-Za-z0-9]", "", vat or "").upper()
    if len(v) < 4:
        return None
    prefix, rest = v[:2], v[2:]
    if not prefix.isalpha():                   # number without prefix: take the country from the partner
        prefix, rest = (country or "").upper(), v
    prefix = "EL" if prefix == "GR" else prefix
    return (prefix, rest) if prefix in EU and len(rest) <= 12 else None


def compute(odoo: Odoo, cfg: dict, period: str) -> ViesReport:
    tag_map, items = tagged_lines(odoo, cfg, period, set(COLUMNS) | set(KIR_COLUMNS) | {"12"})
    by_partner: dict[int, list[tuple[str, dict]]] = {}
    f12 = 0.0
    no_partner = []
    for it in items:
        names = {tag_map[t] for t in it["tax_tag_ids"] if t in tag_map}
        if "12" in names:
            f12 += -it["balance"]
        cols = {COLUMNS[t] for t in names & set(COLUMNS)}
        if not cols and "12" in names:          # no rp_* tag on this line: use the KIR column tag
            cols = {KIR_COLUMNS[t] for t in names & set(KIR_COLUMNS)}
        for col in cols:
            if not it["partner_id"]:
                no_partner.append(it["move_name"])
                continue
            by_partner.setdefault(it["partner_id"][0], []).append((col, it))

    warnings = [f"Entry {m} has an EU-supply tag but no partner – it is left out." for m in sorted(set(no_partner))]
    rows: list[Row] = []
    if by_partner:
        partners = odoo.call("res.partner", "read", ids=list(by_partner),
                             fields=["commercial_partner_id"])
        commercial = {p["id"]: p["commercial_partner_id"][0] for p in partners}
        companies = {c["id"]: c for c in odoo.call("res.partner", "read", ids=list(set(commercial.values())),
                                                   fields=["name", "vat", "country_code"])}
        grouped: dict[int, Row] = {}
        for pid, entries in by_partner.items():
            c = companies[commercial[pid]]
            row = grouped.get(c["id"])
            if not row:
                vat = split_vat(c.get("vat"), c.get("country_code"))
                if not vat:
                    warnings.append(f"{c['name']}: missing or invalid EU VAT number ({c.get('vat') or 'none'}) – "
                                    f"left out. Fix the VAT number in Odoo; RP-O needs it.")
                    continue
                row = grouped[c["id"]] = Row(c["name"], vat[0], vat[1], {})
            for col, it in entries:
                row.amounts[col] = round(row.amounts.get(col, 0.0) - it["balance"], 2)
                row.entries.append((col, it["move_name"], it["date"], -it["balance"]))
        for row in grouped.values():
            for col, v in list(row.amounts.items()):
                if v < 0:
                    warnings.append(f"{row.customer}: {COLUMN_NAMES[col].lower()} total is negative ({v:.2f}), e.g. a "
                                    f"credit note for an earlier month. RP-O can't hold negatives here: report it as "
                                    f"a correction of that month (section B, new total value) in eDavki. Left out.")
                    del row.amounts[col]
            if any(whole_euros(v) for v in row.amounts.values()):
                rows.append(row)
        rows.sort(key=lambda r: (r.country, r.vat))

    totals = {TOTALS[c]: sum(r.rounded.get(c, 0) for r in rows) for c in COLUMNS.values()}
    # Reconciliation with DDV-O field 12 (FURS: A13+A14+A16+A17 = 12, plus A15 with triangular supplies; ±5 %).
    rp = totals["A13"] + totals["A14"] + totals["A15"] + totals["A16"] + totals["A17"]
    f12_rounded = whole_euros(f12)
    if abs(rp - f12_rounded) > max(1, 0.05 * f12_rounded):
        warnings.append(f"RP-O total {rp} doesn't match DDV-O field 12 ({f12_rounded}). Field 12 also includes EU "
                        f"supplies that aren't on RP-O (e.g. own-goods transfers); otherwise check the taxes.")
    return ViesReport(period, rows, totals, round(f12, 2), warnings)


def to_xml(r: ViesReport, cfg: dict):
    root, body = envelope(NS, cfg, attachment_list=True, by_vat_number=True)
    v = sub(body, NS, "VIES_KP")
    g = sub(v, NS, "General")
    y, m = map(int, r.period.split("-"))
    sub(g, NS, "Year", y)
    sub(g, NS, "Month", m)
    for t in ("A13", "A14", "A15", "A16", "A17"):
        sub(g, NS, t, r.totals[t])
    c = cfg.get("contact", {})
    if c.get("responsible_person"):
        sub(g, NS, "RPO17_ResponsiblePerson", c["responsible_person"])
    if c.get("name"):
        sub(g, NS, "RPO18", c["name"])
    if c.get("phone"):
        sub(g, NS, "RPO19", c["phone"])
    a = sub(v, NS, "A_Current")
    for row in r.rows:
        el = sub(a, NS, "A")
        sub(el, NS, "A1", row.country)
        sub(el, NS, "A2", row.vat)
        for col in ("A3", "A4", "A5", "A6", "A7"):
            if row.rounded.get(col):
                sub(el, NS, col, row.rounded[col])
    for section in ("B_PastCorrections", "C_TransferOfGoods", "D_ReturnOfGoods", "E_Customer",
                    "F_GoodsCorrections", "G_CustomerCorrections"):
        sub(v, NS, section)          # required by the schema; corrections are entered in eDavki by hand
    return root


def save(r: ViesReport, cfg: dict) -> dict:
    xml = write_xml(to_xml(r, cfg), "VIES_KP_6.xsd", REPORTS / r.period / f"RP-O_{r.period}.xml")
    cols = ["A3", "A4", "A5", "A6", "A7"]
    summary = [["Customer", "A1 Country", "A2 VAT number", *[f"{c} {COLUMN_NAMES[c]}" for c in cols]]]
    summary += [[row.customer, row.country, row.vat, *[row.rounded.get(c) for c in cols]] for row in r.rows]
    summary += [["Total", None, None, *[r.totals[TOTALS[c]] for c in cols]]]
    detail = [["Customer", "Column", "Entry", "Date", "Amount"]]
    detail += [[row.customer, col, mv, dt, amt] for row in r.rows for col, mv, dt, amt in row.entries]
    sheets = {"RP-O": summary, "Entries": detail}
    if r.warnings:
        sheets["Warnings"] = [["Warning"]] + [[w] for w in r.warnings]
    xlsx = write_xlsx(REPORTS / r.period / f"RP-O_{r.period}.xlsx", sheets)
    return {"xml": str(xml), "xlsx": str(xlsx)}
