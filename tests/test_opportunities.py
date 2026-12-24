"""Opportunities: arithmetic, frequency rule, automation hypothesis, privacy,
raw-file citation checks, the pipeline stage, and consistency of the real
output. No model and no network. The real-output tests read the versioned
data/analysis/opportunities.json and skip if it is absent."""

from __future__ import annotations

import copy
import csv
import importlib.util
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from observation_agent.analysis import cases, opportunities as op
from observation_agent.analysis.pipeline import OUTPUT_FILES, analyze
from observation_agent.ingest import ingest

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "src" / "observation_agent" / "analysis" / "opportunities.schema.json"
REAL_OUTPUT = ROOT / "data" / "analysis" / "opportunities.json"
AUDIT_SCRIPT = ROOT / "scripts" / "privacy_audit.py"
AUDIT_REPORT = ROOT / "docs" / "privacy_audit.md"
EFFORT = {"triage": (5, 10, 15), "validation": (5, 10, 20), "request_preparation": (5, 10, 15), "follow_up": (5, 10, 20)}
NO_NAMES = {"firsts": set(), "lasts": set(), "pairs": set()}


def scen(low, base, high):
    return {"low": low, "base": base, "high": high}


# --- arithmetic ---------------------------------------------------------------


def test_hourly_rate_is_85_and_dollars_come_from_exact_hours():
    assert op.OPPORTUNITY_CONFIG["hourly_rate_usd"] == 85
    hours, usd = op.hours_and_usd(scen(7, 60, 90))
    for s in op.SCENARIOS:
        assert usd[s] == hours[s] * 85
    # 7 minutes: 0.11666.. h -> 9.9166.. USD. From the rounded hours (0.12) it would be 10.20.
    assert op.round2(hours["low"]) == 0.12 and op.round2(usd["low"]) == 9.92


def test_rounding_is_half_up_at_output_only():
    assert op.round2(Decimal("10.625")) == 10.63
    assert op.round2(Decimal("0.125")) == 0.13
    assert op.round2(Decimal("10.624999")) == 10.62
    assert op.ratio(Decimal(6) / 11) == 0.5455


def test_synthetic_example_figures_match_the_approved_reconciliation():
    total = scen(240, 480, 840)            # 12 incidents x 20/40/70 min
    automatable = scen(180, 360, 600)      # 12 x (triage + request_preparation + follow_up)
    window, _ = op.money_block(total, automatable)
    assert window == {
        "total_hours": scen(4.0, 8.0, 14.0), "total_usd": scen(340.0, 680.0, 1190.0),
        "automatable_hours_hypothesis": scen(3.0, 6.0, 10.0), "automatable_usd_hypothesis": scen(255.0, 510.0, 850.0),
    }
    monthly, _ = op.money_block(total, automatable, months=24)
    assert monthly == {
        "total_hours": scen(0.17, 0.33, 0.58), "total_usd": scen(14.17, 28.33, 49.58),
        "automatable_hours_hypothesis": scen(0.13, 0.25, 0.42), "automatable_usd_hypothesis": scen(10.63, 21.25, 35.42),
    }


def test_writeoff_example_figures_match_the_approved_reconciliation():
    window, _ = op.money_block(scen(220, 440, 770), scen(185, 370, 630))
    assert window["total_hours"] == scen(3.67, 7.33, 12.83)
    assert window["total_usd"] == scen(311.67, 623.33, 1090.83)
    assert window["automatable_hours_hypothesis"] == scen(3.08, 6.17, 10.5)
    assert window["automatable_usd_hypothesis"] == scen(262.08, 524.17, 892.5)


def test_scenarios_are_ordered_low_base_high():
    block, _ = op.money_block(scen(20, 40, 70), scen(15, 30, 50), months=3)
    for values in block.values():
        assert values["low"] <= values["base"] <= values["high"]


def test_totals_are_rounded_sums_of_exact_values_per_scenario():
    _, a = op.money_block(scen(7, 7, 7), scen(7, 7, 7))
    _, b = op.money_block(scen(7, 7, 7), scen(7, 7, 7))
    total = op.sum_blocks([a, b])
    # Two exact 9.9166.. sum to 19.8333.. -> 19.83 (adding rounded parts would give 19.84).
    assert total["total_usd"] == scen(19.83, 19.83, 19.83)
    assert op.sum_blocks([]) is None


# --- frequency ----------------------------------------------------------------


