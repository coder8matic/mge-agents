"""Gmail -> AI classification -> Drive (and optionally Odoo)."""
from __future__ import annotations

import re
from datetime import date

from .ai import Classifier, Document, decide
from .base import State, clean_name, log
from .google import Drive, Gmail, Message
from .odoo import Odoo

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]

# Document kind in Drive file names – accountant-facing, stays Slovenian
KIND_IN_FILENAME = {"invoice": "", "credit_note": "dobropis", "proforma": "predracun",
                    "payment_receipt": "potrdilo_o_placilu", "reminder": "opomin", "other": "drugo"}


class Folders:
    """Accounting/YYYY/MM-Month/{Invoices (issued), Bills (received), Statements, Other}.
    Existing month folders are found by their 'MM-' prefix."""

    def __init__(self, drive: Drive, cfg: dict):
        self.d, self.n = drive, cfg["drive"]
        self._cache: dict[str, str] = {}

    def month(self, dt: date) -> str:
        key = f"{dt.year}-{dt.month:02d}"
        if key not in self._cache:
            year = self.d.folder(self.n["root_id"], str(dt.year))
            mm = f"{dt.month:02d}-"
            existing = [f for f in self.d.children(year, folders_only=True) if f["name"].startswith(mm)]
            mid = existing[0]["id"] if existing else self.d.folder(year, mm + MONTHS[dt.month - 1])
            for k in ("invoices", "bills", "statements"):
                self.d.folder(mid, self.n[k])
            self._cache[key] = mid
        return self._cache[key]

    def sub(self, dt: date, key: str) -> str:
        return self.d.folder(self.month(dt), self.n[key])

    def existing_sub(self, dt: date, key: str) -> str | None:
        f = self.d.find(self.month(dt), self.n[key], folder=True)
        return f["id"] if f else None


def sender_name(sender: str) -> str:
    m = re.search(r"@([^>\s]+)", sender)
    domain = m.group(1).lower() if m else "unknown"
    domain = re.sub(r"^(mail|email|e|noreply|no-reply)\.", "", domain)
    parts = domain.split(".")
    return parts[-2] if len(parts) >= 2 else domain


def _valid_date(s: str) -> date | None:
    try:
        return date.fromisoformat(s) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or "") else None
    except ValueError:
        return None


def file_name(d: Document | None, m: Message, original: str) -> str:
    if d is None:
        return clean_name(f"{m.date:%Y-%m-%d}_{sender_name(m.sender)}_{original}")
    dt = _valid_date(d.invoice_date) or m.date.date()
    parts = [dt.isoformat(), d.issuer or sender_name(m.sender),
             KIND_IN_FILENAME.get(d.kind, d.kind),
             d.number or original.rsplit(".", 1)[0],
             f"{d.total:.2f}{d.currency}" if d.total else ""]
    return clean_name("_".join(p for p in parts if p))[:120] + ".pdf"


def _description(m: Message, d: Document | None) -> str:
    lines = [f"Source: Gmail {m.account} | From: {m.sender} | Subject: {m.subject}", f"Mail: {m.link}"]
    if d:
        lines += [f"AI: {d.reason}", d.model_dump_json()]   # the last line is read back by close_month
    else:
        lines += ["AI: no result – review by hand"]
    return "\n".join(lines)


