"""Privacy checks of every published artifact file. Shared by the artifact
validator (a gate before writing) and scripts/privacy_audit.py (a read-only audit).

The blocking rules are exactly the production rules of
analysis/opportunities.py (``privacy_findings``: email address, phone number,
attested name pair, name-like pair, capitalized first-name token), plus an "@"
outside a Message-ID and a labelled commercial identifier left unmasked
(``commercial_ids.findings``). Nothing here relaxes them:

- JSON: every string is checked, identifiers and paths included. Only the "@"
  check skips the values of fields named ``message_id``.
- Markdown: every line is checked. Only the exact Message-IDs of the evidence
  packages are masked first; paths, case ids and opportunity ids stay in.
- Traces: they may hold only template keys and JSON pointers, so they cannot
  carry corpus text.

A separate review layer counts what the blocking rules cannot see: a
capitalized word from the header name dictionary in any position, including
the start of a sentence or text after a colon, where the production rule does
not look. It never blocks: most matches are common words that are also names.

Findings are reported by rule name, file and field or line. The text that
triggered a rule is never part of a finding; only ``details`` (local
inspection, stderr) holds it.
"""

from __future__ import annotations

import json
import re

from observation_agent import commercial_ids
from observation_agent.analysis import opportunities as op
from observation_agent.artifacts import render

MESSAGE_ID_FIELDS = frozenset({"message_id"})
AT_SIGN_RULE = "at_sign_outside_message_id"
TRACE_KEYS = frozenset({"schema_version", "artifact", "kind", "opportunity_id", "package", "segments"})
_POINTER = re.compile(r"^(/[A-Za-z0-9_]+)+$")
_OPPORTUNITY_ID = re.compile(r"^op-[0-9a-f]{12}$")


def rule_names(block: list[str], review: list[str]) -> list[str]:
    """Rule names only: production findings carry the matched words after a colon."""
    return sorted({finding.split(":", 1)[0] for finding in block + review})


def text_rules(text: str, names: dict, at_sign_allowed: bool = False) -> list[str]:
    block, review = op.privacy_findings(text, names)
    rules = rule_names(block, review) + commercial_ids.findings(text)
    if not at_sign_allowed and "@" in text and "email_address" not in rules:
        rules.append(AT_SIGN_RULE)
    return sorted(rules)


