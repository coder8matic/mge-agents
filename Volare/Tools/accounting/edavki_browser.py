"""Drive eDavki in the user's own Chrome so the agent can import DDV-O / RP-O XML.

The user logs in (digital certificate) and signs/submits; this module never does either.
Chrome runs as a normal, visible window with its own profile (Volare/.edavki-chrome, not in git) and a local
DevTools port; each command connects, does one small step and disconnects, leaving the window open.

Commands (python -m accounting edavki <cmd>):
  open                 start Chrome on eDavki (the user then logs in with the certificate)
  page                 URL, title, visible text and a numbered list of buttons/links/inputs
  click N | --text T   click element N from `page` (or the first one with text T)
  select N VALUE       choose an option in a <select>
  fill N VALUE | --text T VALUE   type VALUE into input N (or the first input whose name contains T)
  upload FILE [N]      attach FILE to file input N (default: the first file input on the page)
  shot                 save a screenshot and print its path
Clicking anything that signs or submits is refused: that step is always the user's.
"""
from __future__ import annotations

import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from .base import PROJECT

URL = "https://edavki.durs.si/"
PORT = 9333
PROFILE = PROJECT.parent / ".edavki-chrome"            # Volare/.edavki-chrome
SHOTS = PROJECT.parent / "artifacts" / "edavki-screens"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# Never click these – signing and submitting are done by the user.
# "Uvoz evidenc" (the button on Send_KirKpr.aspx) files the VAT records at once – no signing step – so it's the
# user's click too. Navigate to that page by URL, not by clicking the menu link of the same name.
FORBIDDEN = re.compile(r"podpi|pošlji|poslji|oddaj|sign|submit|send|^\s*uvoz evidenc\s*$", re.I)

_LIST_JS = r"""
(start) => {
  const sel = 'a[href], button, input, select, textarea, [role=button], [onclick]';
  const out = [];
  let i = start;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || st.visibility === 'hidden' || st.display === 'none') continue;
    if (el.type === 'hidden') continue;
    el.setAttribute('data-agent-idx', String(i));
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || el.title || el.name || '')
      .trim().replace(/\s+/g, ' ').slice(0, 80);
    out.push({i, tag: el.tagName.toLowerCase(), type: el.type || '', text,
              href: el.getAttribute('href') || '', disabled: !!el.disabled});
    i++;
  }
  return out;
}
"""