def collect(cfg: dict, days: int | None = None, dry_run: bool = False) -> dict:
    days = days or cfg["collect"]["days_back"]
    threshold, limit = cfg["ai"]["threshold"], cfg["ai"]["max_per_run"]
    state = State()
    drive = Drive(cfg["drive"]["account"])
    folders = Folders(drive, cfg)
    ai = Classifier(cfg)
    odoo = None
    if cfg["odoo"].get("upload_bills") and not dry_run:
        try:
            odoo = Odoo(cfg)
        except Exception as e:  # Odoo must not stop the collection
            log.error("Odoo unreachable, bills will not go to Odoo: %s", e)

    counts = {"pdf": 0, "invoice": 0, "attachment": 0, "review": 0, "none": 0, "errors": 0}
    for g in cfg["gmail"]:
        try:
            gm = Gmail(g["account"])
            ids = gm.search(f"{g['query']} newer_than:{days}d")
        except Exception as e:
            log.error("Gmail %s: %s", g["account"], e)
            counts["errors"] += 1
            continue
        log.info("%s: %d emails to check", g["account"], len(ids))
        for mid in ids:
            if state.processed(g["account"], mid):
                continue
            if counts["pdf"] >= limit:
                log.info("Reached the limit of %d PDFs per run – continuing on the next run.", limit)
                break
            try:
                outcome, subject = _process(gm, mid, ai, threshold, drive, folders, cfg, state, odoo, dry_run, counts)
                if not dry_run:
                    state.record(g["account"], mid, outcome, subject)
            except Exception:
                log.exception("Error on email %s/%s (will retry on the next run)", g["account"], mid)
                counts["errors"] += 1
    try:  # bank statements from ~/Downloads
        from .statements import upload_statements
        counts["statements"] = len(upload_statements(cfg, folders, drive, dry_run))
    except Exception:
        log.exception("Error uploading statements")
        counts["errors"] += 1
    log.info("Done: %s", counts)
    return counts


def _process(gm, mid, ai, threshold, drive, folders, cfg, state, odoo, dry_run, counts) -> tuple[str, str]:
    m = gm.read(mid)
    pdfs = [a for a in m.attachments if a.name.lower().endswith(".pdf")]
    xmls = [a for a in m.attachments if a.name.lower().endswith(".xml")]
    if not pdfs:
        return "no_pdf", m.subject

    results = []
    for a in pdfs:
        content = gm.content(mid, a)
        d = ai.analyse(content, a.name, m.sender, m.to, m.subject, m.date.date().isoformat(), m.text)
        decision = decide(d, threshold)
        counts["pdf"] += 1
        counts[decision] += 1
        results.append((a, content, d, decision))

    first_invoice = None  # (folder, name) – XML (eSLOG) attachments go next to it
    for a, content, d, decision in results:
        label = f"{m.account} | {m.subject[:60]} | {a.name} -> {decision}" + (f" ({d.reason})" if d else "")
        if decision == "none":
            log.info("skipped: %s", label)
            continue
        dt = m.date.date()
        if cfg["collect"]["month_by"] == "invoice" and d and _valid_date(d.invoice_date):
            dt = _valid_date(d.invoice_date)
        key = "bills" if decision == "invoice" else "other"
        name = file_name(d, m, a.name)
        if decision == "review":
            name = "PREVERI_" + name   # accountant-facing prefix, stays Slovenian
        if dry_run:
            log.info("[DRY RUN] %s => %s/%s", label, cfg["drive"][key], name)
            continue
        folder = folders.sub(dt, key)
        if drive.find(folder, name):
            log.info("already on Drive: %s", name)
            continue
        fid = drive.upload(folder, name, content, "application/pdf", _description(m, d))
        state.record_file(m.account, mid, a.name, decision, fid, name, d.model_dump() if d else None)
        log.info("uploaded: %s", label)
        if decision == "invoice":
            first_invoice = first_invoice or (folder, name)
            if odoo:
                try:
                    odoo.upload_bill(name, content)
                except Exception as e:
                    log.error("Odoo upload of %s failed: %s", name, e)

    if first_invoice and xmls:
        folder, name = first_invoice
        stem = name[:-4]
        for x in xmls:
            xname = stem + (".xml" if len(xmls) == 1 else "_" + clean_name(x.name))
            if not drive.find(folder, xname):
                drive.upload(folder, xname, gm.content(mid, x), "application/xml", f"eSLOG for {name}")

    outcome = next((o for o in ("invoice", "review", "attachment") if any(x[3] == o for x in results)), "none")
    return outcome, m.subject
