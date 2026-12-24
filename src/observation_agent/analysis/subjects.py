"""Recurring subjects, subject templates and subject terms. Observed facts only."""

from __future__ import annotations

from collections import Counter

from observation_agent.analysis.loader import ref, sort_key
from observation_agent.analysis.normalize import content_terms, plural_map, term_key


def _group_summary(members: list[dict], membership: dict[str, str]) -> dict:
    ordered = sorted(members, key=sort_key)
    dated = [m["when"] for m in ordered if m["when"]]
    verbatim = Counter(m["subject"] for m in ordered)
    return {
        "messages": len(ordered),
        "threads": len({membership[m["path"]] for m in ordered}),
        "senders": sorted({a for m in ordered for a in m["from"]}),
        "first_date": min(dated) if dated else None,
        "last_date": max(dated) if dated else None,
        "active_months": len({d[:7] for d in dated}),
        # Subjects exactly as written, most frequent first.
        "example_subjects": [
            s for s, _ in sorted(verbatim.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        ],
        "evidence": [ref(m) for m in ordered],
    }


def _recurring(messages: list[dict], key: str, membership: dict[str, str], minimum: int) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for message in messages:
        if message[key]:
            groups.setdefault(message[key], []).append(message)
    result = [
        {"finding_type": "observed", key: value, **_group_summary(members, membership)}
        for value, members in groups.items()
        if len(members) >= minimum
    ]
    result.sort(key=lambda g: (-g["messages"], g[key]))
    return result


def analyze_subjects(messages: list[dict], membership: dict[str, str], minimum: int = 2) -> dict:
    """Normalized subjects and templates seen in at least `minimum` messages."""
    # Terms come from the template, so dates, months and weekdays never
    # count as recurring words. Singular and plural forms of one word are
    # counted together when both occur ("deal", "deals").
    words = {m["path"]: content_terms(m["subject_template"]) for m in messages}
    mapping = plural_map(w for ws in words.values() for w in ws)
    terms: dict[str, list[dict]] = {}
    forms: dict[str, set[str]] = {}
    for message in messages:
        for word in words[message["path"]]:
            forms.setdefault(term_key(word, mapping), set()).add(word)
        for term in dict.fromkeys(term_key(w, mapping) for w in words[message["path"]]):
            terms.setdefault(term, []).append(message)

    recurring_terms = [
        {
            "finding_type": "observed",
            "term": term,
            "forms": sorted(forms[term]),
            "templates": len({m["subject_template"] for m in members}),
            **_group_summary(members, membership),
        }
        for term, members in terms.items()
        if len({membership[m["path"]] for m in members}) >= minimum
    ]
    recurring_terms.sort(key=lambda g: (-g["threads"], -g["messages"], g["term"]))

    return {
        "messages_without_subject": sum(1 for m in messages if not m["subject_normalized"]),
        "distinct_normalized_subjects": len({m["subject_normalized"] for m in messages}),
        "distinct_templates": len({m["subject_template"] for m in messages}),
        "recurring_normalized_subjects": _recurring(messages, "subject_normalized", membership, minimum),
        "recurring_templates": _recurring(messages, "subject_template", membership, minimum),
        "recurring_terms": recurring_terms,
    }
