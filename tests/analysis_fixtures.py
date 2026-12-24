"""Synthetic inventory records for analysis tests. No real corpus, no model."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

BASE = datetime(2001, 1, 1, 9, 0, tzinfo=timezone.utc)


def record(
    path: str,
    *,
    sender: str = "alice@example.com",
    to: tuple[str, ...] = ("bob@example.com",),
    cc: tuple[str, ...] = (),
    subject: str = "Status",
    body: str = "Some text.",
    when: datetime | None = BASE,
    date_status: str | None = None,
    date_raw: str | None = None,
    message_id: str | None = None,
    duplicate_of: str | None = None,
) -> dict:
    """An inventory record shaped like ingest.py output."""
    status = date_status or ("ok" if when else "missing")
    iso = when.isoformat() if when and status == "ok" else None
    return {
        "path": path,
        "mailbox": path.split("/", 1)[0],
        "parser_version": 3,
        "sha256": hashlib.sha256(f"{path}|{subject}|{body}|{iso}".encode()).hexdigest(),
        "message_id": message_id or f"<{path}@test>",
        "date": iso,
        "date_raw": date_raw if date_raw is not None else (iso if iso else None),
        "date_status": status,
        "date_utc": iso,
        "from": [sender],
        "to": list(to),
        "cc": list(cc),
        "subject": subject,
        "body": body,
        "own_text": body,
        "body_chars": len(body),
        "x_from": sender.split("@")[0].title(),
        "x_folder": "Inbox",
        "x_origin": None,
        "content_key": None,
        "oversized": False,
        "duplicate": duplicate_of is not None,
        "duplicate_of": duplicate_of,
        "copies": 1,
    }


def days(n: float) -> timedelta:
    return timedelta(days=n)
