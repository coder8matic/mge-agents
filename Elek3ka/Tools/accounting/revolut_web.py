"""Revolut Business in the browser (Playwright): statements (business + savings) and the subscription invoice.

No password and no automatic code reading: you log in yourself in the browser window,
and the session is kept in a local profile (only on this Mac, accessible only to your user account).
"""
from __future__ import annotations

import os
from pathlib import Path

# Folder name kept for compatibility (existing browser session)
PROFILE = Path.home() / "Library" / "Application Support" / "elek3ka-accounting" / "revolut-profil"
START = "https://business.revolut.com/statements"


def _browser(p, headless: bool):
    PROFILE.mkdir(parents=True, exist_ok=True)
    os.chmod(PROFILE, 0o700)
    return p.chromium.launch_persistent_context(
        str(PROFILE), channel="chrome", headless=headless, accept_downloads=True,   # real Google Chrome
        viewport={"width": 1400, "height": 900}, locale="en-GB")


def record() -> None:
    """Open the browser and the Playwright Inspector: you log in, then record the clicks for the downloads."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = _browser(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(START)
        print("1) Log in to Revolut in the open window (only you; enter the code by hand).\n"
              "2) In the 'Playwright Inspector' window click Record (red dot).\n"
              "3) Download: business statement PDF + XML, savings statement, subscription invoice.\n"
              "4) Stop, copy the code from the Inspector to ~/Downloads/revolut-recording.py, close the window.")
        page.pause()
        ctx.close()
