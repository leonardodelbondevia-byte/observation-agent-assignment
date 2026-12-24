"""Operational cases (analysis/cases.py) on synthetic inventory records.

Manual CSV files are written to a temporary directory and read by the real
loader. Messages, threads, extractions and candidates come from the real
analysis functions, so every case check runs against real intermediate data.
"""

from __future__ import annotations

import copy
import csv
import random
import re
from datetime import timedelta

import pytest

from analysis_fixtures import BASE, record
from observation_agent.analysis import cases as case_module
from observation_agent.analysis.cases import (
    ManualInputError,
    build_cases,
    case_claims,
    load_manual,
    validate_cases,
)
from observation_agent.analysis.extract import extract_all
from observation_agent.analysis.loader import build_messages
from observation_agent.analysis.patterns import find_candidates
from observation_agent.analysis.threads import analyze_threads
from observation_agent.parser import split_own_text

EVIDENCE_HEADER = case_module.EVIDENCE_COLUMNS
QUOTE = "\n\n-----Original Message-----\nFrom: someone\nSent: Monday\n\n"


def mail(path, body, subject="Meter 721113 flow", day=0, sender="alice@example.com", **extra):
    base = record(path, subject=subject, body=body, sender=sender, when=BASE + timedelta(days=day))
    return {**base, "own_text": split_own_text(body), **extra}


def case_row(case_id, paths, name="Brown Common Point - Meter 721113", issue="", action="", outcome="not_confirmed"):
    return {
        "case_id": case_id, "case_name": name, "source_paths": ";".join(paths), "exception_type": "missing_deal",
        "documented_issue": issue, "requested_action": action, "outcome": outcome,
        "automation_potential": "detect", "evidence_status": "direct_request",
    }


def write_manual(directory, rows, groups=None, effort=None):
    directory.mkdir(parents=True, exist_ok=True)

    def write(name, header, data):
        with (directory / name).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=header)
            writer.writeheader()
            writer.writerows(data)

    write("opportunity_evidence.csv", EVIDENCE_HEADER, rows)
    write("opportunity_groups.csv", ["case_id", "case_name", "primary_group"], groups if groups is not None else [
        {"case_id": r["case_id"], "case_name": r["case_name"], "primary_group": "contract_deal_coverage"} for r in rows
    ])
    write("effort_assumptions.csv", case_module.EFFORT_COLUMNS, effort if effort is not None else [
        {"activity": "triage", "low_minutes": "5", "base_minutes": "10", "high_minutes": "15",
         "estimate_type": "hypothesis", "justification": "x"},
    ])
    return directory


def run(records, rows, tmp_path, **manual_kwargs):
    manual = load_manual(write_manual(tmp_path / "manual", rows, **manual_kwargs))
    messages, _ = build_messages(records)
    threads, membership = analyze_threads(messages)
    for message in messages:
        message["thread_id"] = membership[message["path"]]
    extracted, _ = extract_all(records)
    candidates = find_candidates(messages, threads, membership)
    found, links = build_cases(manual, records, messages, threads, extracted, candidates)
    validate_cases(found, links, records, messages, threads, extracted, candidates)
    return {c["case_id"]: c for c in found}, links, (records, messages, threads, extracted, candidates)


# --- loading -------------------------------------------------------------------


def test_loader_rejects_malformed_manual_files(tmp_path):
    good = [case_row("a", ["box/1"])]
    with pytest.raises(ManualInputError, match="duplicate case_id"):
        load_manual(write_manual(tmp_path / "dup", good + good))
    with pytest.raises(ManualInputError, match="without group"):
        load_manual(write_manual(tmp_path / "nogroup", good, groups=[]))
    bad_effort = [{"activity": "t", "low_minutes": "20", "base_minutes": "10", "high_minutes": "15",
                   "estimate_type": "hypothesis", "justification": "x"}]
    with pytest.raises(ManualInputError, match="low <= base <= high"):
        load_manual(write_manual(tmp_path / "effort", good, effort=bad_effort))
    measured = [dict(bad_effort[0], low_minutes="5", estimate_type="measured")]
    with pytest.raises(ManualInputError, match="hypothesis"):
        load_manual(write_manual(tmp_path / "measured", good, effort=measured))
    directory = write_manual(tmp_path / "columns", good)
    text = (directory / "opportunity_evidence.csv").read_text().replace("documented_issue", "issue")
    (directory / "opportunity_evidence.csv").write_text(text)
    with pytest.raises(ManualInputError, match="expected columns"):
        load_manual(directory)


