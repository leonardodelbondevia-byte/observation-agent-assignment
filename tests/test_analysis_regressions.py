"""Regression tests for four defects found in the generated report.

1. The cadence label and the "regular spacing" confidence point disagreed.
2. Addresses of one person were neither merged nor flagged; they must be
   flagged as inferred possible aliases with evidence, and never merged.
3. "deal" and "deals" were separate subject-term families.
4. A subject saying "daily" was labeled "about monthly" from irregular gaps.
"""

from datetime import timedelta

from analysis_fixtures import BASE, days, record

from observation_agent.analysis.loader import build_messages
from observation_agent.analysis.normalize import plural_map
from observation_agent.analysis.participants import alias_candidates, analyze_participants
from observation_agent.analysis.patterns import _cadence, find_candidates
from observation_agent.analysis.pipeline import build_summary, render_report
from observation_agent.analysis.subjects import analyze_subjects
from observation_agent.analysis.threads import analyze_threads


def analyzed(records):
    messages, _ = build_messages(records)
    threads, membership = analyze_threads(messages)
    return messages, threads, membership


def candidates_for(records):
    return find_candidates(*analyzed(records))


def iso_days(offsets):
    return [(BASE + days(n)).date().isoformat() for n in offsets]


# --- 1. cadence label and regularity score agree ---------------------------


def test_regular_spacing_is_never_labeled_irregular():
    # Five occurrences 46 days apart: the case that read "+1: regular
    # spacing" next to "cadence irregular or infrequent".
    cadence = _cadence(iso_days([0, 46, 92, 138, 184]))
    assert cadence["regular"] is True
    assert cadence["band"] == "every few months"
    assert not cadence["label"].startswith("irregular")


def test_score_point_and_label_come_from_one_measure():
    records = [
        record(f"box/n{i}", subject=f"Natural gas nomination for {i + 2}/00", when=BASE + days(46 * i))
        for i in range(5)
    ]
    candidate = next(c for c in candidates_for(records) if c["kind"] == "recurring_subject_template")
    cadence = candidate["observed"]["cadence"]
    has_point = any("regular spacing" in r for r in candidate["confidence_reasons"])
    assert has_point is cadence["regular"] is True
    assert cadence["label"].startswith("regular")


def test_irregular_spacing_earns_no_point_and_names_no_band():
    records = [
        record(f"box/x{i}", subject="Pipeline outage notice", when=BASE + days(n))
        for i, n in enumerate([0, 1, 2, 60, 61, 200])
    ]
    candidate = next(c for c in candidates_for(records) if c["kind"] == "recurring_subject_template")
    cadence = candidate["observed"]["cadence"]
    assert cadence["regular"] is False and cadence["band"] is None
    assert cadence["label"].startswith("irregular")
    assert not any("regular spacing" in r for r in candidate["confidence_reasons"])


def test_weekend_gaps_do_not_break_business_daily_spacing():
    # Every weekday for four weeks: Friday to Monday is one business day.
    start = BASE - timedelta(days=BASE.weekday())  # a Monday
    weekdays = [start + days(n) for n in range(28) if (start + days(n)).weekday() < 5]
    cadence = _cadence([d.date().isoformat() for d in weekdays])
    assert cadence["regular"] is True and cadence["band"] == "daily"
    assert cadence["median_interval_business_days"] == 1


def test_too_few_days_are_not_judged():
    cadence = _cadence(iso_days([0, 30, 60]))
    assert cadence["regular"] is False and cadence["band"] is None
    assert cadence["label"].startswith("too few occurrences")


# --- 2. possible aliases: flagged with evidence, never merged ---------------


def alias_records():
    exchange = "Doe, Jane </O=EXAMPLE/OU=NA/CN=RECIPIENTS/CN=Jdoe>"
    return [
        dict(record("f/1", sender="jane.doe@example.com", to=("pat@enron.com",)), x_from=exchange),
        dict(record("f/2", sender="jane.doe@example.com", when=BASE + days(1)), x_from="Jane Q Doe"),
        record("f/3", sender="pat@enron.com", to=("jdoe@example.com",), when=BASE + days(2)),
        record("f/4", sender="pat@enron.com", to=("q..doe@example.com",), when=BASE + days(3)),
        # Fits "q..doe" too, but nothing ties it to Jane.
        record("f/5", sender="pat@enron.com", to=("qdoe@example.com",), when=BASE + days(4)),
    ]


def pairs_of(aliases):
    return {tuple(side["address"] for side in p["addresses"]): p for p in aliases}


