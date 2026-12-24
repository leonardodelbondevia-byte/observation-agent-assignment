"""Unified extraction: entities, relations and flow volumes from message text.

The three body extractors (``entities``, ``relations``, ``extraction``) are
called unchanged and their results are mapped to one schema. Every record
cites its source message (path and Message-ID) and every span it relies on:

    {
      "record_id": "ex-<12 hex>",          # digest of the record's content
      "path": ..., "message_id": ...,
      "extraction_type": "entity" | "relation" | "flow",
      "subtype": ...,                      # meter, replaces, daily_entries, ...
      "value": {...},                      # type-specific, never filled in by guessing
      "evidence_status": "observed" | "inferred" | "hypothesis",
      "in_quoted_text": bool,              # any span lies in a quoted chain
      "evidence": [{"role", "field", "start", "end", "text", "in_quoted_text"}],
      "extractor": {"module": ..., "schema_version": ...},
    }

``field[start:end] == text`` holds for every span against the stored
inventory record; ``validate_spans`` enforces it before anything is written.
A span with ``in_quoted_text`` was written by someone other than the sender
of the cited message, and must never be presented as that sender's statement.

Flow text that the flow extractor does not recognise is not discarded. It is
listed separately for review (``flow_format_unrecognized``), with the cue
spans that flagged it, and carries no value: it must never contribute to a
volume total or any other figure. Lines rejected by the flow extractor (for
example an impossible date) are listed the same way (``flow_line_rejected``).
"""

from __future__ import annotations

import hashlib
import json
import re

from observation_agent import entities, extraction, relations
from observation_agent.evidence import HYPOTHESIS, INFERRED, OBSERVED, TEXT_FIELDS, quote_boundary

SCHEMA_VERSION = 1

# Source files, relative to the observation_agent package, whose code can
# change extraction output. The pipeline's code version covers all of them.
EXTRACTOR_SOURCES = ("entities.py", "relations.py", "extraction.py", "evidence.py", "parser.py")

# Flags text that looks like a flow report: an MMBtu unit, or a form of
# "flow" followed by a number in the same sentence. Used only to list
# unrecognised formats for review; it extracts nothing.
FLOW_CUE = re.compile(
    r"(?<![a-z])mmbtu(?:'?s)?(?![a-z])|\bflow(?:s|ed|ing)?\b[^\n.?!]{0,60}?\d(?:[\d,]*\d)?(?:\.\d+)?",
    re.IGNORECASE,
)

EXTRACTION_CONFIG = {
    "schema_version": SCHEMA_VERSION,
    "messages": "unique messages only (canonical copy of each duplicate group)",
    "entity_fields": list(entities.EMAIL_FIELDS),
    "relation_fields": {"deal": "subject + own_text", "contract": "body (quoted spans flagged)"},
    "flow_fields": "own_text; body only when own_text has no recognised flow (quoted spans flagged)",
    "flow_cue_pattern": FLOW_CUE.pattern,
    "evidence_statuses": [OBSERVED, INFERRED, HYPOTHESIS],
}

_FIELD_ORDER = {field: i for i, field in enumerate(("subject", "own_text", "body"))}


def _digest(prefix: str, content: dict) -> str:
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"{prefix}-{hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:12]}"


def _span(role: str, field: str, start: int, end: int, text: str, quoted_from: int | None) -> dict:
    return {
        "role": role,
        "field": field,
        "start": start,
        "end": end,
        "text": text,
        "in_quoted_text": field == "body" and quoted_from is not None and start >= quoted_from,
    }


def _record(record: dict, extraction_type: str, subtype: str, value: dict, status: str, evidence: list[dict], module: str) -> dict:
    identity = {
        "path": record["path"],
        "extraction_type": extraction_type,
        "subtype": subtype,
        "value": value,
        "evidence_status": status,
        "evidence": [(s["role"], s["field"], s["start"], s["end"]) for s in evidence],
    }
    return {
        "record_id": _digest("ex", identity),
        "path": record["path"],
        "message_id": record["message_id"],
        "extraction_type": extraction_type,
        "subtype": subtype,
        "value": value,
        "evidence_status": status,
        "in_quoted_text": any(s["in_quoted_text"] for s in evidence),
        "evidence": evidence,
        "extractor": {"module": module, "schema_version": SCHEMA_VERSION},
    }


# --- adapters ----------------------------------------------------------------


def entity_records(record: dict) -> list[dict]:
    """Labelled identifiers from the subject and the sender's own text."""
    result = []
    for item in entities.extract_email_entities(record, record["path"]):
        span = _span("match", item["source_field"], item["start"], item["end"], item["evidence"], None)
        value = {"entity_type": item["entity_type"], "identifier": item["entity_id"]}
        result.append(_record(record, "entity", item["entity_type"], value, item["basis"], [span], "entities"))
    return result


