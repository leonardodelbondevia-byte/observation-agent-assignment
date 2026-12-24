"""Deterministic text normalization for subjects and bodies.

Nothing here interprets meaning. Subjects are reduced to a comparable form,
and variable tokens (dates, months, numbers) are masked so that the same kind
of message sent on different days or for different identifiers groups together.
"""

from __future__ import annotations

import hashlib
import re

# Reply/forward prefixes, possibly repeated and mixed ("RE: FW: re:").
_PREFIX = re.compile(r"^\s*(?:(?:re|fw|fwd)\s*(?:\[\d+\])?\s*:\s*)+", re.IGNORECASE)
_REPLY = re.compile(r"^\s*re\s*(?:\[\d+\])?\s*:", re.IGNORECASE)
_FORWARD = re.compile(r"^\s*fwd?\s*(?:\[\d+\])?\s*:", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_WEEKDAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?"

# Order matters: full dates before partial ones, partial dates before bare numbers.
_MASKS = [
    (re.compile(r"\b\d{1,4}([/-])\d{1,2}\1\d{1,4}\b"), "<date>"),
    (re.compile(r"\b\d{1,2}/\d{2,4}\b"), "<period>"),
    (re.compile(rf"\b{_WEEKDAY}\b,?", re.IGNORECASE), "<weekday>"),
    (
        re.compile(
            rf"\b{_MONTH}\b\.?(?:\s*\d{{1,2}}(?:st|nd|rd|th)?\b,?)?(?:\s*'?\d{{4}}\b|\s*'?\d{{2}}\b)?",
            re.IGNORECASE,
        ),
        "<month>",
    ),
    (re.compile(r"\b\d+(?:[.,]\d+)*\b"), "<n>"),
]
_PLACEHOLDER = re.compile(r"<(?:date|period|weekday|month|n)>")
_WORD = re.compile(r"[a-z][a-z0-9&']*[a-z0-9]|[a-z]")

# Function words that never identify a topic on their own. Kept deliberately
# small: it removes grammar, not business vocabulary.
STOPWORDS = frozenset(
    """
    a an and are as at be but by for from has have i in is it its of on or our
    re fw fwd the this that to we with you your me my us was were will not no
    yes please thanks thank hi hello all any can do if so up out about into
    """.split()
)


def strip_prefixes(subject: str) -> str:
    return _PREFIX.sub("", subject or "").strip()


def is_reply(subject: str) -> bool:
    return bool(_REPLY.match(subject or ""))


def is_forward(subject: str) -> bool:
    return bool(_FORWARD.match(subject or ""))


def normalize_subject(subject: str) -> str:
    """Subject without RE/FW prefixes, lowercased, whitespace collapsed."""
    return _WHITESPACE.sub(" ", strip_prefixes(subject)).strip().lower()


def subject_template(subject: str) -> str:
    """Normalized subject with dates, months, weekdays and numbers masked."""
    text = normalize_subject(subject)
    for pattern, placeholder in _MASKS:
        text = pattern.sub(placeholder, text)
    return _WHITESPACE.sub(" ", text).strip()


def content_terms(text: str) -> list[str]:
    """Literal words of a subject or template, without placeholders or stopwords."""
    text = _PLACEHOLDER.sub(" ", text.lower())
    return [
        word
        for word in _WORD.findall(text)
        if word not in STOPWORDS and len(word) >= 3 and not word.isdigit()
    ]


def body_fingerprint(own_text: str) -> str | None:
    """Hash of the sender's own text with variable tokens masked.

    Two messages share a fingerprint when they are the same text apart from
    dates and numbers: the signature of a templated or repeated message.
    Empty text has no fingerprint.
    """
    text = _WHITESPACE.sub(" ", (own_text or "").lower()).strip()
    if not text:
        return None
    for pattern, placeholder in _MASKS:
        text = pattern.sub(placeholder, text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[1] if "@" in address else ""


# Words that end in "s" but are not plurals of another subject word.
_NOT_PLURAL = frozenset(
    """
    news gas plus bus its has was yes this thus always series species status
    analysis basis crisis lens alias canvas atlas texas kansas
    """.split()
)


def _singular_forms(word: str) -> list[str]:
    """Possible singulars of a word, most specific rule first. Rules only."""
    if word in _NOT_PLURAL or len(word) < 4 or not word.endswith("s"):
        return []
    if word.endswith(("ss", "us", "is")):
        return []
    forms = []
    if word.endswith("ies") and len(word) > 4:
        forms.append(word[:-3] + "y")
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        forms.append(word[:-2])
    forms.append(word[:-1])
    return forms


def plural_map(vocabulary) -> dict[str, str]:
    """Map each plural word to its singular, when both are in the vocabulary.

    A word is merged only when a singular form produced by the rules is
    itself observed, so "deals" joins "deal" but "gas" never becomes "ga".
    Words that only appear in their plural form are left as they are.
    """
    words = set(vocabulary)
    mapping = {}
    for word in sorted(words):
        for form in _singular_forms(word):
            if form in words and form != word:
                mapping[word] = form
                break
    return mapping


def term_key(word: str, mapping: dict[str, str]) -> str:
    return mapping.get(word, word)
