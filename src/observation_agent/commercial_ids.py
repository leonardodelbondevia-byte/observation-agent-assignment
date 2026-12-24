"""Commercial identifiers in published copies: meter, contract and deal numbers.

Publication layer only. Every check (raw file, inventory offsets, Message-ID,
case claims, volumes) runs first on the original records; this module then
replaces the identifiers in the copies that are written or served. A span
whose text changes keeps its path, Message-ID, field and offsets and gets
``text_status: masked_commercial``, so it still points at the exact original
text, which ``original_span`` reads back from the inventory and checks.

A number is masked by its context, never by its length alone:

- Free text: only a number that a label introduces: "meter", "meters",
  "mtr", "deal", "deals", "deal ticket", "contract", "contracts", "track id", and,
  inside a reviewer case, "identifier" for that case's own identifier claims.
  The label may be joined by spaces, "_", "#", "no." or ":". After a meter
  label the number may have 2 or 3 digits ("Meter 512"); any other label
  needs 4 or more, and so does every later number of a list. A list
  ("meters 4410 and 4411") and the dashed meter form ("098-4410") are masked
  whole. A number followed by a unit (MMBtu, Mcf, Dth, %) or a decimal part is
  a quantity and is kept. A number sign before 5 or more digits with no label
  ("#555123") is masked as ``[BUSINESS_ID]``: the sign marks an identifier, but
  not its kind.
- Structured fields, by their declared type: a case claim of type ``meter`` or
  ``identifier`` (the claimed value and its matched spans), an entity's
  ``identifier``, a relation's ``source_entity`` and ``target_entity``, and a
  context link's ``meter``.
- Reviewer case ids: a digit group of the id that is a meter number stated in
  the case name becomes ``m1``, ``m2`` (its position in the name). The table
  from old to new id is built in memory from the local manual file and is
  never written.

Dates, amounts, volumes, percentages, counts, months, paths, Message-IDs and
record ids are not touched.

Markers carry the category only: two different meters both read
``[METER_ID]``. A per-identifier token would need either a stored table from
identifier to token, or a hash of a short number, which anyone can reverse by
trying every number; neither is published.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Iterable

METER = "[METER_ID]"
CONTRACT = "[CONTRACT_ID]"
BUSINESS = "[BUSINESS_ID]"
MASKED = "masked_commercial"
RULE = "commercial_identifier"
MARKERS = (METER, CONTRACT, BUSINESS)
CATEGORY = {METER: "meter", CONTRACT: "contract", BUSINESS: "business"}

# Keys whose values are pointers, never prose: they are left exactly as they are.
POINTER_KEYS = frozenset({"path", "message_id", "cited_path", "record_id", "entity_record_id", "link_id",
                          "thread_id", "candidate_id", "opportunity_id", "sha256", "inventory_sha256"})

_NUM = r"(?:\d{3}-)?\d{4,12}(?!\d|[.,]\d)(?!\s*(?:mmbtu|mcf|dth|%))"
# The first number after a label may be shorter: a meter can be "Meter 512". Only a meter label
# accepts fewer than 4 digits (checked in _labelled); later numbers of a list always need 4.
_FIRST = r"(?:\d{3}-)?\d{2,12}(?!\d|[.,]\d)(?!\s*(?:mmbtu|mcf|dth|%))"
_LIST = rf"{_FIRST}(?:\s*(?:,|and|&|or|/)\s*(?:and\s+|or\s+)?{_NUM})*"
_LABELLED = re.compile(
    r"(?<![A-Za-z])(?P<label>meters?|mtrs?|deal[\s_]+tickets?|deals?|contracts?|track[\s_]*ids?|identifiers?)(?![A-Za-z])"
    rf"(?P<sep>[\s_]*(?:#|no\.?|number)?[\s_:#]*)(?P<nums>{_LIST})",
    re.IGNORECASE,
)
_ONE = re.compile(_FIRST, re.IGNORECASE)
SHORT_METER_DIGITS = 2
# A number sign before 5 or more digits, with no label: an identifier of unstated kind ("I created #555123").
_HASH_NUMBER = re.compile(r"(?<![\w#])#\s?(\d{5,12})(?![\d])")
_METER_NAME = re.compile(r"\bMeters?\s+(\d{4,6}(?:\s*(?:and|,|&)\s*\d{4,6})*)", re.IGNORECASE)


def marker_for(label: str | None) -> str:
    label = (label or "").lower()
    if label.startswith(("meter", "mtr")):
        return METER
    if label.startswith("contract"):
        return CONTRACT
    return BUSINESS


def _labelled(text: str, counts: Counter, hints: dict[str, str] | None) -> str:
    def one(match: re.Match) -> str:
        label = match.group("label")
        first = re.match(r"(?:\d{3}-)?(\d+)", match.group("nums")).group(1)
        if len(first) < 4 and marker_for(label) != METER:
            return match.group(0)  # a short number after "deal" or "contract" is not taken as an identifier
        if label.lower().startswith("identifier"):
            if not hints:
                return match.group(0)
            numbers = _ONE.findall(match.group("nums"))
            if not all(n in hints for n in numbers):
                return match.group(0)
            pick = lambda n: hints[n.group(0)]
        else:
            pick = lambda n: marker_for(label)

        def number(n: re.Match) -> str:
            marker = pick(n)
            counts[CATEGORY[marker]] += 1
            return marker

        return label + match.group("sep") + _ONE.sub(number, match.group("nums"))

    text = _LABELLED.sub(one, text)

    def hashed(match: re.Match) -> str:
        counts[CATEGORY[BUSINESS]] += 1
        return match.group(0)[: match.start(1) - match.start(0)] + BUSINESS

    return _HASH_NUMBER.sub(hashed, text)


def mask_text(text: str, counts: Counter | None = None) -> str:
    """Free text with every labelled identifier masked. A pure function: no table."""
    return _labelled(text, counts if counts is not None else Counter(), None)


def findings(text: str) -> list[str]:
    """[RULE] if a labelled identifier is left in published text."""
    return [RULE] if mask_text(text) != text else []


def case_meters(case_name: str) -> list[str]:
    match = _METER_NAME.search(case_name or "")
    return re.findall(r"\d{4,6}", match.group(1)) if match else []


def public_case_ids(cases: Iterable[tuple[str, str]]) -> dict[str, str]:
    """{case_id: public id} for the ids that hold a meter number of their own case name."""
    cases = list(cases)
    table: dict[str, str] = {}
    for case_id, case_name in cases:
        meters = case_meters(case_name)
        public = re.sub(r"(?<![0-9])\d+(?![0-9])",
                        lambda m: f"m{meters.index(m.group()) + 1}" if m.group() in meters else m.group(), case_id)
        if public != case_id:
            table[case_id] = public
    seen = {table.get(cid, cid) for cid, _ in cases}
    if len(seen) != len({cid for cid, _ in cases}):
        raise ValueError("two reviewer cases would share one public id")
    return table


class PublicMask:
    """The publication copy of analysis records, with what was masked counted."""

    def __init__(self, cases: Iterable[tuple[str, str]] = ()):
        self._case_ids = public_case_ids(cases)
        self._case_pattern = (re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(
            re.escape(c) for c in sorted(self._case_ids, key=len, reverse=True)) + r")(?![A-Za-z0-9_])")
            if self._case_ids else None)
        self.counts: Counter = Counter()

    def __repr__(self) -> str:  # never shows the ids
        return f"PublicMask({len(self._case_ids)} case ids)"

    __str__ = __repr__

    @property
    def renamed_case_ids(self) -> int:
        return len(self._case_ids)

    def original_case_id_found(self, text: str) -> bool:
        return bool(self._case_pattern and self._case_pattern.search(text))

    def case_id(self, case_id: str) -> str:
        return self._case_ids.get(case_id, case_id)

    def text(self, text: str, hints: dict[str, str] | None = None) -> str:
        if self._case_pattern:
            def swap(m: re.Match) -> str:
                self.counts["case_id"] += 1
                return self._case_ids[m.group(1)]
            text = self._case_pattern.sub(swap, text)
        return _labelled(text, self.counts, hints)

    def _whole(self, value, marker: str):
        if isinstance(value, str) and value and value not in MARKERS:
            self.counts[CATEGORY[marker]] += 1
            return marker
        return value

    def _span(self, span: dict, marker: str | None, hints) -> dict:
        out = {}
        for k, v in span.items():
            if k == "text":
                out[k] = self._whole(v, marker) if marker else self.text(v, hints)
            else:
                out[k] = self.publish(v, hints, k)
        if out["text"] != span["text"]:
            out["text_status"] = MASKED
        return out

    def publish(self, node, hints: dict[str, str] | None = None, key: str | None = None):
        """A masked copy of ``node``; the input is never changed."""
        if isinstance(node, list):
            return [self.publish(v, hints, key) for v in node]
        if isinstance(node, str):
            return node if key in POINTER_KEYS else self.text(node, hints)
        if not isinstance(node, dict):
            return node
        if isinstance(node.get("claim_checks"), list):  # a reviewer case: its own identifier claims guide its text
            hints = {**(hints or {}), **{c["claimed"]: marker_for("meter" if c["claim_type"] == "meter" else c.get("label"))
                                         for c in node["claim_checks"] if c.get("claim_type") in ("meter", "identifier")}}
        whole: dict[str, str] = {}
        span_marker = None
        if node.get("claim_type") in ("meter", "identifier"):
            span_marker = marker_for("meter" if node["claim_type"] == "meter" else node.get("label"))
            whole["claimed"] = span_marker
        if "identifier" in node and "entity_type" in node:
            whole["identifier"] = marker_for(node["entity_type"])
        if str(node.get("identifier_kind", "")).endswith("_number"):  # a counterparty name is not a number
            for k in ("source_entity", "target_entity"):
                whole[k] = marker_for(node.get("entity_type"))
        if "meter" in node and "entity_record_id" in node:
            whole["meter"] = METER
        if isinstance(node.get("text"), str) and "start" in node and "end" in node:
            return self._span(node, None, hints)
        out = {}
        for k, v in node.items():
            new_key = self.text(k) if isinstance(k, str) and (self._case_pattern or _LABELLED.search(k)) else k
            if k in whole:
                out[new_key] = self._whole(v, whole[k])
            elif k == "evidence" and span_marker and isinstance(v, list):
                out[new_key] = [self._span(s, span_marker, hints) if isinstance(s, dict) and isinstance(s.get("text"), str)
                                else self.publish(s, hints, k) for s in v]
            else:
                out[new_key] = self.publish(v, hints, k)
        return out


def strip_markers(text: str) -> str:
    """The text with the markers removed: a marker stands for digits, never for a word."""
    for marker in MARKERS:
        text = text.replace(marker, "")
    return text


def original_span(field_text: str, span: dict) -> str | None:
    """The original text of a published span, read at its offsets from the
    record field it names, or None if the published text does not follow from
    it (verbatim, or masked by ``mask_text``). Held in memory only."""
    original = field_text[span["start"]:span["end"]]
    if span.get("text_status") == MASKED:
        return original if original != span["text"] and mask_text(original) == span["text"] else None
    return original if original == span["text"] else None


# --- audit helpers: counts only, never the numbers --------------------------------

YEARS = frozenset(str(y) for y in range(1990, 2011))
_POINTERS = re.compile(
    r"mailbox_\d\d/[^\s`\"'|)]*"           # public corpus paths
    r"|<[^<>\s]+@[^<>\s]+>"                  # Message-IDs
    r"|\b[a-z]{1,5}-[0-9a-f]{8,64}\b"         # record, link, opportunity and candidate ids
    r"|\b[0-9a-f]{64}\b"                      # SHA-256
    r"|\b\d{4}-\d\d(?:-\d\d(?:[T ][\d:.+-]+)?)?\b"  # months, dates and timestamps
)
_DIGITS = re.compile(r"(?<![\d.,])\d{4,12}(?!\d|[.,]\d)")  # a decimal part makes it a quantity


def known_identifiers(records) -> frozenset[str]:
    """Every number a label marks as a meter, contract or deal anywhere in the
    inventory records, years aside. Built in memory for checks; never written."""
    found = set()
    for record in records:
        for field in ("subject", "own_text", "body"):
            for match in _LABELLED.finditer(record.get(field) or ""):
                if not match.group("label").lower().startswith("identifier"):
                    found.update(re.findall(r"\d{4,12}", match.group("nums")))
    return frozenset(found - YEARS)


def unlabelled_known(text: str, known: frozenset[str]) -> int:
    """How many digit groups of ``text`` equal a known identifier once paths,
    Message-IDs, record ids, hashes and dates are set aside."""
    return sum(1 for n in _DIGITS.findall(_POINTERS.sub(" ", text)) if n in known)


def published_strings(text: str, kind: str) -> list[str]:
    """The text a reader sees in a published file: every string (keys included)
    of a JSON or JSON Lines file, never its numbers (offsets, counts, volumes);
    the whole text of any other file."""
    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from walk(v)
        elif isinstance(node, list):
            for v in node:
                yield from walk(v)
        elif isinstance(node, str):
            yield node
    if kind == "json":
        return list(walk(json.loads(text)))
    if kind == "jsonl":
        return [s for line in text.splitlines() if line.strip() for s in walk(json.loads(line))]
    return [text]


def marker_counts(text: str) -> Counter:
    return Counter({CATEGORY[m]: text.count(m) for m in MARKERS if m in text})
