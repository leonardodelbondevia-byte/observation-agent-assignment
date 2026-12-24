"""Communication volume over time. Observed facts only.

Months are UTC calendar months. Weekday and hour use the sender's local
wall-clock time as written in the Date header. Messages without a usable date
(missing, invalid or outlier) are counted separately and never bucketed.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from observation_agent.analysis.loader import ref, sort_key

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _sorted_counts(counter: Counter) -> dict:
    return {key: counter[key] for key in sorted(counter)}


def analyze_frequency(messages: list[dict], top_senders: int = 25) -> dict:
    dated = sorted((m for m in messages if m["when"]), key=sort_key)
    undated = [m for m in messages if not m["when"]]

    months: dict[str, list[dict]] = {}
    for message in dated:
        months.setdefault(message["when"][:7], []).append(message)

    monthly = [
        {
            "finding_type": "observed",
            "month": month,
            "messages": len(members),
            "by_mailbox": _sorted_counts(Counter(m["mailbox"] for m in members)),
            "distinct_senders": len({a for m in members for a in m["from"]}),
            "evidence": [ref(m, compact=True) for m in members],
        }
        for month, members in sorted(months.items())
    ]

    weekday: dict[str, list[dict]] = {day: [] for day in WEEKDAYS}
    hour: dict[str, list[dict]] = {f"{h:02d}": [] for h in range(24)}
    for message in dated:
        local = datetime.fromisoformat(message["when_local"])
        weekday[WEEKDAYS[local.weekday()]].append(message)
        hour[f"{local.hour:02d}"].append(message)

    def buckets(key: str, groups: dict[str, list[dict]]) -> list[dict]:
        return [
            {
                "finding_type": "observed",
                key: name,
                "messages": len(members),
                "evidence": [ref(m, compact=True) for m in members],
            }
            for name, members in groups.items()
        ]

    sent: dict[str, list[dict]] = {}
    for message in dated:
        for sender in dict.fromkeys(message["from"]):
            sent.setdefault(sender, []).append(message)
    busiest = sorted(sent.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:top_senders]
    sender_monthly = [
        {
            "finding_type": "observed",
            "sender": sender,
            "messages": len(members),
            "by_month": _sorted_counts(Counter(m["when"][:7] for m in members)),
            "evidence": [ref(m, compact=True) for m in members],
        }
        for sender, members in busiest
    ]

    return {
        "dated_messages": len(dated),
        "undated_messages": len(undated),
        "undated_evidence": [
            {**ref(m), "date_raw": m["date_raw"], "date_quality": m["date_quality"]}
            for m in sorted(undated, key=lambda m: m["path"])
        ],
        "first_date": dated[0]["when"] if dated else None,
        "last_date": dated[-1]["when"] if dated else None,
        "monthly": monthly,
        "by_weekday_local": buckets("weekday", weekday),
        "by_hour_local": buckets("hour", hour),
        "top_senders_monthly": sender_monthly,
    }