@pytest.mark.parametrize("months, reason", [
    (["2000-01", "2000-02", "2000-03", "2000-04", "2000-05"], "5 incidents < 6"),
    (["2000-01"] * 3 + ["2000-02"] * 3 + ["2000-03"] * 2, "3 active months < 6"),
    (["2000-12"] * 6 + ["2000-01", "2000-02", "2000-03", "2000-04", "2000-05"], "54.55% of incidents fall in 2000-12"),
])
def test_insufficient_frequency_gives_no_monthly_rate(months, reason):
    result = op.evaluate_frequency(months, 25)
    assert result["monthly_rate_status"] == "insufficient"
    assert result["monthly_rate"] is None
    assert reason in result["monthly_rate_null_reason"]


def test_sufficient_frequency_gives_rate_over_the_window():
    months = ["2000-01", "2000-01", "2000-03", "2000-03", "2000-06", "2000-06",
              "2000-09", "2000-09", "2001-01", "2001-01", "2001-05", "2001-10"]
    result = op.evaluate_frequency(months, 24)
    assert result["monthly_rate_status"] == "sufficient"
    assert result["monthly_rate"] == 0.5
    assert result["monthly_rate_null_reason"] is None
    assert all(r["passed"] for r in result["rule_results"])


def test_half_of_incidents_in_one_month_is_the_boundary_and_passes():
    months = ["2000-12"] * 6 + ["2000-01", "2000-02", "2000-03", "2000-04", "2000-05", "2000-06"]
    assert op.evaluate_frequency(months, 25)["monthly_rate_status"] == "sufficient"


def test_frequency_rule_is_configurable_without_changing_the_logic():
    months = ["2000-01", "2000-02", "2000-03"]
    assert op.evaluate_frequency(months, 12)["monthly_rate_status"] == "insufficient"
    relaxed = {**op.OPPORTUNITY_CONFIG["frequency_rule"], "min_incidents": 3, "min_active_months": 3}
    assert op.evaluate_frequency(months, 12, relaxed)["monthly_rate_status"] == "sufficient"
    assert op.OPPORTUNITY_CONFIG["frequency_rule"]["kind"] == "heuristic"


def test_month_span_counts_both_ends():
    assert op.month_span("1999-12", "2001-12") == 25
    assert op.month_span("2000-01", "2000-01") == 1


# --- automation hypothesis ---------------------------------------------------


def test_tags_map_to_activities_as_a_hypothesis_and_unknown_tags_are_kept():
    mapped, unmapped = op.map_tags(["detect_missing_deal", "prepare_writeoff_request", "track_approval",
                                    "compare_deal_periods", "renegotiate_contract"])
    assert mapped == {"triage": ["detect_missing_deal"], "request_preparation": ["prepare_writeoff_request"],
                      "follow_up": ["track_approval"], "validation": ["compare_deal_periods"]}
    assert unmapped == ["renegotiate_contract"]
    assert op.OPPORTUNITY_CONFIG["automation_mapping"]["status"] == "hypothesis"
    assert "does not prove" in op.OPPORTUNITY_CONFIG["automation_mapping"]["limitation"]


# --- privacy ------------------------------------------------------------------


NAMES = {"firsts": {"jane", "market"}, "lasts": {"doe", "smith"}, "pairs": {("jane", "doe")}}


@pytest.mark.parametrize("text, expected", [
    ("Call jane.doe@example.com today", "email_address"),
    ("Call 713-555-0101 today", "phone_number"),
    ("Approved by Jane Doe", "attested_name_pair"),
    ("Doe, Jane approved it", "attested_name_pair"),
])
def test_block_rules(text, expected):
    block, _ = op.privacy_findings(text, NAMES)
    assert any(f.startswith(expected) for f in block)


def test_review_rules_and_exemptions():
    assert op.privacy_findings("ask Jane about it", NAMES)[1] == ["first_name_token: Jane"]
    assert op.privacy_findings("the Jane Smith report", NAMES)[1][0].startswith("name_like_pair")
    assert op.privacy_findings("Jane asked. It flowed", NAMES) == ([], [])          # sentence start
    assert op.privacy_findings("flow on Jan 15 and May 2", {**NAMES, "firsts": {"jan", "may"}}) == ([], [])
    assert op.privacy_findings("no deal in Unify", {**NAMES, "firsts": {"unify"}}) == ([], [])
    assert op.privacy_findings("Flow @ meter began", NAMES) == ([], [])             # bare @ is not an address


def test_privacy_protection_is_declared_partial():
    assert op.OPPORTUNITY_CONFIG["privacy"]["protection"] == "partial"
    assert "not anonymization" in op.OPPORTUNITY_CONFIG["privacy"]["statement"]


