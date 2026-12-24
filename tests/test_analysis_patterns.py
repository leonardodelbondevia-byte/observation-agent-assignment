from analysis_fixtures import BASE, days, record

from observation_agent.analysis.loader import build_messages
from observation_agent.analysis.patterns import find_candidates
from observation_agent.analysis.threads import analyze_threads


def candidates_for(records):
    messages, _ = build_messages(records)
    threads, membership = analyze_threads(messages)
    return find_candidates(messages, threads, membership)


def by_kind(candidates, kind):
    return {c["label"]: c for c in candidates if c["kind"] == kind}


def monthly_report(count, start=0, sender="ops@example.com"):
    return [
        record(
            f"box/report-{start + i:03d}",
            sender=sender,
            subject=f"Monthly volume report for {i + 1}/01",
            body=f"Attached are volumes for {i + 1}/01. Total 1,{i}00 MMBtu. Please confirm by Friday.",
            when=BASE + days(31 * i),
        )
        for i in range(count)
    ]


def test_recurring_template_becomes_an_inferred_candidate_with_evidence():
    records = monthly_report(7)
    candidate = by_kind(candidates_for(records), "recurring_subject_template")[
        "monthly volume report for <period>"
    ]

    assert candidate["finding_type"] == "inferred"
    assert candidate["observed"]["occurrences"] == 7
    assert candidate["observed"]["active_months"] >= 6
    assert candidate["observed"]["cadence"]["regular"] is True
    assert candidate["observed"]["cadence"]["band"] == "monthly"
    assert candidate["observed"]["cadence"]["label"].startswith("regular, about monthly")
    assert candidate["observed"]["core_participants"][0] == {
        "address": "bob@example.com",
        "occurrence_share": 1.0,
        "mailbox_anchor": True,
    }
    assert candidate["confidence"] == "high"
    assert any("distinct months" in r for r in candidate["confidence_reasons"])
    # Every message is cited by path and Message-ID; nothing else is.
    assert [e["path"] for e in candidate["evidence"]] == [r["path"] for r in records]
    assert all(e["message_id"] == f"<{e['path']}@test>" for e in candidate["evidence"])
    assert candidate["candidate_id"].startswith("pc-")
    assert "not established" in candidate["inference"]


def test_too_few_occurrences_produce_no_candidate():
    candidates = candidates_for(monthly_report(2))
    assert by_kind(candidates, "recurring_subject_template") == {}


def test_replies_are_one_occurrence_not_three():
    records = [
        record("box/1", subject="Fuel waiver"),
        record("box/2", sender="bob@example.com", to=("alice@example.com",), subject="RE: Fuel waiver", when=BASE + days(1)),
        record("box/3", subject="RE: Fuel waiver", when=BASE + days(2)),
    ]
    assert by_kind(candidates_for(records), "recurring_subject_template") == {}


def test_templates_without_words_are_not_candidates():
    records = [record(f"box/{i}", subject=f"{i}/01", when=BASE + days(i)) for i in range(5)]
    assert by_kind(candidates_for(records), "recurring_subject_template") == {}


def test_low_evidence_candidate_is_labeled_low():
    records = [record(f"box/{i}", subject="Lunch", when=BASE + days(i)) for i in range(3)]
    candidate = by_kind(candidates_for(records), "recurring_subject_template")["lunch"]
    assert candidate["confidence"] == "low"
    assert candidate["confidence_score"] < 3


def test_repeated_body_template_is_detected_across_days():
    records = [
        record(
            f"box/{i}",
            subject=f"Subject variant {chr(97 + i)}",
            body=f"Nomination for {i + 1}/15/01 is 5,{i}00 MMBtu at point 4410. Confirm receipt.",
            when=BASE + days(i),
        )
        for i in range(3)
    ]
    bodies = [c for c in candidates_for(records) if c["kind"] == "repeated_body_template"]
    assert len(bodies) == 1
    assert bodies[0]["observed"]["messages"] == 3
    assert bodies[0]["observed"]["templated_body_share"] == 1.0
    assert "body_fingerprint" in bodies[0]["observed"]


