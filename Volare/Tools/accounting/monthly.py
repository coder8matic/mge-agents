"""Monthly invoicing: draft invoices from customers.toml, then posting after approval.

Everything here is deterministic. Nothing is posted by `prepare`; only `post` posts,
and only drafts carrying this period's tag.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

from .odoo import Odoo

# Invoice line text goes to Slovenian customers, so month names stay in Slovenian.
MONTHS_SL = ["januar", "februar", "marec", "april", "maj", "junij",
             "julij", "avgust", "september", "oktober", "november", "december"]

INVOICE_FIELDS = ["id", "name", "partner_id", "invoice_date", "invoice_origin",
                  "amount_untaxed", "amount_total", "currency_id", "state"]


# ── Periods ──

def previous_period(today: date) -> str:
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{y}-{m:02d}"


def shift_period(period: str, months: int) -> str:
    y, m = map(int, period.split("-"))
    i = y * 12 + (m - 1) + months
    return f"{i // 12}-{i % 12 + 1:02d}"


def period_label(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{MONTHS_SL[m - 1]} {y}"


def tag(cfg: dict, period: str) -> str:
    return f"{cfg['invoicing']['tag_prefix']} {period}"


# ── Results ──

@dataclass
class Result:
    customer: str
    status: str            # created | would_create | exists | skipped | error
    amount_untaxed: float | None = None
    invoice: str = ""
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def _one(odoo: Odoo, model: str, name: str, extra: list | None = None) -> tuple[dict | None, str]:
    """Exactly one record with this exact name, or a reason why not."""
    rows = odoo.call(model, "search_read", domain=[["name", "=", name], *(extra or [])],
                     fields=["id", "name"], limit=2)
    if len(rows) == 1:
        return rows[0], ""
    return None, f"{'no' if not rows else 'more than one'} {model} named exactly '{name}'"


def _tagged(odoo: Odoo, invoice_tag: str, partner_id: int | None = None, state: str | None = None) -> list[dict]:
    domain: list = [["move_type", "=", "out_invoice"], ["invoice_origin", "=", invoice_tag],
                    ["state", "!=", "cancel"]]
    if partner_id:
        domain.append(["partner_id", "=", partner_id])
    if state:
        domain.append(["state", "=", state])
    return odoo.call("account.move", "search_read", domain=domain, fields=INVOICE_FIELDS, order="id")


# ── Commands ──

def prepare(odoo: Odoo, cfg: dict, customers: list[dict], period: str, today: date,
            dry_run: bool = False) -> list[Result]:
    inv = cfg["invoicing"]
    this_tag, prev_tag = tag(cfg, period), tag(cfg, shift_period(period, -1))
    label = period_label(period)
    results = []

    for c in customers:
        name = c["partner"]
        try:
            partner, why = _one(odoo, "res.partner", name)
            if not partner:
                results.append(Result(name, "skipped", note=why))
                continue

            # Idempotency: one invoice per customer per period (draft or posted).
            existing = _tagged(odoo, this_tag, partner["id"])
            if existing:
                e = existing[0]
                results.append(Result(name, "exists", e["amount_untaxed"], e["name"] or f"id {e['id']}",
                                      f"already {e['state']}"))
                continue

            lines, missing = [], []
            for item in c["items"]:
                product, why = _one(odoo, "product.product", item["product"], [["sale_ok", "=", True]])
                if not product:
                    missing.append(why)
                    continue
                lines.append([0, 0, {
                    "product_id": product["id"],
                    "quantity": float(item.get("quantity", 1)),
                    "price_unit": float(item["price_unit"]),
                    "name": item.get("description", item["product"]).replace("{period}", label),
                }])
            if missing:
                results.append(Result(name, "skipped", note="; ".join(missing)))
                continue

            amount = round(sum(l[2]["quantity"] * l[2]["price_unit"] for l in lines), 2)
            note = _compare(odoo, prev_tag, partner["id"], amount, inv["anomaly_pct"])

            if dry_run:
                results.append(Result(name, "would_create", amount, note=note))
                continue

            ids = odoo.call("account.move", "create", vals_list=[{
                "move_type": "out_invoice",
                "partner_id": partner["id"],
                "invoice_date": today.isoformat(),
                "invoice_origin": this_tag,
                "invoice_line_ids": lines,
            }])
            new = odoo.call("account.move", "read", ids=ids if isinstance(ids, list) else [ids],
                            fields=INVOICE_FIELDS)[0]
            results.append(Result(name, "created", new["amount_untaxed"], f"draft id {new['id']}", note))
        except Exception as e:   # one bad customer must not stop the others
            results.append(Result(name, "error", note=str(e)[:300]))
    return results


def _compare(odoo: Odoo, prev_tag: str, partner_id: int, amount: float, pct: float) -> str:
    prev = _tagged(odoo, prev_tag, partner_id)
    if not prev:
        return "no previous-month invoice to compare"
    before = sum(p["amount_untaxed"] for p in prev)
    if before and abs(amount - before) / before * 100 > pct:
        return f"ANOMALY: {before:.2f} → {amount:.2f} ({(amount - before) / before * 100:+.0f}%)"
    return ""


def drafts(odoo: Odoo, cfg: dict, period: str) -> list[dict]:
    return _tagged(odoo, tag(cfg, period), state="draft")


def post(odoo: Odoo, cfg: dict, period: str, ids: list[int]) -> list[dict]:
    """Post the given drafts after re-checking they are still this period's tagged drafts."""
    t = tag(cfg, period)
    current = odoo.call("account.move", "read", ids=ids,
                        fields=["id", "state", "move_type", "invoice_origin"])
    bad = [r for r in current
           if r["state"] != "draft" or r["move_type"] != "out_invoice" or r["invoice_origin"] != t]
    if bad or len(current) != len(ids):
        raise RuntimeError(f"Not valid drafts for {t}: {bad or 'records missing'}")
    odoo.call("account.move", "action_post", ids=ids)
    return odoo.call("account.move", "read", ids=ids, fields=["id", "name", "state", "amount_total"])
