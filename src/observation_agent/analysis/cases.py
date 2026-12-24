"""Operational cases: hand-curated cases linked to messages, threads and extractions.

The three files in ``data/manual/`` are read, never written. A case is a
reviewer's assertion, not a fact. This module checks the parts of it that can
be checked deterministically against the messages it cites, and links it to
the rest of the analysis. Four levels stay distinct:

- message: one email in the inventory (observed);
- thread: messages grouped by reconstruction (inferred);
- operational case: a row of ``opportunity_evidence.csv`` (reviewer assertion);
- recurring process: a candidate from ``patterns.py`` (inferred).

What ``support_status`` means, and does not mean
------------------------------------------------
``supported`` means only that every checkable claim of the case (anchor
meters, MMBtu volumes, deal and other identifiers) was found in the sender's
own text of the cited messages, with no volume conflict. It does not mean the
process was proven, that a requested action was completed, or that the
manually entered outcome is confirmed. Outcomes stay ``machine_verified:
false``: no deterministic check of an outcome exists. ``partially_supported``
means some claim was found only in quoted text, only by a weak match, not at
all, or conflicts with an extracted volume. ``inconclusive`` means a citation
did not resolve, no anchor meter was found, or the case has no checkable claim.

Direct evidence and context
---------------------------
Only cited messages and the claim spans found in them are evidence. Thread
neighbours, other messages that mention the same meter, recurring-pattern
membership and overlaps with other cases are context (``is_evidence: false``,
confidence ``low`` or capped). Context never contributes to ``support_status``,
``event_messages``, volumes or event counts.

Quoted text
-----------
Text in a quoted or forwarded chain was written by someone else, usually in an
earlier message. It never creates a new event or a new volume: a cited
message whose claim evidence is only quoted, or that quotes another cited
message, is a restatement. Flows extracted from quoted text are never
compared with or added to a case's volumes.

Two cases that share a message, a meter, a contract or a deal are recorded as
an overlap with its evidence. They are never merged or treated as one case.
No hours, dollars, savings or ROI are computed; the effort file is validated
and carried as unvalidated hypotheses only.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from observation_agent.analysis.extract import check_span
from observation_agent.analysis.loader import ref
from observation_agent.evidence import quote_boundary

CASE_SCHEMA_VERSION = 1

MANUAL_FILES = {
    "evidence": "opportunity_evidence.csv",
    "groups": "opportunity_groups.csv",
    "effort": "effort_assumptions.csv",
}
EVIDENCE_COLUMNS = [
    "case_id", "case_name", "source_paths", "exception_type", "documented_issue",
    "requested_action", "outcome", "automation_potential", "evidence_status",
]
GROUP_COLUMNS = ["case_id", "case_name", "primary_group"]
EFFORT_COLUMNS = ["activity", "low_minutes", "base_minutes", "high_minutes", "estimate_type", "justification"]

# Claim patterns, applied to the reviewer's text (never to messages).
_METER_LABEL = re.compile(r"\bMeters?\s+(\d{4,6}(?:\s*(?:and|,|&)\s*\d{4,6})*)", re.IGNORECASE)
_VOLUME = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*MMBtu", re.IGNORECASE)
_IDENTIFIER = re.compile(r"(?<![\d,.])(\d{5,9})(?!\d|[.,]\d|\s*MMBtu)", re.IGNORECASE)
_LABEL_BEFORE = re.compile(r"\b(deal|contract|meter|track\s+id|track)\W{0,3}$", re.IGNORECASE)
_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    r"(?:\s+\d{1,2}(?:\s*(?:and|to|-)\s*\d{1,2})?)?(?:,?\s+\d{4})?"
    r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b",
)
_UNIT_AFTER = re.compile(r"\s*mmbtu", re.IGNORECASE)
# A bare number shorter than this, with no unit or label, is too common to
# count as a match: "10" or "15" appear in many unrelated places.
SHORT_NUMBER_DIGITS = 4
# A quoted chain restates a cited message when it contains that message's
# own text (whitespace and case normalised), of at least this length.
RESTATEMENT_MIN_CHARS = 40

CASE_CONFIG = {
    "schema_version": CASE_SCHEMA_VERSION,
    "manual_files": MANUAL_FILES,
    "claim_types": {
        "meter": "numbers after 'Meter'/'Meters' in case_name (the case's anchor)",
        "volume_mmbtu": "numbers followed by MMBtu in documented_issue",
        "identifier": "standalone 5-9 digit numbers in documented_issue, requested_action and outcome",
        "date": "listed as not_checked in this schema version",
    },
    "short_number_digits": SHORT_NUMBER_DIGITS,
    "restatement_min_chars": RESTATEMENT_MIN_CHARS,
    "claim_confidence": {
        "high": "found in the sender's own text with a label, unit or matching extraction",
        "medium": "found in the sender's own text as a literal number of 5+ digits or a formatted volume",
        "low": "found only in quoted text, or only as a short literal number",
    },
    "support_status": {
        "supported": "every checkable claim found in own text at medium or high confidence, no volume conflict",
        "partially_supported": "some claim quoted-only, low confidence, not found, or in volume conflict",
        "inconclusive": "a citation unresolved, no anchor meter found, or no checkable claim",
    },
    "context_links": "thread neighbours, same-meter messages (own text only), process candidates, case overlaps: never evidence",
}

SUPPORT_SCOPE = (
    "support_status describes only whether the checkable claims of this case were found in the cited "
    "messages. It does not prove the process, does not mean the requested action was completed, and "
    "does not confirm the manually entered outcome."
)


class ManualInputError(ValueError):
    """A manual input file is missing or malformed."""


# --- loading ---------------------------------------------------------------------


def manual_hashes(manual_dir: Path | None) -> dict[str, str] | None:
    if manual_dir is None:
        return None
    hashes = {}
    for name in MANUAL_FILES.values():
        path = manual_dir / name
        if not path.is_file():
            raise ManualInputError(f"missing manual input: {path}")
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def _read_csv(path: Path, columns: list[str]) -> list[dict]:
    text = path.read_bytes().decode("utf-8")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames != columns:
        raise ManualInputError(f"{path.name}: expected columns {columns}, found {reader.fieldnames}")
    rows = list(reader)
    for number, row in enumerate(rows, start=2):
        if None in row or any(value is None for value in row.values()):
            raise ManualInputError(f"{path.name} line {number}: wrong number of fields")
    return rows


def load_manual(manual_dir: Path) -> dict:
    """Read and validate the three manual files. They are opened read-only."""
    evidence = _read_csv(manual_dir / MANUAL_FILES["evidence"], EVIDENCE_COLUMNS)
    groups = _read_csv(manual_dir / MANUAL_FILES["groups"], GROUP_COLUMNS)
    effort = _read_csv(manual_dir / MANUAL_FILES["effort"], EFFORT_COLUMNS)

    for name, rows in (("evidence", evidence), ("groups", groups)):
        ids = [r["case_id"] for r in rows]
        if any(not i.strip() for i in ids):
            raise ManualInputError(f"{MANUAL_FILES[name]}: empty case_id")
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ManualInputError(f"{MANUAL_FILES[name]}: duplicate case_id {duplicates}")
    group_of = {r["case_id"]: r for r in groups}
    missing = sorted(r["case_id"] for r in evidence if r["case_id"] not in group_of)
    extra = sorted(set(group_of) - {r["case_id"] for r in evidence})
    if missing or extra:
        raise ManualInputError(f"case_id without group {missing} or group without case {extra}")

    for row in effort:
        try:
            low, base, high = (int(row[k]) for k in ("low_minutes", "base_minutes", "high_minutes"))
        except ValueError as error:
            raise ManualInputError(f"effort '{row['activity']}': minutes must be integers") from error
        if not 0 <= low <= base <= high:
            raise ManualInputError(f"effort '{row['activity']}': expected low <= base <= high")
        if row["estimate_type"] != "hypothesis":
            raise ManualInputError(f"effort '{row['activity']}': estimate_type must be 'hypothesis'")

    return {"evidence": evidence, "group_of": group_of, "effort": effort}


# --- claims -----------------------------------------------------------------------


def case_claims(row: dict) -> list[dict]:
    """Checkable statements in the reviewer's text, in a fixed order."""
    claims: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(claim_type: str, claimed: str, source_field: str, label: str | None) -> None:
        key = (claim_type, claimed.replace(",", ""))
        if key not in seen:
            seen.add(key)
            claims.append({"claim_type": claim_type, "claimed": claimed, "source_field": source_field, "label": label})

    name_meters = _METER_LABEL.search(row["case_name"])
    for number in re.findall(r"\d{4,6}", name_meters.group(1) if name_meters else ""):
        add("meter", number, "case_name", "meter")
    for match in _VOLUME.finditer(row["documented_issue"]):
        add("volume_mmbtu", match.group(1), "documented_issue", None)
    for field in ("documented_issue", "requested_action", "outcome"):
        text = row[field].replace("_", " ") if field == "outcome" else row[field]
        for match in _IDENTIFIER.finditer(text):
            if ("meter", match.group(1)) in seen:
                continue
            label = _LABEL_BEFORE.search(text[: match.start()])
            add("identifier", match.group(1), field, label.group(1).lower() if label else None)
    for match in _DATE.finditer(row["documented_issue"]):
        add("date", match.group(0), "documented_issue", None)
    return claims