def test_name_dictionary_reads_sender_and_recipient_headers_and_addresses():
    head = ("X-From: Doe, Jane </O=EXAMPLE/CN=JDOE>\nX-To: Bob K Smith/HOU/ECT@ECT, Ann Lee <a@x.com>\n"
            "X-cc: \nX-bcc: ")
    names = op.name_dictionary([head], [{"from": ["mary.jones@example.com"], "to": [], "cc": []}])
    assert {("jane", "doe"), ("bob", "smith"), ("ann", "lee"), ("mary", "jones")} <= names["pairs"]


def test_privacy_gate_stops_a_published_name(tmp_path):
    document = {"opportunities": [{"description": "Escalated to Jane Doe", "evidence": []}]}
    with pytest.raises(op.OpportunityError, match="privacy"):
        op.privacy_gate(document, NAMES)
    op.privacy_gate({"opportunities": [{"description": "Escalated to the desk", "path": "jane/doe"}]}, NAMES)


# --- raw-file and inventory checks -------------------------------------------


def raw_sources(tmp_path, body: bytes, message_id="<m1@example.com>", record=None):
    corpus = tmp_path / "corpus"
    (corpus / "box").mkdir(parents=True)
    (corpus / "box" / "1.").write_bytes(b"Message-ID: " + message_id.encode() + b"\r\nSubject: x\r\n\r\n" + body)
    record = record or {"path": "mailbox_01/1.", "message_id": "<m1@example.com>", "own_text": "", "subject": "x"}
    return op.Sources(corpus, [record])


def test_message_id_must_match_the_raw_file_and_the_inventory(tmp_path):
    sources = raw_sources(tmp_path, b"Hello", message_id="<other@example.com>")
    with pytest.raises(op.OpportunityError, match="Message-ID"):
        sources.check_message_id("mailbox_01/1.", "<m1@example.com>")
    with pytest.raises(op.OpportunityError, match="not found"):
        sources.check_message_id("mailbox_01/2.", "<m1@example.com>")


def test_quote_is_checked_in_the_raw_file_literally_or_after_quoted_printable(tmp_path):
    text = "flows of 1,703 Mmbtus at the meter"
    record = {"path": "mailbox_01/1.", "message_id": "<m1@example.com>", "own_text": text, "subject": "x"}
    sources = raw_sources(tmp_path, b"flows of 1,703 Mm=\r\nbtus at the meter", record=record)
    quote, status = op.make_quote(sources, NO_NAMES, "mailbox_01/1.", "own_text", 0, len(text), text, False)
    assert status == "validated" and quote["raw_check"] == "quoted_printable_decoded"
    assert quote["inventory_check"] == "match" and quote["quote_kind"] == "statement"


def test_quote_missing_from_the_raw_file_is_not_published(tmp_path):
    text = "a sentence the raw file lacks"
    record = {"path": "mailbox_01/1.", "message_id": "<m1@example.com>", "own_text": text, "subject": "x"}
    sources = raw_sources(tmp_path, b"something else entirely", record=record)
    quote, status = op.make_quote(sources, NO_NAMES, "mailbox_01/1.", "own_text", 0, len(text), text, False)
    assert quote is None and status == "none_available"
    assert sources.counts["quotes_failed_raw_check"] == 1


def test_quote_that_disagrees_with_the_inventory_stops_the_run(tmp_path):
    record = {"path": "mailbox_01/1.", "message_id": "<m1@example.com>", "own_text": "different", "subject": "x"}
    sources = raw_sources(tmp_path, b"the meter flowed", record=record)
    with pytest.raises(op.OpportunityError, match="inventory"):
        op.make_quote(sources, NO_NAMES, "mailbox_01/1.", "own_text", 0, 16, "the meter flowed", False)


def test_quote_with_a_name_or_on_the_manual_list_is_withheld(tmp_path, monkeypatch):
    text = "approved by Jane Doe today"
    record = {"path": "mailbox_01/1.", "message_id": "<m1@example.com>", "own_text": text, "subject": "x"}
    sources = raw_sources(tmp_path, text.encode(), record=record)
    assert op.make_quote(sources, NAMES, "mailbox_01/1.", "own_text", 0, len(text), text, False) == (None, "withheld_privacy")
    safe = "the meter flowed today"
    record2 = {**record, "own_text": safe}
    sources2 = raw_sources(tmp_path / "b", safe.encode(), record=record2)
    privacy = {**op.OPPORTUNITY_CONFIG["privacy"],
               "withheld_manually": [{"path": "mailbox_01/1.", "field": "own_text", "start": 0, "end": len(safe), "reason": "test"}]}
    monkeypatch.setitem(op.OPPORTUNITY_CONFIG, "privacy", privacy)
    assert op.make_quote(sources2, NO_NAMES, "mailbox_01/1.", "own_text", 0, len(safe), safe, False) == (None, "withheld_privacy")


