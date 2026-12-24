from analysis_fixtures import BASE, days, record

from observation_agent.analysis import normalize
from observation_agent.analysis.frequency import analyze_frequency
from observation_agent.analysis.loader import FEATURE_VERSION, build_messages
from observation_agent.analysis.participants import (
    analyze_participants,
    analyze_relationships,
    domain_counts,
)
from observation_agent.analysis.subjects import analyze_subjects
from observation_agent.analysis.threads import analyze_threads


def messages_of(*records):
    messages, _ = build_messages(list(records))
    return messages


# --- normalize -------------------------------------------------------------


def test_normalize_subject_strips_stacked_prefixes():
    assert normalize.normalize_subject("RE: FW: re:  Gas   Volumes ") == "gas volumes"
    assert normalize.is_reply("Re: x") and not normalize.is_reply("Fw: x")
    assert normalize.is_forward("FWD: x") and normalize.is_forward("FW: x")


def test_subject_template_masks_variable_tokens():
    assert normalize.subject_template("Meter 368020 for 1/16/99") == "meter <n> for <date>"
    assert normalize.subject_template("RE: Enron actuals for March 2001") == "enron actuals for <month>"
    assert normalize.subject_template("Natural gas nomination for 06/01") == "natural gas nomination for <period>"
    assert (
        normalize.subject_template("Capacity report for week of 6/25-6/29")
        == "capacity report for week of <period>-<period>"
    )
    assert normalize.subject_template("Tuesday, December 26th") == "<weekday> <month>"


def test_content_terms_drop_placeholders_and_stopwords():
    assert normalize.content_terms("the meter <n> for <date> report") == ["meter", "report"]
    assert normalize.content_terms("<month>") == []


def test_body_fingerprint_ignores_dates_and_numbers():
    first = normalize.body_fingerprint("Volumes for 1/5/01: 2,500 MMBtu at meter 12")
    second = normalize.body_fingerprint("Volumes for 2/9/01: 3,100 MMBtu at meter 99")
    assert first == second
    assert first != normalize.body_fingerprint("Something else entirely")
    assert normalize.body_fingerprint("   ") is None


# --- loader ----------------------------------------------------------------


def test_duplicates_are_collapsed_and_their_paths_kept():
    records = [
        record("a/1"),
        record("b/1", duplicate_of="a/1"),
        {"path": "a/broken", "error": "unreadable"},
    ]
    messages, stats = build_messages(records)
    assert [m["path"] for m in messages] == ["a/1"]
    assert messages[0]["duplicate_paths"] == ["b/1"]
    assert stats["duplicate_files"] == 1
    assert stats["inventory_errors"] == 1


def test_date_quality_flags_missing_invalid_and_outliers():
    records = [record(f"box/{i}", when=BASE + days(i)) for i in range(100)]
    records.append(record("box/missing", when=None))
    records.append(record("box/invalid", when=None, date_status="invalid", date_raw="32 Febuary"))
    records.append(record("box/future", when=BASE + days(365 * 30)))
    by_path = {m["path"]: m for m in messages_of(*records)}

    assert by_path["box/0"]["date_quality"] == "ok"
    assert by_path["box/missing"]["date_quality"] == "missing"
    assert by_path["box/invalid"]["date_quality"] == "invalid"
    assert by_path["box/future"]["date_quality"] == "outlier"
    # Untrustworthy dates are never used for ordering or time series.
    assert by_path["box/future"]["when"] is None


def test_feature_cache_is_reused_only_for_unchanged_content():
    original = record("a/1", subject="Meter 5 report")
    first, stats = build_messages([original])
    assert stats["features_computed"] == 1
    cache = {m["path"]: m for m in first}

    _, stats = build_messages([original], cache)
    assert stats["features_reused"] == 1

    changed = record("a/1", subject="Meter 6 changed")
    second, stats = build_messages([changed], cache)
    assert stats["features_computed"] == 1
    assert second[0]["subject_normalized"] == "meter 6 changed"

    stale = {"a/1": {**cache["a/1"], "feature_version": "old"}}
    assert build_messages([original], stale)[1]["features_computed"] == 1
    assert first[0]["feature_version"] == FEATURE_VERSION


# --- threads ---------------------------------------------------------------


def test_replies_join_their_thread_in_order():
    messages = messages_of(
        record("m/1", subject="Deal 12", when=BASE),
        record("m/2", sender="bob@example.com", to=("alice@example.com",), subject="RE: Deal 12", when=BASE + days(1)),
        record("m/3", subject="RE: RE: Deal 12", when=BASE + days(1.5)),
    )
    threads, membership = analyze_threads(messages)
    assert len(threads) == 1
    thread = threads[0]
    assert [s["path"] for s in thread["sequence"]] == ["m/1", "m/2", "m/3"]
    assert [s["kind"] for s in thread["sequence"]] == ["original", "reply", "reply"]
    assert thread["response_hours"] == [24.0, 12.0]
    assert thread["reconstruction"]["confidence"] == "high"
    assert thread["finding_type"] == "inferred"
    assert set(membership) == {"m/1", "m/2", "m/3"}
    assert {e["message_id"] for e in thread["evidence"]} == {"<m/1@test>", "<m/2@test>", "<m/3@test>"}