def _message_pattern(claim: dict) -> re.Pattern[str]:
    if claim["claim_type"] == "volume_mmbtu":
        forms = sorted({claim["claimed"], claim["claimed"].replace(",", "")}, key=len, reverse=True)
        alternatives = "|".join(re.escape(f) for f in forms)
        return re.compile(rf"(?<![\d,.])(?:{alternatives})(?!\d|[.,]\d)")
    return re.compile(rf"(?<!\d){re.escape(claim['claimed'])}(?!\d)")


def _span(source: dict, field: str, match: re.Match, quoted_from: int | None) -> dict:
    return {
        **ref(source, compact=True),
        "field": field,
        "start": match.start(),
        "end": match.end(),
        "text": match.group(0),
        "in_quoted_text": field == "body" and quoted_from is not None and match.start() >= quoted_from,
    }


def _search(source: dict, pattern: re.Pattern[str]) -> list[dict]:
    """Matches in the subject, the sender's own text, and the quoted part of the body."""
    spans = []
    for field in ("subject", "own_text"):
        spans += [_span(source, field, m, None) for m in pattern.finditer(source.get(field) or "")]
    body = source.get("body") or ""
    quoted_from = quote_boundary(body)
    if quoted_from is not None:
        spans += [_span(source, "body", m, quoted_from) for m in pattern.finditer(body, quoted_from)]
    return spans