def relation_records(record: dict) -> list[dict]:
    """Deal and contract relations; a question stays a hypothesis."""
    result = []
    for item in relations.extract_relations(record, record["path"]):
        evidence = [
            {k: s[k] for k in ("role", "field", "start", "end", "text", "in_quoted_text")} for s in item["evidence"]
        ]
        value = {
            "relation": item["relation"],
            "entity_type": item["entity_type"],
            "identifier_kind": item["identifier_kind"],
            "source_entity": item["source_entity"],
            "target_entity": item["target_entity"],
            "relation_status": item["status"],
        }
        result.append(_record(record, "relation", item["relation"], value, item["basis"], evidence, "relations"))
    return result


def _flow_from(record: dict, field: str) -> tuple[dict, int | None]:
    text = record.get(field) or ""
    quoted_from = quote_boundary(text) if field == "body" else None
    return extraction.extract_flow_evidence(text), quoted_from


def flow_records(record: dict) -> tuple[list[dict], list[dict]]:
    """Recognised flow volumes, and review items for rejected or unrecognised text.

    The sender's own text is read first. The full body is read only when the
    own text has no recognised flow, so a forwarded report is still found,
    with its spans flagged as quoted.
    """
    found, quoted_from = _flow_from(record, "own_text")
    field = "own_text"
    review = [_rejected(record, field, line, quoted_from) for line in found["rejected_lines"]]
    if found["flow_type"] == "unknown" and record.get("body"):
        found, quoted_from = _flow_from(record, "body")
        field = "body"
        # The unquoted part of the body is the own text already scanned:
        # only lines in the quoted chain are new.
        review += [
            _rejected(record, field, line, quoted_from)
            for line in found["rejected_lines"]
            if quoted_from is not None and line["start"] >= quoted_from
        ]

    if found["flow_type"] == "unknown":
        cue = _unrecognized(record)
        return [], review + ([cue] if cue else [])

    if found["flow_type"] == "daily_entries":
        evidence = [
            _span("entry", field, e["evidence"]["start"], e["evidence"]["end"], e["evidence"]["text"], quoted_from)
            for e in found["entries"]
        ]
        entries = [
            {"date": e["date"], "volume_mmbtu": e["volume_mmbtu"], "evidence_index": i}
            for i, e in enumerate(found["entries"])
        ]
    else:
        evidence = [_span("match", field, s["start"], s["end"], s["text"], quoted_from) for s in found["evidence"]]
        entries = []
    value = {
        "flow_type": found["flow_type"],
        "entries": entries,
        **{
            key: found[key]
            for key in ("flow_date", "period_start", "period_end", "total_volume_mmbtu", "total_basis", "flow_days")
        },
    }
    flow = _record(record, "flow", found["flow_type"], value, OBSERVED, evidence, "extraction")
    return [flow], review


def _rejected(record: dict, field: str, line: dict, quoted_from: int | None) -> dict:
    span = _span("rejected", field, line["start"], line["end"], line["text"], quoted_from)
    content = {"path": record["path"], "kind": "flow_line_rejected", "span": (field, span["start"], span["end"])}
    return {
        "record_id": _digest("fr", content),
        "kind": "flow_line_rejected",
        "path": record["path"],
        "message_id": record["message_id"],
        "reason": line["reason"],
        "in_quoted_text": span["in_quoted_text"],
        "evidence": [span],
    }


def _unrecognized(record: dict) -> dict | None:
    """Flow-like cues in a message where no flow format was recognised."""
    cues = [
        _span("cue", "own_text", m.start(), m.end(), m.group(0), None)
        for m in FLOW_CUE.finditer(record.get("own_text") or "")
    ]
    body = record.get("body") or ""
    quoted_from = quote_boundary(body)
    if quoted_from is not None:
        cues += [
            _span("cue", "body", m.start(), m.end(), m.group(0), quoted_from)
            for m in FLOW_CUE.finditer(body, quoted_from)
        ]
    if not cues:
        return None
    content = {"path": record["path"], "kind": "flow_format_unrecognized", "cues": [(c["field"], c["start"], c["end"]) for c in cues]}
    return {
        "record_id": _digest("fu", content),
        "kind": "flow_format_unrecognized",
        "path": record["path"],
        "message_id": record["message_id"],
        "note": "Flow-like text in no recognised format. Listed for review only; no value is extracted.",
        "in_quoted_text": all(c["in_quoted_text"] for c in cues),
        "evidence": cues,
    }