def json_strings(node, pointer: str = "", key: str | None = None):
    """(pointer, field name, string) for every string in a JSON document, keys included."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield f"{pointer}/{k}", "<key>", k
            yield from json_strings(v, f"{pointer}/{k}", k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from json_strings(v, f"{pointer}/{i}", key)
    elif isinstance(node, str):
        yield pointer, key, node


def json_findings(document, names: dict) -> tuple[list[dict], list[dict], int]:
    """(findings, details, strings checked). Findings name the pointer and rules only."""
    findings, details, checked = [], [], 0
    for pointer, key, text in json_strings(document):
        checked += 1
        rules = text_rules(text, names, at_sign_allowed=key in MESSAGE_ID_FIELDS)
        if rules:
            findings.append({"where": pointer or "/", "rules": rules})
            details.append({"where": pointer or "/", "rules": rules, "text": text})
    return findings, details, checked


def mask_message_ids(text: str, message_ids: set[str]) -> str:
    for mid in sorted(message_ids, key=len, reverse=True):
        text = text.replace(mid, " ")
    return text


def markdown_findings(text: str, message_ids: set[str], names: dict) -> tuple[list[dict], list[dict], int]:
    """(findings, details, lines checked). Only the given exact Message-IDs are masked."""
    findings, details, checked = [], [], 0
    for number, line in enumerate(mask_message_ids(text, message_ids).split("\n"), 1):
        if not line.strip():
            continue
        checked += 1
        rules = text_rules(line, names)
        if rules:
            findings.append({"where": f"line {number}", "rules": rules})
            details.append({"where": f"line {number}", "rules": rules, "text": line})
    return findings, details, checked


def trace_findings(trace) -> tuple[list[dict], int]:
    """Structural check: a trace holds template keys and pointers, never free text."""
    findings = []
    if not isinstance(trace, dict) or set(trace) != TRACE_KEYS:
        return [{"where": "/", "rules": ["trace_unexpected_fields"]}], 0
    kind = trace["kind"]
    if (kind not in render.ARTIFACT_FILES or trace["artifact"] != render.ARTIFACT_FILES[kind]
            or trace["package"] != "evidence_package.json" or trace["schema_version"] != 1
            or not isinstance(trace["opportunity_id"], str) or not _OPPORTUNITY_ID.match(trace["opportunity_id"])):
        findings.append({"where": "/", "rules": ["trace_unexpected_value"]})
    segments = trace["segments"] if isinstance(trace["segments"], list) else []
    if not isinstance(trace["segments"], list):
        findings.append({"where": "/segments", "rules": ["trace_unexpected_value"]})
    for i, segment in enumerate(segments):
        ok = isinstance(segment, dict) and (
            (set(segment) == {"t"} and segment["t"] in render.TEXT)
            or (set(segment) == {"v", "f"} and isinstance(segment["v"], str) and _POINTER.match(segment["v"])
                and segment["f"] in render.FORMATS)
        )
        if not ok:
            findings.append({"where": f"/segments/{i}", "rules": ["trace_segment_not_key_or_pointer"]})
    return findings, len(segments)


def review_tokens(text: str, names: dict) -> list[str]:
    """Capitalized words from the name dictionary, in any position (review only).

    The exemptions are exactly the production ones (month and weekday names,
    ``non_person_tokens``); no other word is exempt, so common words that are
    also names (such as "The") are counted.
    """
    exempt = set(op.OPPORTUNITY_CONFIG["privacy"]["non_person_tokens"]) | op._MONTH_WORDS
    pool = names["firsts"] | names["lasts"]
    return [w for w in op._WORD.findall(text) if w[0].isupper() and w.lower() in pool and w.lower() not in exempt]


def artifact_message_ids(packages: list[dict]) -> set[str]:
    return {c["message_id"] for p in packages for c in p.get("citations", []) if c.get("message_id")}



def file_findings(rel: str, data: bytes, message_ids: set[str], names: dict) -> dict:
    """Every check of one published file, by its extension. Never raises on content."""
    result = {"findings": [], "details": [], "strings": 0, "lines": 0, "segments": 0, "review_tokens": []}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        result["findings"].append({"where": "/", "rules": ["not_utf8"]})
        return result

    if rel.endswith(".jsonl"):
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                document = json.loads(line)
            except json.JSONDecodeError:
                result["findings"].append({"where": f"line {number}", "rules": ["invalid_json"]})
                continue

            findings, details, checked = json_findings(document, names)
            result["strings"] += checked
            result["findings"].extend(
                {"where": f"line {number}{f['where']}", "rules": f["rules"]}
                for f in findings
            )
            result["details"].extend(
                {"where": f"line {number}{d['where']}", "rules": d["rules"], "text": d["text"]}
                for d in details
            )
            result["review_tokens"].extend(
                token for _, _, value in json_strings(document)
                for token in review_tokens(value, names)
            )

    elif rel.endswith(".json"):
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            result["findings"].append({"where": "/", "rules": ["invalid_json"]})
            return result
        findings, details, result["strings"] = json_findings(document, names)
        if rel.endswith(".trace.json"):
            structural, result["segments"] = trace_findings(document)
            findings = findings + structural
        result["review_tokens"] = [t for _, _, s in json_strings(document) for t in review_tokens(s, names)]

    elif rel.endswith(".md"):
        findings, details, result["lines"] = markdown_findings(text, message_ids, names)
        result["review_tokens"] = review_tokens(mask_message_ids(text, message_ids), names)

    else:
        findings, details = [{"where": "/", "rules": ["unexpected_file_type"]}], []

    result["findings"], result["details"] = findings, details
    return result