def _strength(claim: dict, span: dict, source: dict, labeled: set[tuple[str, str, int]]) -> str:
    """Confidence of one own-text match."""
    digits = claim["claimed"].replace(",", "")
    text = source.get(span["field"]) or ""
    if claim["claim_type"] == "volume_mmbtu":
        if _UNIT_AFTER.match(text, span["end"]):
            return "high"
        return "medium" if len(digits) >= SHORT_NUMBER_DIGITS or "," in claim["claimed"] else "low"
    if (span["path"], span["field"], span["start"]) in labeled:
        return "high"
    return "medium" if len(digits) >= 5 else "low"


def check_claim(claim: dict, cited: list[dict], labeled: set[tuple[str, str, int]]) -> dict:
    result = {**claim, "result": None, "confidence": None, "evidence": []}
    if claim["claim_type"] == "date":
        return {**result, "result": "not_checked", "note": "dates are not checked in this schema version"}
    if not cited:
        return {**result, "result": "not_checkable", "note": "no cited message resolved"}

    pattern = _message_pattern(claim)
    spans = [s for source in cited for s in _search(source, pattern)]
    by_path = {s["path"]: s for s in cited}
    own = [s for s in spans if not s["in_quoted_text"]]
    if own:
        rank = {"high": 0, "medium": 1, "low": 2}
        strengths = [_strength(claim, s, by_path[s["path"]], labeled) for s in own]
        result.update(result="found_own_text", confidence=min(strengths, key=rank.get))
    elif spans:
        result.update(result="found_quoted_only", confidence="low")
    else:
        result.update(result="not_found")
    result["evidence"] = spans
    return result


