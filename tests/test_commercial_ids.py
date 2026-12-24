"""Commercial identifiers: masking rules, the publication copy, and the real outputs.

Every number in this file is fictitious. The real-output tests build the known
identifiers and the case id table in memory, from the inventory and the local
manual file, and never print or write them.
"""
from __future__ import annotations

import csv
import re
import json
import subprocess
from pathlib import Path

import pytest

from observation_agent import commercial_ids as ci
from observation_agent.analysis import opportunities as op

ROOT = Path(__file__).resolve().parent.parent
ANALYSIS = ROOT / "data" / "analysis"
ARTIFACTS = ROOT / "output" / "artifacts"
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
MANUAL = ROOT / "data" / "manual" / "opportunity_evidence.csv"


# --- free text -------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Meter #904417 flowed", "Meter #[METER_ID] flowed"),
    ("meters 098-4410 and 098-4411 executed", "meters [METER_ID] and [METER_ID] executed"),
    ("Meters 4410, 4411 and 4412", "Meters [METER_ID], [METER_ID] and [METER_ID]"),
    ("flow at Mtr 4410.", "flow at Mtr [METER_ID]."),
    ("Deal # 527310 and deal 527311", "Deal # [BUSINESS_ID] and deal [BUSINESS_ID]"),
    ("deal ticket 527312", "deal ticket [BUSINESS_ID]"),
    ("track id 55512", "track id [BUSINESS_ID]"),
    ("Contract #96600123", "Contract #[CONTRACT_ID]"),
    ("deal_527310_created_later", "deal_[BUSINESS_ID]_created_later"),
    ("meter_4410_extension_confirmed_meter_4411_pending", "meter_[METER_ID]_extension_confirmed_meter_[METER_ID]_pending"),
    ("I created #555123 for the flow", "I created #[BUSINESS_ID] for the flow"),
    ("RE: Meter 512", "RE: Meter [METER_ID]"),
    ("flow at meter 47 on 9/14", "flow at meter [METER_ID] on 9/14"),
    ("meter 4410 and 30 days", "meter [METER_ID] and 30 days"),
])
def test_labelled_identifiers_are_masked_whole(text, expected):
    assert ci.mask_text(text) == expected
    assert ci.findings(text) == [ci.RULE] and ci.findings(expected) == []


@pytest.mark.parametrize("text", [
    "the meter 5000 MMBtu", "meter 1234% of plan", "deal 12345.67", "invoiced 1,234 units for May 2001 at 2.345",
    "contract ended February 28, 2001", "Hughes #1 CMP", "Unit #22", "mailbox_01/logistics/2005.",
    "<12345678.1075840434103.JavaMail.evans@thyme>", "36,085 MMBtu flowed", "2000-12", "identifier 527310",
    "deal 99 was late", "contract 12 pages", "the meter 7", "meter 40 MMBtu",
])
def test_quantities_dates_paths_and_unlabelled_numbers_stay(text):
    assert ci.mask_text(text) == text


def test_a_case_identifier_claim_guides_its_own_text_only():
    mask = ci.PublicMask()
    case = {"support_reasons": ["found_quoted_only: identifier 527310"],
            "claim_checks": [{"claim_type": "identifier", "claimed": "527310", "label": "contract", "evidence": []}]}
    assert mask.publish(case)["support_reasons"] == ["found_quoted_only: identifier [CONTRACT_ID]"]
    assert ci.mask_text("found_quoted_only: identifier 527310") == "found_quoted_only: identifier 527310"


# --- structured records ------------------------------------------------------------------------

