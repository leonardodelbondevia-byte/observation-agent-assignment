"""Check every quote an agent proposes against the original message.

The checks are the production ones of analysis/opportunities.py: the text must
be in the inventory at exact offsets, the Message-ID must match the raw file,
the quote must be in the raw file, and the privacy rules decide whether it may
be shown. A quote is never repaired. What fails is dropped and counted.
"""
from __future__ import annotations

from collections import Counter

from observation_agent.analysis import opportunities as op
from observation_agent.artifacts import privacy
from observation_agent.observe import config, contracts
from observation_agent.observe.batches import _digest
from observation_agent.parser import QUOTE_MARKER


def locate(record: dict, quote: str) -> tuple[str, int, bool] | None:
    """(field, start, whether it lies in a quoted chain). The sender's own text comes first."""
    for field in ("own_text", "subject"):
        start = (record.get(field) or "").find(quote)
        if start >= 0:
            return field, start, False
    body = record.get("body") or ""
    start = body.find(quote)
    if start < 0:
        return None
    marker = QUOTE_MARKER.search(body)
    return "body", start, bool(marker and start + len(quote) > marker.start())


class Checker:
    def __init__(self, sources: op.Sources, names: dict):
        self.sources, self.names = sources, names

    def quote(self, path: str, quote: str, allowed: set[str]) -> tuple[dict | None, str]:
        """(evidence, "ok"), or (None, the reason it is dropped)."""
        if path not in allowed:
            return None, "path_not_in_batch"
        if "\n" in quote or not config.QUOTE_MIN_CHARS <= len(quote.strip()) <= config.QUOTE_MAX_CHARS:
            return None, "quote_length"
        quote = quote.strip()
        record = self.sources.records[path]
        found = locate(record, quote)
        if found is None:
            elsewhere = any(locate(self.sources.records[p], quote) for p in allowed)
            return None, "quote_from_another_message" if elsewhere else "quote_not_in_message"
        if not record.get("message_id"):
            return None, "message_without_id"
        try:
            self.sources.check_message_id(path, record["message_id"])
            if self.sources.raw_quote_check(path, quote) is None:
                return None, "quote_not_in_raw_file"
            field, start, quoted = found
            shown, status = op.make_quote(self.sources, self.names, path, field, start, start + len(quote), quote, quoted)
        except op.OpportunityError:
            return None, "source_check_failed"
        return {"path": path, "message_id": record["message_id"], "in_quoted_text": quoted, "field": field,
                "start": start, "end": start + len(quote), "quote": shown,
                "quote_status": status}, "ok"

    def evidence(self, items: list[dict], allowed: set[str], dropped: Counter) -> list[dict]:
        """The valid evidence, one entry per message."""
        out: dict[str, dict] = {}
        for item in items:
            entry, reason = self.quote(item["path"], item["quote"], allowed)
            if entry is None:
                dropped[reason] += 1
            elif item["path"] not in out or (out[item["path"]]["quote"] is None and entry["quote"]):
                out[item["path"]] = entry
        return list(out.values())

    def label(self, text: str) -> bool:
        return not privacy.text_rules(text, self.names)


def check_batch(raw: str, batch: dict, checker: Checker) -> dict:
    """The validated result of one batch. Raises contracts.Refused when it must be redone."""
    data = contracts.observer(raw, batch)
    allowed = set(batch["paths"])
    dropped: Counter = Counter()
    observations, proposed = [], 0
    for index, item in enumerate(data["observations"]):
        proposed += len(item["evidence"])
        evidence = checker.evidence(item["evidence"], allowed, dropped)
        if not evidence:
            dropped["observation_without_evidence"] += 1
            continue
        if not checker.label(item["process"]):
            dropped["observation_label_privacy"] += 1
            continue
        stall = None
        if item["stall"]:
            proof = checker.evidence(item["stall"]["evidence"], allowed, dropped)
            if not proof:
                dropped["stall_without_evidence"] += 1
            elif not checker.label(item["stall"]["reason"]):
                dropped["stall_label_privacy"] += 1
            else:
                stall = {"reason": item["stall"]["reason"].strip(), "evidence": proof}
        observations.append({
            "observation_id": f"o-{_digest(batch['batch_id'], str(index), item['process'])[:12]}",
            "process": item["process"].strip(), "kind": item["kind"], "confidence": item["confidence"],
            "stall": stall, "evidence": evidence})
    invalid = sum(dropped[r] for r in ("quote_not_in_message", "quote_from_another_message", "path_not_in_batch"))
    if proposed >= 4 and invalid * 2 > proposed:
        raise contracts.Refused("most_quotes_are_not_in_the_messages")
    return {"batch_id": batch["batch_id"], "observations": observations,
            "counts": {"observations_proposed": len(data["observations"]), "observations_kept": len(observations),
                       "quotes_proposed": proposed, "evidence_kept": sum(len(o["evidence"]) for o in observations)},
            "dropped": dict(sorted(dropped.items()))}