def _volume_comparison(claim: dict, own_flows: list[dict]) -> dict:
    """Manual and extracted volume side by side. Never picks one of them."""
    claimed = float(claim["claimed"].replace(",", ""))
    totals = [
        {**ref({"path": f["path"], "message_id": f["message_id"]}, compact=True), "record_id": f["record_id"],
         "total_volume_mmbtu": f["value"]["total_volume_mmbtu"], "total_basis": f["value"]["total_basis"]}
        for f in own_flows
    ]
    if not totals:
        comparison = "no_extraction"
    elif any(t["total_volume_mmbtu"] == claimed for t in totals):
        comparison = "consistent"
    else:
        comparison = "conflict"
    return {"manual_value": claim["claimed"], "manual_value_mmbtu": claimed, "comparison": comparison,
            "extracted": totals}


# --- cases and links -------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _restates(source: dict, other: dict) -> bool:
    """Whether the quoted chain of ``source`` contains the own text of ``other``."""
    own = _norm(other.get("own_text"))
    body = source.get("body") or ""
    boundary = quote_boundary(body)
    return boundary is not None and len(own) >= RESTATEMENT_MIN_CHARS and own in _norm(body[boundary:])


def _link_id(content: dict) -> str:
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "cl-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _link(case_id, link_type, kind, target_id, confidence, reasons, is_evidence, evidence, detail=None) -> dict:
    positions = [(e["path"], e.get("field"), e.get("start")) for e in evidence]
    return {
        "link_id": _link_id({"case": case_id, "type": link_type, "target": [kind, target_id], "evidence": positions}),
        "case_id": case_id,
        "link_type": link_type,
        "target": {"kind": kind, "id": target_id},
        "confidence": confidence,
        "confidence_reasons": reasons,
        "is_evidence": is_evidence,
        "detail": detail or {},
        "evidence": evidence,
    }


_CAP = {"high": 0, "medium": 1, "low": 2}


def _cap(level: str, ceiling: str) -> str:
    return level if _CAP[level] >= _CAP[ceiling] else ceiling


