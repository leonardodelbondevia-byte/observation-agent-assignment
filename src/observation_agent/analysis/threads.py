"""Reconstruct conversation threads and their message sequences.

The corpus carries no In-Reply-To or References headers, so threads are
inferred with a fixed, documented rule:

1. Messages are grouped by normalized subject (RE/FW prefixes removed).
2. Within a group, in chronological order, an original message (no RE/FW
   prefix and no quoted chain in its body) starts a new thread: the same
   subject sent again is a new occurrence.
3. A continuation joins the most recent thread of its group that shares at
   least one participant with it and whose last message is no more than
   MAX_GAP earlier. Otherwise it starts a thread whose root is not in the corpus.
   Continuations are replies, forwards, and messages without a prefix whose
   body quotes an earlier message: Lotus Notes forwards often keep the subject
   unchanged and only add a "Forwarded by" block.
4. Messages with an empty subject or no usable date are single-message threads.

Threads are therefore an inference, and every thread says how it was built.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from statistics import median

from observation_agent.analysis.loader import ref, sort_key

MAX_GAP = timedelta(days=30)
METHOD = "normalized-subject + reply/forward prefix or quoted chain + shared participant + 30-day gap"


def participants_of(message: dict) -> set[str]:
    return set(message["from"]) | set(message["to"]) | set(message["cc"])


def _kind(message: dict) -> str:
    if message["is_reply"]:
        return "reply"
    if message["is_forward"]:
        return "forward"
    if message["has_quoted_chain"]:
        return "quoted"
    return "original"


def _hours(start: str, end: str) -> float:
    delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    return round(delta.total_seconds() / 3600, 2)


def group_threads(messages: list[dict]) -> list[list[dict]]:
    """Partition messages into threads, each in chronological order."""
    threads: list[list[dict]] = []
    open_by_subject: dict[str, list[dict]] = {}

    for message in sorted(messages, key=sort_key):
        subject = message["subject_normalized"]
        if not subject or message["when"] is None:
            threads.append([message])
            continue

        candidates = open_by_subject.setdefault(subject, [])
        target = None
        if _kind(message) != "original":
            instant = datetime.fromisoformat(message["when"])
            people = participants_of(message)
            for thread in reversed(candidates):
                last = datetime.fromisoformat(thread["members"][-1]["when"])
                if instant - last <= MAX_GAP and people & thread["participants"]:
                    target = thread
                    break

        if target is None:
            target = {"members": [], "participants": set()}
            candidates.append(target)
            threads.append(target["members"])
        target["members"].append(message)
        target["participants"] |= participants_of(message)

    threads.sort(key=lambda members: sort_key(members[0]))
    return threads


def thread_id(members: list[dict]) -> str:
    return "t-" + hashlib.sha256(members[0]["path"].encode("utf-8")).hexdigest()[:12]


def describe_thread(members: list[dict]) -> dict:
    root = members[0]
    sequence = []
    response_hours = []
    previous = None
    for step, message in enumerate(members, start=1):
        since = None
        sender_changed = None
        if previous is not None and previous["when"] and message["when"]:
            since = _hours(previous["when"], message["when"])
            sender_changed = set(previous["from"]) != set(message["from"])
            if sender_changed:
                response_hours.append(since)
        sequence.append(
            {
                "step": step,
                "kind": _kind(message),
                "path": message["path"],
                "message_id": message["message_id"],
                "date": message["when"],
                "from": message["from"],
                "to": message["to"],
                "cc": message["cc"],
                "hours_since_previous": since,
                "sender_changed": sender_changed,
            }
        )
        previous = message

    dated = [m["when"] for m in members if m["when"]]
    participants = sorted(set().union(*(participants_of(m) for m in members)))
    root_observed = _kind(root) == "original"
    if root["when"] is None or not root["subject_normalized"]:
        confidence = "low"
        reason = "no usable date or subject: kept as a single-message thread"
    elif root_observed:
        confidence = "high"
        reason = "starts with an original message; replies matched on subject and participants"
    else:
        confidence = "medium"
        reason = "starts with a reply, forward or quoted message: the original is not in the corpus"

    return {
        "finding_type": "inferred",
        "thread_id": thread_id(members),
        "subject": root["subject"],
        "subject_normalized": root["subject_normalized"],
        "subject_template": root["subject_template"],
        "message_count": len(members),
        "participants": participants,
        "senders": sorted({a for m in members for a in m["from"]}),
        "mailboxes": sorted({m["mailbox"] for m in members}),
        "first_date": min(dated) if dated else None,
        "last_date": max(dated) if dated else None,
        "duration_hours": _hours(min(dated), max(dated)) if len(dated) > 1 else 0.0 if dated else None,
        "response_hours": response_hours,
        "median_response_hours": round(median(response_hours), 2) if response_hours else None,
        "max_response_hours": max(response_hours) if response_hours else None,
        "reconstruction": {
            "method": METHOD,
            "root_observed": root_observed,
            "confidence": confidence,
            "reason": reason,
        },
        "sequence": sequence,
        "evidence": [ref(m) for m in members],
    }


def analyze_threads(messages: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """Return (thread descriptions, path -> thread_id)."""
    threads = [describe_thread(members) for members in group_threads(messages)]
    membership = {
        step["path"]: thread["thread_id"] for thread in threads for step in thread["sequence"]
    }
    return threads, membership