def test_structured_fields_are_masked_by_their_declared_type_and_spans_keep_their_place():
    mask = ci.PublicMask([("north_4410", "North - Meter 4410"), ("plain_case", "Plain case")])
    case = {
        "case_id": "north_4410", "case_name": "North - Meter 4410",
        "claim_checks": [
            {"claim_type": "meter", "claimed": "4410", "label": "meter",
             "evidence": [{"path": "mailbox_01/a/1.", "message_id": "<a@b>", "field": "own_text", "start": 6,
                           "end": 10, "text": "4410"}]},
            {"claim_type": "volume_mmbtu", "claimed": "36,085", "evidence": [{"path": "p", "start": 0, "end": 6,
                                                                              "text": "36,085"}]},
        ],
    }
    out = mask.publish(case)
    assert out["case_id"] == "north_m1" and out["case_name"] == "North - Meter [METER_ID]"
    span = out["claim_checks"][0]["evidence"][0]
    assert out["claim_checks"][0]["claimed"] == span["text"] == "[METER_ID]"
    assert span["text_status"] == ci.MASKED and (span["path"], span["field"], span["start"], span["end"]) == (
        "mailbox_01/a/1.", "own_text", 6, 10)
    assert out["claim_checks"][1]["claimed"] == "36,085" and "text_status" not in out["claim_checks"][1]["evidence"][0]
    assert case["case_id"] == "north_4410"  # the input is never changed
    entity = {"value": {"entity_type": "contract", "identifier": "96600123"}}
    relation = {"value": {"relation": "replaces", "entity_type": "deal", "identifier_kind": "deal_number",
                          "source_entity": "527310", "target_entity": None}}
    named = {"value": {"relation": "terminated", "entity_type": "contract", "identifier_kind": "counterparty_name",
                       "source_entity": "North Gas, Ltd.", "target_entity": None}}
    assert mask.publish(entity)["value"]["identifier"] == "[CONTRACT_ID]"
    assert mask.publish(relation)["value"] == {**relation["value"], "source_entity": "[BUSINESS_ID]"}
    assert mask.publish(named) == named
    assert mask.publish({"north_4410": 1, "path": "mailbox_01/north_4410/1."}) == {"north_m1": 1,
                                                                                   "path": "mailbox_01/north_4410/1."}
    assert "4410" not in repr(mask) and "north" not in repr(mask)


def test_case_ids_use_the_position_of_the_meter_in_the_name_and_never_collide():
    table = ci.public_case_ids([("east_4410_4411", "East - Meters 4410 and 4411"), ("well_1_cmp", "Well #1 CMP"),
                                ("meter_4412", "HPL Meter 4412"), ("hpl_904417", "HPL Meter 904417")])
    assert table == {"east_4410_4411": "east_m1_m2", "meter_4412": "meter_m1", "hpl_904417": "hpl_m1"}
    with pytest.raises(ValueError):
        ci.public_case_ids([("a_4410", "A - Meter 4410"), ("a_4411", "A - Meter 4411")])


def test_the_original_of_a_masked_span_is_read_back_and_checked():
    field = "There is flow at meter 4410 for Oct."
    start = field.index("meter")
    masked = {"start": start, "end": start + 10, "text": "meter [METER_ID]", "text_status": ci.MASKED}
    assert ci.original_span(field, masked) == "meter 4410"
    assert ci.original_span(field, {**masked, "text": "meter [CONTRACT_ID]"}) is None
    assert ci.original_span(field, {"start": 0, "end": 5, "text": "There"}) == "There"
    assert ci.original_span(field, {"start": 0, "end": 5, "text": "Where"}) is None


def test_the_audit_count_sets_pointers_aside():
    known = frozenset({"4410", "1485"})
    assert ci.unlabelled_known("flow at 4410 today", known) == 1
    assert ci.unlabelled_known("mailbox_01/logistics/1485. cl-1485aaaa0000 2000-12 1999-11-05T03:39:00", known) == 0
    assert ci.unlabelled_known("1485.0 MMBtu, 4410.5", known) == 0
    assert ci.published_strings('{"a": "4410", "start": 1485}', "json") == ["a", "4410", "start"]


# --- real outputs ------------------------------------------------------------------------------

def _need(*paths):
    for path in paths:
        if not path.exists():
            pytest.skip(f"{path.relative_to(ROOT)} is not available")


@pytest.fixture(scope="module")
def known():
    _need(INVENTORY)
    return ci.known_identifiers(json.loads(line) for line in INVENTORY.read_text(encoding="utf-8").splitlines())


