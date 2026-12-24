"""Candidate process patterns: repeated activity inferred from observed recurrence.

A candidate is an inference, never a fact. It says only that a kind of message
recurs; it does not name a department, owner or business purpose. Its label is
always text taken from the messages (a subject template or a subject term).
Each candidate separates:

- "observed": counts and dates computed directly from the cited messages;
- "inference" and "confidence": what the recurrence suggests, how strongly,
  and which fixed criteria produced that score;
- "evidence": every message behind it, by path and Message-ID.

Three deterministic detectors produce candidates:

- recurring_subject_template: threads whose root subject has the same template
  (dates and numbers masked) recur at least MIN_OCCURRENCES times, starting
  on at least MIN_OCCURRENCES distinct days (a same-day burst is not recurrence);
- repeated_body_template: messages whose own text is identical apart from
  dates and numbers, on at least MIN_OCCURRENCES distinct days;
- subject_term_family: one subject word shared by several templates and many
  threads (e.g. the same identifier type across differently worded subjects).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date, timedelta
from statistics import mean, median, pstdev

from observation_agent.analysis.loader import ref, sort_key
from observation_agent.analysis.normalize import content_terms, plural_map, term_key
from observation_agent.analysis.participants import mailbox_anchors

MIN_OCCURRENCES = 3
MIN_BODY_CHARS = 40
TERM_MIN_THREADS = 8
TERM_MIN_TEMPLATES = 3
TERM_MIN_MONTHS = 3
# A family must contain at least this many member templates that recur on
# their own (in two or more threads); otherwise the word is just vocabulary
# spread over one-off subjects.
TERM_MIN_RECURRING_TEMPLATES = 2
# One shared word is weaker evidence than a shared template: cap its confidence.
TERM_MAX_CONFIDENCE = "medium"
# A term found in more than this share of all threads is too common to
# describe one activity.
TERM_MAX_THREAD_SHARE = 0.10
CORE_PARTICIPANT_SHARE = 0.5
STABLE_PARTICIPANT_SHARE = 0.8
REGULAR_CV = 0.6
# Fewer distinct days than this give too few gaps to judge spacing at all.
CADENCE_MIN_DAYS = 5
# Cadence bands, by median gap in business days (weekends are not gaps).
CADENCE_BANDS = [(1.5, "daily"), (7, "weekly"), (12, "every two weeks"), (26, "monthly"), (70, "every few months")]
# Frequency words a subject may state, with the band they claim.
STATED_FREQUENCY = {"daily": "daily", "weekly": "weekly", "biweekly": "every two weeks", "monthly": "monthly"}
_FREQUENCY_TOKEN = re.compile(r"[a-z]+(?:-[a-z]+)*")

CRITERIA = {
    "min_occurrences": MIN_OCCURRENCES,
    "min_body_chars": MIN_BODY_CHARS,
    "term_min_threads": TERM_MIN_THREADS,
    "term_min_templates": TERM_MIN_TEMPLATES,
    "term_min_months": TERM_MIN_MONTHS,
    "term_min_recurring_templates": TERM_MIN_RECURRING_TEMPLATES,
    "term_max_thread_share": TERM_MAX_THREAD_SHARE,
    "term_max_confidence": TERM_MAX_CONFIDENCE,
    "core_participant_share": CORE_PARTICIPANT_SHARE,
    "stable_participant_share": STABLE_PARTICIPANT_SHARE,
    "regular_cadence_max_cv": REGULAR_CV,
    "cadence_min_days": CADENCE_MIN_DAYS,
    "cadence_interval_unit": "business days (Monday to Friday)",
    "cadence_bands_max_median_business_days": {label: limit for limit, label in CADENCE_BANDS},
    "confidence_levels": "high >= 5 points, medium >= 3, low otherwise",
}


def _business_days(a: date, b: date) -> int:
    """Weekdays after a, up to and including b; at least 1 for distinct days."""
    count = 0
    day = a
    while day < b:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return max(count, 1)


def _days(n: float) -> str:
    value = int(n) if float(n).is_integer() else n
    return f"{value} day" if value == 1 else f"{value} days"


def _band(median_business_days: float) -> str:
    for limit, label in CADENCE_BANDS:
        if median_business_days <= limit:
            return label
    return "less often than every few months"


def _cadence(start_days: list[str]) -> dict:
    """Spacing between occurrences, from their distinct start days.

    One measure decides both the label and the "regular spacing" confidence
    point, so the two can never disagree. Gaps are counted in business days,
    so a Friday-to-Monday gap is one step, not three. A band ("weekly",
    "monthly") is named only for regular spacing; irregular spacing is
    reported with its median gap and nothing more. Every figure describes
    this archive, which may hold only some of the messages actually sent.
    """
    days = sorted({date.fromisoformat(d) for d in start_days})
    result = {
        "distinct_days": len(days),
        "span_days": (days[-1] - days[0]).days if days else 0,
        "median_interval_days": None,
        "median_interval_business_days": None,
        "interval_cv": None,
        "regular": False,
        "band": None,
    }
    if len(days) < 2:
        result["label"] = "single day" if days else "no dated occurrences"
        return result

    calendar = [(b - a).days for a, b in zip(days, days[1:])]
    business = [_business_days(a, b) for a, b in zip(days, days[1:])]
    middle = median(business)
    cv = round(pstdev(business) / mean(business), 2)
    result.update(
        median_interval_days=median(calendar),
        median_interval_business_days=middle,
        interval_cv=cv,
    )
    facts = (
        f"{_days(len(days))} over {_days(result['span_days'])}, median gap {_days(median(calendar))}"
    )
    if len(days) < CADENCE_MIN_DAYS:
        result["label"] = f"too few occurrences to judge spacing ({facts})"
    elif cv <= REGULAR_CV:
        result["regular"] = True
        result["band"] = _band(middle)
        result["label"] = f"regular, about {result['band']} ({facts}, interval CV {cv})"
    else:
        result["label"] = f"irregular ({facts}, interval CV {cv})"
    return result


def _stated_frequency(label: str, cadence: dict) -> dict | None:
    """Compare a frequency word in the label ("daily") with observed spacing.

    The word is text from the subject, not evidence of a schedule. When the
    archive does not show that spacing, the candidate says so.
    """
    # Hyphenated words are read whole: "bi-weekly" is not "weekly", and an
    # unlisted compound ("semi-monthly", "bi-monthly") states no band at all.
    tokens = (t.replace("-", "") for t in _FREQUENCY_TOKEN.findall(label.lower()))
    words = [w for w in tokens if w in STATED_FREQUENCY]
    if not words:
        return None
    word = words[0]
    claimed = STATED_FREQUENCY[word]
    consistent = cadence["regular"] and cadence["band"] == claimed
    note = (
        f"The subject says '{word}' and the observed spacing is {claimed}."
        if consistent
        else f"The subject says '{word}', but this archive does not show {claimed} spacing: "
        f"{cadence['label']}. It may hold only some of these messages; "
        "the word alone does not establish a schedule."
    )
    return {"word": word, "claimed_band": claimed, "consistent_with_observed": consistent, "note": note}


def _profile(threads: list[dict], messages: list[dict], anchors: frozenset[str]) -> dict:
    """Observed metrics of a set of threads and the messages in them."""
    ordered = sorted(messages, key=sort_key)
    dated = [m["when"] for m in ordered if m["when"]]
    starts = [t["first_date"][:10] for t in threads if t["first_date"]]

    presence = Counter(a for t in threads for a in t["participants"])
    core = [
        {"address": a, "occurrence_share": round(n / len(threads), 2), "mailbox_anchor": a in anchors}
        for a, n in sorted(presence.items(), key=lambda kv: (-kv[1], kv[0]))
        if n / len(threads) >= CORE_PARTICIPANT_SHARE
    ]
    senders = Counter(a for m in ordered for a in m["from"])
    recipients = Counter(a for m in ordered for a in set(m["to"]) | set(m["cc"]))
    responses = [h for t in threads for h in t["response_hours"]]
    fingerprints = Counter(m["body_fingerprint"] for m in ordered if m["body_fingerprint"])

    return {
        "occurrences": len(threads),
        "messages": len(ordered),
        "first_date": min(dated) if dated else None,
        "last_date": max(dated) if dated else None,
        "active_months": len({d[:7] for d in dated}),
        "messages_by_month": dict(sorted(Counter(d[:7] for d in dated).items())),
        "cadence": _cadence(starts),
        "core_participants": core,
        "top_senders": [
            {"address": a, "messages": n}
            for a, n in sorted(senders.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        ],
        "top_recipients": [
            {"address": a, "messages": n}
            for a, n in sorted(recipients.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        ],
        "median_messages_per_occurrence": median(t["message_count"] for t in threads),
        "occurrences_with_replies": sum(1 for t in threads if t["message_count"] > 1),
        "median_response_hours": round(median(responses), 2) if responses else None,
        "max_response_hours": max(responses) if responses else None,
        "templated_body_share": round(
            sum(n for n in fingerprints.values() if n > 1) / len(ordered), 2
        ),
        "mailboxes": sorted({m["mailbox"] for m in ordered}),
        "example_subjects": [
            s for s, _ in sorted(Counter(m["subject"] for m in ordered).items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        ],
    }


def _confidence(observed: dict, label: str, cap: str | None = None) -> tuple[str, int, list[str]]:
    score = 0
    reasons = []
    occurrences = observed["occurrences"]
    if occurrences >= 10:
        score += 2
        reasons.append(f"+2: {occurrences} separate occurrences (>= 10)")
    elif occurrences >= 5:
        score += 1
        reasons.append(f"+1: {occurrences} separate occurrences (>= 5)")

    months = observed["active_months"]
    if months >= 6:
        score += 2
        reasons.append(f"+2: active in {months} distinct months (>= 6)")
    elif months >= 3:
        score += 1
        reasons.append(f"+1: active in {months} distinct months (>= 3)")

    cadence = observed["cadence"]
    if cadence["regular"]:
        score += 1
        reasons.append(
            f"+1: regular spacing, about {cadence['band']} (interval CV {cadence['interval_cv']} <= {REGULAR_CV})"
        )

    # Mailbox anchors are in most messages of their mailbox by construction,
    # so their presence says nothing about a stable process.
    stable = [
        p
        for p in observed["core_participants"]
        if p["occurrence_share"] >= STABLE_PARTICIPANT_SHARE and not p["mailbox_anchor"]
    ]
    if stable:
        score += 1
        reasons.append(f"+1: {stable[0]['address']} takes part in {stable[0]['occurrence_share']:.0%} of occurrences")

    terms = content_terms(label)
    if len(terms) >= 2:
        score += 1
        reasons.append(f"+1: specific label ({len(terms)} content words)")

    level = "high" if score >= 5 else "medium" if score >= 3 else "low"
    if not reasons:
        reasons.append("0: meets only the minimum recurrence threshold")
    if cap == "medium" and level == "high":
        level = "medium"
        reasons.append("capped at medium: a single shared subject word")
    return level, score, reasons


def _candidate(
    kind: str,
    key: str,
    label: str,
    inference: str,
    threads: list[dict],
    messages: list[dict],
    anchors: frozenset[str],
    extra: dict | None = None,
) -> dict:
    observed = _profile(threads, messages, anchors)
    if extra:
        observed.update(extra)
    observed["stated_frequency"] = _stated_frequency(label, observed["cadence"])
    cap = TERM_MAX_CONFIDENCE if kind == "subject_term_family" else None
    level, score, reasons = _confidence(observed, label, cap)
    digest = hashlib.sha256(f"{kind}\0{key}".encode("utf-8")).hexdigest()[:12]
    return {
        "candidate_id": f"pc-{digest}",
        "finding_type": "inferred",
        "kind": kind,
        "label": label,
        "inference": inference,
        "confidence": level,
        "confidence_score": score,
        "confidence_reasons": reasons,
        "observed": observed,
        "thread_ids": sorted(t["thread_id"] for t in threads),
        "evidence": [ref(m) for m in sorted(messages, key=sort_key)],
    }


def find_candidates(messages: list[dict], threads: list[dict], membership: dict[str, str]) -> list[dict]:
    anchors = frozenset(a["address"] for a in mailbox_anchors(messages))
    by_path = {m["path"]: m for m in messages}
    by_thread = {t["thread_id"]: t for t in threads}

    def thread_messages(selected: list[dict]) -> list[dict]:
        return [by_path[step["path"]] for t in selected for step in t["sequence"]]

    candidates = []

    # 1. Recurring subject templates, counted in threads.
    by_template: dict[str, list[dict]] = {}
    for thread in threads:
        if content_terms(thread["subject_template"]):
            by_template.setdefault(thread["subject_template"], []).append(thread)
    for template, selected in by_template.items():
        start_days = {t["first_date"][:10] for t in selected if t["first_date"]}
        if len(selected) >= MIN_OCCURRENCES and len(start_days) >= MIN_OCCURRENCES:
            candidates.append(
                _candidate(
                    "recurring_subject_template",
                    template,
                    template,
                    f"{len(selected)} separate threads share the subject template '{template}'. "
                    "Recurrence suggests a repeated activity; its purpose is not established.",
                    selected,
                    thread_messages(selected),
                    anchors,
                )
            )

    # 2. Repeated body text (dates and numbers masked), counted in distinct days.
    by_body: dict[str, list[dict]] = {}
    for message in messages:
        if message["body_fingerprint"] and message["own_text_chars"] >= MIN_BODY_CHARS:
            by_body.setdefault(message["body_fingerprint"], []).append(message)
    for fingerprint, members in by_body.items():
        days = {m["when"][:10] for m in members if m["when"]}
        if len(days) < MIN_OCCURRENCES:
            continue
        selected = [by_thread[tid] for tid in sorted({membership[m["path"]] for m in members})]
        label = Counter(m["subject_template"] for m in members).most_common(1)[0][0] or "(no subject)"
        candidates.append(
            _candidate(
                "repeated_body_template",
                fingerprint,
                label,
                f"{len(members)} messages on {len(days)} different days carry the same text apart from "
                "dates and numbers. This suggests a templated or generated message.",
                selected,
                members,
                anchors,
                {"body_fingerprint": fingerprint},
            )
        )

    # 3. Subject term families across several templates.
    # Singular and plural forms form one family ("deal", "deals"), but only
    # when both forms occur; the label is the singular form.
    thread_words = {t["thread_id"]: content_terms(t["subject_template"]) for t in threads}
    mapping = plural_map(w for ws in thread_words.values() for w in ws)
    term_threads: dict[str, list[dict]] = {}
    term_forms: dict[str, set[str]] = {}
    for thread in threads:
        for word in thread_words[thread["thread_id"]]:
            term_forms.setdefault(term_key(word, mapping), set()).add(word)
        for term in dict.fromkeys(term_key(w, mapping) for w in thread_words[thread["thread_id"]]):
            term_threads.setdefault(term, []).append(thread)
    template_threads = Counter(t["subject_template"] for t in threads)
    for term, selected in term_threads.items():
        templates = sorted({t["subject_template"] for t in selected})
        recurring = [t for t in templates if template_threads[t] >= 2]
        months = {t["first_date"][:7] for t in selected if t["first_date"]}
        forms = sorted(term_forms[term])
        if (
            len(selected) >= TERM_MIN_THREADS
            and len(templates) >= TERM_MIN_TEMPLATES
            and len(recurring) >= TERM_MIN_RECURRING_TEMPLATES
            and len(months) >= TERM_MIN_MONTHS
            and len(selected) / len(threads) <= TERM_MAX_THREAD_SHARE
        ):
            candidates.append(
                _candidate(
                    "subject_term_family",
                    term,
                    term,
                    f"The subject word '{term}'"
                    + (f" (as {', '.join(repr(f) for f in forms)})" if len(forms) > 1 else "")
                    + f" recurs in {len(selected)} threads under {len(templates)} "
                    "different subject templates. This suggests a family of related activities; "
                    "the shared word may also be coincidental.",
                    selected,
                    thread_messages(selected),
                    anchors,
                    {
                        "term_forms": forms,
                        "member_templates": templates[:25],
                        "member_template_count": len(templates),
                        "recurring_member_templates": recurring[:25],
                    },
                )
            )

    rank = {"high": 0, "medium": 1, "low": 2}
    candidates.sort(
        key=lambda c: (rank[c["confidence"]], -c["confidence_score"], -c["observed"]["occurrences"], c["kind"], c["label"])
    )
    return candidates