def build_cases(
    manual: dict,
    records: list[dict],
    messages: list[dict],
    threads: list[dict],
    extracted: list[dict],
    candidates: list[dict],
) -> tuple[list[dict], list[dict]]:
    """Cases with claim checks and support status, and every link, sorted."""
    canonical = {m["path"]: m for m in messages}
    by_record = {r["path"]: r for r in records}
    thread_of = {t["thread_id"]: t for t in threads}
    by_message: dict[str, list[dict]] = {}
    for item in extracted:
        by_message.setdefault(item["path"], []).append(item)
    labeled = {
        (e["path"], s["field"], s["start"] + s["text"].find(e["value"]["identifier"]))
        for e in extracted
        if e["extraction_type"] == "entity"
        for s in e["evidence"]
    }
    meter_mentions: dict[str, list[dict]] = {}
    for item in extracted:
        if item["extraction_type"] == "entity" and item["subtype"] == "meter" and not item["in_quoted_text"]:
            meter_mentions.setdefault(item["value"]["identifier"], []).append(item)

    cases, links = [], []
    for row in manual["evidence"]:
        case_id = row["case_id"]
        citations, cited = [], []
        for raw in row["source_paths"].split(";"):
            cited_path = raw.strip()
            record = by_record.get(cited_path)
            if record is not None and cited_path in canonical:
                resolution, target = "exact", record
            elif record is not None and record.get("duplicate_of") in canonical:
                resolution, target = "duplicate_copy", by_record[record["duplicate_of"]]
            else:
                citations.append({"cited_path": raw, "resolved": False, "reason": "citation_unresolved"})
                continue
            if target["path"] in {c["path"] for c in cited}:
                continue
            cited.append(target)
            citations.append({"cited_path": cited_path, "resolved": True, "resolution": resolution,
                              **ref(target, compact=True), "thread_id": canonical[target["path"]]["thread_id"]})

        claims = [check_claim(c, cited, labeled) for c in case_claims(row)]
        own_flows = [
            f for s in cited for f in by_message.get(s["path"], [])
            if f["extraction_type"] == "flow" and not f["in_quoted_text"]
        ]
        quoted_flows = [
            f for s in cited for f in by_message.get(s["path"], [])
            if f["extraction_type"] == "flow" and f["in_quoted_text"]
        ]
        volumes = [_volume_comparison(c, own_flows) for c in claims if c["claim_type"] == "volume_mmbtu"]
        # A volume stated in own text that equals an extracted own-text flow
        # is confirmed by the extraction (see CASE_CONFIG["claim_confidence"]).
        for claim, volume in zip([c for c in claims if c["claim_type"] == "volume_mmbtu"], volumes):
            if claim["result"] == "found_own_text" and volume["comparison"] == "consistent":
                claim["confidence"] = "high"

        # Events and restatements, from direct evidence only.
        restates = {
            s["path"]: sorted(o["path"] for o in cited if o is not s and _restates(s, o)) for s in cited
        }
        roles = {}
        for source in cited:
            # The subject of a reply or forward is inherited from an earlier
            # message, so only an original message's subject is its own. Lotus
            # Notes forwards keep the subject without a prefix: a message that
            # quotes another cited message inherits that message's subject.
            features = canonical[source["path"]]
            inherited = features["is_reply"] or features["is_forward"] or bool(restates[source["path"]])
            own_hit = any(
                e["path"] == source["path"] and not e["in_quoted_text"]
                and (e["field"] == "own_text" or not inherited)
                for c in claims for e in c["evidence"]
            ) or any(f["path"] == source["path"] for f in own_flows)
            quoted_hit = any(e["path"] == source["path"] and e["in_quoted_text"] for c in claims for e in c["evidence"])
            if own_hit:
                roles[source["path"]] = "event"
            elif quoted_hit or restates[source["path"]]:
                roles[source["path"]] = "restatement"
            else:
                roles[source["path"]] = "no_claim_evidence"
        for citation in citations:
            if citation["resolved"]:
                citation["role"] = roles[citation["path"]]
                citation["restates_cited_messages"] = restates[citation["path"]]

        status, reasons = _support(citations, claims, volumes)
        outcome = row["outcome"]
        cases.append({
            "case_id": case_id,
            "finding_type": "reviewer_assertion",
            "case_name": row["case_name"],
            "primary_group": manual["group_of"][case_id]["primary_group"],
            "manual": {k: row[k] for k in EVIDENCE_COLUMNS if k not in ("case_id", "case_name", "source_paths")},
            "manual_source_paths": row["source_paths"],
            "outcome_review": {
                "outcome": outcome,
                "claims_completion": bool(re.search(r"(?<!not_)(?:confirmed|created|completed)", outcome)),
                "machine_verified": False,
                "note": "The outcome is the reviewer's assertion. No completed action is inferred from it.",
            },
            "citations": citations,
            "claim_checks": claims,
            "volumes": volumes,
            "quoted_flows_excluded": [
                {**ref({"path": f["path"], "message_id": f["message_id"]}, compact=True), "record_id": f["record_id"],
                 "total_volume_mmbtu": f["value"]["total_volume_mmbtu"]}
                for f in quoted_flows
            ],
            "support_status": status,
            "support_reasons": reasons,
            "support_scope": SUPPORT_SCOPE,
            "event_messages": sorted(p for p, r in roles.items() if r == "event"),
            "restatement_messages": sorted(p for p, r in roles.items() if r == "restatement"),
        })
        links += _case_links(case_id, cited, claims, own_flows, quoted_flows, canonical, thread_of,
                             by_message, meter_mentions, candidates)

    links += _overlaps(cases)
    cases.sort(key=lambda c: c["case_id"])
    order = {t: i for i, t in enumerate([
        "cited_message", "entity", "relation", "flow", "thread", "thread_context_message",
        "identifier_context_message", "process_candidate", "case_overlap",
    ])}
    links.sort(key=lambda l: (l["case_id"], order[l["link_type"]], l["target"]["id"], l["link_id"]))
    return cases, links


