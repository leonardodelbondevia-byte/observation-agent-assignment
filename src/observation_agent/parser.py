from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path

# Bump whenever the shape or meaning of a parsed record changes, so cached
# records produced by an older parser are re-parsed instead of reused.
PARSER_VERSION = 3

# Start of a quoted or forwarded message inside a body (Outlook and Lotus Notes).
QUOTE_MARKER = re.compile(
    r"^[ \t>]*(?:-{2,}\s*Original Message\s*-{2,}"
    r"|-{5,}\s*Forwarded by\b)",
    re.IGNORECASE | re.MULTILINE,
)


def extract_addresses(value: str | None) -> list[str]:
    if not value:
        return []

    return [
        address.lower()
        for _, address in getaddresses([value])
        if address
    ]


def _to_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError, IndexError):
        return None


def parse_date(value: str | None) -> str | None:
    parsed = _to_datetime(value)
    return parsed.isoformat() if parsed else None


def parse_date_fields(value: str | None) -> dict:
    """Date as written, as parsed, and in UTC, plus why it may be missing."""
    raw = str(value).strip() if value is not None else ""
    parsed = _to_datetime(raw)

    if not raw:
        status = "missing"
    elif parsed is None:
        status = "invalid"
    else:
        status = "ok"

    has_zone = parsed is not None and parsed.tzinfo is not None
    return {
        "date": parsed.isoformat() if parsed else None,
        "date_raw": raw or None,
        "date_status": status,
        "date_utc": parsed.astimezone(timezone.utc).isoformat() if has_zone else None,
    }


def split_own_text(body: str) -> str:
    """The part of the body the sender wrote, before any quoted/forwarded chain."""
    match = QUOTE_MARKER.search(body)
    return (body[: match.start()] if match else body).strip()


def extract_body(message) -> str:
    parts = []

    if message.is_multipart():
        for part in message.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if part.get_content_disposition() == "attachment":
                continue
            if part.get_content_type() == "text/plain":
                try:
                    parts.append(part.get_content())
                except (LookupError, UnicodeDecodeError, ValueError):
                    payload = part.get_payload(decode=True)
                    if payload:
                        parts.append(payload.decode("utf-8", errors="replace"))
    else:
        try:
            content = message.get_content()
            if isinstance(content, str):
                parts.append(content)
        except (LookupError, UnicodeDecodeError, ValueError):
            payload = message.get_payload(decode=True)
            if payload:
                parts.append(payload.decode("utf-8", errors="replace"))

    return "\n".join(parts).strip()


def parse_message(raw: bytes) -> dict:
    """Parse one raw email. The caller owns the record's path."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    body = extract_body(message)

    return {
        "parser_version": PARSER_VERSION,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "message_id": str(message.get("Message-ID", "")).strip() or None,
        **parse_date_fields(message.get("Date")),
        "from": extract_addresses(message.get("From")),
        "to": extract_addresses(message.get("To")),
        "cc": extract_addresses(message.get("Cc")),
        "subject": str(message.get("Subject", "")).strip(),
        "body": body,
        "own_text": split_own_text(body),
        "body_chars": len(body),
        "x_from": str(message.get("X-From", "")).strip() or None,
        "x_folder": str(message.get("X-Folder", "")).strip() or None,
        "x_origin": str(message.get("X-Origin", "")).strip() or None,
    }


def parse_email(path: Path) -> dict:
    return parse_message(path.read_bytes())
