"""Settings, secrets (macOS Keychain), state (SQLite), log and run log."""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import subprocess
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import keyring

PROJECT = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("Europe/Ljubljana")
KEYCHAIN = "elek3ka-racuni"   # old name kept: existing secrets are stored under it
DATA_DIR = Path.home() / "Library" / "Application Support" / "elek3ka-accounting"
LOG_FILE = Path.home() / "Library" / "Logs" / "elek3ka-accounting.log"
RUNS_LOG = PROJECT.parent / "logs" / "runs.jsonl"   # Elek3ka/logs/runs.jsonl, one line per run

log = logging.getLogger("accounting")


def setup_log() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for h in (logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.setLevel(logging.INFO)


def settings() -> dict:
    with open(PROJECT / "config.toml", "rb") as f:
        return tomllib.load(f)


# ── Secrets ──

def secret(name: str) -> str:
    v = keyring.get_password(KEYCHAIN, name)
    if not v:
        raise RuntimeError(f"Secret '{name}' is missing from Keychain. Run: python -m accounting set-key {name}")
    return v


def save_secret(name: str, value: str) -> None:
    keyring.set_password(KEYCHAIN, name, value)


def secret_or_none(name: str) -> str | None:
    return keyring.get_password(KEYCHAIN, name)


# ── State ──

class State:
    """Processed emails and uploaded files.
    Table and column names are Slovenian on purpose: kept for compatibility with the existing stanje.sqlite."""

    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DATA_DIR / "stanje.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sporocila (
                racun TEXT, msg_id TEXT, cas TEXT, izid TEXT, zadeva TEXT,
                PRIMARY KEY (racun, msg_id));
            CREATE TABLE IF NOT EXISTS datoteke (
                racun TEXT, msg_id TEXT, priponka TEXT, odlocitev TEXT,
                drive_id TEXT, ime TEXT, ai TEXT, cas TEXT);
            """
        )

    def processed(self, account: str, msg_id: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM sporocila WHERE racun=? AND msg_id=?", (account, msg_id)
        ).fetchone() is not None

    def record(self, account: str, msg_id: str, outcome: str, subject: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO sporocila VALUES (?,?,?,?,?)",
            (account, msg_id, datetime.now(TZ).isoformat(), outcome, subject),
        )
        self.db.commit()

    def record_file(self, account, msg_id, attachment, decision, drive_id, name, ai) -> None:
        self.db.execute(
            "INSERT INTO datoteke VALUES (?,?,?,?,?,?,?,?)",
            (account, msg_id, attachment, decision, drive_id, name,
             json.dumps(ai, ensure_ascii=False) if ai else None, datetime.now(TZ).isoformat()),
        )
        self.db.commit()


# ── Run log ──

RUN: dict = {}   # commands put a short result summary here; it is written with the run


@contextmanager
def run_log(argv: list[str]):
    """Write one JSON line per command run: when, what, who started it, how it ended, how long."""
    scheduled = os.environ.get("XPC_SERVICE_NAME", "").startswith("si.elek3ka.")
    entry = {"start": datetime.now(TZ).isoformat(timespec="seconds"), "command": argv,
             "trigger": "schedule" if scheduled else "manual", "status": "ok"}
    t0 = time.monotonic()
    try:
        yield
    except SystemExit as e:
        if e.code not in (0, None):
            entry.update(status="stopped", message=str(e.code)[:500])
        raise
    except KeyboardInterrupt:
        entry["status"] = "cancelled"
        raise
    except Exception as e:
        entry.update(status="error", error=f"{type(e).__name__}: {e}"[:1000])
        raise
    finally:
        entry["duration_s"] = round(time.monotonic() - t0, 1)
        if RUN:
            entry["result"] = RUN
        try:
            RUNS_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(RUNS_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        except OSError as e:
            log.error("Could not write run log: %s", e)


# ── Helpers ──

def clean_name(s: str) -> str:
    s = re.sub(r'[\/\\:*?"<>|\x00-\x1f]+', "-", str(s))
    return re.sub(r"\s+", "_", s).strip("_")


def notify(title: str, text: str) -> None:
    """macOS notification (never raises)."""
    esc = lambda t: t.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.run(
        ["osascript", "-e", f'display notification "{esc(text)}" with title "{esc(title)}"'],
        check=False, capture_output=True,
    )