def _support(citations: list[dict], claims: list[dict], volumes: list[dict]) -> tuple[str, list[str]]:
    unresolved = [c["cited_path"] for c in citations if not c["resolved"]]
    if unresolved:
        return "inconclusive", [f"citation_unresolved: {p!r}" for p in unresolved]
    checkable = [c for c in claims if c["claim_type"] != "date"]
    if not checkable:
        return "inconclusive", ["no_checkable_claims"]
    anchors = [c for c in checkable if c["claim_type"] == "meter"]
    if anchors and all(c["result"] == "not_found" for c in anchors):
        return "inconclusive", ["anchor_not_found: " + ", ".join(c["claimed"] for c in anchors)]

    reasons = []
    for claim in checkable:
        name = f"{claim['claim_type']} {claim['claimed']}"
        if claim["result"] != "found_own_text":
            reasons.append(f"{claim['result']}: {name}")
        elif claim["confidence"] == "low":
            reasons.append(f"weak_match: {name}")
    reasons += [f"volume_conflict: {v['manual_value']} MMBtu" for v in volumes if v["comparison"] == "conflict"]
    if reasons:
        return "partially_supported", reasons
    return "supported", [f"all {len(checkable)} checkable claim(s) found in the sender's own text"]


def _case_links(case_id, cited, claims, own_flows, quoted_flows, canonical, thread_of, by_message,
                meter_mentions, candidates) -> list[dict]:
    links = []
    cited_paths = {s["path"] for s in cited}
    claimed_ids = {c["claimed"] for c in claims if c["claim_type"] in ("meter", "identifier")}

    for source in cited:
        links.append(_link(case_id, "cited_message", "message", source["path"], "curated",
                           ["cited by the reviewer; path and Message-ID resolved"], True, [ref(source, compact=True)]))
        for item in by_message.get(source["path"], []):
            spans = [{**ref({"path": item["path"], "message_id": item["message_id"]}, compact=True), **s}
                     for s in item["evidence"]]
            if item["extraction_type"] == "entity":
                mentioned = item["value"]["identifier"] in claimed_ids
                links.append(_link(
                    case_id, "entity", "extraction", item["record_id"], "high" if mentioned else "low",
                    ["identifier named by the case and labelled in the cited message" if mentioned
                     else "in a cited message but not named by the case"],
                    mentioned, spans, {"entity_type": item["subtype"], "identifier": item["value"]["identifier"]},
                ))
            elif item["extraction_type"] == "relation":
                level = {"observed": "high", "inferred": "medium", "hypothesis": "low"}[item["evidence_status"]]
                reasons = [f"relation evidence_status is {item['evidence_status']}"]
                if item["in_quoted_text"]:
                    level = _cap(level, "medium")
                    reasons.append("stated in quoted text, not by the sender of the cited message")
                links.append(_link(
                    case_id, "relation", "extraction", item["record_id"], level, reasons, True, spans,
                    {"evidence_status": item["evidence_status"], **item["value"]},
                ))
            elif item["extraction_type"] == "flow":
                quoted = item["in_quoted_text"]
                links.append(_link(
                    case_id, "flow", "extraction", item["record_id"], "low" if quoted else "high",
                    ["quoted restatement; never counted as a new volume" if quoted
                     else "flow stated in the sender's own text of a cited message"],
                    not quoted, spans,
                    {"total_volume_mmbtu": item["value"]["total_volume_mmbtu"],
                     "total_basis": item["value"]["total_basis"], "in_quoted_text": quoted},
                ))

    case_threads = sorted({canonical[p]["thread_id"] for p in cited_paths})
    for thread_id in case_threads:
        thread = thread_of[thread_id]
        members = [canonical[s["path"]] for s in thread["sequence"]]
        links.append(_link(
            case_id, "thread", "thread", thread_id, thread["reconstruction"]["confidence"],
            [f"reconstruction confidence of the thread ({thread['reconstruction']['confidence']})",
             "a thread groups messages; it is not evidence by itself"],
            False, [ref(m, compact=True) for m in members if m["path"] in cited_paths],
        ))
        for member in members:
            if member["path"] not in cited_paths:
                links.append(_link(
                    case_id, "thread_context_message", "message", member["path"], "low",
                    ["same reconstructed thread as a cited message; not cited by the reviewer"],
                    False, [ref(member, compact=True)],
                ))

    in_threads = {s["path"] for t in case_threads for s in thread_of[t]["sequence"]}
    for claim in claims:
        if claim["claim_type"] != "meter":
            continue
        for item in meter_mentions.get(claim["claimed"], []):
            if item["path"] in in_threads:
                continue
            spans = [{**ref({"path": item["path"], "message_id": item["message_id"]}, compact=True), **s}
                     for s in item["evidence"]]
            links.append(_link(
                case_id, "identifier_context_message", "message", item["path"], "low",
                [f"mentions meter {claim['claimed']} in its own text; a shared meter does not make it part of the case"],
                False, spans, {"meter": claim["claimed"], "entity_record_id": item["record_id"]},
            ))

    for candidate in candidates:
        shared = sorted({e["path"] for e in candidate["evidence"]} & cited_paths)
        if not shared:
            continue
        level = candidate["confidence"]
        reasons = [f"a cited message belongs to this {candidate['kind']}; the case is not the process",
                   f"candidate confidence {level}"]
        if candidate["kind"] == "subject_term_family":
            level = "low"
            reasons.append("capped at low: a shared subject word")
        links.append(_link(
            case_id, "process_candidate", "candidate", candidate["candidate_id"], level, reasons, False,
            [ref(canonical[p], compact=True) for p in shared], {"kind": candidate["kind"], "label": candidate["label"]},
        ))
    return links