def test_claims_from_reviewer_text():
    row = case_row(
        "a", [], name="Ravenmoor Oil - Meters 7107 and 9284",
        issue="36,085 MMBtu flowed after deal 929841, expired on January 5, 1999; Track ID 34242 pending.",
        action="Extend Deal 953496.", outcome="deal_508223_created_later_period_correction_not_confirmed",
    )
    claims = [(c["claim_type"], c["claimed"], c["label"]) for c in case_claims(row)]
    assert claims == [
        ("meter", "7107", "meter"), ("meter", "9284", "meter"), ("volume_mmbtu", "36,085", None),
        ("identifier", "929841", "deal"), ("identifier", "34242", "track id"),
        ("identifier", "953496", "deal"), ("identifier", "508223", "deal"), ("date", "January 5, 1999", None),
    ]


# --- citations -----------------------------------------------------------------


def test_unresolved_citation_is_kept_and_leaves_the_case_inconclusive(tmp_path):
    records = [mail("box/1", "Meter 721113 flowed 203 MMBtu.")]
    found, _, _ = run(records, [case_row("a", ["box/1", "box/missing"], issue="203 MMBtu flowed.")], tmp_path)
    case = found["a"]
    assert case["support_status"] == "inconclusive"
    assert case["support_reasons"] == ["citation_unresolved: 'box/missing'"]
    assert {"cited_path": "box/missing", "resolved": False, "reason": "citation_unresolved"} in case["citations"]
    assert case["manual_source_paths"] == "box/1;box/missing"


def test_citation_of_a_duplicate_copy_resolves_to_the_kept_copy(tmp_path):
    original = mail("box/1", "Meter 721113 flowed 203 MMBtu.")
    copy_ = dict(mail("box/2", "Meter 721113 flowed 203 MMBtu."), duplicate=True, duplicate_of="box/1")
    found, _, _ = run([original, copy_], [case_row("a", ["box/2"], issue="203 MMBtu.")], tmp_path)
    (citation,) = found["a"]["citations"]
    assert (citation["cited_path"], citation["path"], citation["resolution"]) == ("box/2", "box/1", "duplicate_copy")


# --- claims, volumes and status ----------------------------------------------------


def test_volume_consistent_conflict_and_no_extraction(tmp_path):
    records = [
        mail("box/1", "Meter 721113, total 3,500 MMBtu:\n1/5/99 1,000\n1/6/99 2,500\n"),
        mail("box/2", "Meter 721113 total 9,999 MMBtu:\n1/5/99 1,000\n1/6/99 2,500\n", day=1),
        mail("box/3", "Meter 721113 flowed 7,777 MMBtu in May.", day=2),
    ]
    rows = [
        case_row("consistent", ["box/1"], issue="3,500 MMBtu flowed."),
        case_row("conflict", ["box/2"], issue="9,999 MMBtu flowed."),
        case_row("none", ["box/3"], issue="7,777 MMBtu flowed."),
    ]
    found, _, _ = run(records, rows, tmp_path)

    (consistent,) = found["consistent"]["volumes"]
    assert consistent["comparison"] == "consistent" and found["consistent"]["support_status"] == "supported"
    assert found["consistent"]["claim_checks"][1]["confidence"] == "high"

    (conflict,) = found["conflict"]["volumes"]
    assert conflict["comparison"] == "conflict"
    # Both values are kept and neither is chosen.
    assert conflict["manual_value"] == "9,999" and [e["total_volume_mmbtu"] for e in conflict["extracted"]] == [3500.0]
    assert "volume_conflict: 9,999 MMBtu" in found["conflict"]["support_reasons"]
    assert found["conflict"]["support_status"] == "partially_supported"

    assert found["none"]["volumes"][0]["comparison"] == "no_extraction"


def test_claim_only_in_quoted_text_is_partial(tmp_path):
    records = [mail("box/1", "Please see below." + QUOTE + "Deal 162524 expired at meter 721113.")]
    found, _, _ = run(records, [case_row("a", ["box/1"], issue="Deal 162524 expired.")], tmp_path)
    claim = next(c for c in found["a"]["claim_checks"] if c["claimed"] == "162524")
    assert claim["result"] == "found_quoted_only" and claim["confidence"] == "low"
    assert found["a"]["support_status"] == "partially_supported"


def test_short_bare_number_is_not_a_volume_match(tmp_path):
    records = [mail("box/1", "Meter 721113 flowed on day 10 of the month.")]
    found, _, _ = run(records, [case_row("a", ["box/1"], issue="10 MMBtu flowed.")], tmp_path)
    claim = next(c for c in found["a"]["claim_checks"] if c["claim_type"] == "volume_mmbtu")
    # "10" is found as a literal, but a short number without a unit is weak.
    assert claim["confidence"] == "low"
    assert found["a"]["support_status"] == "partially_supported"


