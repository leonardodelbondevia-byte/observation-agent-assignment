"""Unified extraction (analysis/extract.py): schema, provenance, validation.

Synthetic inventory records are built the way ingest.py builds them: the
sender's own text is split from the body by the real parser.
"""

from __future__ import annotations

import copy
import random

import pytest

from analysis_fixtures import record
from observation_agent.analysis.extract import (
    extract_all,
    flow_records,
    relation_records,
    summarize,
    validate_spans,
)
from observation_agent.extraction import parse_us_date
from observation_agent.parser import split_own_text

QUOTE = "\n\n-----Original Message-----\nFrom: someone\nSent: Monday\n\n"


def mail(path: str, body: str, subject: str = "Meter 664325") -> dict:
    return dict(record(path, subject=subject, body=body), own_text=split_own_text(body))


def resolves(item: dict, source: dict) -> bool:
    return all(source[s["field"]][s["start"]:s["end"]] == s["text"] for s in item["evidence"])


SCHEMA_KEYS = {
    "record_id", "path", "message_id", "extraction_type", "subtype", "value",
    "evidence_status", "in_quoted_text", "evidence", "extractor",
}
SPAN_KEYS = {"role", "field", "start", "end", "text", "in_quoted_text"}


# --- schema and adapters -----------------------------------------------------


def test_every_record_has_the_unified_schema_and_resolves():
    source = mail(
        "box/1",
        "Deal 129297 was made to replace deal 790449.\n\n1/5/99 1,000\n1/6/99 2,500\n",
        subject="Deal 129297 at meter 664325",
    )
    extracted, review = extract_all([source])
    assert review == []
    assert {r["extraction_type"] for r in extracted} == {"entity", "relation", "flow"}
    for item in extracted:
        assert set(item) == SCHEMA_KEYS
        assert item["path"] == "box/1" and item["message_id"] == "<box/1@test>"
        assert item["evidence_status"] in {"observed", "inferred", "hypothesis"}
        assert item["evidence"] and all(set(s) == SPAN_KEYS for s in item["evidence"])
        assert resolves(item, source)
    assert validate_spans(extracted, [source]) == sum(len(i["evidence"]) for i in extracted)


def test_entity_keeps_identifier_and_field():
    source = mail("box/1", "Please check deal #788954.", subject="Meter 664325")
    extracted, _ = extract_all([source])
    entities = {(r["subtype"], r["value"]["identifier"], r["evidence"][0]["field"]) for r in extracted}
    assert entities == {("meter", "664325", "subject"), ("deal", "788954", "own_text")}


def test_unresolved_source_is_never_filled_in():
    source = mail("box/1", "Deal 790449 will be replaced. This is to replace deal 790449.")
    (relation,) = relation_records(source)
    assert relation["value"]["source_entity"] is None
    assert relation["value"]["relation_status"] == "source_unresolved"


def test_question_stays_a_hypothesis():
    # The wording of mailbox_01/logistics/838.: a leading clause and no "?".
    source = mail(
        "box/1",
        "Can you verify this purchase?  If so, is there another deal to replace deal #805462 "
        "of should this deal be extended into January.",
        subject="Deal 120000",
    )
    (relation,) = relation_records(source)
    assert relation["subtype"] == "replacement_requested"
    assert relation["evidence_status"] == "hypothesis"
    assert relation["value"]["source_entity"] is None


def test_quoted_contract_relation_is_flagged_as_quoted():
    body = (
        "See below." + QUOTE + "The contract executed by Thornbury Enterprises, Ltd. was terminated. "
        "A replacement contract was sent to Ravenmoor Oil Company, Ltd., but they have not executed and returned it."
    )
    source = mail("box/1", body)
    relations = relation_records(source)
    assert relations and all(r["in_quoted_text"] for r in relations)
    assert all(s["in_quoted_text"] and s["field"] == "body" for r in relations for s in r["evidence"])
    validate_spans(relations, [source])


def test_daily_entries_map_each_value_to_its_span():
    source = mail("box/1", "Flow at the meter:\n1/5/99 1,000\n1/6/99 2,500\n")
    (flow,), review = flow_records(source)
    assert review == []
    value = flow["value"]
    assert value["total_volume_mmbtu"] == 3500.0 and value["total_basis"] == "computed"
    assert flow["evidence_status"] == "observed" and flow["in_quoted_text"] is False
    for entry in value["entries"]:
        span = flow["evidence"][entry["evidence_index"]]
        raw_date, raw_volume = span["text"].split()
        assert span["role"] == "entry"
        assert parse_us_date(raw_date) == entry["date"]
        assert float(raw_volume.replace(",", "")) == entry["volume_mmbtu"]


def test_flow_only_in_quoted_chain_is_read_from_body_and_flagged():
    source = mail("box/1", "FYI, see the volumes below." + QUOTE + "1/5/99 1,000\n1/6/99 2,500\n")
    (flow,), _ = flow_records(source)
    assert flow["in_quoted_text"] is True
    assert {s["field"] for s in flow["evidence"]} == {"body"}
    validate_spans([flow], [source])