def _overlaps(cases: list[dict]) -> list[dict]:
    """Shared messages or identifiers between cases. Never a merge."""
    links = []
    found = {
        c["case_id"]: {
            (cl["claim_type"], cl["claimed"]) for cl in c["claim_checks"]
            if cl["claim_type"] in ("meter", "identifier") and cl["result"] == "found_own_text"
        }
        for c in cases
    }
    cited = {c["case_id"]: {x["path"]: x for x in c["citations"] if x["resolved"]} for c in cases}
    ids = sorted(found)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            shared_messages = sorted(cited[a].keys() & cited[b].keys())
            shared_ids = sorted(found[a] & found[b])
            if not shared_messages and not shared_ids:
                continue
            evidence = [{"path": p, "message_id": cited[a][p]["message_id"]} for p in shared_messages]
            detail = {"shared_messages": shared_messages,
                      "shared_identifiers": [{"type": t, "value": v} for t, v in shared_ids]}
            reasons = ["shared material only; the cases are not merged or treated as the same case"]
            for case_id, other in ((a, b), (b, a)):
                links.append(_link(case_id, "case_overlap", "case", other, "low", reasons, False, evidence, detail))
    return links


# --- validation and summary ------------------------------------------------------

LINK_TYPES_THAT_ARE_CONTEXT = {"thread", "thread_context_message", "identifier_context_message",
                               "process_candidate", "case_overlap"}
# Context that can never rise above low: a process link keeps its candidate's
# confidence (capped at low for subject-word families), a thread its own.
ALWAYS_LOW = {"thread_context_message", "identifier_context_message", "case_overlap"}


