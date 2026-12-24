"""Operational cases inside the pipeline, and on the real corpus and manual files.

Pipeline tests use a synthetic corpus run through the real ingestion step and
manual files written to a temporary directory. The real-corpus tests ingest
the whole of corpus/ and read the real data/manual/ files, read-only.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from observation_agent.analysis import cases, loader, pipeline
from observation_agent.analysis.cases import ManualInputError
from observation_agent.analysis.pipeline import OUTPUT_FILES, analyze
from observation_agent.ingest import ingest

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "corpus"
MANUAL = ROOT / "data" / "manual"
CASE_OUTPUTS = ["cases.json", "case_links.jsonl", "case_summary.json"]
EARLIER_OUTPUTS = [name for name in OUTPUT_FILES if name not in CASE_OUTPUTS]


def write_mail(path: Path, *, subject: str, body: str, message_id: str, day: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"Message-ID: {message_id}\nDate: Mon, {day} Jan 2001 08:00:00 -0600\nFrom: ops@example.com\n"
        f"To: desk@example.com\nSubject: {subject}\nX-From: Ops Desk\nX-Folder: Inbox\n\n{body}\n",
        encoding="utf-8",
    )


def write_manual(directory: Path, source_paths: str = "mailbox_01/1.") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    rows = [{
        "case_id": "brown", "case_name": "Brown Common Point - Meter 130314", "source_paths": source_paths,
        "exception_type": "missing_deal", "documented_issue": "3,500 MMBtu flowed with no deal.",
        "requested_action": "Provide a deal.", "outcome": "not_confirmed", "automation_potential": "detect",
        "evidence_status": "direct_request",
    }]
    for name, header, data in (
        ("opportunity_evidence.csv", cases.EVIDENCE_COLUMNS, rows),
        ("opportunity_groups.csv", cases.GROUP_COLUMNS,
         [{"case_id": "brown", "case_name": rows[0]["case_name"], "primary_group": "uncovered_volume_and_writeoff"}]),
        ("effort_assumptions.csv", cases.EFFORT_COLUMNS,
         [{"activity": "triage", "low_minutes": "5", "base_minutes": "10", "high_minutes": "15",
           "estimate_type": "hypothesis", "justification": "x"}]),
    ):
        with (directory / name).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=header)
            writer.writeheader()
            writer.writerows(data)
    return directory


def hashes(directory: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.iterdir())}


@pytest.fixture
def setup(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "ops" / "1.", subject="Meter 130314", message_id="<m1@example.com>", day=1,
               body="Meter 130314 flowed 3,500 MMBtu with no deal:\n1/5/99 1,000\n1/6/99 2,500\n")
    write_mail(corpus / "ops" / "2.", subject="RE: Meter 130314", message_id="<m2@example.com>", day=2,
               body="Looking into it.")
    inventory = tmp_path / "cache" / "inventory.jsonl"
    ingest(corpus, inventory)
    return inventory, write_manual(tmp_path / "manual")


def test_pipeline_writes_validated_cases_and_never_touches_manual_files(setup, tmp_path):
    inventory, manual = setup
    before = hashes(manual)
    out = tmp_path / "analysis"
    result = analyze(inventory, out, manual_dir=manual)
    assert hashes(manual) == before

    found = json.loads((out / "cases.json").read_text())["cases"]
    assert [(c["case_id"], c["support_status"]) for c in found] == [("brown", "supported")]
    assert found[0]["volumes"][0]["comparison"] == "consistent"
    links = [json.loads(line) for line in (out / "case_links.jsonl").read_text().splitlines()]
    context = [l for l in links if l["link_type"] == "thread_context_message"]
    assert [(l["target"]["id"], l["is_evidence"], l["confidence"]) for l in context] == [("mailbox_01/2.", False, "low")]

    summary = json.loads((out / "case_summary.json").read_text())
    assert summary["manual_inputs"]["files_sha256"] == before
    assert all(row["used_in_calculations"] is False for row in summary["manual_inputs"]["effort_assumptions"])
    assert summary["spans_validated"] > 0 and summary["citations_validated"] > 0
    assert result["cases"]["cases_by_support_status"] == {"supported": 1}


def test_cases_leave_every_earlier_output_unchanged(setup, tmp_path):
    inventory, manual = setup
    analyze(inventory, tmp_path / "with", manual_dir=manual)
    analyze(inventory, tmp_path / "without")
    for name in EARLIER_OUTPUTS:
        assert (tmp_path / "with" / name).read_bytes() == (tmp_path / "without" / name).read_bytes(), name
    assert json.loads((tmp_path / "without" / "cases.json").read_text())["cases"] == []


def test_volume_only_derivable_by_summing_is_not_a_literal_match(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "ops" / "1.", subject="Meter 130314", message_id="<m1@example.com>", day=1,
               body="Meter 130314 flowed with no deal:\n1/5/99 1,000\n1/6/99 2,500\n")
    inventory = tmp_path / "inventory.jsonl"
    ingest(corpus, inventory)
    out = tmp_path / "analysis"
    analyze(inventory, out, manual_dir=write_manual(tmp_path / "manual"))
    (case,) = json.loads((out / "cases.json").read_text())["cases"]
    # The sum agrees, but the reviewer's number is not in the text: both are recorded.
    assert case["volumes"][0]["comparison"] == "consistent"
    assert next(c for c in case["claim_checks"] if c["claim_type"] == "volume_mmbtu")["result"] == "not_found"
    assert case["support_status"] == "partially_supported"


def test_unresolved_manual_citation_does_not_stop_the_run(setup, tmp_path):
    inventory, _ = setup
    manual = write_manual(tmp_path / "broken", source_paths="mailbox_01/1.;mailbox_01/does-not-exist")
    out = tmp_path / "analysis"
    analyze(inventory, out, manual_dir=manual)
    (case,) = json.loads((out / "cases.json").read_text())["cases"]
    assert case["support_status"] == "inconclusive"
    assert case["support_reasons"] == ["citation_unresolved: 'mailbox_01/does-not-exist'"]
    assert any(c.get("cited_path") == "mailbox_01/does-not-exist" and not c["resolved"] for c in case["citations"])


def test_malformed_manual_file_stops_before_any_output(setup, tmp_path):
    inventory, manual = setup
    broken = tmp_path / "malformed"
    shutil.copytree(manual, broken)
    (broken / "opportunity_groups.csv").write_text("case_id,case_name,primary_group\n", encoding="utf-8")
    out = tmp_path / "analysis"
    with pytest.raises(ManualInputError):
        analyze(inventory, out, manual_dir=broken)
    assert not any((out / name).exists() for name in OUTPUT_FILES + ["manifest.json"])


def test_rerun_is_byte_identical_and_reacts_to_manual_edits(setup, tmp_path, monkeypatch):
    inventory, manual = setup
    out = tmp_path / "analysis"
    analyze(inventory, out, manual_dir=manual)
    first = {name: (out / name).read_bytes() for name in OUTPUT_FILES}
    assert analyze(inventory, out, manual_dir=manual)["status"] == "up_to_date"
    analyze(inventory, out, manual_dir=manual, force=True)
    assert {name: (out / name).read_bytes() for name in OUTPUT_FILES} == first

    # Running without the manual files is a different input.
    assert analyze(inventory, out)["status"] == "analyzed"
    assert analyze(inventory, out, manual_dir=manual)["status"] == "analyzed"

    # Editing a manual file triggers a rerun (the copy is edited, not data/manual).
    edited = tmp_path / "edited"
    shutil.copytree(manual, edited)
    analyze(inventory, out, manual_dir=edited)
    path = edited / "effort_assumptions.csv"
    path.write_text(path.read_text().replace(",15,", ",20,"), encoding="utf-8")
    assert analyze(inventory, out, manual_dir=edited)["status"] == "analyzed"

    monkeypatch.setattr(cases, "CASE_CONFIG", {**cases.CASE_CONFIG, "schema_version": 99})
    assert analyze(inventory, out, manual_dir=edited)["status"] == "analyzed"


def test_editing_cases_module_changes_the_code_version(tmp_path, monkeypatch):
    package = tmp_path / "observation_agent"
    shutil.copytree(loader.PACKAGE_DIR, package, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(loader, "PACKAGE_DIR", package)
    before = pipeline.code_version()
    (package / "analysis" / "cases.py").write_bytes((package / "analysis" / "cases.py").read_bytes() + b"\n# edit\n")
    assert pipeline.code_version() != before


def test_cli_reads_manual_dir_and_can_skip_it(setup, tmp_path, capsys):
    inventory, manual = setup
    out = tmp_path / "analysis"
    # A synthetic inventory has no files in the real corpus/, so the raw-file checks are skipped explicitly.
    assert pipeline.main(["--inventory", str(inventory), "--output-dir", str(out), "--manual-dir", str(manual),
                          "--no-corpus"]) == 0
    assert json.loads(capsys.readouterr().out)["cases"]["cases_by_support_status"] == {"supported": 1}
    pipeline.main(["--inventory", str(inventory), "--output-dir", str(out), "--no-manual", "--no-corpus"])
    assert json.loads((out / "cases.json").read_text())["cases"] == []


# --- the real corpus and the real manual files ------------------------------------


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    if not CORPUS.is_dir() or not all((MANUAL / name).is_file() for name in cases.MANUAL_FILES.values()):
        pytest.skip("corpus/ or data/manual/ is not available")
    before = hashes(MANUAL)
    base = tmp_path_factory.mktemp("real_cases")
    inventory = base / "inventory.jsonl"
    ingest(CORPUS, inventory)
    out = base / "analysis"
    analyze(inventory, out, manual_dir=MANUAL)
    assert hashes(MANUAL) == before, "data/manual/ must never be modified"
    found = {c["case_id"]: c for c in json.loads((out / "cases.json").read_text())["cases"]}
    links = [json.loads(line) for line in (out / "case_links.jsonl").read_text().splitlines()]
    return found, links, json.loads((out / "case_summary.json").read_text())


def test_real_every_citation_resolves(real):
    found, _, summary = real
    assert len(found) == 27
    assert summary["manual_inputs"]["unresolved_citations"] == 0
    assert all(c["resolved"] for case in found.values() for c in case["citations"])


def test_real_volumes_keep_both_values(real):
    found, _, _ = real
    assert found["hoff_heller"]["volumes"][0]["comparison"] == "consistent"
    for case_id, manual_value, extracted in (("rusk_lone_star", "30,287", 16529.0), ("bammel_m1", "13,043", 577.0)):
        (volume,) = found[case_id]["volumes"]
        assert volume["comparison"] == "conflict"
        assert volume["manual_value"] == manual_value
        assert [e["total_volume_mmbtu"] for e in volume["extracted"]] == [extracted]
        assert found[case_id]["support_status"] == "partially_supported"


def test_real_quoted_flow_is_never_a_new_volume(real):
    case = real[0]["bammel_m1"]
    assert [q["path"] for q in case["quoted_flows_excluded"]] == ["mailbox_01/logistics/1963."]
    assert [e["path"] for e in case["volumes"][0]["extracted"]] == ["mailbox_01/logistics/1961."]


def test_real_shared_messages_do_not_merge_cases(real):
    found, links, _ = real
    overlaps = sorted((l["case_id"], l["target"]["id"]) for l in links if l["link_type"] == "case_overlap")
    assert overlaps == [("crow_oconnor_m1", "sarco_lateral_m1"), ("sarco_lateral_m1", "crow_oconnor_m1")]
    assert "crow_oconnor_m1" in found and "sarco_lateral_m1" in found
    assert found["crow_oconnor_m1"]["restatement_messages"] == ["mailbox_01/logistics/1106."]


def test_real_quoted_identifiers_and_context(real):
    found, links, _ = real
    wellhead = found["wellhead_meters_m1_m2"]
    # Both deal numbers of the case are found only in quoted text; the published copy masks them.
    quoted = [(c["claimed"], c["label"], c["result"]) for c in wellhead["claim_checks"] if c["claim_type"] == "identifier"]
    assert quoted == [("[BUSINESS_ID]", "deal", "found_quoted_only")] * 2
    assert wellhead["support_status"] == "partially_supported"
    context = [l for l in links if l["case_id"] == "wellhead_meters_m1_m2" and l["link_type"] == "thread_context_message"]
    assert len(context) == 2 and all(not l["is_evidence"] and l["confidence"] == "low" for l in context)


def test_real_inconclusive_and_outcomes(real):
    found, _, summary = real
    assert found["hughes_1_cmp"]["support_status"] == "inconclusive"
    assert found["hughes_1_cmp"]["support_reasons"] == ["no_checkable_claims"]
    assert summary["outcomes_machine_verified"] == 0
    assert all(c["outcome_review"]["machine_verified"] is False for c in found.values())
    assert found["tatton_m1"]["claim_checks"][-1]["claimed"] in {"[BUSINESS_ID]", "August 1, 1999"}
