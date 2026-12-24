"""Explicitly labelled business identifiers (meters, deals, contracts).

Only numbers introduced by their label ("Meter #829471", "Deal 314896",
"Contract #44662857") are extracted. Unlabelled numbers are never guessed to
be identifiers, so recall is deliberately traded for precision.

Known gaps: meter numbers written with a dash ("098-3740") and plural lists
("meters 098-3740 and 098-6261") are not extracted.
"""

from __future__ import annotations

import re

from observation_agent.evidence import OBSERVED, require_email, require_text

ENTITY_PATTERNS: dict[str, re.Pattern[str]] = {
    "meter": re.compile(
        r"\bmeter\s*(?:#|no\.?\s*)?(\d{4,8})\b",
        re.IGNORECASE,
    ),
    "deal": re.compile(
        r"\bdeal(?:\s+ticket)?\s*#?\s*(\d{4,9})\b",
        re.IGNORECASE,
    ),
    "contract": re.compile(
        r"\bcontract\s*#?\s*(\d{5,12})\b",
        re.IGNORECASE,
    ),
}

CONTEXT_CHARS = 100

# Fields scanned by extract_email_entities. The quoted chain in "body" is
# excluded on purpose: it repeats identifiers already counted in the message
# that originally carried them.
EMAIL_FIELDS = ("subject", "own_text")


def extract_entities(
    text: str,
    source_file: str | None = None,
    source_field: str = "own_text",
) -> list[dict]:
    """Extract labelled identifiers from ``text``.

    ``start`` and ``end`` are offsets into ``text``; ``source_field`` must name
    the message field ``text`` was taken from so the span can be re-located.
    Repeated mentions are kept as separate records.

    Raises:
        TypeError: if ``text`` is not a string.
    """
    if not isinstance(text, str):
        raise TypeError(
            f"Expected text to be str, got {type(text).__name__}."
        )

    entities = []
    for entity_type, pattern in ENTITY_PATTERNS.items():
        for match in pattern.finditer(text):
            start, end = match.span()
            entities.append({
                "entity_type": entity_type,
                "entity_id": match.group(1),
                "basis": OBSERVED,
                "source_file": source_file,
                "source_field": source_field,
                "evidence": match.group(0),
                "context": text[
                    max(0, start - CONTEXT_CHARS):end + CONTEXT_CHARS
                ],
                "start": start,
                "end": end,
            })

    entities.sort(key=lambda item: (item["start"], item["entity_type"]))
    return entities


def extract_email_entities(email: dict, source_file: str) -> list[dict]:
    """Extract identifiers from an email's subject and its own (unquoted) text.

    Raises:
        TypeError: if ``email`` is not a mapping or a text field is not a string.
    """
    require_email(email)
    entities = []
    for field in EMAIL_FIELDS:
        entities.extend(
            extract_entities(
                require_text(email.get(field), field),
                source_file=source_file,
                source_field=field,
            )
        )
    return entities