def test_case_without_checkable_claims_is_inconclusive(tmp_path):
    records = [mail("box/1", "Gas kept flowing after the transport contract expired.", subject="Hughes")]
    found, _, _ = run(records, [case_row("a", ["box/1"], name="Hughes #1 CMP", issue="Gas kept flowing.")], tmp_path)
    assert found["a"]["support_status"] == "inconclusive"
    assert found["a"]["support_reasons"] == ["no_checkable_claims"]


def test_missing_anchor_meter_is_inconclusive(tmp_path):
    records = [mail("box/1", "Deal 162524 expired.", subject="Expired deal")]
    found, _, _ = run(records, [case_row("a", ["box/1"], issue="Deal 162524 expired.")], tmp_path)
    assert found["a"]["support_status"] == "inconclusive"
    assert found["a"]["support_reasons"] == ["anchor_not_found: 721113"]


# --- outcomes, requests and hypotheses -----------------------------------------------


def test_confirmed_outcome_is_never_verified_and_never_changes_status(tmp_path):
    records = [mail("box/1", "Meter 721113 flowed 203 MMBtu.")]
    rows = [
        case_row("plain", ["box/1"], issue="203 MMBtu.", outcome="not_confirmed"),
        case_row("claims", ["box/1"], issue="203 MMBtu.", outcome="deal_created_and_writeoff_confirmed"),
    ]
    found, _, _ = run(records, rows, tmp_path)
    assert found["claims"]["outcome_review"]["claims_completion"] is True
    assert found["claims"]["outcome_review"]["machine_verified"] is False
    assert found["plain"]["outcome_review"]["claims_completion"] is False
    assert found["claims"]["support_status"] == found["plain"]["support_status"]


def test_question_in_a_cited_message_stays_a_hypothesis(tmp_path):
    records = [mail("box/1", "Deal 46597 expired at meter 721113, is there a new deal to replace it?")]
    found, links, _ = run(records, [case_row("a", ["box/1"], action="Create a new deal.")], tmp_path)
    (relation,) = [l for l in links if l["link_type"] == "relation"]
    assert relation["detail"]["evidence_status"] == "hypothesis"
    assert relation["detail"]["relation_status"] == "requested"
    assert relation["confidence"] == "low"


# --- evidence and context --------------------------------------------------------------


def test_thread_neighbour_and_same_meter_message_are_context_only(tmp_path):
    cited = mail("box/1", "Meter 721113 flowed 203 MMBtu.", subject="Meter 721113 flow")
    neighbour = mail("box/2", "Thanks, looking at it.", subject="RE: Meter 721113 flow", day=1,
                     sender="bob@example.com", to=("alice@example.com",))
    elsewhere = mail("box/3", "Meter 721113 needs a new deal for 1,234 MMBtu.", subject="Other topic", day=40)
    rows = [case_row("a", ["box/1"], issue="203 MMBtu.")]
    with_context, links, _ = run([cited, neighbour, elsewhere], rows, tmp_path / "with")
    without, _, _ = run([cited], rows, tmp_path / "without")

    by_type = {l["link_type"]: l for l in links}
    for link_type, path in (("thread_context_message", "box/2"), ("identifier_context_message", "box/3")):
        link = by_type[link_type]
        assert link["target"]["id"] == path and link["is_evidence"] is False and link["confidence"] == "low"
    case = with_context["a"]
    assert case["event_messages"] == ["box/1"]
    assert all(e["path"] == "box/1" for c in case["claim_checks"] for e in c["evidence"])
    for key in ("support_status", "support_reasons", "volumes", "event_messages"):
        assert case[key] == without["a"][key], key


def test_quoted_restatement_is_not_an_event_and_its_flow_is_excluded(tmp_path):
    original_text = "Meter 721113 recorded the following volumes for January:\n1/5/99 1,000\n1/6/99 2,500\n"
    original = mail("box/1", original_text, subject="Meter 721113 volumes")
    forward = mail("box/2", "FYI." + QUOTE + original_text, subject="FW: Meter 721113 volumes", day=1)
    found, links, _ = run([original, forward], [case_row("a", ["box/1", "box/2"], issue="3,500 MMBtu.")], tmp_path)
    case = found["a"]
    assert case["event_messages"] == ["box/1"] and case["restatement_messages"] == ["box/2"]
    roles = {c["path"]: (c["role"], c["restates_cited_messages"]) for c in case["citations"]}
    assert roles["box/2"] == ("restatement", ["box/1"])
    (volume,) = case["volumes"]
    assert [e["path"] for e in volume["extracted"]] == ["box/1"]
    assert [q["path"] for q in case["quoted_flows_excluded"]] == ["box/2"]
    quoted_flow = next(l for l in links if l["link_type"] == "flow" and l["detail"]["in_quoted_text"])
    assert quoted_flow["is_evidence"] is False


