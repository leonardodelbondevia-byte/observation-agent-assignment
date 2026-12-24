"""Append-only, hash-chained audit log of the governance hooks.

One JSON object per line in ``.claude/audit/governance.jsonl``. Every entry
carries the SHA-256 of the previous one, so editing, removing or reordering an
entry breaks the chain. ``.claude/state/audit-head.json`` keeps the sequence
number and hash of the last entry, so cutting the end of the log shows too.

The chain has no key: it makes tampering visible, it does not make it
impossible. Prevention is the job of the guard and of the sandbox.

Entries never hold file content, a full command, or a path inside protected
data (corpus directory names identify people).
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

LOG = Path(".claude/audit/governance.jsonl")
HEAD = Path(".claude/state/audit-head.json")
LOCK = Path(".claude/state/audit.lock")
GENESIS = "0" * 64
FIELDS = frozenset({
    "event", "tool", "decision", "category", "rule", "path", "command", "ticket", "reason", "session",
    "problems", "sha256_before", "sha256_after", "integrity_sha256", "categories_changed", "anchor_updated",
    "audit_reset", "error", "is_interrupt",
})


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def write_atomic(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


@contextlib.contextmanager
def _locked(root: Path):
    path = root / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def entry_hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_head(root: Path) -> dict:
    """The last known entry. A missing head is the start of a new log."""
    try:
        head = json.loads((root / HEAD).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"seq": 0, "hash": GENESIS, "accepted_integrity_sha256": None}
    if not isinstance(head, dict) or not isinstance(head.get("seq"), int) or not isinstance(head.get("hash"), str):
        raise ValueError("audit head is malformed")
    return head


def append(root: Path, **fields) -> dict:
    unknown = set(fields) - FIELDS
    if unknown:
        raise ValueError(f"audit fields not allowed: {sorted(unknown)}")
    with _locked(root):
        head = read_head(root)
        entry = {"seq": head["seq"] + 1, "ts": now(), "prev": head["hash"]}
        entry.update({k: v for k, v in fields.items() if v is not None})
        entry["hash"] = entry_hash(entry)
        path = root / LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        accepted = fields.get("integrity_sha256") or head.get("accepted_integrity_sha256")
        write_atomic(root / HEAD, json.dumps(
            {"seq": entry["seq"], "hash": entry["hash"], "accepted_integrity_sha256": accepted}) + "\n")
        return entry


def verify(root: Path) -> str | None:
    """None if the whole chain holds, otherwise a short reason."""
    with _locked(root):
        try:
            head = read_head(root)
        except ValueError:
            return "head_malformed"
        try:
            lines = (root / LOG).read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return None if head["seq"] == 0 else "log_missing"
        previous, seq, accepted = GENESIS, 0, None
        head_seen = head["seq"] == 0 and not lines
        for line in lines:
            try:
                entry = json.loads(line)
                stored = entry["hash"]
            except (ValueError, KeyError, TypeError):
                return "entry_malformed"
            seq += 1
            if entry.get("seq") != seq or entry.get("prev") != previous or entry_hash(entry) != stored:
                return "chain_broken"
            previous = stored
            accepted = entry.get("integrity_sha256") or accepted
            head_seen = head_seen or (seq == head["seq"] and stored == head["hash"])
        if not head_seen:
            return "log_truncated"
        if accepted != head.get("accepted_integrity_sha256"):
            return "head_mismatch"
        return None


def rotate_broken(root: Path) -> str | None:
    """Set a broken log aside, unchanged, so a new chain can start. Human acceptance only."""
    with _locked(root):
        kept = None
        if (root / LOG).exists():
            kept = f"governance.broken-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.jsonl"
            os.rename(root / LOG, (root / LOG).with_name(kept))
        (root / HEAD).unlink(missing_ok=True)
        return kept