@pytest.fixture(scope="module")
def local_case_ids():
    _need(MANUAL)
    rows = list(csv.DictReader(MANUAL.open(encoding="utf-8", newline="")))
    return ci.PublicMask((r["case_id"], r["case_name"]) for r in rows)


PUBLISHED_OUTPUTS = ["opportunities.json", "cases.json", "case_links.jsonl", "extractions.jsonl", "flow_review.jsonl",
                     "case_summary.json", "extraction_summary.json", "summary.json", "report.md", "manifest.json"]


def publishable_files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.split("\n")
    return [ROOT / f for f in listed if f and not f.startswith("corpus/") and (ROOT / f).is_file()]


def test_versioned_outputs_hold_no_commercial_identifier(known, local_case_ids):
    _need(ANALYSIS / "opportunities.json", ARTIFACTS / "manifest.json")
    files = [ANALYSIS / n for n in PUBLISHED_OUTPUTS] + sorted(p for p in ARTIFACTS.rglob("*") if p.is_file())
    files += sorted((ROOT / "docs").glob("*.md")) + sorted((ROOT / "output" / "logs").glob("*.jsonl"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        where = path.relative_to(ROOT).as_posix()
        kind = {".json": "json", ".jsonl": "jsonl"}.get(path.suffix, "text")
        assert ci.findings(text) == [], where
        if not where.startswith("docs/"):  # the audit reports are tables of counts, checked for labels only
            assert sum(ci.unlabelled_known(t, known) for t in ci.published_strings(text, kind)) == 0, where
        assert not local_case_ids.original_case_id_found(text), where


def test_no_publishable_file_holds_a_real_commercial_identifier_or_case_id(known, local_case_ids):
    # Code, tests and documentation may show fictitious identifiers; none may show a real one.
    found = {}
    for path in publishable_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        labelled = [n for m in ci._LABELLED.finditer(text) for n in re.findall(r"\d{4,12}", m.group("nums"))]
        real = sum(1 for n in labelled if n in known)
        if real or local_case_ids.original_case_id_found(text):
            found[path.relative_to(ROOT).as_posix()] = real
    assert found == {}


def test_reviewer_case_files_are_kept_local():
    ignored = subprocess.run(["git", "check-ignore", "data/manual/opportunity_evidence.csv",
                              "data/manual/opportunity_groups.csv"], cwd=ROOT, capture_output=True, text=True)
    assert ignored.stdout.split() == ["data/manual/opportunity_evidence.csv", "data/manual/opportunity_groups.csv"]
    assert subprocess.run(["git", "check-ignore", "-q", "data/manual/effort_assumptions.csv"], cwd=ROOT).returncode == 1


def test_masked_quotes_still_check_against_the_raw_files():
    _need(ANALYSIS / "opportunities.json", INVENTORY, ROOT / "corpus")
    doc = json.loads((ANALYSIS / "opportunities.json").read_text(encoding="utf-8"))
    records = [json.loads(line) for line in INVENTORY.read_text(encoding="utf-8").splitlines() if line.strip()]
    sources = op.Sources(ROOT / "corpus", records)
    evidence = [e for o in doc["opportunities"] for e in o["evidence"]]
    quotes = [e for e in evidence if e["quote"]]
    masked = [e for e in quotes if e["quote"].get("text_status") == ci.MASKED]
    assert masked, "some published quotes carry a masked identifier"
    for e in quotes:
        assert sources.check_message_id(e["path"], e["message_id"]) == "match"
        original = sources.original_quote(e["path"], e["quote"])
        assert original is not None, e["path"]
        assert sources.raw_quote_check(e["path"], original) == e["quote"]["raw_check"], e["path"]
    assert doc["validation"]["citations_checked"] == len(evidence) == 222
    assert (doc["validation"]["raw_quote_literal"], doc["validation"]["quotes_withheld_privacy"],
            doc["validation"]["quotes_failed_raw_check"]) == (204, 7, 0)
