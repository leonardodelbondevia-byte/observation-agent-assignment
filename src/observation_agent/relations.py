"""Replacement and termination relations between deals and contracts.

Every relation records its ``basis`` (see ``observation_agent.evidence``):

- ``observed``: one span of text states the relation, e.g.
  "Deal 561581 was made to replace deal 230287."
- ``inferred``: the relation links separate spans, e.g. the deal number in the
  subject with "this is the deal ... to replace deal 230287" in the body, or a
  replacement contract with a termination two sentences earlier.
- ``hypothesis``: the text asks for or proposes a relation that has not
  happened, e.g. "Is there another deal to replace deal #351943?".

A question is never recorded as a relation that happened. Each relation lists
every span it relies on in ``evidence``; offsets are relative to the field the
span names. Relations are extracted for review only: none of them authorises
any change to a deal or contract.
"""

from __future__ import annotations

import re

from observation_agent.evidence import (
    HYPOTHESIS,
    INFERRED,
    OBSERVED,
    quote_boundary,
    require_email,
    require_text,
    span,
)

DEAL_REF = re.compile(r"\bdeal\s*#?\s*(\d{4,9})\b", re.IGNORECASE)

REPLACE_DEAL = re.compile(
    r"\bto\s+replace\s+deal\s*#?\s*(\d{4,9})\b",
    re.IGNORECASE,
)

EXPIRED_REPLACEMENT_REQUEST = re.compile(
    r"\bdeal\s*#?\s*(\d{4,9})\s+expired\b"
    r".{0,100}?\bis\s+there\s+(?:a\s+)?(?:new|another)\s+deal\s+"
    r"to\s+replace\s+it\b",
    re.IGNORECASE | re.DOTALL,
)

# Sentence boundaries: terminal punctuation followed by whitespace or end of
# text, or a blank line.
SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\n[ \t]*\n")
QUESTION_OPENER = re.compile(
    r"^\s*(?:is|are|should|can|could|do|does|will|would)\b",
    re.IGNORECASE,
)
# A question after a short leading clause: "If so, is there another deal ...".
# The auxiliary must be followed by a subject pronoun (an inverted question),
# so a statement such as "As agreed, will replace deal 1234" is not caught.
CLAUSE_QUESTION = re.compile(
    r"^\s*[^,.;:?!\n]{1,40},\s*"
    r"(?:is|are|should|can|could|do|does|will|would)\s+"
    r"(?:there|you|we|i|it|this|that|they|he|she)\b",
    re.IGNORECASE,
)

# Counterparty names must start with a capital letter, so the keywords are
# case-insensitive locally instead of compiling the whole pattern with
# IGNORECASE.
TERMINATED_CONTRACT = re.compile(
    r"(?i:\bcontract\b).{0,180}?(?i:\bexecuted\s+by\s+)"
    r"([A-Z][A-Za-z&.,' ]+?)(?i:\s+was\s+terminated\b)",
    re.DOTALL,
)

SENT_REPLACEMENT_CONTRACT = re.compile(
    r"(?i:\breplacement\s+contract\b).{0,180}?"
    r"(?i:\bwas\s+(?:subsequently\s+)?sent\s+to\s+)"
    r"([A-Z][A-Za-z&.,' ]+?)(?i:,\s*but\b|\s+but\b)",
    re.DOTALL,
)

PENDING_SIGNATURE = re.compile(
    r"\bhas\s+not\s+(?:yet\s+)?executed\s+and\s+returned\b",
    re.IGNORECASE,
)

# Maximum characters between a termination and a replacement contract for the
# two to be linked, and between the replacement and its pending-signature note.
PAIRING_WINDOW = 400
PENDING_WINDOW = 200


def _relation(
    relation: str,
    entity_type: str,
    identifier_kind: str,
    source_entity: str | None,
    target_entity: str | None,
    status: str,
    basis: str,
    source_file: str | None,
    evidence: list[dict],
) -> dict:
    return {
        "relation": relation,
        "entity_type": entity_type,
        "identifier_kind": identifier_kind,
        "source_entity": source_entity,
        "target_entity": target_entity,
        "status": status,
        "basis": basis,
        "source_file": source_file,
        "evidence": evidence,
    }


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """Start and end offsets of the sentence containing ``text[start:end]``."""
    sentence_start = 0
    for boundary in SENTENCE_END.finditer(text, 0, start):
        sentence_start = boundary.end()
    closing = SENTENCE_END.search(text, end)
    sentence_end = closing.end() if closing else len(text)
    return sentence_start, sentence_end


def _is_question(sentence: str) -> bool:
    stripped = sentence.strip()
    return (
        stripped.endswith("?")
        or bool(QUESTION_OPENER.match(stripped))
        or bool(CLAUSE_QUESTION.match(stripped))
    )