def test_thread_boundaries():
    messages = messages_of(
        # The same subject sent again without a prefix is a new occurrence.
        record("m/1", subject="Daily nomination", when=BASE),
        record("m/2", subject="Daily nomination", when=BASE + days(1)),
        # A reply among strangers does not join a thread it shares no one with.
        record("m/3", sender="x@other.com", to=("y@other.com",), subject="RE: Daily nomination", when=BASE + days(1.1)),
        # A reply after the 30-day gap starts its own thread.
        record("m/4", subject="RE: Daily nomination", when=BASE + days(60)),
        # No subject: always a single-message thread.
        record("m/5", subject="", when=BASE),
        record("m/6", subject="", when=BASE),
    )
    threads, membership = analyze_threads(messages)
    assert len(threads) == 6
    assert len(set(membership.values())) == 6
    by_root = {t["sequence"][0]["path"]: t for t in threads}
    assert by_root["m/3"]["reconstruction"]["root_observed"] is False
    assert by_root["m/3"]["reconstruction"]["confidence"] == "medium"
    assert by_root["m/5"]["reconstruction"]["confidence"] == "low"


def test_reply_joins_the_matching_thread_not_just_the_latest():
    messages = messages_of(
        record("m/1", sender="a@x.com", to=("b@x.com",), subject="Fuel", when=BASE),
        record("m/2", sender="c@x.com", to=("d@x.com",), subject="Fuel", when=BASE + days(1)),
        record("m/3", sender="b@x.com", to=("a@x.com",), subject="RE: Fuel", when=BASE + days(2)),
    )
    _, membership = analyze_threads(messages)
    assert membership["m/3"] == membership["m/1"] != membership["m/2"]


def test_thread_ids_are_stable():
    records = [record("m/1", subject="Fuel"), record("m/2", subject="RE: Fuel", when=BASE + days(1))]
    first, _ = analyze_threads(messages_of(*records))
    second, _ = analyze_threads(messages_of(*reversed(records)))
    assert first == second


# --- participants ----------------------------------------------------------


def test_participants_and_relationships():
    messages = messages_of(
        record("m/1", sender="a@x.com", to=("b@x.com",), cc=("c@y.com",)),
        record("m/2", sender="b@x.com", to=("a@x.com",), when=BASE + days(1)),
        record("m/3", sender="a@x.com", to=("b@x.com", "a@x.com"), when=BASE + days(2)),
    )
    people = {p["address"]: p for p in analyze_participants(messages)}
    assert people["a@x.com"]["messages_sent"] == 2
    assert people["a@x.com"]["messages_received_to"] == 2
    assert people["c@y.com"]["messages_received_cc"] == 1
    assert people["c@y.com"]["evidence"] == [{"path": "m/1", "message_id": "<m/1@test>"}]
    assert people["a@x.com"]["display_names"] == ["A"]

    edges = {(e["sender"], e["recipient"]): e for e in analyze_relationships(messages)}
    assert edges[("a@x.com", "b@x.com")]["messages"] == 2
    assert edges[("a@x.com", "b@x.com")]["reciprocal"] is True
    assert edges[("a@x.com", "c@y.com")]["as_cc"] == 1
    assert edges[("a@x.com", "c@y.com")]["reciprocal"] is False
    # Writing to yourself is not a relationship.
    assert ("a@x.com", "a@x.com") not in edges

    domains = domain_counts(messages)
    assert [(d["domain"], d["messages"]) for d in domains] == [("x.com", 3), ("y.com", 1)]
    assert [e["path"] for e in domains[1]["evidence"]] == ["m/1"]


# --- subjects and frequency ------------------------------------------------


def test_recurring_subjects_and_templates():
    messages = messages_of(
        record("m/1", subject="Meter 101 for 1/5/01", when=BASE),
        record("m/2", subject="Meter 202 for 2/5/01", when=BASE + days(35)),
        record("m/3", subject="RE: Meter 202 for 2/5/01", when=BASE + days(36)),
        record("m/4", subject="One-off", when=BASE),
    )
    _, membership = analyze_threads(messages)
    result = analyze_subjects(messages, membership)

    templates = {t["subject_template"]: t for t in result["recurring_templates"]}
    meter = templates["meter <n> for <date>"]
    assert (meter["messages"], meter["threads"], meter["active_months"]) == (3, 2, 2)
    assert meter["finding_type"] == "observed"
    assert [e["path"] for e in meter["evidence"]] == ["m/1", "m/2", "m/3"]
    assert "one-off" not in {s["subject_normalized"] for s in result["recurring_normalized_subjects"]}
    assert {t["term"] for t in result["recurring_terms"]} == {"meter"}


