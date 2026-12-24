"""Publication guards that the name rules cannot express.

Two rules, applied to every published string (free text and identifiers):

- ``original_mailbox_id``: an original corpus directory name, in any case and
  with "-", "_" or a space between its parts. The names come from
  ``MailboxMap.original_ids()`` at run time and are held in memory only; with
  no corpus at hand the rule has nothing to match and the other rule still runs.
- ``reviewed_term``: a word a reviewer marked for withholding. The register
  below holds only a salted SHA-256 of each normalized word, never the word,
  so publishing the register does not publish the term. This hides the term
  from casual reading only: anyone holding the corpus can test its words
  against the hash.

Findings carry the rule name only, never the matched text.
"""
from __future__ import annotations

import hashlib
import re
from typing import Iterable

SALT = "observation-agent/reviewed-terms/v1"
ORIGINAL_MAILBOX_RULE = "original_mailbox_id"
REVIEWED_TERM_RULE = "reviewed_term"
_LETTERS = re.compile(r"[A-Za-z]+")


def term_hash(word: str) -> str:
    return hashlib.sha256(f"{SALT}\0{word.lower()}".encode("utf-8")).hexdigest()


# Reviewer decisions. Add an entry with term_hash(word); never the word itself.
REVIEWED_TERMS: tuple[dict, ...] = (
    {
        "id": "rt-1",
        "sha256": "54da8c87c00b5f8663559bf784fd05ae27053112cbb42a79a196fa09305e8b22",
        "classification": "pending_review",
        "decision": "withhold",
        "reason": (
            "A capitalized word naming a contract counterparty in one corpus message and in one reviewer case. "
            "In context it acts as an organization name, but it may also be a family name; it is not in the "
            "header name dictionary, so no name rule detects it. Withheld until someone confirms its nature."
        ),
        "seen_in": "one message; reviewer case masked_counterparty_m1_m2",
    },
    {
        "id": "rt-2",
        "sha256": "d64af82b596b440027251fe74742b08a5b52709c4f8a837a72ae5f2250ca10a9",
        "classification": "pending_review",
        "decision": "withhold",
        "reason": (
            "A capitalized word that names a contract in one reviewer case; in the same corpus message it also "
            "begins the name of the party that executed that contract. It may be a contract or lease name or a "
            "family name, and nothing in the data settles which; it is not in the header name dictionary, so no "
            "name rule detects it. Withheld until someone confirms its classification."
        ),
        "seen_in": "one message; reviewer case masked_counterparty_m1_m2 (documented_issue)",
    },
)

REVIEWED_HASHES = frozenset(t["sha256"] for t in REVIEWED_TERMS if t["decision"] == "withhold")


def mailbox_variants(original_ids: Iterable[str]) -> list[re.Pattern]:
    patterns = []
    for name in sorted(original_ids):
        parts = [re.escape(p) for p in re.split(r"[-_ ]+", name.lower()) if p]
        if not parts:
            continue
        body = r"[-_ ]".join(parts)
        patterns.append(re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])", re.IGNORECASE))
    return patterns


def reviewed_term_found(text: str, hashes: frozenset[str] = REVIEWED_HASHES) -> bool:
    return any(term_hash(w) in hashes for w in _LETTERS.findall(text))


def mask_reviewed_terms(text: str, hashes: frozenset[str] = REVIEWED_HASHES, mask: str = "[withheld]") -> str:
    """The text with every reviewed word replaced, letter run by letter run."""
    return _LETTERS.sub(lambda m: mask if term_hash(m.group()) in hashes else m.group(), text)


class Guard:
    """Both rules, with the original mailbox names held in memory only."""

    __slots__ = ("_patterns",)

    def __init__(self, original_ids: Iterable[str] = ()):
        self._patterns = mailbox_variants(original_ids)

    def __repr__(self) -> str:  # never shows the names
        return f"Guard({len(self._patterns)} mailbox names, {len(REVIEWED_HASHES)} reviewed terms)"

    __str__ = __repr__

    @property
    def knows_mailboxes(self) -> bool:
        return bool(self._patterns)

    def findings(self, text: str) -> list[str]:
        rules = []
        if any(p.search(text) for p in self._patterns):
            rules.append(ORIGINAL_MAILBOX_RULE)
        if reviewed_term_found(text):
            rules.append(REVIEWED_TERM_RULE)
        return rules


NO_MAILBOXES = Guard()


def mask_published(items, hashes: frozenset[str] = REVIEWED_HASHES):
    """A copy of ``items`` ready to publish, and what was masked.

    A text span (a dict with "text", "start" and "end") whose text holds a
    reviewed word is withheld whole: its text becomes null and
    ``text_status: withheld_privacy``; path, Message-ID, field and offsets stay,
    so the span still points at its exact place in the message. Any other
    string has the reviewed word itself replaced. Validation runs on the
    unmasked records before this, so no check is weakened.
    """
    counts = {"spans_withheld": 0, "strings_masked": 0}

    def walk(node):
        if isinstance(node, dict):
            if (isinstance(node.get("text"), str) and "start" in node and "end" in node
                    and reviewed_term_found(node["text"], hashes)):
                counts["spans_withheld"] += 1
                out = {k: (None if k == "text" else walk(v)) for k, v in node.items()}
                out["text_status"] = "withheld_privacy"
                return out
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        if isinstance(node, str) and reviewed_term_found(node, hashes):
            counts["strings_masked"] += 1
            return mask_reviewed_terms(node, hashes)
        return node

    return walk(items), counts