# --- candidates ---------------------------------------------------------------


def candidate(cid, label, kind="recurring_subject_template", confidence="medium"):
    return {"candidate_id": cid, "label": label, "kind": kind, "confidence": confidence, "thread_ids": [], "evidence": []}


def test_candidate_selection_merges_same_label_and_explains_every_exclusion():
    chosen, excluded = op.select_candidates([
        candidate("pc-1", "daily gas nomination"),
        candidate("pc-2", "daily gas nomination", kind="repeated_body_template"),
        candidate("pc-3", "lunch"),
        candidate("pc-4", "meter", kind="subject_term_family"),
        candidate("pc-5", "deal <n>", confidence="low"),
    ])
    assert list(chosen) == ["daily gas nomination"]
    assert [c["candidate_id"] for c in chosen["daily gas nomination"]] == ["pc-1", "pc-2"]
    reasons = {e["candidate_id"]: e["reason"] for e in excluded}
    assert reasons == {"pc-3": "label has no operational term",
                       "pc-4": "kind 'subject_term_family' is not used for opportunities",
                       "pc-5": "confidence 'low' is below 'medium'"}


# --- pipeline stage on a synthetic raw corpus ---------------------------------


def write_mail(path: Path, *, subject: str, body: str, message_id: str, month: int, year: int = 2000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"Message-ID: {message_id}\nDate: Mon, 3 {['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][month-1]} "
        f"{year} 08:00:00 -0600\nFrom: ops@example.com\nTo: desk@example.com, lead@example.com\nSubject: {subject}\n"
        f"X-From: Ops Desk\nX-To: Desk Team\nX-Folder: Inbox\n\n{body}\n",
        encoding="utf-8",
    )


def write_manual(directory: Path, rows: list[dict]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    evidence = [{
        "case_id": r["case_id"], "case_name": r["case_name"], "source_paths": r["paths"], "exception_type": "missing_deal",
        "documented_issue": "Gas flowed with no deal.", "requested_action": "Provide a deal.", "outcome": "not_confirmed",
        "automation_potential": r["tags"], "evidence_status": "direct_request",
    } for r in rows]
    groups = [{"case_id": r["case_id"], "case_name": r["case_name"], "primary_group": r["group"]} for r in rows]
    effort = [{"activity": a, "low_minutes": str(m[0]), "base_minutes": str(m[1]), "high_minutes": str(m[2]),
               "estimate_type": "hypothesis", "justification": "x"} for a, m in EFFORT.items()]
    for name, header, data in (("opportunity_evidence.csv", cases.EVIDENCE_COLUMNS, evidence),
                               ("opportunity_groups.csv", cases.GROUP_COLUMNS, groups),
                               ("effort_assumptions.csv", cases.EFFORT_COLUMNS, effort)):
        with (directory / name).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=header)
            writer.writeheader()
            writer.writerows(data)
    return directory


@pytest.fixture
def world(tmp_path):
    """Eight cases over eight months in one group (sufficient), two cases in a
    second group (insufficient), one message cited by a case in each group, and
    a case that also cites a context message holding none of its claims."""
    corpus = tmp_path / "corpus"
    rows = []
    for i in range(8):
        meter = 100001 + i
        write_mail(corpus / "ops" / f"{i + 1}.", subject=f"Meter {meter}", message_id=f"<m{i + 1}@example.com>",
                   month=i + 1, body=f"Meter {meter} flowed 120 MMBtu with no deal attached for the month.")
        rows.append({"case_id": f"many_{i}", "case_name": f"Site {i} - Meter {meter}", "paths": f"mailbox_01/{i + 1}.",
                     "group": "g_many", "tags": "detect_missing_deal;prepare_request;track_approval"})
    write_mail(corpus / "ops" / "20.", subject="Meters 200001 and 200002", message_id="<m20@example.com>", month=3,
               body="Meter 200001 flowed with no deal attached.\nMeter 200002 flowed with no deal attached.")
    rows.append({"case_id": "few_a", "case_name": "North - Meter 200001", "paths": "mailbox_01/20.", "group": "g_few",
                 "tags": "validate_deal;track_approval"})
    rows.append({"case_id": "shared_b", "case_name": "South - Meter 200002", "paths": "mailbox_01/20.", "group": "g_many_b",
                 "tags": "detect_missing_deal"})
    write_mail(corpus / "ops" / "31.", subject="Meter 300001", message_id="<m31@example.com>", month=9,
               body="Meter 300001 flowed with no deal attached.")
    write_mail(corpus / "ops" / "30.", subject="Status", message_id="<m30@example.com>", month=9,
               body="Nothing new to report on the east side today.")
    rows.append({"case_id": "ctx_case", "case_name": "East - Meter 300001", "paths": "mailbox_01/31.;mailbox_01/30.",
                 "group": "g_context", "tags": "track_approval"})
    inventory = tmp_path / "cache" / "inventory.jsonl"
    ingest(corpus, inventory)
    return inventory, corpus, write_manual(tmp_path / "manual", rows)


