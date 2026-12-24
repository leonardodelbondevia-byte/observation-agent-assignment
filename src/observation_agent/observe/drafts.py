"""Evidence packages for the drafter, and the checks a draft must pass.

A draft is free text from a model, so the checks bound what it may contain:
every number, quoted passage and evidence id must come from its package. They
cannot prove that a sentence follows from the evidence it cites; the published
draft says so.
"""
from __future__ import annotations

import json
import re

from observation_agent.artifacts import privacy, validate
from observation_agent.observe import config
from observation_agent.observe.scoring import shown_quotes

_CITE = re.compile(r"\[(E\d+(?:\s*,\s*E\d+)*)\]")
_NUMBER = re.compile(r"\d+(?:[.,:/-]\d+)*")
_LIST_NUMBER = re.compile(r"^\s*(?:#+\s*)?(?:step\s+)?\d+[.):]\s", re.IGNORECASE | re.MULTILINE)
_QUOTED = re.compile(r'"([^"\n]{15,})"')
MIN_CHARS, MAX_CHARS = 400, 12_000
NOTICE = ("> Draft proposal, written by an agent from the cited messages and checked by code. It names no owner, sets "
          "no deadline and proves no saving. A person must review it before use.\n")


def selected(documents: list[dict]) -> list[dict]:
    return [d for d in documents if d["occurrences"] >= config.DRAFT_MIN_OCCURRENCES and d["confidence"] != "low"
            and shown_quotes(d) >= config.DRAFT_MIN_SHOWN_QUOTES][:config.MAX_DRAFTS]


def package(document: dict) -> dict:
    """What the drafter sees: shown quotes only, no path, no Message-ID, no dollars."""
    return {"opportunity_id": document["opportunity_id"], "artifact": config.DRAFT_KINDS[document["kind"]],
            "name": document["name"], "description": document["description"],
            "waits": [s["reason"] for s in document["stalls"]], "open_questions": document["open_questions"],
            "evidence": [{"id": e["evidence_id"], "date": e["date"], "quote": e["quote"]["text"]}
                         for e in document["evidence"] if e["quote"]]}


def package_text(pack: dict) -> str:
    return json.dumps(pack, indent=1, ensure_ascii=False) + "\n"


def repeats(markdown: str, withheld: list[str]) -> bool:
    """Does the draft repeat a number or a quoted passage of a withheld text?"""
    numbers = {n for t in withheld for n in _NUMBER.findall(t) if len(n) > 2}
    return (bool(numbers & set(_NUMBER.findall(markdown)))
            or any(q.strip(" .,;") in t for q in _QUOTED.findall(markdown) for t in withheld))


def problems(markdown: str, pack: dict, names: dict) -> list[str]:
    """Codes only; empty when the draft may be published."""
    found = []
    ids = {e["id"] for e in pack["evidence"]}
    cited = {i.strip() for group in _CITE.findall(markdown) for i in group.split(",")}
    source = package_text(pack)
    texts = [e["quote"] for e in pack["evidence"]] + [pack["name"], pack["description"], *pack["waits"], *pack["open_questions"]]
    if not MIN_CHARS <= len(markdown) <= MAX_CHARS:
        found.append("draft_length")
    if not markdown.lstrip().startswith("# "):
        found.append("no_title")
    if not markdown.isascii():
        found.append("not_ascii")
    if cited - ids:
        found.append("unknown_evidence_id")
    if len(cited & ids) < 3:
        found.append("fewer_than_3_citations")
    plain = _LIST_NUMBER.sub("", _CITE.sub("", markdown))
    if set(_NUMBER.findall(plain)) - set(_NUMBER.findall(source)):
        found.append("number_not_in_package")
    if any(not any(q.strip(" .,;") in t for t in texts) for q in _QUOTED.findall(markdown)):
        found.append("quote_not_in_package")
    if any(not _CITE.search(s) and "[TO CONFIRM" not in s for s in re.split(r"(?m)^## ", markdown)[1:]):
        found.append("section_without_evidence")
    if validate.forbidden_claims(markdown):
        found.append("claims_a_saving")
    rules = {r for f in privacy.markdown_findings(markdown, set(), names)[0] for r in f["rules"]}
    return found + [f"privacy_{r}" for r in sorted(rules)]
