"""Intervals between responses, from the pipeline's reconstructed threads.

The one place where the dashboard computes figures: descriptive statistics
(median and 90th percentile) over the ``response_hours`` the pipeline already
wrote to data/analysis/threads.jsonl. No rule of the analysis is repeated.

What is measured: the calendar hours between two consecutive dated messages
of a reconstructed thread, counted only when the sender changes (that is how
threads.py records ``response_hours``). It is the time between messages, not
the time a step took: work can be done long before the reply is sent, and
work that leaves no email is not seen at all.

Sample rules: no statistic below its minimum sample, and every statistic is
shown with its n. Per opportunity the same rules apply, so small samples get
no number. Only numbers leave this module: no thread subject, sender,
recipient, address or message text is kept.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import median

MIN_N_MEDIAN = 10
MIN_N_P90 = 20
# Upper bounds in hours; the last bucket is open.
BUCKETS = [(1, "under 1 hour"), (4, "1 to 4 hours"), (24, "4 to 24 hours"), (72, "1 to 3 days"),
           (168, "3 to 7 days"), (None, "7 days or more")]

MEASURE = ("Hours between two consecutive dated messages of a reconstructed thread, counted only when the "
           "sender changes. This is the time between messages, not the time a process step took.")
METHOD = {
    "median": f"Middle value of the sample (mean of the two middle values when n is even); computed only when "
              f"n is at least {MIN_N_MEDIAN}.",
    "p90": f"Nearest-rank 90th percentile: the smallest observed interval with at least 90% of the sample at or "
           f"below it; computed only when n is at least {MIN_N_P90}.",
    "hours": "Calendar hours, nights and weekends included; values rounded to 2 places.",
}
LIMITATIONS = [
    "Intervals between messages are not processing times: a reply can be sent long after the work was done, "
    "and work that produces no email is invisible here.",
    "Threads are reconstructed by the pipeline from subjects, prefixes, quoted chains and participants; an "
    "interval exists only where a thread has two consecutive dated messages from different senders.",
    "No process steps are timed: the flow-like texts the pipeline found are in no recognised format, so there "
    "is no step structure to measure.",
    f"An opportunity gets a median only with at least {MIN_N_MEDIAN} intervals and a 90th percentile only with "
    f"at least {MIN_N_P90}; smaller samples are shown with their n and no statistic.",
]


def p90_nearest_rank(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.9 * len(ordered)) - 1]


def summarize(values: list[float]) -> dict:
    """n, median and P90, each statistic only when the sample is large enough."""
    n = len(values)
    out = {"n": n, "median_hours": None, "p90_hours": None,
           "median_status": "computed" if n >= MIN_N_MEDIAN else "insufficient_sample",
           "p90_status": "computed" if n >= MIN_N_P90 else "insufficient_sample"}
    if n >= MIN_N_MEDIAN:
        out["median_hours"] = round(median(values), 2)
    if n >= MIN_N_P90:
        out["p90_hours"] = round(p90_nearest_rank(values), 2)
    return out


def distribution(values: list[float]) -> list[dict]:
    counts = [0] * len(BUCKETS)
    for v in values:
        for i, (limit, _) in enumerate(BUCKETS):
            if limit is None or v < limit:
                counts[i] += 1
                break
    return [{"bucket": label, "upper_hours": limit, "count": c} for (limit, label), c in zip(BUCKETS, counts)]


def load_threads(path: Path) -> list[dict]:
    """Only what the statistics need: id, confidence, intervals and member paths.
    Subjects, senders, recipients and dates are dropped as each line is read."""
    threads = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        t = json.loads(line)
        threads.append({"thread_id": t["thread_id"], "confidence": t["reconstruction"]["confidence"],
                        "response_hours": [float(h) for h in t["response_hours"]],
                        "paths": [s["path"] for s in t["sequence"]]})
    return threads


def load_candidate_threads(path: Path) -> dict[str, list[str]]:
    return {c["candidate_id"]: c["thread_ids"] for c in json.loads(path.read_text(encoding="utf-8"))["candidates"]}


def opportunity_threads(opportunities: list[dict], threads: list[dict],
                        candidate_threads: dict[str, list[str]]) -> dict[str, set[str]]:
    """The threads of each opportunity: for a case group, the threads holding its
    counted messages; for a recurring pattern, the threads of its candidates."""
    thread_of_path = {p: t["thread_id"] for t in threads for p in t["paths"]}
    linked = {}
    for o in opportunities:
        ids = set()
        for unit in o["frequency"]["units"]:
            for m in unit["messages"]:
                if m["path"] in thread_of_path:
                    ids.add(thread_of_path[m["path"]])
        for cid in o["source"]["candidate_ids"]:
            ids.update(candidate_threads.get(cid, []))
        linked[o["opportunity_id"]] = ids
    return linked


def build(threads: list[dict], opportunities: list[dict], candidate_threads: dict[str, list[str]]) -> dict:
    """The /api/bottlenecks response."""
    by_id = {t["thread_id"]: t for t in threads}
    values = [h for t in threads for h in t["response_hours"]]
    by_confidence = {}
    for level in sorted({t["confidence"] for t in threads}):
        sample = [h for t in threads if t["confidence"] == level for h in t["response_hours"]]
        by_confidence[level] = {"threads_with_intervals": sum(1 for t in threads if t["confidence"] == level
                                                              and t["response_hours"]), **summarize(sample)}
    linked = opportunity_threads(opportunities, threads, candidate_threads)
    rows = []
    for o in sorted(opportunities, key=lambda o: o["rank"]):
        ids = [i for i in sorted(linked[o["opportunity_id"]]) if i in by_id]
        sample = [h for i in ids for h in by_id[i]["response_hours"]]
        rows.append({"opportunity_id": o["opportunity_id"], "name": o["name"], "rank": o["rank"],
                     "category": o["category"], "threads_linked": len(ids),
                     "threads_with_intervals": sum(1 for i in ids if by_id[i]["response_hours"]),
                     **summarize(sample)})
    return {
        "measure": MEASURE,
        "is_processing_time": False,
        "method": METHOD,
        "min_n": {"median": MIN_N_MEDIAN, "p90": MIN_N_P90},
        "threads": {"total": len(threads), "with_intervals": sum(1 for t in threads if t["response_hours"])},
        "overall": summarize(values),
        "distribution": distribution(values),
        "by_reconstruction_confidence": by_confidence,
        "opportunities": rows,
        "opportunities_with_median": sum(1 for r in rows if r["median_status"] == "computed"),
        "opportunities_with_p90": sum(1 for r in rows if r["p90_status"] == "computed"),
        "limitations": LIMITATIONS,
    }
