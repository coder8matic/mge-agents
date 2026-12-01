"""VAT records ("Evidenca obračunanega DDV in evidenca odbitka DDV", eDavki DDV_KIR_KPR_1) from Odoo tax tags.

Filed monthly by the DDV-O deadline: eDavki → Dokumenti → Uvoz → "Uvoz evidenc" with a ZIP holding ONE XML file.
That upload IS the filing (no separate signing), so the user clicks it.

One KIR row (issued/output side) and/or one KPR row (received/input side) per Odoo journal entry, built from the
same tax tags as the DDV-O (field → column mapping from FURS DDV_KIR_KPR_Polja.xlsx):
  KIR: 11→P7, 11a→P8, 15→P9, 12→P10 (P11 if triangular, tag ir_11), 13→P12, 14→P13, 21→P14, 22→P15, 22a→P16,
       23→P17, 23a→P18, 24→P19, 24a→P20, 24b→P21, 24c→P22, 25→P23, 25a→P24, 25b→P25, 26→P26
  KPR: 31→P8, 31a→P9, 32→P10, 32a→P11, 34→P12, 35→P13, 33→P14, 41→P18, 42→P19, 42a→P20, 43→P21
Self-assessed VAT on a supplier bill (23a, 25 …) goes to KIR, its base (32a, 31 …) to KPR – same as the DDV-O.
Spec: https://edavki.durs.si/OpenPortal/Dokumenti/DDV_KIR_KPR.zip
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from .edavki import REPORTS, period_bounds, write_xlsx, write_xml
from .odoo import Odoo
from .vat import FIELDS, compute as vat_compute, tagged_lines

NS = "http://edavki.durs.si/Documents/Schemas/DDV_KIR_KPR_1.xsd"
KIR_MAP = {"11": "P7", "11a": "P8", "15": "P9", "12": "P10", "13": "P12", "14": "P13", "21": "P14", "22": "P15",
           "22a": "P16", "23": "P17", "23a": "P18", "24": "P19", "24a": "P20", "24b": "P21", "24c": "P22",
           "25": "P23", "25a": "P24", "25b": "P25", "26": "P26"}
KPR_MAP = {"31": "P8", "31a": "P9", "32": "P10", "32a": "P11", "34": "P12", "35": "P13", "33": "P14",
           "41": "P18", "42": "P19", "42a": "P20", "43": "P21"}
KIR_AMOUNTS = [f"P{i}" for i in range(7, 28)]
KPR_AMOUNTS = [f"P{i}" for i in range(8, 22)]
NACIN = {1: "samoprijava", 2: "vloga za predložitev po roku", 3: "ne bom uporabil instituta samoprijave"}


@dataclass
class Row:
    move: str
    booked: str            # P2 – booking date (Odoo entry date)
    number: str            # P3 – document number (supplier's reference for bills)
    doc_date: str          # P4 (KIR) / P5 (KPR) – document date
    received: str          # KPR P4 – date received (Odoo has none: entry date)
    partner: str           # name and address
    country: str
    vat: str               # VAT ID without country code
    amounts: dict[str, float] = field(default_factory=dict)


@dataclass
class Records:
    period: str
    kir: list[Row]
    kpr: list[Row]
    nacin: int | None
    warnings: list[str] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)


def _partner(odoo: Odoo, ids: set[int]) -> dict[int, dict]:
    if not ids:
        return {}
    rows = odoo.call("res.partner", "read", ids=sorted(ids),
                     fields=["name", "commercial_partner_id", "street", "zip", "city", "country_id", "vat"])
    out = {}
    for p in rows:
        addr = ", ".join(x for x in [p.get("street"), " ".join(filter(None, [p.get("zip"), p.get("city")])),
                                     p["country_id"][1] if p.get("country_id") else None] if x)
        name = p["commercial_partner_id"][1] if p.get("commercial_partner_id") else (p.get("name") or "")
        vat = (p.get("vat") or "").replace(" ", "").upper()
        cc = vat[:2] if vat[:2].isalpha() else ""
        out[p["id"]] = {"name": f"{name}, {addr}" if addr else name, "vat": vat[2:] if cc else vat,
                        "country": "EL" if cc == "GR" else cc}
    return out


def compute(odoo: Odoo, cfg: dict, period: str, nacin: int | None = None) -> Records:
    tag_map, items = tagged_lines(odoo, cfg, period, set(KIR_MAP) | set(KPR_MAP) | {"ir_11"})
    moves = odoo.call("account.move", "read", ids=sorted({i["move_id"][0] for i in items}) if items else [],
                      fields=["name", "ref", "date", "invoice_date", "move_type", "partner_id"]) if items else []
    mv = {m["id"]: m for m in moves}
    partners = _partner(odoo, {m["partner_id"][0] for m in moves if m.get("partner_id")})
    atypical = cfg["vat"].get("atypical", True)

    kir: dict[int, Row] = {}
    kpr: dict[int, Row] = {}
    warnings: list[str] = []

    def row(store: dict[int, Row], m: dict, purchase: bool) -> Row:
        if m["id"] not in store:
            p = partners.get(m["partner_id"][0], {}) if m.get("partner_id") else {}
            number = (m.get("ref") or m["name"]) if purchase else m["name"]
            store[m["id"]] = Row(m["name"], m["date"], number, m.get("invoice_date") or m["date"], m["date"],
                                 p.get("name", ""), p.get("country", ""), p.get("vat", ""))
        return store[m["id"]]

    for it in items:
        m = mv[it["move_id"][0]]
        names = {tag_map[t] for t in it["tax_tag_ids"] if t in tag_map}
        purchase = m["move_type"] in ("in_invoice", "in_refund", "in_receipt")
        for tag in names:
            if tag in KIR_MAP:
                col = "P11" if tag == "12" and "ir_11" in names else KIR_MAP[tag]
                r = row(kir, m, purchase)
                r.amounts[col] = round(r.amounts.get(col, 0.0) - it["balance"], 2)
            elif tag in KPR_MAP:
                if atypical and tag in ("41", "42", "42a", "43"):
                    continue                                   # atypical taxpayer: no deduction (as in DDV-O)
                r = row(kpr, m, purchase)
                r.amounts[KPR_MAP[tag]] = round(r.amounts.get(KPR_MAP[tag], 0.0) + it["balance"], 2)

    for r in list(kir.values()) + list(kpr.values()):
        if not r.partner:
            warnings.append(f"{r.move}: no partner – name/address (P5/P6) will be empty.")
    for r in kpr.values():
        if not r.vat:
            warnings.append(f"{r.move}: supplier has no VAT ID / tax number – KPR P7DS is required. Add it in Odoo.")
    if atypical and kpr:
        warnings.append("KPR (purchases) rows for an atypical taxpayer: check with the accountant whether the "
                        "non-deductible self-assessed VAT also belongs in KPR P17 (not filled by this tool).")

    # Cross-check with the DDV-O built from the same data.
    v = vat_compute(odoo, cfg, period)
    for f, col in KIR_MAP.items():
        tot = sum(r.amounts.get(col, 0) for r in kir.values()) + \
              (sum(r.amounts.get("P11", 0) for r in kir.values()) if f == "12" else 0)
        if abs(tot - v.values.get(f, 0)) > 0.01:
            warnings.append(f"KIR total for DDV-O field {f} is {tot:.2f}, DDV-O has {v.values.get(f, 0):.2f}.")
    return Records(period, sorted(kir.values(), key=lambda r: (r.booked, r.move)),
                   sorted(kpr.values(), key=lambda r: (r.booked, r.move)), nacin, warnings)


def to_xml(rec: Records, cfg: dict) -> ET.Element:
    ET.register_namespace("", NS)
    q = lambda n: f"{{{NS}}}{n}"
    start, end = period_bounds(rec.period)
    mm = start[5:7]
    root = ET.Element(q("DDV_KIR_KPR"))
    g = ET.SubElement(root, q("Glava"))
    vals = [("TaxPayerID", str(cfg["company"]["tax_number"])), ("OBDOBJE_OD", start), ("OBDOBJE_DO", end),
            ("KIR", "true" if rec.kir else "false"), ("KPR", "true" if rec.kpr else "false"),
            ("VRACILO", "false"), ("ODBDELEZ", "false")]
    if rec.nacin:
        vals.append(("NACIN", str(rec.nacin)))
    for k, val in vals:
        ET.SubElement(g, q(k)).text = val

    def amounts(el, r: Row, cols: list[str]):
        for c in cols:
            if r.amounts.get(c):
                ET.SubElement(el, q(c)).text = f"{r.amounts[c]:.2f}"

    if rec.kir:
        lst = ET.SubElement(root, q("Lista_KIR"))
        for i, r in enumerate(rec.kir, 1):
            e = ET.SubElement(lst, q("KIR"))
            for k, val in [("ZAPST", str(i)), ("OBDOBJE", mm + mm), ("P2", r.booked), ("P3", r.number[:250]),
                           ("P4", r.doc_date)]:
                ET.SubElement(e, q(k)).text = val
            if r.partner:
                ET.SubElement(e, q("P5")).text = r.partner[:250]
            if r.country and r.vat:
                ET.SubElement(e, q("P6")).text = r.country
                ET.SubElement(e, q("P6DS")).text = r.vat
            amounts(e, r, KIR_AMOUNTS)
            ET.SubElement(e, q("OBRAVNAVA")).text = "1"
    if rec.kpr:
        lst = ET.SubElement(root, q("Lista_KPR"))
        for i, r in enumerate(rec.kpr, 1):
            e = ET.SubElement(lst, q("KPR"))
            for k, val in [("ZAPST", str(i)), ("OBDOBJE", mm + mm), ("P2", r.booked), ("P3", r.number[:250]),
                           ("P4", r.received), ("P5", r.doc_date), ("P6", (r.partner or "-")[:250])]:
                ET.SubElement(e, q(k)).text = val
            if r.country:
                ET.SubElement(e, q("P7")).text = r.country
            ET.SubElement(e, q("P7DS")).text = r.vat or r.country
            amounts(e, r, KPR_AMOUNTS)
            ET.SubElement(e, q("OBRAVNAVA")).text = "1"
    return root


def save(rec: Records, cfg: dict) -> dict[str, str]:
    folder = REPORTS / rec.period
    xml = write_xml(to_xml(rec, cfg), "DDV_KIR_KPR_1.xsd", folder / f"DDV-Evidenci_{rec.period}.xml")
    zpath = folder / f"DDV-Evidenci_{rec.period}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:     # exactly one file, no __MACOSX
        z.write(xml, xml.name)
    head = ["Entry", "P2 booked", "P3 number", "Document date", "Partner", "Country", "VAT ID"]
    sheets = {
        "KIR (issued)": [head + KIR_AMOUNTS] + [[r.move, r.booked, r.number, r.doc_date, r.partner, r.country,
                                                 r.vat] + [r.amounts.get(c) for c in KIR_AMOUNTS] for r in rec.kir],
        "KPR (received)": [head + KPR_AMOUNTS] + [[r.move, r.booked, r.number, r.doc_date, r.partner, r.country,
                                                   r.vat] + [r.amounts.get(c) for c in KPR_AMOUNTS] for r in rec.kpr],
        "Warnings": [["Warning"]] + [[w] for w in rec.warnings],
    }
    xlsx = write_xlsx(folder / f"DDV-Evidenci_{rec.period}.xlsx", sheets)
    rec.files = {"zip": str(zpath), "xml": str(xml), "xlsx": str(xlsx)}
    return rec.files