def test_exchange_name_links_addresses_at_medium_with_evidence():
    messages, _, _ = analyzed(alias_records())
    pair = pairs_of(alias_candidates(messages))[("jane.doe@example.com", "jdoe@example.com")]
    assert pair["finding_type"] == "inferred"
    assert pair["merged"] is False
    assert pair["confidence"] == "medium"
    exchange = next(s for s in pair["signals"] if s["signal"] == "exchange_dn")
    assert exchange["evidence"] == [{"path": "f/1", "message_id": "<f/1@test>"}]
    assert pair["addresses"][1]["example_evidence"] == [{"path": "f/3", "message_id": "<f/3@test>"}]


def test_name_pattern_alone_stays_low():
    messages, _, _ = analyzed(alias_records())
    pairs = pairs_of(alias_candidates(messages))
    pair = pairs[("jane.doe@example.com", "q..doe@example.com")]
    assert pair["confidence"] == "low"
    assert {s["signal"] for s in pair["signals"]} == {"name_pattern"}
    # An address that matches no display-name rule is not linked at all.
    assert ("jane.doe@example.com", "qdoe@example.com") not in pairs


def test_addresses_on_one_message_are_counter_evidence():
    records = alias_records() + [
        record("f/6", sender="pat@enron.com", to=("jane.doe@example.com", "jdoe@example.com"), when=BASE + days(5))
    ]
    messages, _, _ = analyzed(records)
    pair = pairs_of(alias_candidates(messages))[("jane.doe@example.com", "jdoe@example.com")]
    assert pair["confidence"] == "low"
    assert pair["counter_evidence"] == ["both addresses appear on 1 message(s)"]
    assert pair["co_addressed_evidence"] == [{"path": "f/6", "message_id": "<f/6@test>"}]


def test_aliases_never_change_per_address_counts():
    messages, _, _ = analyzed(alias_records())
    people = {p["address"]: p for p in analyze_participants(messages)}
    assert people["jane.doe@example.com"]["messages_sent"] == 2
    assert people["jdoe@example.com"]["messages_received_to"] == 1
    assert "jdoe@example.com" in people and "q..doe@example.com" in people


def test_report_flags_aliases_without_merging_them():
    messages, threads, membership = analyzed(alias_records())
    people = analyze_participants(messages)
    aliases = alias_candidates(messages)
    subject_data = analyze_subjects(messages, membership)
    freq = {"first_date": None, "last_date": None, "monthly": []}
    summary = build_summary(
        {"unique_messages": len(messages), "duplicate_files": 0}, messages, threads, people, [], [],
        subject_data, freq, [], aliases,
    )
    assert summary["inferred"]["addresses_merged"] == 0
    assert summary["observed"]["participants"] == len(people)
    report = render_report(summary, [], people, subject_data, aliases=aliases)
    assert "Possible address aliases (not merged)" in report
    # The report counts the aliases of each address but names no address.
    rank = next(i for i, p in enumerate(people, start=1) if p["address"] == "jane.doe@example.com")
    assert f"| {rank} | example.com | 2 | 0 | 0 | 2 |" in report
    assert "@" not in report
    assert not any(part in report.lower() for part in ("jane", "jdoe", "q..doe", "qdoe"))


# --- 3. singular and plural subject terms ----------------------------------


def test_plural_joins_singular_only_when_both_occur():
    mapping = plural_map(["deal", "deals", "books", "book", "gas", "ga", "status", "texas", "policies", "policy"])
    assert mapping == {"deals": "deal", "books": "book", "policies": "policy"}
    # A plural without its singular in the vocabulary is left alone.
    assert plural_map(["meters"]) == {}


def deal_records():
    subjects = [
        "Deal 1 for HPL", "Deal 2 for HPL", "Deal 3 for Calpine", "Deal 4 for Calpine",
        "New deals for HPL", "New deals for HPL", "Deals to fix", "Deals to fix",
        "Missing deal ticket", "Missing deal ticket",
    ]
    deals = [record(f"box/d{i}", subject=s, when=BASE + days(20 * i)) for i, s in enumerate(subjects)]
    # Unrelated one-off threads, so "deal" is not in most threads (a word in
    # more than TERM_MAX_THREAD_SHARE of threads is too common to be a family).
    letters = "bcdfghjklmnpqrstvwxz"
    filler = [
        record(f"box/o{i}", subject=f"Misc {letters[i // 20]}{letters[i % 20]}o", when=BASE + days(i))
        for i in range(100)
    ]
    return deals + filler