def test_frequency_buckets_and_excludes_undated():
    messages = messages_of(
        record("m/1", when=BASE),  # Monday 2001-01-01
        record("m/2", when=BASE + days(1)),
        record("m/3", when=BASE + days(40)),
        record("m/4", when=None),
    )
    result = analyze_frequency(messages)
    assert [(m["month"], m["messages"]) for m in result["monthly"]] == [("2001-01", 2), ("2001-02", 1)]
    assert result["undated_messages"] == 1
    assert result["undated_evidence"][0]["path"] == "m/4"
    weekday = {b["weekday"]: b for b in result["by_weekday_local"]}
    hour = {b["hour"]: b for b in result["by_hour_local"]}
    assert list(weekday)[0] == "Monday" and len(hour) == 24
    assert weekday["Monday"]["messages"] == 1
    assert [e["path"] for e in weekday["Monday"]["evidence"]] == ["m/1"]
    assert hour["09"]["messages"] == 3
    assert sum(b["messages"] for b in hour.values()) == 3
    assert [e["path"] for e in result["top_senders_monthly"][0]["evidence"]] == ["m/1", "m/2", "m/3"]


# --- regression tests from the audit ---------------------------------------


def test_cached_features_are_not_recomputed(monkeypatch):
    from observation_agent.analysis import loader

    original = record("a/1", subject="Meter 5 report")
    cache = {m["path"]: m for m in build_messages([original])[0]}

    def fail(_record):
        raise AssertionError("features recomputed despite a valid cache entry")

    monkeypatch.setattr(loader, "message_features", fail)
    messages, stats = build_messages([original], cache)
    assert stats["features_reused"] == 1
    assert messages[0]["subject_template"] == "meter <n> report"


def test_feature_version_covers_parser_source(tmp_path, monkeypatch):
    import shutil

    from observation_agent.analysis import loader

    package = tmp_path / "observation_agent"
    shutil.copytree(loader.PACKAGE_DIR, package, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(loader, "PACKAGE_DIR", package)
    names = ("analysis/normalize.py", "analysis/loader.py", "parser.py")
    before = loader._source_digest(*names)
    with (package / "parser.py").open("a", encoding="utf-8") as file:
        file.write("\n# changed\n")
    assert loader._source_digest(*names) != before


def test_duplicate_whose_canonical_is_missing_is_kept():
    messages, stats = build_messages([record("b/1", duplicate_of="a/1")])
    assert [m["path"] for m in messages] == ["b/1"]
    assert stats["unique_messages"] == 1


def test_unprefixed_lotus_notes_forward_continues_the_thread():
    chain = "\n---------------------- Forwarded by Ann Lee/HOU/ECT on 01/02/2001 ---------------------------\n\nOld text"
    messages = messages_of(
        record("m/1", subject="Industrial Accounts", when=BASE),
        record("m/2", sender="bob@example.com", subject="Industrial Accounts", body="See below." + chain, when=BASE + days(0.2)),
        # Same subject, no quoted chain: still a new occurrence.
        record("m/3", subject="Industrial Accounts", when=BASE + days(1)),
    )
    threads, membership = analyze_threads(messages)
    assert membership["m/2"] == membership["m/1"] != membership["m/3"]
    first = next(t for t in threads if t["sequence"][0]["path"] == "m/1")
    assert [s["kind"] for s in first["sequence"]] == ["original", "quoted"]


def test_quoted_root_is_not_an_observed_original():
    chain = "\n-----Original Message-----\nFrom: someone\n\nOld text"
    threads, _ = analyze_threads(messages_of(record("m/1", subject="Fuel", body="FYI" + chain)))
    assert threads[0]["reconstruction"]["root_observed"] is False
    assert threads[0]["reconstruction"]["confidence"] == "medium"


def test_recurring_terms_exclude_dates_and_weekdays():
    messages = messages_of(
        record("m/1", subject="Fuel report March 2001", when=BASE),
        record("m/2", subject="Fuel report April 2001", when=BASE + days(31)),
        record("m/3", subject="Tuesday lunch", when=BASE),
        record("m/4", subject="Tuesday golf", when=BASE + days(7)),
    )
    _, membership = analyze_threads(messages)
    terms = {t["term"] for t in analyze_subjects(messages, membership)["recurring_terms"]}
    assert terms == {"fuel", "report"}


def test_mailbox_anchor_is_reported_only_above_half():
    from observation_agent.analysis.participants import mailbox_anchors

    messages = messages_of(
        record("box/1", sender="owner@x.com", to=("a@x.com",)),
        record("box/2", sender="b@x.com", to=("owner@x.com",)),
        record("box/3", sender="c@x.com", to=("d@x.com",)),
        record("other/1", sender="e@x.com", to=("f@x.com",)),
        record("other/2", sender="g@x.com", to=("h@x.com",)),
    )
    anchors = mailbox_anchors(messages)
    assert [(a["mailbox"], a["address"], a["share"]) for a in anchors] == [("box", "owner@x.com", 0.67)]
    assert [e["path"] for e in anchors[0]["evidence"]] == ["box/1", "box/2"]