def test_unrecognized_flow_format_is_listed_separately_without_a_value():
    source = mail("box/1", "On 5/31/2000 the above meter has recorded flow of 16 Mmbtus from HPL's pipeline.")
    extracted, review = extract_all([source])
    assert not any(r["extraction_type"] == "flow" for r in extracted)
    (item,) = review
    assert item["kind"] == "flow_format_unrecognized"
    assert "value" not in item
    assert [c["text"] for c in item["evidence"]] == ["flow of 16", "Mmbtus"]
    validate_spans(review, [source])


def test_quoted_only_cues_are_flagged_as_quoted():
    source = mail("box/1", "Thanks." + QUOTE + "We saw 556 MMBtu at the meter.")
    _, (item,) = extract_all([source])
    assert item["in_quoted_text"] is True
    assert all(c["field"] == "body" and c["in_quoted_text"] for c in item["evidence"])


def test_text_without_flow_cues_is_not_flagged():
    assert extract_all([mail("box/1", "Lunch on Friday at noon?", subject="Lunch")]) == ([], [])


def test_rejected_flow_lines_are_listed_not_extracted():
    source = mail("box/1", "Volumes:\n13/45/99 1,000\n")
    extracted, review = extract_all([source])
    assert not any(r["extraction_type"] == "flow" for r in extracted)
    # Listed once, against the sender's own text, although the body is read too.
    (rejected,) = review
    assert rejected["kind"] == "flow_line_rejected" and rejected["evidence"][0]["field"] == "own_text"
    assert "13/45/99" in rejected["reason"] and rejected["evidence"][0]["text"] == "13/45/99 1,000"
    validate_spans(review, [source])


def test_rejected_line_in_quoted_chain_is_flagged_as_quoted():
    source = mail("box/1", "See below." + QUOTE + "13/45/99 1,000\n")
    _, (rejected,) = extract_all([source])
    assert rejected["in_quoted_text"] is True and rejected["evidence"][0]["field"] == "body"
    validate_spans([rejected], [source])


def test_summary_never_sums_review_items():
    source = mail("box/1", "On 5/31/2000 the above meter has recorded flow of 16 Mmbtus.")
    extracted, review = extract_all([source])
    summary = summarize(extracted, review, 0, 0)
    assert summary["flow_review_items"] == {"flow_format_unrecognized": 1}
    assert not any("volume" in key or "saving" in key or "roi" in key for key in summary)


def test_duplicate_copies_are_skipped():
    original = mail("box/1", "Deal 788954.")
    copy_ = dict(mail("box/2", "Deal 788954."), duplicate=True, duplicate_of="box/1")
    extracted, _ = extract_all([original, copy_])
    assert {r["path"] for r in extracted} == {"box/1"}


# --- determinism ---------------------------------------------------------------


def corpus():
    return [
        mail(f"box/{i}", f"Deal {100000 + i} was made to replace deal {200000 + i}.\n1/5/99 1,000\n", subject=f"Meter {9000 + i}")
        for i in range(12)
    ] + [mail("box/q", "Thanks." + QUOTE + "Flow of 556 MMBtu.")]


def test_output_is_independent_of_input_order():
    records = corpus()
    shuffled = records[:]
    random.Random(7).shuffle(shuffled)
    assert extract_all(records) == extract_all(shuffled)


def test_record_ids_are_unique_and_cover_every_span():
    extracted, review = extract_all(corpus())
    ids = [r["record_id"] for r in extracted + review]
    assert len(ids) == len(set(ids))
    multi = next(r for r in extracted if r["extraction_type"] == "relation" and len(r["evidence"]) == 2)
    moved = copy.deepcopy(multi)
    moved["evidence"][1]["start"] += 1
    from observation_agent.analysis.extract import _record

    rebuilt = _record(
        {"path": moved["path"], "message_id": moved["message_id"]}, moved["extraction_type"], moved["subtype"],
        moved["value"], moved["evidence_status"], moved["evidence"], "relations",
    )
    assert rebuilt["record_id"] != multi["record_id"]


# --- validation fails loudly ---------------------------------------------------


@pytest.mark.parametrize(
    "tamper, message",
    [
        (lambda i: i["evidence"][0].update(text="Deal 999999"), "span does not match"),
        (lambda i: i["evidence"][0].update(field="body", in_quoted_text=False, start=10_000, end=10_010), "span does not match"),
        (lambda i: i["evidence"][0].update(field="x_from"), "unknown field"),
        (lambda i: i["evidence"][0].update(in_quoted_text=True), "quoted-text flag"),
        (lambda i: i.update(message_id="<other@test>"), "Message-ID mismatch"),
        (lambda i: i.update(path="box/none"), "unknown path"),
        (lambda i: i.update(evidence=[]), "no evidence"),
    ],
)
def test_validation_rejects_any_span_that_does_not_resolve(tamper, message):
    source = mail("box/1", "Please check deal #788954.")
    extracted, _ = extract_all([source])
    item = copy.deepcopy(extracted[0])
    tamper(item)
    with pytest.raises(ValueError, match=message):
        validate_spans([item], [source])
