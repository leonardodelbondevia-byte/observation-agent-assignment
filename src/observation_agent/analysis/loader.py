"""Turn the ingestion inventory into the message view every analysis uses.

One analysis message per unique email (the canonical copy of each duplicate
group). Every message keeps the paths of all its copies, so any finding can be
traced to every file it came from.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from observation_agent.analysis import normalize
from observation_agent.parser import QUOTE_MARKER

# Bump whenever per-message features change shape or meaning, so cached
# features from an older version are recomputed.
ANALYSIS_VERSION = 1


PACKAGE_DIR = Path(__file__).resolve().parent.parent


def _source_digest(*names: str) -> str:
    """Digest of source files, named relative to the observation_agent package."""
    digest = hashlib.sha256()
    for name in sorted(names):
        digest.update(name.encode("utf-8") + b"\0" + (PACKAGE_DIR / name).read_bytes())
    return digest.hexdigest()[:12]


# The feature cache key also covers the code that computes features, so an
# edited normalization rule can never be served from a stale cache even if
# nobody remembers to bump ANALYSIS_VERSION.
FEATURE_VERSION = f"{ANALYSIS_VERSION}-{_source_digest('analysis/normalize.py', 'analysis/loader.py', 'parser.py')}"

# A date is an outlier when it falls this far outside the 1st-99th percentile
# range of the corpus's own dates. Derived from the data, not from an assumed era.
OUTLIER_MARGIN = timedelta(days=365)


def read_inventory(path: Path) -> list[dict]:
    """Read the inventory. The file is opened read-only and never modified."""
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


FEATURE_KEYS = (
    "subject_normalized",
    "subject_template",
    "is_reply",
    "is_forward",
    "has_quoted_chain",
    "body_fingerprint",
)


def message_features(record: dict) -> dict:
    """Per-message features that depend only on the record's own content."""
    subject = record.get("subject", "")
    return {
        "subject_normalized": normalize.normalize_subject(subject),
        "subject_template": normalize.subject_template(subject),
        "is_reply": normalize.is_reply(subject),
        "is_forward": normalize.is_forward(subject),
        # The body quotes or forwards an earlier message (Outlook "Original
        # Message" or Lotus Notes "Forwarded by"), whatever the subject says.
        # Lotus Notes forwards often carry no FW: prefix.
        "has_quoted_chain": bool(QUOTE_MARKER.search(record.get("body") or "")),
        "body_fingerprint": normalize.body_fingerprint(record.get("own_text", "")),
    }


def _parse_instant(record: dict) -> tuple[datetime | None, bool]:
    """UTC instant of a record and whether its timezone had to be assumed."""
    if record.get("date_utc"):
        return datetime.fromisoformat(record["date_utc"]), False
    if record.get("date"):
        # No zone in the header: read the wall-clock time as UTC and say so.
        return datetime.fromisoformat(record["date"]).replace(tzinfo=timezone.utc), True
    return None, False


def _percentile(sorted_values: list, fraction: float):
    index = min(len(sorted_values) - 1, max(0, round(fraction * (len(sorted_values) - 1))))
    return sorted_values[index]


def build_messages(records: list[dict], feature_cache: dict[str, dict] | None = None) -> tuple[list[dict], dict]:
    """Return (messages, stats). Messages are sorted by path.

    feature_cache maps path -> a previous message dict; its features are reused
    when the sha256 and analysis version match.
    """
    feature_cache = feature_cache or {}
    valid = [r for r in records if "sha256" in r]
    errors = [r for r in records if "sha256" not in r]

    # A copy whose canonical record is absent (a hand-edited or partial
    # inventory) is analyzed as its own message instead of silently dropped.
    valid_paths = {r["path"] for r in valid}

    def canonical_of(record: dict) -> str:
        target = record.get("duplicate_of")
        return target if record.get("duplicate") and target in valid_paths else record["path"]

    copies: dict[str, list[str]] = {}
    for record in valid:
        copies.setdefault(canonical_of(record), []).append(record["path"])

    canonical_records = sorted((r for r in valid if canonical_of(r) == r["path"]), key=lambda r: r["path"])

    instants = {}
    for record in canonical_records:
        instants[record["path"]] = _parse_instant(record)
    dated = sorted(i for i, _ in instants.values() if i is not None)
    if dated:
        low = _percentile(dated, 0.01) - OUTLIER_MARGIN
        high = _percentile(dated, 0.99) + OUTLIER_MARGIN
    else:
        low = high = None

    messages = []
    reused = 0
    for record in canonical_records:
        cached = feature_cache.get(record["path"])
        if (
            cached
            and cached.get("sha256") == record["sha256"]
            and cached.get("feature_version") == FEATURE_VERSION
        ):
            features = {key: cached[key] for key in FEATURE_KEYS}
            reused += 1
        else:
            features = message_features(record)

        instant, zone_assumed = instants[record["path"]]
        if record["date_status"] != "ok":
            date_quality = record["date_status"]
        elif instant < low or instant > high:
            date_quality = "outlier"
        else:
            date_quality = "ok"

        messages.append(
            {
                "path": record["path"],
                "message_id": record.get("message_id"),
                "sha256": record["sha256"],
                "feature_version": FEATURE_VERSION,
                "mailbox": record["mailbox"],
                "duplicate_paths": sorted(p for p in copies[record["path"]] if p != record["path"]),
                "date_raw": record.get("date_raw"),
                "date_quality": date_quality,
                "timezone_assumed": zone_assumed,
                # Only trustworthy dates are used for ordering and time series.
                "when": instant.isoformat() if date_quality == "ok" else None,
                # Wall-clock time as written by the sender's mail server.
                "when_local": record.get("date") if date_quality == "ok" else None,
                "from": record.get("from", []),
                "x_from": record.get("x_from"),
                "to": record.get("to", []),
                "cc": record.get("cc", []),
                "subject": record.get("subject", ""),
                **features,
                "own_text_chars": len(record.get("own_text") or ""),
                "x_folder": record.get("x_folder"),
            }
        )

    stats = {
        "inventory_records": len(records),
        "inventory_errors": len(errors),
        "unique_messages": len(messages),
        "duplicate_files": len(valid) - len(messages),
        "features_reused": reused,
        "features_computed": len(messages) - reused,
    }
    return messages, stats


def ref(message: dict, compact: bool = False) -> dict:
    """Citation of one message: its file path and Message-ID, plus date and subject.

    compact=True keeps only path and Message-ID, for findings that cite
    thousands of messages; date and subject are in messages.jsonl.
    """
    if compact:
        return {"path": message["path"], "message_id": message["message_id"]}
    return {
        "path": message["path"],
        "message_id": message["message_id"],
        "date": message["when"],
        "subject": message["subject"],
    }


def sort_key(message: dict) -> tuple:
    """Chronological order; undated messages last, ties broken by path."""
    return (message["when"] is None, message["when"] or "", message["path"])
