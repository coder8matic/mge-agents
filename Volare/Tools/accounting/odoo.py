"""Odoo JSON-2 API (Odoo 19+, /json/2/<model>/<method>), API key from Keychain."""
from __future__ import annotations

import requests

from .base import secret


class Odoo:
    def __init__(self, cfg: dict):
        o = cfg["odoo"]
        self.url = o["url"].rstrip("/") + "/json/2"
        self.lang = o.get("lang")   # product names are searched in this language
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"bearer {secret('odoo')}",
            "User-Agent": "mge-volare",
        })
        if o.get("db"):
            self.session.headers["X-Odoo-Database"] = o["db"]
        self.uid = self.call("res.users", "context_get").get("uid")
        if not self.uid:
            raise RuntimeError("Odoo login failed (check the API key)")

    def call(self, model: str, method: str, **kwargs):
        if self.lang:
            kwargs.setdefault("context", {"lang": self.lang})
        r = self.session.post(f"{self.url}/{model}/{method}", json=kwargs, timeout=120)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.text
            except ValueError:
                msg = r.text
            raise RuntimeError(f"Odoo {model}.{method}: HTTP {r.status_code}: {msg[:300]}")
        return r.json()