def build(world, tmp_path, name="out", **kwargs):
    inventory, corpus, manual = world
    out = tmp_path / name
    analyze(inventory, out, manual_dir=manual, corpus_dir=kwargs.pop("corpus_dir", corpus), **kwargs)
    return out, json.loads((out / "opportunities.json").read_text(encoding="utf-8"))


def by_key(document):
    return {o["source"]["key"]: o for o in document["opportunities"]}


def test_pipeline_builds_opportunities_with_raw_checked_citations(world, tmp_path):
    _, doc = build(world, tmp_path)
    assert doc["status"] == "built"
    ops = by_key(doc)
    assert {k for k, o in ops.items() if o["category"] == "exception_handling"} == {"g_context", "g_few", "g_many", "g_many_b"}
    # The eight "Meter 10000N" subjects also form a recurring pattern; it is listed but never quantified.
    assert ops["meter <n>"]["category"] == "recurring_process" and ops["meter <n>"]["effort"]["window"] is None
    assert ops["meter <n>"]["rank_tier"] == "unquantified" and ops["meter <n>"]["rank"] > ops["g_few"]["rank"]
    many = ops["g_many"]
    assert many["frequency"]["incidents"] == 8 and many["frequency"]["monthly_rate_status"] == "sufficient"
    assert many["rank"] == 1 and many["rank_tier"] == "quantified_monthly"
    assert ops["g_few"]["frequency"]["monthly_rate_status"] == "insufficient"
    for o in doc["opportunities"]:
        for ev in o["evidence"]:
            assert ev["raw_message_id_check"] == "match"
            if ev["quote"]:
                assert ev["quote"]["raw_check"] in ("literal", "quoted_printable_decoded")
    v = doc["validation"]
    assert v["citations_checked"] == v["raw_message_id_matches"] == sum(len(o["evidence"]) for o in doc["opportunities"])


def test_a_message_shared_by_two_groups_is_evidence_in_both_but_each_case_counts_once(world, tmp_path):
    _, doc = build(world, tmp_path)
    ops = by_key(doc)
    assert ops["g_few"]["frequency"]["incidents"] == 1 and ops["g_many_b"]["frequency"]["incidents"] == 1
    assert ops["g_few"]["shared_evidence"][0]["also_in"] == [ops["g_many_b"]["opportunity_id"]]
    groups = [o for o in doc["opportunities"] if o["category"] == "exception_handling"]
    assert sum(o["frequency"]["incidents"] for o in groups) == 11   # eleven cases, eleven incidents


def assert_no_duplicate_links(doc):
    for o in doc["opportunities"]:
        shared = [(x["path"], x["message_id"]) for x in o["shared_evidence"]]
        assert len(shared) == len(set(shared)), o["name"]
        assert all(o["opportunity_id"] not in x["also_in"] for x in o["shared_evidence"])
        assert len({x["opportunity_id"] for x in o["overlap"]}) == len(o["overlap"]), o["name"]
        assert all(x["opportunity_id"] != o["opportunity_id"] for x in o["overlap"])
        keys = [(e["path"], e["case_id"], e["candidate_id"]) for e in o["evidence"]]
        assert len(keys) == len(set(keys)), o["name"]


def test_overlap_between_two_groups_is_listed_once_and_counts_each_case_once(world, tmp_path):
    _, doc = build(world, tmp_path)
    assert_no_duplicate_links(doc)
    ops = by_key(doc)
    few, b = ops["g_few"], ops["g_many_b"]
    # The same message is the event of one case in each group.
    assert few["shared_evidence"] == [{"path": "mailbox_01/20.", "message_id": "<m20@example.com>", "also_in": [b["opportunity_id"]]}]
    assert b["shared_evidence"] == [{"path": "mailbox_01/20.", "message_id": "<m20@example.com>", "also_in": [few["opportunity_id"]]}]
    # Each group counts its own case once; group-to-group sharing is never an overlap entry.
    assert few["frequency"]["incidents"] == 1 and b["frequency"]["incidents"] == 1
    groups = {o["opportunity_id"] for o in doc["opportunities"] if o["category"] == "exception_handling"}
    for o in doc["opportunities"]:
        if o["category"] == "exception_handling":
            assert not {x["opportunity_id"] for x in o["overlap"]} & groups


