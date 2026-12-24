"""From validated observations and a synthesis to ranked opportunities.

Counts, months, hours, dollars and ranks are computed here, never by a model.

An occurrence is one thread with evidence in the sender's own words, dated by
its earliest such message. Text in a quoted chain restates another message and
is never counted. Only occurrences that an agent quoted and code validated are
counted, so each figure is a floor for what the archive holds, not a census.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

from observation_agent import commercial_ids
from observation_agent.analysis import opportunities as op
from observation_agent.observe import config, effort
from observation_agent.observe.batches import _digest


def observation_refs(results: list[dict]) -> dict[str, dict]:
    """Short ids (o001, ...) for the synthesis, in a stable order."""
    ordered = [o for r in sorted(results, key=lambda r: r["batch_id"]) for o in r["observations"]]
    return {f"o{i:03d}": o for i, o in enumerate(ordered, 1)}


def synthesis_lines(refs: dict[str, dict]) -> str:
    lines = []
    for ref, o in refs.items():
        stall = f" | waits: {o['stall']['reason']}" if o["stall"] else ""
        mailbox = o["evidence"][0]["path"].split("/", 1)[0]
        lines.append(f"{ref} | {o['kind']} | {len(o['evidence'])} messages | {mailbox} | {o['process']}{stall}")
    return "\n".join(lines) + "\n"


def _merge_evidence(observations: list[dict]) -> list[dict]:
    """One entry per message; a quote that can be shown wins over a withheld one."""
    best: dict[str, dict] = {}
    for o in observations:
        for e in o["evidence"]:
            kept = best.get(e["path"])
            if kept is None or (e["in_quoted_text"], e["quote"] is None) < (kept["in_quoted_text"], kept["quote"] is None):
                best[e["path"]] = e
    return list(best.values())


def _date(message: dict) -> str | None:
    return message["when"][:10] if message.get("when") and message["date_quality"] == "ok" else None


def _estimate(kind: str, occurrences: int, months: int) -> tuple[dict, dict]:
    minutes = dict(zip(effort.SCENARIOS, effort.MINUTES[kind]))
    total = {s: minutes[s] * occurrences for s in effort.SCENARIOS}
    window_hours, window_usd = op.hours_and_usd(total)
    month_hours, month_usd = op.hours_and_usd(total, months)
    exact = {"hours_per_month": month_hours, "usd_per_month": month_usd,
             "window_hours": window_hours, "window_usd": window_usd}
    return {"status": "hypothesis", "minutes_per_occurrence": minutes,
            **{k: {s: op.round2(v[s]) for s in effort.SCENARIOS} for k, v in exact.items()}}, exact


def _confidence(occurrences: int, months: int, sustained: bool) -> str:
    if sustained and occurrences >= 12:
        return "high"
    return "medium" if occurrences >= 6 and months >= 3 else "low"


class Scorer:
    def __init__(self, messages: list[dict], anchors: set[str], existing: dict | None = None):
        self.by_path = {m["path"]: m for m in messages}
        self.dated = [m for m in messages if _date(m)]
        self.anchors = anchors
        self.domains: dict[str, set] = defaultdict(set)
        for m in messages:
            for address in m["from"] + m["to"] + m["cc"]:
                if "@" in address:
                    self.domains[address.split("@", 1)[1].lower()].add(address)
        self.cited_by: dict[str, set] = defaultdict(set)
        for o in (existing or {}).get("opportunities", []):
            for e in o["evidence"]:
                self.cited_by[e["path"]].add(o["opportunity_id"])

    def opportunity(self, process: dict, refs: dict[str, dict]) -> tuple[dict, dict]:
        observations = [refs[i] for i in process["observation_ids"]]
        evidence = _merge_evidence(observations)
        threads: dict[str, list[str]] = defaultdict(list)
        for e in evidence:
            date = _date(self.by_path[e["path"]])
            if date and not e["in_quoted_text"]:
                threads[self.by_path[e["path"]]["thread_id"]].append(date)
        starts = {t: min(dates) for t, dates in threads.items()}
        weight = Counter()
        for o in observations:
            weight[o["kind"]] += len(o["evidence"])
        kind = min(weight, key=lambda k: (-weight[k], effort.KINDS.index(k)))
        window = op.observation_window({self.by_path[e["path"]]["mailbox"] for e in evidence}, self.dated)
        frequency = op.evaluate_frequency([d[:7] for d in starts.values()], max(1, window["months"]))
        estimate, exact = _estimate(kind, len(starts), max(1, window["months"]))
        sustained = frequency["monthly_rate_status"] == "sufficient"

        items = []
        for e in sorted(evidence, key=lambda e: (_date(self.by_path[e["path"]]) or "9", e["path"])):
            items.append({"evidence_id": f"E{len(items) + 1}", "path": e["path"], "message_id": e["message_id"],
                          "date": _date(self.by_path[e["path"]]),
                          "role": "restatement" if e["in_quoted_text"] else "occurrence",
                          "quote": e["quote"], "quote_status": e["quote_status"]})
        stalls = {}
        for o in observations:
            if o["stall"]:
                same = stalls.setdefault(o["stall"]["reason"].lower(), {"reason": o["stall"]["reason"], "evidence": []})
                same["evidence"] += [{k: e[k] for k in ("path", "message_id", "quote", "quote_status")}
                                     for e in o["stall"]["evidence"]]
        document = {
            "opportunity_id": "ob-" + _digest(*sorted(o["observation_id"] for o in observations))[:12],
            "name": process["label"].strip(), "description": process["description"].strip(), "kind": kind,
            "confidence": _confidence(len(starts), frequency["active_months"], sustained),
            "occurrences": len(starts), "distinct_days": len(set(starts.values())),
            "first_date": min(starts.values(), default=None), "last_date": max(starts.values(), default=None),
            "occurrences_by_month": frequency["incidents_by_month"], "window": window,
            "frequency": {"basis": "sustained" if sustained else "sparse",
                          "occurrences_per_month": op.ratio(Decimal(len(starts)) / max(1, window["months"]))},
            "estimate": estimate,
            "stalls": [stalls[k] for k in sorted(stalls)],
            "participants": op.participant_roles(sorted(e["path"] for e in evidence), self.by_path, self.anchors, self.domains),
            "evidence": items,
            "open_questions": [q.strip() for q in process["open_questions"]],
            "also_cited_by": sorted({i for e in evidence for i in self.cited_by.get(e["path"], ())}),
        }
        return document, {"exact": exact, "threads": set(starts)}

    def build(self, synthesis: dict, refs: dict[str, dict]) -> dict:
        scored = [self.opportunity(p, refs) for p in synthesis["processes"]]
        scored.sort(key=lambda s: (-s[1]["exact"]["usd_per_month"]["base"], -s[0]["occurrences"], s[0]["opportunity_id"]))
        kept = [s for s in scored if not missing_support(s[0])]
        excluded = Counter(r for s in scored for r in missing_support(s[0])[:1])
        for rank, (document, _) in enumerate(kept, 1):
            document["rank"] = rank
        documents = commercial_ids.PublicMask().publish([d for d, _ in kept])
        return {"opportunities": documents, "totals": self.totals(kept), "excluded": dict(sorted(excluded.items())),
                "processes_proposed": len(scored), "observations_unassigned": len(synthesis["unassigned"])}

    @staticmethod
    def totals(kept: list) -> dict:
        """A thread that supports two opportunities is counted once, for the higher rank."""
        seen: set[str] = set()
        shared = 0
        sums = {k: {s: Decimal(0) for s in effort.SCENARIOS} for k in ("hours_per_month", "usd_per_month")}
        for document, more in kept:
            new = more["threads"] - seen
            shared += len(more["threads"]) - len(new)
            seen |= new
            for key, values in sums.items():
                for s in effort.SCENARIOS:
                    values[s] += more["exact"][key][s] * len(new) / max(1, len(more["threads"]))
        return {"status": "hypothesis", **{k: {s: op.round2(v[s]) for s in effort.SCENARIOS} for k, v in sums.items()},
                "opportunities": len(kept), "occurrences_counted": len(seen), "shared_occurrences_counted_once": shared,
                "proven_savings": None}


def shown_quotes(document: dict) -> int:
    return sum(e["quote"] is not None and e["role"] == "occurrence" for e in document["evidence"])


def missing_support(document: dict) -> list[str]:
    """Why an opportunity may not be published; empty when it may."""
    return [code for code, ok in (
        ("too_few_occurrences", document["occurrences"] >= config.MIN_OCCURRENCES),
        ("too_few_days", document["distinct_days"] >= config.MIN_DAYS),
        ("too_few_quotes_to_show", shown_quotes(document) >= config.MIN_SHOWN_QUOTES)) if not ok]