def validate_cases(
    cases: list[dict], links: list[dict], records: list[dict], messages: list[dict], threads: list[dict],
    extracted: list[dict], candidates: list[dict],
) -> int:
    """Fail loudly on any span, target or invariant that does not hold. Returns spans checked."""
    by_record = {r["path"]: r for r in records}
    targets = {
        "message": {m["path"] for m in messages},
        "thread": {t["thread_id"] for t in threads},
        "extraction": {e["record_id"] for e in extracted},
        "candidate": {c["candidate_id"] for c in candidates},
        "case": {c["case_id"] for c in cases},
    }
    if len(targets["case"]) != len(cases):
        raise ValueError("duplicate case_id")
    if len({l["link_id"] for l in links}) != len(links):
        raise ValueError("duplicate link_id")

    flows_quoted = {e["record_id"]: e["in_quoted_text"] for e in extracted if e["extraction_type"] == "flow"}
    boundaries: dict[str, int | None] = {}
    checked = 0

    def spans(span_list, label):
        nonlocal checked
        for span in span_list:
            if "field" not in span:
                continue
            source = by_record.get(span["path"])
            if source is None or source["message_id"] != span["message_id"]:
                raise ValueError(f"{label}: span cites an unknown message {span['path']}")
            check_span(span, source, label, boundaries)
            checked += 1

    for case in cases:
        resolved = {c["path"] for c in case["citations"] if c["resolved"]}
        if not set(case["event_messages"]) | set(case["restatement_messages"]) <= resolved:
            raise ValueError(f"{case['case_id']}: event or restatement outside its cited messages")
        if case["outcome_review"]["machine_verified"] is not False:
            raise ValueError(f"{case['case_id']}: an outcome cannot be machine-verified")
        if any(not c["resolved"] for c in case["citations"]) and case["support_status"] != "inconclusive":
            raise ValueError(f"{case['case_id']}: unresolved citation must leave the case inconclusive")
        for claim in case["claim_checks"]:
            spans(claim["evidence"], case["case_id"])
        for volume in case["volumes"]:
            for item in volume["extracted"]:
                if flows_quoted.get(item["record_id"]) is not False:
                    raise ValueError(f"{case['case_id']}: a volume is compared with a quoted or unknown flow")
    for link in links:
        if link["case_id"] not in targets["case"]:
            raise ValueError(f"{link['link_id']}: unknown case {link['case_id']}")
        if link["target"]["id"] not in targets[link["target"]["kind"]]:
            raise ValueError(f"{link['link_id']}: unknown target {link['target']}")
        if link["link_type"] in LINK_TYPES_THAT_ARE_CONTEXT and link["is_evidence"]:
            raise ValueError(f"{link['link_id']}: context link marked as evidence")
        if link["link_type"] in ALWAYS_LOW and link["confidence"] != "low":
            raise ValueError(f"{link['link_id']}: {link['link_type']} link above low confidence")
        if (link["link_type"] == "process_candidate" and link["detail"]["kind"] == "subject_term_family"
                and link["confidence"] != "low"):
            raise ValueError(f"{link['link_id']}: subject word family link above low confidence")
        spans(link["evidence"], link["link_id"])
    return checked


def summarize(cases, links, manual, hashes, spans_checked, citations_checked) -> dict:
    def count(values):
        result: dict[str, int] = {}
        for value in values:
            result[value] = result.get(value, 0) + 1
        return dict(sorted(result.items()))

    return {
        "config": CASE_CONFIG,
        "manual_inputs": {
            "files_sha256": hashes,
            "cases": len(manual["evidence"]),
            "cited_paths": sum(len(c["citations"]) for c in cases),
            "unresolved_citations": sum(1 for c in cases for x in c["citations"] if not x["resolved"]),
            "effort_assumptions": [
                {**row, "used_in_calculations": False} for row in manual["effort"]
            ],
        },
        "cases_by_support_status": count(c["support_status"] for c in cases),
        "cases_by_group": count(c["primary_group"] for c in cases),
        "claims_by_result": count(f"{x['claim_type']} / {x['result']}" for c in cases for x in c["claim_checks"]),
        "volume_comparisons": count(v["comparison"] for c in cases for v in c["volumes"]),
        "outcomes_claiming_completion": sum(1 for c in cases if c["outcome_review"]["claims_completion"]),
        "outcomes_machine_verified": 0,
        "links_by_type": count(l["link_type"] for l in links),
        "links_by_confidence": count(f"{l['link_type']} / {l['confidence']}" for l in links),
        "evidence_links": sum(1 for l in links if l["is_evidence"]),
        "context_links": sum(1 for l in links if not l["is_evidence"]),
        "case_overlap_pairs": sum(1 for l in links if l["link_type"] == "case_overlap") // 2,
        "spans_validated": spans_checked,
        "citations_validated": citations_checked,
        "note": (
            SUPPORT_SCOPE + " Context links are never evidence. Quoted text never creates an event or a volume. "
            "Effort assumptions are unvalidated hypotheses and are used in no calculation; no hours, dollars, "
            "savings or ROI are computed."
        ),
    }