def test_short_bodies_are_not_body_templates():
    records = [record(f"box/{i}", subject=f"S{i} topic", body="Thanks!", when=BASE + days(i)) for i in range(5)]
    assert [c for c in candidates_for(records) if c["kind"] == "repeated_body_template"] == []


def test_subject_term_family_needs_recurring_members_and_is_capped():
    records = []
    templates = ["Meter {} flow issue", "Meter {} allocation", "Meter {} shut in"]
    n = 0
    for template in templates:
        for month in range(3):
            records.append(
                record(f"box/{n:03d}", subject=template.format(100 + n), when=BASE + days(31 * month + n))
            )
            n += 1
    # Filler threads keep "meter" below the share-of-all-threads cap (10%).
    records += [record(f"filler/{i:03d}", subject=f"Topic {chr(65 + i % 26)}{i // 26} misc") for i in range(100)]

    family = by_kind(candidates_for(records), "subject_term_family")["meter"]
    assert family["observed"]["occurrences"] == 9
    assert family["observed"]["member_template_count"] == 3
    assert len(family["observed"]["recurring_member_templates"]) == 3
    assert family["confidence"] in {"low", "medium"}


def test_term_spread_over_one_off_subjects_is_not_a_family():
    records = [
        record(f"box/{i:03d}", subject=f"New {word}", when=BASE + days(20 * i))
        for i, word in enumerate(["printer", "chair", "badge", "phone", "desk", "laptop", "monitor", "cable", "door"])
    ]
    records += [record(f"filler/{i:03d}", subject=f"Topic {chr(65 + i % 26)}{i // 26} misc") for i in range(80)]
    assert "new" not in by_kind(candidates_for(records), "subject_term_family")


def test_candidates_are_deterministic_and_ranked():
    records = monthly_report(7) + [record(f"lunch/{i}", subject="Lunch", when=BASE + days(i)) for i in range(3)]
    first = candidates_for(records)
    second = candidates_for(list(reversed(records)))
    assert first == second
    order = {"high": 0, "medium": 1, "low": 2}
    assert [order[c["confidence"]] for c in first] == sorted(order[c["confidence"]] for c in first)


def test_mailbox_anchor_does_not_earn_the_stable_participant_point():
    # bob@example.com receives every message in mailbox "box": an anchor.
    anchored = by_kind(candidates_for(monthly_report(3)), "recurring_subject_template")[
        "monthly volume report for <period>"
    ]
    assert not any("bob@example.com takes part" in r for r in anchored["confidence_reasons"])

    # A counterpart outside the mailbox's anchor still earns it.
    records = monthly_report(3) + [
        record(f"box/other-{i:03d}", sender="z@example.com", to=(f"p{i}@example.com",), subject=f"Other {chr(97 + i)}")
        for i in range(10)
    ]
    other = by_kind(candidates_for(records), "recurring_subject_template")["monthly volume report for <period>"]
    assert any("bob@example.com takes part in 100%" in r for r in other["confidence_reasons"])


def test_lotus_notes_forward_is_not_a_new_occurrence():
    chain = "\n---------------------- Forwarded by Ann Lee/HOU/ECT on 01/02/2001 ---------------------------\n\nOld"
    records = [
        record("box/1", subject="Point change for deals", when=BASE),
        record("box/2", subject="Point change for deals", body="Please handle." + chain, when=BASE + days(0.1)),
        record("box/3", subject="Point change for deals", body="Done." + chain, when=BASE + days(0.2)),
    ]
    assert by_kind(candidates_for(records), "recurring_subject_template") == {}


def test_same_day_burst_is_not_a_recurring_template():
    records = [record(f"box/{i}", subject="TW - Available Capacity", when=BASE + days(i * 0.1)) for i in range(4)]
    assert by_kind(candidates_for(records), "recurring_subject_template") == {}