def test_overlap_between_a_group_and_a_recurring_pattern_is_counted_in_the_group_only(world, tmp_path):
    _, doc = build(world, tmp_path)
    assert_no_duplicate_links(doc)
    ops = by_key(doc)
    group, pattern = ops["g_many"], ops["meter <n>"]
    # The eight event threads of g_many, and the one of g_context, are also occurrences of "meter <n>".
    context = ops["g_context"]
    assert sorted(pattern["overlap"], key=lambda x: x["shared_threads"]) == [
        {"opportunity_id": context["opportunity_id"], "shared_threads": 1, "counted_in": context["opportunity_id"]},
        {"opportunity_id": group["opportunity_id"], "shared_threads": 8, "counted_in": group["opportunity_id"]},
    ]
    # The context message of g_context (no_claim_evidence) is not an incident thread, so it adds no overlap.
    assert context["overlap"] == [{"opportunity_id": pattern["opportunity_id"], "shared_threads": 1,
                                   "counted_in": context["opportunity_id"]}]
    assert {"opportunity_id": pattern["opportunity_id"], "shared_threads": 8,
            "counted_in": group["opportunity_id"]} in group["overlap"]
    assert len([x for x in group["shared_evidence"] if pattern["opportunity_id"] in x["also_in"]]) == 8
    # Only the group is quantified and counted in the totals.
    assert pattern["effort"]["window"] is None
    assert pattern["opportunity_id"] not in doc["totals"]["counted_opportunities"]["window"]
    assert group["opportunity_id"] in doc["totals"]["counted_opportunities"]["window"]


def test_citation_roles_are_published_as_cases_py_gave_them(world, tmp_path):
    _, doc = build(world, tmp_path)
    ctx = by_key(doc)["g_context"]
    roles = {e["path"]: e["role"] for e in ctx["evidence"]}
    # The context message resolves exactly but holds no claim: it keeps its role, it is not "unresolved".
    assert roles == {"mailbox_01/31.": "event", "mailbox_01/30.": "no_claim_evidence"}
    assert ctx["frequency"]["incidents"] == 1
    context_item = next(e for e in ctx["evidence"] if e["path"] == "mailbox_01/30.")
    assert context_item["raw_message_id_check"] == "match"
    assert all(e["role"] != "unresolved" for o in doc["opportunities"] for e in o["evidence"])


def test_excluded_candidates_carry_id_and_reason_but_no_label():
    _, excluded = op.select_candidates([candidate("pc-9", "golf"), candidate("pc-8", "resume", kind="subject_term_family")])
    assert excluded == [{"candidate_id": "pc-8", "reason": "kind 'subject_term_family' is not used for opportunities"},
                        {"candidate_id": "pc-9", "reason": "label has no operational term"}]


def test_totals_monthly_projection_minutes_and_proven_savings(world, tmp_path):
    _, doc = build(world, tmp_path)
    assert_consistent(doc)
    many = by_key(doc)["g_many"]
    # 8 incidents x (triage + request_preparation + follow_up) = 8 x 15/30/50
    assert many["effort"]["automatable_minutes_hypothesis"] == scen(120, 240, 400)
    window_months = many["frequency"]["observation_window"]["months"]
    assert many["frequency"]["monthly_rate"] == round(8 / window_months, 4)


def test_without_a_corpus_opportunities_are_skipped_and_other_outputs_are_unchanged(world, tmp_path):
    out_with, _ = build(world, tmp_path, "with")
    out_without, doc = build(world, tmp_path, "without", corpus_dir=None)
    assert doc["status"] == "skipped" and doc["opportunities"] == [] and doc["totals"]["window"] is None
    for name in OUTPUT_FILES:
        if name != "opportunities.json":
            assert (out_with / name).read_bytes() == (out_without / name).read_bytes(), name


def test_opportunities_are_deterministic_and_a_corpus_change_of_mode_reruns(world, tmp_path):
    inventory, corpus, manual = world
    out = tmp_path / "out"
    analyze(inventory, out, manual_dir=manual, corpus_dir=corpus)
    first = (out / "opportunities.json").read_bytes()
    assert analyze(inventory, out, manual_dir=manual, corpus_dir=corpus)["status"] == "up_to_date"
    analyze(inventory, out, manual_dir=manual, corpus_dir=corpus, force=True)
    assert (out / "opportunities.json").read_bytes() == first
    assert analyze(inventory, out, manual_dir=manual)["status"] == "analyzed"          # no corpus: not current
    assert analyze(inventory, out, manual_dir=manual, corpus_dir=corpus)["status"] == "analyzed"


