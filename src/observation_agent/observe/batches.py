"""Split the whole inventory into batch files that one subagent can read.

Every inventory record ends in the coverage list, once: either delivered in a
batch or named as a duplicate of a delivered message. Nothing is truncated: a
long message becomes several parts. Quoted text is left out of a message only
when the same text is delivered elsewhere (its header lines aside), and every
omission is recorded. When in doubt the text is delivered twice.

Boundaries depend on the messages near them, not on a running count, so a
changed message changes its own batch and at most a few after it.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from observation_agent.analysis import normalize
from observation_agent.observe import config
from observation_agent.parser import QUOTE_MARKER

_SPACE = re.compile(r"[\s>]+")
_SUBJECT_LINE = re.compile(r"^[ \t>]*Subject:.*$", re.IGNORECASE | re.MULTILINE)
_HEADER_LINE = re.compile(r"^[ \t>]*(from|sent|to|cc|bcc|date|importance|sensitivity)\s*:|[@/]", re.IGNORECASE)
_HEADER_CHARS = 1_500       # where the header block of a quoted message is looked for
CHECKPOINT = "[[checkpoint {}]]"


class BatchError(ValueError):
    """The inventory cannot be covered in full."""


@dataclass
class Unit:
    """One message, or one part of a long message."""
    path: str
    text: str


@dataclass
class Batch:
    batch_id: str
    text: str
    paths: list[str]
    checkpoints: list[str]
    mailbox: str


@dataclass
class Plan:
    batches: list[Batch]
    coverage: list[dict]
    omissions: list[dict] = field(default_factory=list)


def _digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _flat(text: str) -> str:
    return _SPACE.sub(" ", text).strip().lower()


def quoted_segments(body: str) -> list[str]:
    """The quoted chain of a body, one segment per quoted or forwarded message."""
    starts = [m.start() for m in QUOTE_MARKER.finditer(body)]
    return [body[a:b] for a, b in zip(starts, starts[1:] + [len(body)])]


def segment_content(segment: str) -> str:
    """A quoted segment without its marker and header lines."""
    subject = _SUBJECT_LINE.search(segment, 0, _HEADER_CHARS)
    if subject:
        return segment[subject.end():]
    return segment.partition("\n")[2]


def has_text_before_subject(segment: str) -> bool:
    """Whether the header block may hold a sentence. Address lists do not count; doubt does."""
    subject = _SUBJECT_LINE.search(segment, 0, _HEADER_CHARS)
    lines = segment[:subject.start()].split("\n")[1:] if subject else []
    return any(len(line.strip()) > 40 and not _HEADER_LINE.search(line) and len(re.findall("[,;]", line)) < 3
               for line in lines)


def message_texts(records: list[dict]) -> tuple[dict[str, str], list[dict]]:
    """(text to deliver by path, omitted quoted segments)."""
    own = "\x1f".join(_flat(r.get("own_text") or "") for r in records)
    delivered: set[str] = set()
    texts, omissions = {}, []
    for record in records:
        body = record.get("body") or ""
        segments = quoted_segments(body)
        kept = [record.get("own_text") or ""]
        for index, segment in enumerate(segments):
            content = _flat(segment_content(segment))
            if not content or has_text_before_subject(segment):
                reason = None       # nothing proves that the text is delivered elsewhere
            else:
                reason = ("in_own_text_of_a_message" if content in own
                          else "in_an_earlier_quoted_segment" if content in delivered else None)
            if reason:
                omissions.append({"path": record["path"], "segment": index, "chars": len(segment), "reason": reason})
                continue
            delivered.add(content)
            kept.append(segment.strip())
        texts[record["path"]] = "\n".join(k for k in kept if k)
    return texts, omissions


def wrap(text: str, limit: int = config.LINE_MAX_CHARS) -> str:
    """Break very long lines at a space. Only whitespace is ever changed."""
    out = []
    for line in text.replace("\r", "").split("\n"):
        while len(line) > limit:
            cut = line.rfind(" ", 1, limit)
            if cut < 1:         # no space: break without losing a character
                out.append(line[:limit])
                line = line[limit:]
            else:
                out.append(line[:cut])
                line = line[cut + 1:]
        out.append(line)
    return "\n".join(out)


def split_parts(text: str, limit: int = config.PART_MAX_CHARS) -> list[str]:
    """Parts of at most ``limit`` characters, cut after a line break when there is one."""
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 1, limit) + 1 or limit
        parts.append(text[:cut])
        text = text[cut:]
    return parts + [text]


def _units(record: dict, text: str) -> list[Unit]:
    parts = split_parts(wrap(text))
    date = (record.get("date") or "no date")[:10]
    subject = _SPACE.sub(" ", record.get("subject") or "").strip()[:300]
    units = []
    for number, part in enumerate(parts, 1):
        share = f" | part {number} of {len(parts)}" if len(parts) > 1 else ""
        units.append(Unit(record["path"], f"=== MESSAGE {record['path']} | {date}{share}\nSubject: {subject}\n\n{part}\n\n"))
    return units


def _closes(path: str) -> bool:
    return int(_digest("boundary", path)[:8], 16) % config.BOUNDARY_MODULUS == 0


def _pack(units: list[Unit]) -> list[list[Unit]]:
    groups, current, size = [], [], 0
    room = config.BATCH_MAX_CHARS - 200     # checkpoint lines
    for unit in units:
        if current and size + len(unit.text) > room:
            groups.append(current)
            current, size = [], 0
        current.append(unit)
        size += len(unit.text)
        if size >= config.BATCH_MIN_CHARS and _closes(unit.path):
            groups.append(current)
            current, size = [], 0
    return groups + ([current] if current else [])


def _render(units: list[Unit], mailbox: str, salt: str) -> Batch:
    plain = "".join(u.text for u in units)
    codes = [_digest("checkpoint", str(i), plain)[:6] for i in range(config.CHECKPOINTS)]
    places = {max(1, round(len(units) * (i + 1) / config.CHECKPOINTS)): [] for i in range(config.CHECKPOINTS)}
    for i, code in enumerate(codes):
        places[max(1, round(len(units) * (i + 1) / config.CHECKPOINTS))].append(code)
    out = []
    for number, unit in enumerate(units, 1):
        out.append(unit.text)
        out += [CHECKPOINT.format(code) + "\n" for code in places.get(number, [])]
    text = "".join(out)
    return Batch(f"b-{_digest(str(config.FORMAT_VERSION), salt, text)[:12]}", text,
                 list(dict.fromkeys(u.path for u in units)), codes, mailbox)


def build_plan(records: list[dict], salt: str = "") -> Plan:
    """Batches for every message. ``salt`` identifies the agent instructions."""
    broken = [r for r in records if "sha256" not in r]
    if broken:
        raise BatchError(f"{len(broken)} files could not be parsed; the corpus cannot be covered in full")
    known = {r["path"] for r in records}
    if len(known) != len(records):
        raise BatchError("the inventory lists a path twice")
    unique = sorted((r for r in records if not (r.get("duplicate") and r.get("duplicate_of") in known)),
                    key=lambda r: r["path"])
    texts, omissions = message_texts(unique)

    # Similar subjects side by side: recurring work is visible inside one batch.
    order = sorted(unique, key=lambda r: (r["mailbox"], normalize.subject_template(r.get("subject") or ""),
                                          r.get("date_utc") or r.get("date") or "", r["path"]))
    batches: list[Batch] = []
    for mailbox in sorted({r["mailbox"] for r in order}):
        units = [u for r in order if r["mailbox"] == mailbox for u in _units(r, texts[r["path"]])]
        batches += [_render(group, mailbox, salt) for group in _pack(units)]

    where: dict[str, list[str]] = {}
    for batch in batches:
        for path in batch.paths:
            where.setdefault(path, []).append(batch.batch_id)
    coverage = []
    for record in sorted(records, key=lambda r: r["path"]):
        path = record["path"]
        if path in where:
            coverage.append({"path": path, "status": "in_batch", "batches": where[path]})
        else:
            coverage.append({"path": path, "status": "duplicate_of", "duplicate_of": record["duplicate_of"]})
    missing = [c for c in coverage if c["status"] == "duplicate_of" and c["duplicate_of"] not in where]
    if missing:
        raise BatchError(f"{len(missing)} duplicates point to a message that is in no batch")
    return Plan(batches, coverage, omissions)


def read_inventory(path) -> list[dict]:
    with open(path, encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]
