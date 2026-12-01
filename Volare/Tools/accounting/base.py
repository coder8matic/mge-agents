"""Settings, secrets (macOS Keychain), log and run log."""
from __future__ import annotations

import json
import logging
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import keyring

PROJECT = Path(__file__).resolve().parent.parent          # Volare/Tools
TZ = ZoneInfo("Europe/Ljubljana")
KEYCHAIN = "mge-volare"
LOG_FILE = Path.home() / "Library" / "Logs" / "mge-volare.log"
RUNS_LOG = PROJECT.parent / "logs" / "runs.jsonl"         # Volare/logs/runs.jsonl, one line per run

log = logging.getLogger("volare")


def setup_log() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    h = logging.FileHandler(LOG_FILE, encoding="utf-8")
    h.setFormatter(fmt)
    log.addHandler(h)
    log.setLevel(logging.INFO)


def _toml(name: str) -> dict:
    with open(PROJECT / name, "rb") as f:
        return tomllib.load(f)


def settings() -> dict:
    return _toml("config.toml")


def customers() -> list[dict]:
    return _toml("customers.toml").get("customer", [])


# ── Secrets ──

def secret(name: str) -> str:
    v = keyring.get_password(KEYCHAIN, name)
    if not v:
        raise RuntimeError(f"Secret '{name}' is missing from Keychain. Run: python -m accounting set-key {name}")
    return v


def save_secret(name: str, value: str) -> None:
    keyring.set_password(KEYCHAIN, name, value)


# ── Run log ──

RUN: dict = {}   # commands put a short result summary here; it is written with the run


@contextmanager
def run_log(argv: list[str]):
    """Write one JSON line per command run: when, what, how it ended, how long, and the result."""
    entry = {"start": datetime.now(TZ).isoformat(timespec="seconds"), "command": argv, "status": "ok"}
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