def _distinct_deals(
    pattern_matches: list[re.Match],
    exclude: str,
) -> dict[str, re.Match]:
    """First match per deal number, ignoring the replaced deal itself."""
    found: dict[str, re.Match] = {}
    for match in pattern_matches:
        number = match.group(1)
        if number != exclude and number not in found:
            found[number] = match
    return found


def _deal_relations(
    subject: str,
    text: str,
    field: str,
    source_file: str | None,
) -> list[dict]:
    relations = []

    for target in REPLACE_DEAL.finditer(text):
        target_id = target.group(1)
        target_span = span(field, target, "target")
        sentence_start, sentence_end = _sentence_bounds(
            text, target.start(), target.end()
        )

        if _is_question(text[sentence_start:sentence_end]):
            relations.append(_relation(
                "replacement_requested", "deal", "deal_number",
                None, target_id, "requested", HYPOTHESIS, source_file,
                [target_span],
            ))
            continue

        in_sentence = _distinct_deals(
            list(DEAL_REF.finditer(text, sentence_start, target.start())),
            exclude=target_id,
        )
        in_subject = _distinct_deals(
            list(DEAL_REF.finditer(subject)), exclude=target_id
        )

        if len(in_sentence) == 1:
            (source_id, source_match), = in_sentence.items()
            relations.append(_relation(
                "replaces", "deal", "deal_number",
                source_id, target_id, "stated", OBSERVED, source_file,
                [span(field, source_match, "source"), target_span],
            ))
        elif not in_sentence and len(in_subject) == 1:
            (source_id, source_match), = in_subject.items()
            relations.append(_relation(
                "replaces", "deal", "deal_number",
                source_id, target_id, "stated", INFERRED, source_file,
                [span("subject", source_match, "source"), target_span],
            ))
        else:
            # The replacement is stated, but which deal replaces it is
            # missing or ambiguous. Record it without guessing.
            relations.append(_relation(
                "replaces", "deal", "deal_number",
                None, target_id, "source_unresolved", OBSERVED, source_file,
                [target_span],
            ))

    for request in EXPIRED_REPLACEMENT_REQUEST.finditer(text):
        relations.append(_relation(
            "replacement_requested", "deal", "deal_number",
            None, request.group(1), "requested", HYPOTHESIS, source_file,
            [span(field, request, "target")],
        ))

    return relations


def _contract_relations(
    text: str,
    field: str,
    source_file: str | None,
) -> list[dict]:
    quoted_from = quote_boundary(text) if field == "body" else None
    relations = []

    terminations = list(TERMINATED_CONTRACT.finditer(text))
    for terminated in terminations:
        relations.append(_relation(
            "terminated", "contract", "counterparty_name",
            terminated.group(1).strip(), None, "stated", OBSERVED,
            source_file,
            [span(field, terminated, "source", quoted_from)],
        ))

    for sent in SENT_REPLACEMENT_CONTRACT.finditer(text):
        evidence = [span(field, sent, "source", quoted_from)]

        preceding = [
            terminated for terminated in terminations
            if terminated.end() <= sent.start()
            and sent.start() - terminated.end() <= PAIRING_WINDOW
        ]
        old_counterparty = None
        basis = OBSERVED
        if preceding:
            terminated = preceding[-1]
            old_counterparty = terminated.group(1).strip()
            basis = INFERRED
            evidence.append(span(field, terminated, "target", quoted_from))

        pending = PENDING_SIGNATURE.search(
            text, sent.end(), sent.end() + PENDING_WINDOW
        )
        if pending:
            evidence.append(span(field, pending, "status", quoted_from))

        relations.append(_relation(
            "replaces", "contract", "counterparty_name",
            sent.group(1).strip(), old_counterparty,
            "pending_signature" if pending else "sent",
            basis, source_file, evidence,
        ))

    return relations


def _deduplicate(relations: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for relation in relations:
        key = (
            relation["relation"],
            relation["entity_type"],
            relation["source_entity"],
            relation["target_entity"],
        )
        if key not in seen:
            seen.add(key)
            unique.append(relation)
    return unique


def extract_relations(
    email: dict,
    source_file: str | None = None,
) -> list[dict]:
    """Extract deal and contract relations from one parsed email.

    Deal relations are read from the sender's own text only: a quoted chain
    belongs to another message, whose subject may differ. Contract relations
    are read from the full body, and spans inside the quoted chain are flagged
    with ``in_quoted_text``. If ``body`` is absent, ``own_text`` is used and
    the spans say so.

    Raises:
        TypeError: if ``email`` is not a mapping or a text field is not a string.
    """
    require_email(email)
    subject = require_text(email.get("subject"), "subject")
    own_text = require_text(email.get("own_text"), "own_text")
    body = require_text(email.get("body"), "body")

    relations = _deal_relations(subject, own_text, "own_text", source_file)
    if body:
        relations += _contract_relations(body, "body", source_file)
    else:
        relations += _contract_relations(own_text, "own_text", source_file)

    return _deduplicate(relations)