def test_a_tampered_raw_file_stops_the_run_before_any_output(world, tmp_path):
    inventory, corpus, manual = world
    raw = corpus / "ops" / "1."
    raw.write_text(raw.read_text().replace("<m1@example.com>", "<tampered@example.com>"))
    out = tmp_path / "out"
    with pytest.raises(op.OpportunityError, match="Message-ID"):
        analyze(inventory, out, manual_dir=manual, corpus_dir=corpus)
    assert not any((out / name).exists() for name in OUTPUT_FILES + ["manifest.json"])


def test_synthetic_document_validates_against_the_schema(world, tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    _, doc = build(world, tmp_path)
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    assert list(validator.iter_errors(doc)) == []


def test_schema_is_a_valid_draft_2020_12_document_and_rejects_unsafe_states(world, tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    _, doc = build(world, tmp_path)
    few = next(i for i, o in enumerate(doc["opportunities"]) if o["source"]["key"] == "g_few")
    for path, value in ((("savings", "proven", "usd_per_month"), scen(1, 2, 3)),
                        (("frequency", "monthly_rate"), 0.1),
                        (("participants", 0, "domain"), "someone@example.com")):
        bad = copy.deepcopy(doc)
        node = bad["opportunities"][few]
        for step in path[:-1]:
            node = node[step]
        node[path[-1]] = value
        assert not validator.is_valid(bad), path
    bad = copy.deepcopy(doc)
    bad["config"]["hourly_rate_usd"] = 90
    assert not validator.is_valid(bad)


# --- consistency checks, shared by the synthetic and the real output ----------


def assert_consistent(doc: dict) -> None:
    ops = doc["opportunities"]
    included = {"monthly": [o for o in ops if o["effort"]["monthly"]], "window": [o for o in ops if o["effort"]["window"]]}
    # 1. Totals equal the sum of the included opportunities (each scenario on its own).
    for period, items in included.items():
        assert sorted(o["opportunity_id"] for o in items) == doc["totals"]["counted_opportunities"][period]
        if not items:
            assert doc["totals"][period] is None
            continue
        for field in ("total_hours", "total_usd", "automatable_hours_hypothesis", "automatable_usd_hypothesis"):
            for s in op.SCENARIOS:
                parts = sum(Decimal(str(o["effort"][period][field][s])) for o in items)
                # Totals round the exact sum, so they may differ from the sum of rounded parts by < 0.005 per part.
                assert abs(Decimal(str(doc["totals"][period][field][s])) - parts) <= Decimal("0.005") * len(items)
    # 2. Insufficient frequency never gets a monthly projection.
    for o in ops:
        # The counted units are exactly the incidents (or occurrences) and their months.
        f = o["frequency"]
        assert len(f["units"]) == f["incidents"]
        assert dict(sorted(Counter(u["month"] for u in f["units"]).items())) == f["incidents_by_month"]
        assert len({u["unit_id"] for u in f["units"]}) == len(f["units"])
        cited = {(e["path"], e["message_id"]): e for e in o["evidence"]}
        for u in f["units"]:
            assert u["messages"] and all((m["path"], m["message_id"]) in cited for m in u["messages"])
            if o["category"] == "exception_handling":
                assert u["unit_id"] in o["source"]["case_ids"]
                assert all(cited[(m["path"], m["message_id"])]["role"] == "event" for m in u["messages"])
        if o["frequency"]["monthly_rate_status"] == "insufficient":
            assert o["frequency"]["monthly_rate"] is None
            assert o["effort"]["monthly"] is None and o["savings"]["potential"]["usd_per_month"] is None
            assert o["opportunity_id"] not in doc["totals"]["counted_opportunities"]["monthly"]
            assert o["rank_tier"] != "quantified_monthly"
    # 3. Automatable minutes are reproducible from activities, counts and scenarios.
    for o in ops:
        e = o["effort"]
        if e["status"] != "estimated":
            assert e["window"] is None and e["monthly"] is None
            continue
        n = o["frequency"]["incidents"]
        for s in op.SCENARIOS:
            assert e["automatable_minutes_hypothesis"][s] == sum(
                a["minutes"][s] * a["automation_hypothesis_incidents"] for a in e["activities"])
            assert e["per_incident_minutes_total"][s] == sum(a["minutes"][s] for a in e["activities"])
            assert all(a["automation_hypothesis_incidents"] <= n for a in e["activities"])
        recomputed, _ = op.money_block({s: n * e["per_incident_minutes_total"][s] for s in op.SCENARIOS},
                                       e["automatable_minutes_hypothesis"])
        assert e["window"] == recomputed
        assert o["savings"]["potential"]["usd_window"] == e["window"]["automatable_usd_hypothesis"]
        assert o["savings"]["potential"]["status"] == "hypothesis"
    # 4. Proven savings stay null while nothing is validated.
    assert doc["totals"]["proven_savings"] is None
    for o in ops:
        assert o["savings"]["proven"] == {"status": "not_validated", "usd_per_month": None}
    # Ranks are 1..n with tiers in order.
    tiers = ["quantified_monthly", "quantified_window_only", "unquantified"]
    assert [o["rank"] for o in ops] == list(range(1, len(ops) + 1))
    assert [tiers.index(o["rank_tier"]) for o in ops] == sorted(tiers.index(o["rank_tier"]) for o in ops)


# --- the real, versioned output -----------------------------------------------


@pytest.fixture(scope="module")
def real():
    if not REAL_OUTPUT.is_file():
        pytest.skip("data/analysis/opportunities.json not generated")
    return json.loads(REAL_OUTPUT.read_text(encoding="utf-8"))


def test_real_output_is_consistent(real):
    assert real["status"] == "built"
    assert_consistent(real)
    assert_no_duplicate_links(real)


def test_real_output_validates_against_the_schema(real):
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    assert list(validator.iter_errors(real)) == []


def test_real_output_matches_the_approved_figures(real):
    assert real["totals"]["monthly"] is None
    assert real["totals"]["window"] == {
        "total_hours": scen(8.67, 17.33, 30.33), "total_usd": scen(736.67, 1473.33, 2578.33),
        "automatable_hours_hypothesis": scen(7.33, 14.67, 25.58),
        "automatable_usd_hypothesis": scen(623.33, 1246.67, 2174.58),
    }
    writeoff = next(o for o in real["opportunities"] if o["source"]["key"] == "uncovered_volume_and_writeoff")
    assert writeoff["frequency"]["incidents"] == 11
    assert writeoff["frequency"]["monthly_rate_null_reason"] == "5 active months < 6; 54.55% of incidents fall in 2000-12 (> 50.0%)"
    assert {a["activity"]: a["automation_hypothesis_incidents"] for a in writeoff["effort"]["activities"]} == {
        "triage": 11, "validation": 4, "request_preparation": 11, "follow_up": 11}
    assert writeoff["effort"]["automatable_minutes_hypothesis"] == scen(185, 370, 630)


def test_real_output_keeps_citation_roles_and_publishes_no_excluded_label(real):
    roles = {(e["case_id"], e["path"]): e["role"] for o in real["opportunities"] for e in o["evidence"] if e["case_id"]}
    assert roles[("enerfin_m1", "mailbox_01/logistics/1967.")] == "no_claim_evidence"
    assert roles[("hughes_1_cmp", "mailbox_01/logistics/2027.")] == "no_claim_evidence"
    assert "unresolved" not in roles.values()
    assert real["excluded_candidates"] and all(set(x) == {"candidate_id", "reason"} for x in real["excluded_candidates"])


def test_real_output_passes_the_full_privacy_audit(real):
    """The read-only audit of scripts/privacy_audit.py on the real output: every
    published string, identifiers, paths and Message-IDs included. Only counts
    are asserted; no corpus text appears in this test."""
    spec = importlib.util.spec_from_file_location("privacy_audit", AUDIT_SCRIPT)
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    if not audit.INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    report, _ = audit.audit()
    assert report["passed"] and report["flagged_strings"] == 0 and report["flags_by_rule"] == {}
    assert report["identifier_and_path_strings_checked"] > 0
    assert report["protection"] == "partial"
    assert report["excluded_candidates_with_labels"] == 0
    # The code version comes from the manifest that records this exact file, and is the current code's.
    manifest = json.loads((ROOT / "data" / "analysis" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["outputs"]["opportunities.json"] == report["audited_file_sha256"]
    assert report["code_version"]["code_version"] == manifest["code_version"]
    assert report["code_version"]["matches_current_code"] is True
    assert report["distinct_published_quotes"] == len(
        {e["quote"]["text"] for o in real["opportunities"] for e in o["evidence"] if e["quote"]})
    # The versioned report holds aggregate statistics only, and describes the current output.
    assert AUDIT_REPORT.read_text(encoding="utf-8") == audit.markdown(report) + "\n"


def test_real_output_names_no_address_and_keeps_caveats(real):
    text = json.dumps(real)
    without_ids = text
    for o in real["opportunities"]:
        for ev in o["evidence"]:
            without_ids = without_ids.replace(ev["message_id"], "")
    assert "@" not in without_ids
    for o in real["opportunities"]:
        assert o["limitations"] and o["unverified"]
        if o["category"] == "exception_handling":
            assert o["frequency"]["unit_caveat"].startswith("a definition over the curated sample")
