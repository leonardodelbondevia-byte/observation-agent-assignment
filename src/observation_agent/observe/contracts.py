"""Shape of every agent answer. A malformed answer is refused whole, never repaired.

Refusal reasons are fixed codes: they go to the ledger and back to the agent,
so they never carry text from a message.
"""
from __future__ import annotations

import json
import re

from observation_agent.observe import config, effort

CONFIDENCE = ("high", "medium", "low")
_FENCE = re.compile(r"\A\s*```(?:json)?\s*\n(.*)\n```\s*\Z", re.DOTALL)


class Refused(ValueError):
    """The whole answer is refused; the message is a code."""


def load(raw: str) -> dict:
    fenced = _FENCE.match(raw)
    try:
        data = json.loads(fenced.group(1) if fenced else raw)
    except json.JSONDecodeError:
        raise Refused("not_json") from None
    if not isinstance(data, dict):
        raise Refused("not_an_object")
    return data


def need(condition: bool, code: str) -> None:
    if not condition:
        raise Refused(code)


def text(value, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and "\n" not in value.strip()


def _evidence(items, code: str) -> None:
    need(isinstance(items, list) and len(items) > 0, code)
    for item in items:
        need(isinstance(item, dict) and set(item) == {"path", "quote"}
             and all(isinstance(v, str) for v in item.values()), code)


def observer(raw: str, batch: dict) -> dict:
    data = load(raw)
    need(set(data) == {"batch_id", "checkpoints", "unread", "observations"}, "wrong_fields")
    need(data["batch_id"] == batch["batch_id"], "wrong_batch_id")
    need(data["checkpoints"] == batch["checkpoints"], "checkpoints_do_not_match")
    need(data["unread"] == [], "unread_messages")
    need(isinstance(data["observations"], list) and len(data["observations"]) <= config.MAX_OBSERVATIONS,
         "wrong_observations")
    for item in data["observations"]:
        need(isinstance(item, dict) and set(item) == {"process", "kind", "evidence", "stall", "confidence"},
             "wrong_observation_fields")
        need(text(item["process"], 120), "wrong_process")
        need(item["kind"] in effort.KINDS, "unknown_kind")
        need(item["confidence"] in CONFIDENCE, "unknown_confidence")
        _evidence(item["evidence"], "wrong_evidence")
        if item["stall"] is not None:
            need(isinstance(item["stall"], dict) and set(item["stall"]) == {"reason", "evidence"}
                 and text(item["stall"]["reason"], 160), "wrong_stall")
            _evidence(item["stall"]["evidence"], "wrong_stall")
    return data


def synthesis(raw: str, known: set[str]) -> dict:
    """Every observation id is used exactly once: in one process or in ``unassigned``."""
    data = load(raw)
    need(set(data) == {"processes", "unassigned"}, "wrong_fields")
    need(isinstance(data["processes"], list) and isinstance(data["unassigned"], list), "wrong_fields")
    used = list(data["unassigned"])
    for item in data["processes"]:
        need(isinstance(item, dict) and set(item) == {"label", "description", "observation_ids", "open_questions"},
             "wrong_process_fields")
        need(text(item["label"], 120), "wrong_label")
        need(text(item["description"], 500), "wrong_description")
        need(isinstance(item["open_questions"], list) and all(text(q, 300) for q in item["open_questions"]),
             "wrong_open_questions")
        need(isinstance(item["observation_ids"], list) and len(item["observation_ids"]) > 0, "process_without_observations")
        used += item["observation_ids"]
    need(all(isinstance(i, str) for i in used), "unknown_observation_id")
    need(set(used) <= known, "unknown_observation_id")
    need(len(used) == len(set(used)), "observation_used_twice")
    need(set(used) == known, "observation_missing")
    return data


def review(raw: str, refs: set[str]) -> dict:
    data = load(raw)
    need(set(data) == {"complete", "findings"} and data["complete"] is True, "review_not_complete")
    need(isinstance(data["findings"], list), "wrong_fields")
    for item in data["findings"]:
        need(isinstance(item, dict) and set(item) == {"ref", "kind", "severity"}, "wrong_finding_fields")
        need(item["ref"] in refs, "unknown_ref")
        need(item["severity"] in ("block", "review") and text(item["kind"], 200), "wrong_finding")
    return data