def _port_open() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def open_browser() -> str:
    if _port_open():
        return "Chrome for eDavki is already running – use that window."
    if not Path(CHROME).exists():
        raise RuntimeError(f"Google Chrome not found at {CHROME}")
    PROFILE.mkdir(parents=True, exist_ok=True)
    # Start through macOS `open` so launchd owns Chrome: a child of the agent's shell gets killed when the agent's
    # command/turn ends (seen as "Crashed" in the profile), which closed eDavki under the user.
    subprocess.run(["open", "-na", str(Path(CHROME).parents[2]), "--args", f"--remote-debugging-port={PORT}",
                    f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check", URL],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        if _port_open():
            return ("Chrome opened on eDavki. Log in with your digital certificate "
                    "(Chrome asks you to pick it), then tell the agent.")
        time.sleep(0.25)
    raise RuntimeError("Chrome started but its DevTools port didn't open.")


class _Session:
    def __enter__(self):
        if not _port_open():
            raise RuntimeError("Chrome for eDavki isn't running – run `edavki open` first.")
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        pages = [p for c in self.browser.contexts for p in c.pages]
        if not pages:
            raise RuntimeError("No open tab in the eDavki Chrome window.")
        for p in pages:                        # eDavki help pop-ups: close them, they only get in the way
            if "/Help/" in p.url and len(pages) > 1:
                p.close()
        pages = [p for p in pages if not p.is_closed()]
        edavki = [p for p in pages if "durs.si" in p.url or "gov.si" in p.url]
        self.page = (edavki or pages)[-1]
        return self

    def __exit__(self, *exc):
        self._pw.stop()          # disconnects only; the Chrome window stays open


def _elements(page) -> list[tuple[object, dict]]:
    """Visible interactive elements in all frames, numbered across frames."""
    found = []
    for frame in page.frames:
        try:
            items = frame.evaluate(_LIST_JS, len(found))
        except Exception:
            continue
        found += [(frame, it) for it in items]
    return found


def _find(page, index: int | None, text: str | None):
    for frame, it in _elements(page):
        if (index is not None and it["i"] == index) or \
           (text is not None and text.lower() in it["text"].lower()):
            return frame, it
    raise RuntimeError(f"No element {'#' + str(index) if index is not None else repr(text)} – run `edavki page`.")


def page_info(max_text: int = 6000) -> str:
    with _Session() as s:
        p = s.page
        p.wait_for_load_state("domcontentloaded")
        lines = [f"URL: {p.url}", f"Title: {p.title()}", "", "--- elements ---"]
        for _, it in _elements(p):
            extra = f" href={it['href'][:60]}" if it["href"] and it["href"] != "#" else ""
            dis = " (disabled)" if it["disabled"] else ""
            kind = f"{it['tag']}{'/' + it['type'] if it['type'] else ''}"
            lines.append(f"[{it['i']}] {kind} {it['text']!r}{extra}{dis}")
        text = p.inner_text("body")
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        lines += ["", "--- text ---", text[:max_text] + (" …" if len(text) > max_text else "")]
        return "\n".join(lines)


RECORDS_FILING = re.compile(r"^\s*uvoz evidenc\s*$", re.I)


def click(index: int | None = None, text: str | None = None, file_records: bool = False) -> str:
    """file_records=True allows exactly one forbidden button – "Uvoz evidenc" on the records import page – and only
    when the user said yes to filing the VAT records in this run. Signing/submitting stays refused."""
    with _Session() as s:
        frame, it = _find(s.page, index, text)
        allowed = file_records and RECORDS_FILING.search(it["text"]) and "Send_KirKpr" in s.page.url
        if FORBIDDEN.search(it["text"]) and not allowed:
            raise RuntimeError(f"Refused: {it['text']!r} signs or submits – that step is the user's.")
        frame.locator(f"[data-agent-idx='{it['i']}']").click()
        s.page.wait_for_load_state("domcontentloaded")
        time.sleep(1)
        return f"Clicked [{it['i']}] {it['text']!r}. Now at {s.page.url}"


def select(index: int, value: str) -> str:
    with _Session() as s:
        frame, it = _find(s.page, index, None)
        loc = frame.locator(f"[data-agent-idx='{index}']")
        try:
            loc.select_option(label=value)
        except Exception:
            loc.select_option(value=value)
        return f"Selected {value!r} in [{index}]."


def fill(index: int | None, value: str, text: str | None = None) -> str:
    with _Session() as s:
        frame, it = _find(s.page, index, text)
        loc = frame.locator(f"[data-agent-idx='{it['i']}']")
        loc.fill(value)
        loc.dispatch_event("change")
        loc.blur()
        return f"Filled [{it['i']}] {it['text']!r} with {value!r}."


def upload(file: str, index: int | None = None) -> str:
    path = Path(file).resolve()
    if not path.exists():
        raise RuntimeError(f"File not found: {path}")
    with _Session() as s:
        if index is not None:
            frame, it = _find(s.page, index, None)
            frame.locator(f"[data-agent-idx='{index}']").set_input_files(str(path))
            return f"Attached {path.name} to [{index}]."
        for frame in s.page.frames:
            inputs = frame.locator("input[type=file]")
            if inputs.count():
                inputs.first.set_input_files(str(path))
                return f"Attached {path.name} to the first file input."
        raise RuntimeError("No file input on this page – run `edavki page` and find the import button.")


def screenshot() -> str:
    with _Session() as s:
        SHOTS.mkdir(parents=True, exist_ok=True)
        out = SHOTS / f"edavki-{time.strftime('%Y%m%d-%H%M%S')}.png"
        s.page.screenshot(path=str(out), full_page=True)
        return str(out)


# ── Read-only status of one taxpayer in eDavki ──

BASE = "https://edavki.durs.si/EdavkiPortal/PersonalPortal"


def _rows(page) -> list[list[str]]:
    out = []
    for r in page.locator("tr").all():
        cells = [c.strip().replace("\n", " ") for c in r.inner_text().split("\t") if c.strip()]
        if cells:
            out.append(cells)
    return out


def status(tax_number: str, period: str) -> dict:
    """What eDavki shows for the taxpayer: obligations (Pregled oddaje), VAT records sent, drafts, filed documents.
    Selects the taxpayer first. Read-only, but it navigates the eDavki window."""
    y, m = period.split("-")
    with _Session() as s:
        p = s.page
        p.goto(f"{BASE}/Pages/Logout/DeputyList.aspx"); p.wait_for_load_state("domcontentloaded")
        rows = p.locator("tr").filter(has_text=tax_number)
        own = rows.filter(has_text="dejavnost")             # prefer the business over the private person
        target = own if own.count() else rows
        if target.count():
            target.first.locator("a").first.click()
            p.wait_for_load_state("domcontentloaded"); time.sleep(1)
        body = p.inner_text("body")
        if f"/ {tax_number} /" not in body:
            raise RuntimeError(f"Couldn't select taxpayer {tax_number} – is the user logged in?")

        obligations = {}
        for label, key in (("DDV-O-Obrazec", "DDV-O"), ("DDV-Evidenci-Evidenci", "DDV-Evidenci")):
            p.goto(f"{BASE}/CommonPages/Documents/Overview.aspx"); p.wait_for_load_state("domcontentloaded")
            p.get_by_text(label).first.click(); p.wait_for_load_state("domcontentloaded"); time.sleep(1)
            mine = [r for r in _rows(p) if r and r[0] == tax_number]
            obligations[key] = [" | ".join(r[1:]) for r in mine] or ["(no line)"]

        # The list only fills when opened through the link (a postback), not by its URL.
        p.goto(f"{BASE}/CommonPages/Documents/Vpogledi.aspx?formType=DDV_Evidenci")
        p.wait_for_load_state("domcontentloaded")
        p.get_by_text("Poslani evidenci obračunanega DDV in odbitka DDV").first.click()
        p.wait_for_load_state("domcontentloaded")
        try:                                                   # the list arrives a moment after the page
            p.get_by_text(re.compile(r"KR-\d+-\d+")).first.wait_for(timeout=15000)
        except Exception:
            pass                                               # nothing sent yet
        want = f"1.{int(m)}.{y} -"
        records = [" | ".join(x.strip() for x in line.split("\t") if x.strip())
                   for line in p.inner_text("body").splitlines()
                   if re.search(r"KR-\d+-\d+", line) and want in line]

        p.goto(f"{BASE}/Pages/Documents/ListWorking.aspx"); p.wait_for_load_state("domcontentloaded"); time.sleep(1)
        drafts = [" | ".join(r[:3]) for r in _rows(p) if re.match(r"\d+\. \d+\. \d{4}", r[0])]

        p.goto(f"{BASE}/Pages/Documents/ListPosted.aspx?Asynch=0"); p.wait_for_load_state("domcontentloaded")
        time.sleep(1)
        start = f"01. {['januar','februar','marec','april','maj','junij','julij','avgust','september','oktober','november','december'][int(m)-1]} {y}"
        filed = [" | ".join(r[:5]) for r in _rows(p) if any(c.startswith("EDP-") for c in r) and
                 (f"{y}{m}" in " ".join(r) or start in " ".join(r))]
        return {"taxpayer": tax_number, "period": period, "obligations": obligations,
                "records_sent": records, "drafts": drafts, "filed": filed}
