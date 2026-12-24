"""Evidence spans and input checks shared by the text extractors.

Every extracted fact points back to the exact characters it came from: the
message field, the character offsets inside that field, and the matched text.
Offsets are only meaningful against the field they name, so callers must never
relabel a span with a different field.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from observation_agent.parser import QUOTE_MARKER

# How a fact was established. Downstream consumers must not treat anything
# other than OBSERVED as something the message actually states.
OBSERVED = "observed"  # stated explicitly in a single span of text
INFERRED = "inferred"  # derived by linking separate spans (e.g. subject + body)
HYPOTHESIS = "hypothesis"  # asked, proposed or otherwise unresolved

TEXT_FIELDS = ("subject", "own_text", "body")


def require_text(value: object, field: str) -> str:
    """Return ``value`` as text, treating ``None`` as empty.

    Raises:
        TypeError: if ``value`` is neither ``str`` nor ``None``.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(
            f"Expected field '{field}' to be str or None, "
            f"got {type(value).__name__}."
        )
    return value


def require_email(email: object) -> Mapping:
    """Validate that ``email`` is a mapping with text-typed known fields.

    Raises:
        TypeError: if ``email`` is not a mapping or a known field is not text.
    """
    if not isinstance(email, Mapping):
        raise TypeError(
            f"Expected an email record (mapping), got {type(email).__name__}."
        )
    for field in TEXT_FIELDS:
        require_text(email.get(field), field)
    return email


def quote_boundary(body: str) -> int | None:
    """Offset where the quoted or forwarded chain starts in ``body``, if any."""
    match = QUOTE_MARKER.search(body)
    return match.start() if match else None


def span(
    field: str,
    match: re.Match,
    role: str,
    quoted_from: int | None = None,
) -> dict:
    """Build an evidence span for ``match`` found in message field ``field``.

    ``quoted_from`` is the quote boundary of ``field`` (only relevant for
    ``body``); a span at or after it is flagged as quoted text, i.e. written
    by someone other than the sender of this message.
    """
    return {
        "role": role,
        "field": field,
        "start": match.start(),
        "end": match.end(),
        "text": match.group(0),
        "in_quoted_text": quoted_from is not None
        and match.start() >= quoted_from,
    }