def test_shared_meter_and_message_never_merge_cases(tmp_path):
    shared = mail("box/1", "Meter 9609 and meter 4794 both need deals.", subject="Meters 9609 and 4794")
    other = mail("box/2", "Meter 4794 also flowed without nomination.", subject="Meter 4794", day=3)
    rows = [
        case_row("crow", ["box/1"], name="Crow - Meter 9609"),
        case_row("sarco", ["box/1", "box/2"], name="Sarco - Meter 4794"),
    ]
    found, links, _ = run([shared, other], rows, tmp_path)
    assert set(found) == {"crow", "sarco"}
    overlaps = [l for l in links if l["link_type"] == "case_overlap"]
    assert sorted((l["case_id"], l["target"]["id"]) for l in overlaps) == [("crow", "sarco"), ("sarco", "crow")]
    for link in overlaps:
        assert link["is_evidence"] is False and link["confidence"] == "low"
        assert link["detail"]["shared_messages"] == ["box/1"]
    assert found["crow"]["citations"] != found["sarco"]["citations"]


# --- determinism and validation --------------------------------------------------------


def corpus():
    records = [
        mail(f"box/{i}", f"Meter {985300 + i} flowed {100 + i} MMBtu. Deal {254800 + i} expired.", day=i,
             subject=f"Meter {985300 + i}")
        for i in range(8)
    ]
    rows = [
        case_row(f"case_{i}", [f"box/{i}", f"box/{(i + 1) % 8}"], name=f"Case - Meter {985300 + i}",
                 issue=f"{100 + i} MMBtu after deal {254800 + i} expired.")
        for i in range(8)
    ]
    return records, rows


def test_output_is_deterministic_and_independent_of_order(tmp_path):
    records, rows = corpus()
    first, first_links, _ = run(records, rows, tmp_path / "a")
    shuffled_records, shuffled_rows = records[:], rows[:]
    random.Random(3).shuffle(shuffled_records)
    random.Random(4).shuffle(shuffled_rows)
    second, second_links, _ = run(shuffled_records, shuffled_rows, tmp_path / "b")
    assert first == second and first_links == second_links
    assert len({l["link_id"] for l in first_links}) == len(first_links)


@pytest.mark.parametrize("tamper, message", [
    (lambda cases, links: cases[0]["claim_checks"][0]["evidence"][0].update(text="tampered"), "span does not match"),
    (lambda cases, links: next(l for l in links if l["link_type"] == "thread").update(is_evidence=True),
     "context link marked as evidence"),
    (lambda cases, links: cases[0]["outcome_review"].update(machine_verified=True), "machine-verified"),
    (lambda cases, links: cases[0]["citations"].append(
        {"cited_path": "x", "resolved": False, "reason": "citation_unresolved"}), "inconclusive"),
    (lambda cases, links: links[0]["target"].update(id="nowhere"), "unknown target"),
])
def test_validation_fails_loudly(tmp_path, tamper, message):
    records, rows = corpus()
    found, links, data = run(records, rows, tmp_path)
    cases = copy.deepcopy(sorted(found.values(), key=lambda c: c["case_id"]))
    links = copy.deepcopy(links)
    tamper(cases, links)
    with pytest.raises(ValueError, match=message):
        validate_cases(cases, links, *data)


def test_volume_compared_with_a_quoted_flow_is_rejected(tmp_path):
    original_text = "Meter 721113 volumes:\n1/5/99 1,000\n1/6/99 2,500\n"
    records = [mail("box/1", original_text), mail("box/2", "FYI." + QUOTE + original_text, day=1)]
    found, links, data = run(records, [case_row("a", ["box/1", "box/2"], issue="3,500 MMBtu.")], tmp_path)
    cases = copy.deepcopy(list(found.values()))
    quoted = next(e for e in data[3] if e["extraction_type"] == "flow" and e["in_quoted_text"])
    cases[0]["volumes"][0]["extracted"].append({"path": "box/2", "message_id": "<box/2@test>",
                                                 "record_id": quoted["record_id"], "total_volume_mmbtu": 3500.0,
                                                 "total_basis": "computed"})
    with pytest.raises(ValueError, match="quoted or unknown flow"):
        validate_cases(cases, links, *data)


def test_no_hours_dollars_savings_or_roi_in_any_record(tmp_path):
    records, rows = corpus()
    found, links, _ = run(records, rows, tmp_path)
    forbidden = re.compile(r"hour|dollar|saving|roi\b|cost|usd|\$", re.IGNORECASE)

    def keys(node):
        if isinstance(node, dict):
            for key, value in node.items():
                yield key
                yield from keys(value)
        elif isinstance(node, list):
            for value in node:
                yield from keys(value)

    assert not [k for k in keys([found, links]) if forbidden.search(k)]