def test_deal_and_deals_form_one_term_family():
    families = {
        c["label"]: c for c in candidates_for(deal_records()) if c["kind"] == "subject_term_family"
    }
    assert "deals" not in families
    deal = families["deal"]
    assert deal["observed"]["term_forms"] == ["deal", "deals"]
    assert deal["observed"]["occurrences"] == 10
    assert "(as 'deal', 'deals')" in deal["inference"]


def test_recurring_subject_terms_merge_plural_forms():
    messages, _, membership = analyzed(deal_records())
    terms = {t["term"]: t for t in analyze_subjects(messages, membership)["recurring_terms"]}
    assert "deals" not in terms
    assert terms["deal"]["forms"] == ["deal", "deals"]
    assert terms["deal"]["messages"] == 10


# --- 4. a frequency word in the subject is checked, not trusted -------------


def calpine_records():
    # "daily" in the subject, but irregular gaps between 5 and 90 days.
    gaps = [0, 5, 40, 47, 120, 125, 210, 300, 310, 330]
    return [
        record(f"box/c{i}", sender="ops@calpine.example", subject="Calpine Daily Gas Nomination", when=BASE + days(n))
        for i, n in enumerate(gaps)
    ]


def test_irregular_daily_subject_is_not_called_monthly():
    candidate = next(c for c in candidates_for(calpine_records()) if c["kind"] == "recurring_subject_template")
    cadence = candidate["observed"]["cadence"]
    assert cadence["regular"] is False
    assert "monthly" not in cadence["label"]
    assert cadence["label"].startswith("irregular (10 days over 330 days")


def test_stated_frequency_is_reported_as_unconfirmed():
    candidate = next(c for c in candidates_for(calpine_records()) if c["kind"] == "recurring_subject_template")
    stated = candidate["observed"]["stated_frequency"]
    assert stated["word"] == "daily"
    assert stated["consistent_with_observed"] is False
    assert "does not show daily spacing" in stated["note"]


def test_stated_frequency_that_matches_is_confirmed():
    records = [
        record(f"box/w{i}", subject="Weekly capacity report", when=BASE + days(7 * i)) for i in range(6)
    ]
    candidate = next(c for c in candidates_for(records) if c["kind"] == "recurring_subject_template")
    assert candidate["observed"]["cadence"]["band"] == "weekly"
    assert candidate["observed"]["stated_frequency"]["consistent_with_observed"] is True


def test_hyphenated_frequency_words_are_read_whole():
    # "bi-weekly" must not be read as "weekly"; an unlisted compound states no band.
    def stated(subject, step):
        records = [record(f"box/h{i}", subject=subject, when=BASE + days(step * i)) for i in range(6)]
        candidate = next(c for c in candidates_for(records) if c["kind"] == "recurring_subject_template")
        return candidate["observed"]["stated_frequency"]

    biweekly = stated("Bi-weekly storage report", 14)
    assert biweekly["word"] == "biweekly" and biweekly["claimed_band"] == "every two weeks"
    assert biweekly["consistent_with_observed"] is True
    assert stated("Semi-monthly invoice run", 15) is None


# --- the rendered report carries the same conclusions -----------------------


def report_for(records):
    messages, threads, membership = analyzed(records)
    candidates = find_candidates(messages, threads, membership)
    people = analyze_participants(messages)
    subject_data = analyze_subjects(messages, membership)
    freq = {"first_date": None, "last_date": None, "monthly": []}
    summary = build_summary(
        {"unique_messages": len(messages), "duplicate_files": 0}, messages, threads, people, [], [],
        subject_data, freq, candidates,
    )
    return render_report(summary, candidates, people, subject_data)


def test_report_never_pairs_regular_point_with_irregular_label():
    regular = [
        record(f"box/n{i}", subject=f"Natural gas nomination for {i + 2}/00", when=BASE + days(46 * i))
        for i in range(5)
    ]
    irregular = [
        record(f"box/x{i}", subject="Pipeline outage notice", when=BASE + days(n))
        for i, n in enumerate([0, 1, 2, 60, 61, 200])
    ]
    report = report_for(regular + irregular)
    blocks = report.split("#### ")[1:]
    for block in blocks:
        has_point = "regular spacing" in block
        assert has_point == ("cadence regular, about" in block), block
        assert not (has_point and "cadence irregular" in block), block
    assert any("cadence irregular" in b for b in blocks)
    assert any("cadence regular, about every few months" in b for b in blocks)


def test_report_states_calpine_daily_as_unconfirmed():
    block = next(b for b in report_for(calpine_records()).split("#### ") if b.startswith("calpine daily gas nomination"))
    assert "monthly" not in block
    assert "cadence irregular (10 days over 330 days" in block
    assert "- Stated frequency: The subject says 'daily', but this archive does not show daily spacing" in block
