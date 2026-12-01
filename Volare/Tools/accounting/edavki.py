"""eDavki XML: the common envelope, validation against the official FURS schemas, and output files.

Schemas in Tools/schemas/ are the official files from https://edavki.durs.si/Documents/Schemas/
(DDV_O_11.xsd, VIES_KP_6.xsd, EDP-Common-1.xsd).
"""
from __future__ import annotations

import calendar
import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .base import PROJECT

SCHEMAS = PROJECT / "schemas"
REPORTS = PROJECT.parent / "artifacts"        # Volare/artifacts/<YYYY-MM>/ (not in git: contains financial data)
EDP = "http://edavki.durs.si/Documents/Schemas/EDP-Common-1.xsd"


def period_bounds(period: str) -> tuple[str, str]:
    y, m = map(int, period.split("-"))
    return f"{y}-{m:02d}-01", f"{y}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def whole_euros(x: float | Decimal) -> int:
    """FURS forms use whole euros; round half up (0.50 → 1)."""
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def envelope(ns: str, cfg: dict, attachment_list: bool, by_vat_number: bool = False) -> tuple[ET.Element, ET.Element]:
    """Envelope → Header/taxpayer, (AttachmentList), Signatures, body/bodyContent. Returns (root, body).

    by_vat_number: identify the taxpayer by VAT ID ("SI" + tax number) instead of the tax number. eDavki's own RP-O
    (VIES_KP) export does this, and importing an RP-O with <taxNumber> fails with "Failed to enable constraints"
    although both pass the XSD. DDV-O uses <taxNumber>.
    """
    ET.register_namespace("", ns)
    ET.register_namespace("edp", EDP)
    c = cfg["company"]
    if str(c.get("tax_number", "")) in ("", "12345678"):
        raise RuntimeError("Set Volare's tax number in config.toml ([company] tax_number) before making eDavki XML.")
    root = ET.Element(f"{{{ns}}}Envelope")
    header = ET.SubElement(root, f"{{{EDP}}}Header")
    tp = ET.SubElement(header, f"{{{EDP}}}taxpayer")
    if by_vat_number:
        ET.SubElement(tp, f"{{{EDP}}}vatNumber").text = f"SI{c['tax_number']}"
    else:
        ET.SubElement(tp, f"{{{EDP}}}taxNumber").text = str(c["tax_number"])
    ET.SubElement(tp, f"{{{EDP}}}taxpayerType").text = c.get("taxpayer_type", "PO")
    if attachment_list:
        ET.SubElement(root, f"{{{EDP}}}AttachmentList")
    ET.SubElement(root, f"{{{EDP}}}Signatures")
    body = ET.SubElement(root, f"{{{ns}}}body")
    ET.SubElement(body, f"{{{EDP}}}bodyContent")
    return root, body


def sub(parent: ET.Element, ns: str, name: str, value=None) -> ET.Element:
    el = ET.SubElement(parent, f"{{{ns}}}{name}")
    if value is not None:
        el.text = str(value).lower() if isinstance(value, bool) else str(value)
    return el


def write_xml(root: ET.Element, schema: str, path: Path) -> Path:
    """Validate against the official XSD, then write. Raises if the XML doesn't match the schema."""
    import xmlschema
    ET.indent(root)
    xml = ET.tostring(root, encoding="unicode", xml_declaration=False)
    xml = '<?xml version="1.0" encoding="utf-8"?>\n' + xml + "\n"
    xmlschema.XMLSchema(str(SCHEMAS / schema)).validate(xml)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8")
    return path


def write_xlsx(path: Path, sheets: dict[str, list[list]]) -> Path:
    """One sheet per key; the first row of each is the header."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name[:31])
        for r in rows:
            ws.append(r)
        if rows:
            for cell in ws[1]:
                cell.font = Font(bold=True)
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(
                    60, max(10, *(len(str(c.value or "")) + 2 for c in col)))
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
