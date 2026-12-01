"""Google login (OAuth, tokens in Keychain), Gmail (read-only) and Drive."""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaInMemoryUpload

from .base import TZ, log, save_secret, secret, secret_or_none

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER = "application/vnd.google-apps.folder"
CLIENT_SECRET = "google_odjemalec"   # Keychain name kept for compatibility (existing stored client)


def _token_key(account: str) -> str:
    return f"google_zeton:{account}"   # Keychain name kept for compatibility (existing stored tokens)


def login(account: str, scopes: list[str]) -> None:
    """Open the browser to log in to Google and store the token in Keychain."""
    client = json.loads(secret(CLIENT_SECRET))
    flow = InstalledAppFlow.from_client_config(client, scopes)
    cred = flow.run_local_server(port=0, login_hint=account, prompt="consent",
                                 authorization_prompt_message="Opening the browser to log in: {url}")
    # Check that the user logged in with the right account.
    if scopes == GMAIL_SCOPES:
        actual = build("gmail", "v1", credentials=cred, cache_discovery=False).users().getProfile(
            userId="me").execute()["emailAddress"]
    else:
        actual = build("drive", "v3", credentials=cred, cache_discovery=False).about().get(
            fields="user(emailAddress)").execute()["user"]["emailAddress"]
    if actual.lower() != account.lower():
        raise RuntimeError(f"You logged in as {actual}, expected {account}. Try again.")
    save_secret(_token_key(account), cred.to_json())
    log.info("Login OK: %s", account)


def _credentials(account: str, scopes: list[str]) -> Credentials:
    raw = secret_or_none(_token_key(account))
    if not raw:
        raise RuntimeError(f"Not logged in for {account}. Run: python -m accounting login {account}")
    cred = Credentials.from_authorized_user_info(json.loads(raw), scopes)
    if not cred.valid:
        cred.refresh(Request())
        save_secret(_token_key(account), cred.to_json())
    return cred


# ── Gmail ──

@dataclass
class Attachment:
    name: str
    mime: str
    att_id: str | None
    data: bytes | None = None


@dataclass
class Message:
    account: str
    id: str
    sender: str
    to: str
    subject: str
    date: datetime
    text: str
    attachments: list[Attachment] = field(default_factory=list)

    @property
    def link(self) -> str:
        return f"https://mail.google.com/mail/u/{self.account}/#all/{self.id}"


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Gmail:
    def __init__(self, account: str):
        self.account = account
        self.svc = build("gmail", "v1", credentials=_credentials(account, GMAIL_SCOPES), cache_discovery=False)

    def search(self, q: str, limit: int = 500) -> list[str]:
        ids, token = [], None
        while len(ids) < limit:
            r = self.svc.users().messages().list(userId="me", q=q, pageToken=token, maxResults=100).execute()
            ids += [m["id"] for m in r.get("messages", [])]
            token = r.get("nextPageToken")
            if not token:
                break
        return ids[:limit]

    def read(self, msg_id: str) -> Message:
        m = self.svc.users().messages().get(userId="me", id=msg_id, format="full").execute()
        headers = {h["name"].lower(): h["value"] for h in m["payload"].get("headers", [])}
        attachments, text, html = [], [], []

        def walk(part):
            name = part.get("filename") or ""
            body = part.get("body", {})
            if name:
                attachments.append(Attachment(name, part.get("mimeType", ""), body.get("attachmentId"),
                                              _b64(body["data"]) if body.get("data") else None))
            elif part.get("mimeType") == "text/plain" and body.get("data"):
                text.append(_b64(body["data"]).decode("utf-8", "replace"))
            elif part.get("mimeType") == "text/html" and body.get("data"):
                html.append(_b64(body["data"]).decode("utf-8", "replace"))
            for p in part.get("parts", []) or []:
                walk(p)

        walk(m["payload"])
        plain = "\n".join(text) or re.sub(r"<[^>]+>", " ", "\n".join(html))
        return Message(
            account=self.account, id=msg_id, sender=headers.get("from", ""), to=headers.get("to", ""),
            subject=headers.get("subject", ""),
            date=datetime.fromtimestamp(int(m["internalDate"]) / 1000, TZ),
            text=re.sub(r"\s+\n", "\n", plain)[:4000], attachments=attachments,
        )

    def content(self, msg_id: str, a: Attachment) -> bytes:
        if a.data is None:
            r = self.svc.users().messages().attachments().get(userId="me", messageId=msg_id, id=a.att_id).execute()
            a.data = _b64(r["data"])
        return a.data


# ── Drive ──

def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class Drive:
    def __init__(self, account: str):
        self.svc = build("drive", "v3", credentials=_credentials(account, DRIVE_SCOPES), cache_discovery=False)

    def _list(self, q: str, fields: str = "id,name,description,webViewLink,mimeType") -> list[dict]:
        out, token = [], None
        while True:
            r = self.svc.files().list(q=q, fields=f"nextPageToken,files({fields})", pageToken=token,
                                      supportsAllDrives=True, includeItemsFromAllDrives=True,
                                      pageSize=200).execute()
            out += r.get("files", [])
            token = r.get("nextPageToken")
            if not token:
                return out

    def children(self, parent: str, folders_only: bool = False) -> list[dict]:
        q = f"'{parent}' in parents and trashed=false"
        q += f" and mimeType='{FOLDER}'" if folders_only else f" and mimeType!='{FOLDER}'"
        return self._list(q)

    def find(self, parent: str, name: str, folder: bool = False) -> dict | None:
        q = f"'{parent}' in parents and name='{_q(name)}' and trashed=false"
        q += f" and mimeType{'=' if folder else '!='}'{FOLDER}'"
        r = self._list(q)
        return r[0] if r else None

    def folder(self, parent: str, name: str) -> str:
        f = self.find(parent, name, folder=True)
        if f:
            return f["id"]
        return self.svc.files().create(body={"name": name, "mimeType": FOLDER, "parents": [parent]},
                                       fields="id", supportsAllDrives=True).execute()["id"]

    def upload(self, parent: str, name: str, content: bytes, mime: str, description: str = "") -> str:
        media = MediaInMemoryUpload(content, mimetype=mime, resumable=False)
        return self.svc.files().create(body={"name": name, "parents": [parent], "description": description[:4000]},
                                       media_body=media, fields="id", supportsAllDrives=True).execute()["id"]

    def update(self, file_id: str, content: bytes, mime: str) -> None:
        media = MediaInMemoryUpload(content, mimetype=mime, resumable=False)
        self.svc.files().update(fileId=file_id, media_body=media, supportsAllDrives=True).execute()

    def check_access(self, file_id: str) -> str:
        return self.svc.files().get(fileId=file_id, fields="name", supportsAllDrives=True).execute()["name"]
