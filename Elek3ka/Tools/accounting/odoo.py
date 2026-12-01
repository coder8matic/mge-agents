"""Odoo JSON-2 API (Odoo 19+, /json/2/<model>/<method>), API key from Keychain."""
from __future__ import annotations

import base64

import requests

from .base import secret

ODOO_SECRET = "odoo-elek3ka"   # Keychain name of the Odoo API key


class Odoo:
    def __init__(self, cfg: dict):
        o = cfg["odoo"]
        self.url = o["url"].rstrip("/") + "/json/2"
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"bearer {secret(ODOO_SECRET)}",
            "X-Odoo-Database": o["db"],
            "User-Agent": "elek3ka-accounting",
        })
        self.uid = self.call("res.users", "context_get").get("uid")
        if not self.uid:
            raise RuntimeError("Odoo login failed (check the API key)")

    def call(self, model: str, method: str, **kwargs):
        r = self.session.post(f"{self.url}/{model}/{method}", json=kwargs, timeout=120)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.text
            except ValueError:
                msg = r.text
            raise RuntimeError(f"Odoo {model}.{method}: HTTP {r.status_code}: {msg[:300]}")
        return r.json()

    def issued_invoices(self, date_from: str, date_to: str) -> list[dict]:
        """Posted customer invoices and credit notes with invoice_date in [date_from, date_to)."""
        return self.call("account.move", "search_read", domain=[
            ["move_type", "in", ["out_invoice", "out_refund"]],
            ["state", "=", "posted"],
            ["invoice_date", ">=", date_from],
            ["invoice_date", "<", date_to],
        ], fields=["name", "partner_id", "invoice_date", "amount_untaxed", "amount_tax",
                   "amount_total", "payment_state", "move_type"], order="name asc")

    def invoice_pdf(self, move_id: int) -> bytes | None:
        # Odoo 19: the official PDF is in invoice_pdf_report_id (an attachment bound to a field; a normal search can't see it)
        m = self.call("account.move", "read", ids=[move_id], fields=["invoice_pdf_report_id"])
        if m and m[0].get("invoice_pdf_report_id"):
            att = self.call("ir.attachment", "read", ids=[m[0]["invoice_pdf_report_id"][0]], fields=["raw"])
        else:
            att = self.call("ir.attachment", "search_read", domain=[
                ["res_model", "=", "account.move"], ["res_id", "=", move_id], ["mimetype", "=", "application/pdf"],
            ], fields=["raw"], order="id desc", limit=1)
        return base64.b64decode(att[0]["raw"]) if att and att[0].get("raw") else None

    def upload_bill(self, name: str, pdf: bytes) -> None:
        """Create a draft vendor bill from a PDF (like 'Upload' in Odoo; triggers OCR/eSLOG import)."""
        journal = self.call("account.journal", "search", domain=[["type", "=", "purchase"]], limit=1)
        att = self.call("ir.attachment", "create", vals_list=[{"name": name, "datas": base64.b64encode(pdf).decode(),
                                                               "mimetype": "application/pdf"}])
        self.call("account.journal", "create_document_from_attachment", ids=journal, attachment_ids=att)