# --- running and validation --------------------------------------------------


def _order(item: dict) -> tuple:
    first = item["evidence"][0] if item["evidence"] else {"field": "", "start": -1}
    return (
        item["path"],
        _FIELD_ORDER.get(first["field"], len(_FIELD_ORDER)),
        first["start"],
        item.get("extraction_type", item.get("kind")),
        item.get("subtype", ""),
        item["record_id"],
    )


def extract_all(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Run every extractor over the unique messages of an inventory.

    Returns (extractions, flow_review), each sorted deterministically and
    free of exact duplicates. Input order does not affect the output.
    """
    extracted: dict[str, dict] = {}
    review: dict[str, dict] = {}
    for record in records:
        if record.get("duplicate"):
            continue
        flows, flagged = flow_records(record)
        for item in entity_records(record) + relation_records(record) + flows:
            extracted[item["record_id"]] = item
        for item in flagged:
            review[item["record_id"]] = item
    return sorted(extracted.values(), key=_order), sorted(review.values(), key=_order)


def check_span(span: dict, source: dict, label: str, boundaries: dict | None = None) -> None:
    """Fail loudly unless ``span`` resolves exactly against its field in ``source``.

    Checks that the field is a known text field, the offsets are in range, the
    stored text at those offsets equals the span text, and the quoted-text
    flag matches the field's quote boundary. ``boundaries`` caches quote
    boundaries by path.
    """
    field = span["field"]
    if field not in TEXT_FIELDS:
        raise ValueError(f"{label}: unknown field {field!r}")
    text = source.get(field) or ""
    if not 0 <= span["start"] < span["end"] <= len(text) or text[span["start"]:span["end"]] != span["text"]:
        raise ValueError(f"{label}: span does not match {source['path']} {field}[{span['start']}:{span['end']}]")
    if field == "body":
        cache = boundaries if boundaries is not None else {}
        if source["path"] not in cache:
            cache[source["path"]] = quote_boundary(text)
        boundary = cache[source["path"]]
        quoted = boundary is not None and span["start"] >= boundary
    else:
        quoted = False
    if span["in_quoted_text"] != quoted:
        raise ValueError(f"{label}: wrong quoted-text flag on {source['path']} {field}")


def validate_spans(items: list[dict], records: list[dict]) -> int:
    """Fail loudly unless every span resolves exactly against its source field.

    Checks, for every span: the record exists with the cited Message-ID, the
    field is a known text field, the offsets are in range, the stored text at
    those offsets equals the span text, and the quoted-text flag matches the
    field's quote boundary. Returns the number of spans checked.
    """
    by_path = {r["path"]: r for r in records}
    boundaries: dict[str, int | None] = {}
    checked = 0
    for item in items:
        source = by_path.get(item["path"])
        if source is None:
            raise ValueError(f"{item['record_id']}: unknown path {item['path']}")
        if source["message_id"] != item["message_id"]:
            raise ValueError(f"{item['record_id']}: Message-ID mismatch for {item['path']}")
        if not item["evidence"]:
            raise ValueError(f"{item['record_id']}: no evidence span")
        for span in item["evidence"]:
            check_span(span, source, item["record_id"], boundaries)
            checked += 1
        expected = all if item.get("kind") == "flow_format_unrecognized" else any
        if item["in_quoted_text"] != expected(s["in_quoted_text"] for s in item["evidence"]):
            raise ValueError(f"{item['record_id']}: record quoted-text flag disagrees with its spans")
    return checked


def summarize(extracted: list[dict], review: list[dict], spans_checked: int, citations_checked: int) -> dict:
    """Counts only. Unrecognised and rejected flow items are never summed."""

    def count(items, *keys):
        result: dict[str, int] = {}
        for item in items:
            key = " / ".join(str(item[k]) for k in keys)
            result[key] = result.get(key, 0) + 1
        return dict(sorted(result.items()))

    return {
        "config": EXTRACTION_CONFIG,
        "extractions": len(extracted),
        "by_type": count(extracted, "extraction_type", "subtype"),
        "by_evidence_status": count(extracted, "extraction_type", "evidence_status"),
        "in_quoted_text": sum(1 for i in extracted if i["in_quoted_text"]),
        "messages_with_extractions": len({i["path"] for i in extracted}),
        "flow_review_items": count(review, "kind"),
        "flow_review_messages": len({i["path"] for i in review}),
        "spans_validated": spans_checked,
        "citations_validated": citations_checked,
        "note": (
            "Flow review items are unrecognised or rejected text listed for review. They carry no value "
            "and are excluded from every count of volumes. No savings, cost or ROI figure is computed."
        ),
    }
