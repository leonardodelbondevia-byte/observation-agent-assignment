"""Artifact stage: selection, evidence packages, rendering, validation, cache.

Pure tests use small synthetic inputs. Real-data tests read the versioned
analysis outputs, the raw corpus and the local inventory, write only to
pytest's temporary directories, and skip when the inventory is absent (run
ingestion first). No model, no network.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from observation_agent.artifacts import cli, render, validate
from observation_agent.artifacts import package as pkg
from observation_agent.artifacts.config import ARTIFACT_CONFIG

ROOT = Path(__file__).resolve().parent.parent
ANALYSIS = ROOT / "data" / "analysis"
MANUAL = ROOT / "data" / "manual"
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
CORPUS = ROOT / "corpus"
EXCLUDED = "op-5d29650ad7be"


# --- pure functions, no data needed ----------------------------------------------


def test_template_text_has_no_digit_address_or_saving_claim():
    assert validate.check_template_text() == []
    joined = "\n".join(render.TEXT.values())
    assert "@" not in joined
    assert validate.forbidden_claims(joined) == []


def test_a_digit_in_template_text_is_rejected(monkeypatch):
    monkeypatch.setitem(render.TEXT, "bad", "Saves 3 hours")
    assert validate.check_template_text() == ["template text 'bad' contains a digit"]


def test_forbidden_claims_need_no_negation_to_fire():
    assert validate.forbidden_claims("This step saves time.")
    assert validate.forbidden_claims("Proven savings of the change are large.")
    assert validate.forbidden_claims("The tool will save hours")
    assert validate.forbidden_claims("A guaranteed result")
    assert validate.forbidden_claims("No saving has been proven.") == []
    assert validate.forbidden_claims("automatable effort is an upper bound, not a realized saving") == []
    assert validate.forbidden_claims("No proven saving is reported.") == []


def test_pointers_and_formats():
    doc = {"a": [{"b": 3}, {"b": "x_y"}], "f": 1090.83, "v": 577.0}
    assert render.resolve(doc, "/a/0/b") == 3
    assert render.FORMATS["words"](render.resolve(doc, "/a/1/b")) == "x y"
    assert render.FORMATS["usd"](doc["f"]) == "1,090.83"
    assert render.FORMATS["volume"](doc["v"]) == "577"
    assert render.FORMATS["quote"]("a\nb") == "a\n  > b"
    for bad in ("/a/2/b", "/z", "a", "/a/x"):
        with pytest.raises(render.RenderError):
            render.resolve(doc, bad)
    for fmt, value in (("int", 1.5), ("int", True), ("text", ""), ("text", None), ("usd", "1")):
        with pytest.raises(render.RenderError):
            render.FORMATS[fmt](value)
    with pytest.raises(render.RenderError):
        render.segment_text({"t": "nl", "v": "/f"}, doc)


def _opportunity(tier="quantified_window_only", incidents=5, quotes=4, effort="estimated"):
    evidence = [{"role": "event", "quote_status": "validated"} for _ in range(quotes)]
    evidence += [{"role": "event", "quote_status": "none_available"}, {"role": "restatement",
                                                                       "quote_status": "validated"}]
    return {"rank_tier": tier, "frequency": {"incidents": incidents}, "effort": {"status": effort},
            "evidence": evidence}


def test_selection_rules_each_can_fail_alone():
    def failed(o):
        return [r["rule"] for r in pkg.selection_rules(o) if not r["passed"]]

    assert failed(_opportunity()) == []
    assert failed(_opportunity(tier="unquantified")) == ["rank_tiers"]
    assert failed(_opportunity(effort="not_estimated")) == ["effort_status"]
    assert failed(_opportunity(incidents=2)) == ["min_incidents"]
    # A restatement or an event without a quote does not count.
    assert failed(_opportunity(quotes=2)) == ["min_validated_event_quotes"]
    assert failed(_opportunity(incidents=3, quotes=3)) == []


def test_unknown_group_gets_the_default_artifact():
    assert pkg.artifact_kinds({"source": {"key": "something_new"}}) == ARTIFACT_CONFIG["default_artifacts"]
    assert pkg.artifact_kinds({"source": {"key": "contract_deal_coverage"}}) == ["email_template", "checklist"]


# --- real data -------------------------------------------------------------------


@pytest.fixture(scope="module")
def inputs():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    return pkg.load_inputs(ANALYSIS, MANUAL)


@pytest.fixture(scope="module")
def records(inputs):
    return validate.read_records(INVENTORY)


@pytest.fixture(scope="module")
def ctx(inputs, records):
    return validate.Context(inputs, records, CORPUS)


@pytest.fixture(scope="module")
def built(inputs, records):
    return cli.build(inputs, records, CORPUS)


def _package(built, opportunity_id):
    return next(p for p in built[1] if p["opportunity"]["opportunity_id"] == opportunity_id)


def test_real_threshold_selects_three_of_the_four_quantified_opportunities(built, inputs):
    report = built[0]
    quantified = [r for r in report if r["rank_tier"] == "quantified_window_only"]
    assert len(quantified) == 4
    assert not any(r["rank_tier"] == "quantified_monthly" for r in report)
    assert [r["opportunity_id"] for r in report if r["selected"]] == [
        "op-15ec59d214c4", "op-d0dcaf3a104b", "op-dd59952ffae0"]
    excluded = next(r for r in report if r["opportunity_id"] == EXCLUDED)
    assert excluded["failed_rules"] == ["min_incidents", "min_validated_event_quotes"]
    rules = {r["rule"]: r["observed"] for r in excluded["rule_results"]}
    assert rules["min_incidents"] == 1 and rules["min_validated_event_quotes"] == 0
    assert all(not r["selected"] for r in report if r["rank_tier"] == "unquantified")


def test_real_generation_passes_every_check(built):
    report, packages, artifacts, result = built
    assert result["status"] == "valid", result["errors"]
    assert result["checks"]["packages_checked"] == 3
    assert result["checks"]["artifacts_checked"] == 6
    assert result["checks"]["quotes_checked"] == result["checks"]["quotes_found_in_raw_file"] > 0
    kinds = {(oid, t["kind"]) for oid, _, t in artifacts}
    assert kinds == {("op-15ec59d214c4", "sop"), ("op-15ec59d214c4", "checklist"),
                     ("op-d0dcaf3a104b", "email_template"), ("op-d0dcaf3a104b", "checklist"),
                     ("op-dd59952ffae0", "reconciliation_template"), ("op-dd59952ffae0", "checklist")}


def test_real_package_holds_every_required_part_from_the_sources(built, inputs):
    doc = inputs["opportunities.json"]
    for package in built[1]:
        opportunity = next(o for o in doc["opportunities"]
                           if o["opportunity_id"] == package["opportunity"]["opportunity_id"])
        assert package["opportunity"]["name"] == opportunity["name"]
        assert package["observed_problem"]["summary"] == opportunity["description"]
        assert package["proposed_action"]["activities"]
        assert package["estimates"]["window"] == opportunity["effort"]["window"]
        assert package["estimates"]["status"] == "hypothesis"
        assert package["estimates"]["monthly"] is None and package["estimates"]["savings_proven"]["usd_per_month"] is None
        assert package["assumptions"] == opportunity["assumptions"]
        assert package["limitations"][:len(opportunity["limitations"])] == opportunity["limitations"]
        assert len(package["citations"]) == len(opportunity["evidence"])
        for c in package["citations"]:
            assert c["path"] and c["message_id"].startswith("<")
            if c["quote"]:
                assert c["quote_status"] == "validated"
        assert {c["case_id"] for c in package["reviewer_cases"]} == set(opportunity["source"]["case_ids"])
        for case in package["reviewer_cases"]:
            assert case["outcome_machine_verified"] is False


def test_real_every_number_and_quote_in_an_artifact_comes_from_its_package(built):
    for opportunity_id, markdown, trace in built[2]:
        package = _package(built, opportunity_id)
        assert "".join(render.segment_text(s, package) for s in trace["segments"]) == markdown
        quotes = [render.resolve(package, s["v"]) for s in trace["segments"] if s.get("f") == "quote"]
        published = [c["quote"]["text"] for c in package["citations"] if c["quote"]]
        assert quotes == published
        for c in package["citations"]:
            assert c["message_id"] in markdown


def test_real_generation_is_deterministic(inputs, records):
    first = cli.output_files(*cli.build(inputs, records, CORPUS))
    second = cli.output_files(*cli.build(inputs, records, CORPUS))
    assert first == second


# --- rejection ---------------------------------------------------------------------


def test_a_changed_quote_is_rejected(built, ctx):
    package = copy.deepcopy(_package(built, "op-15ec59d214c4"))
    quoted = next(c for c in package["citations"] if c["quote"])
    quoted["quote"]["text"] = quoted["quote"]["text"] + " plus words never written"
    errors = validate.validate_package(package, ctx)
    assert any("differs from a rebuild" in e for e in errors)
    assert any("not found verbatim in the raw file" in e for e in errors)
    assert any("does not match the inventory" in e for e in errors)


def test_a_wrong_message_id_is_rejected(built, ctx):
    package = copy.deepcopy(_package(built, "op-d0dcaf3a104b"))
    package["citations"][0]["message_id"] = "<0.0.JavaMail.evans@thyme>"
    errors = validate.validate_package(package, ctx)
    assert any("Message-ID" in e for e in errors)
    assert any("citations differ from the opportunity's evidence" in e for e in errors)


def test_a_changed_figure_is_rejected(built, ctx):
    package = copy.deepcopy(_package(built, "op-dd59952ffae0"))
    package["estimates"]["window"]["total_usd"]["base"] += 100
    errors = validate.validate_package(package, ctx)
    assert any("window hours and dollars" in e for e in errors)
    assert any("window dollars (base)" in e for e in errors)


def test_effort_minutes_that_disagree_with_the_csv_are_rejected(built, inputs, records):
    changed = copy.deepcopy(inputs)
    row = next(r for r in changed["effort_rows"] if r["activity"] == "triage")
    row["base_minutes"] = str(int(row["base_minutes"]) + 5)
    local = validate.Context(changed, records, CORPUS)
    errors = validate.validate_package(_package(built, "op-15ec59d214c4"), local)
    assert any("minutes of triage" in e for e in errors)


def test_a_proven_saving_or_monthly_value_in_the_package_is_rejected(built, ctx):
    package = copy.deepcopy(_package(built, "op-15ec59d214c4"))
    package["estimates"]["savings_proven"]["usd_per_month"] = 10.0
    package["estimates"]["monthly"] = {"total_usd": {"base": 1.0}}
    errors = validate.validate_package(package, ctx)
    assert any("proven saving" in e for e in errors)
    assert any("monthly figures" in e for e in errors)


def test_analysis_outputs_that_differ_from_their_manifest_are_rejected(inputs, records):
    changed = copy.deepcopy(inputs)
    changed["hashes"]["data/analysis/opportunities.json"] = "0" * 64
    local = validate.Context(changed, records, CORPUS)
    assert validate.check_analysis(local) == ["data/analysis/opportunities.json does not match "
                                              "data/analysis/manifest.json"]


def test_text_added_to_an_artifact_is_rejected(built, ctx):
    opportunity_id, markdown, trace = built[2][0]
    package = _package(built, opportunity_id)
    errors = validate.validate_artifact(markdown + "\nThe owner is the logistics team by Friday.\n", trace,
                                        package, ctx)
    assert any("differs from its trace" in e for e in errors)


def test_a_trace_that_points_outside_the_package_or_template_is_rejected(built, ctx):
    opportunity_id, markdown, trace = built[2][0]
    package = _package(built, opportunity_id)
    for bad in ({"t": "no_such_text"}, {"v": "/estimates/no_such_field", "f": "text"}, {"v": "/x", "f": "nope"}):
        broken = copy.deepcopy(trace)
        broken["segments"][0] = bad
        assert any("segment 0 is invalid" in e for e in validate.validate_artifact(markdown, broken, package, ctx))


def test_a_quote_that_is_not_a_citation_is_rejected(built, ctx):
    package = _package(built, "op-15ec59d214c4")
    d = render.Doc(package).t("h_evidence", "nl", "quote_open").v("/opportunity/name", "quote").t("nl")
    trace = {"kind": "checklist", "artifact": "checklist.md", "opportunity_id": "op-15ec59d214c4",
             "segments": d.segments}
    errors = validate.validate_artifact(d.text(), trace, package, ctx)
    assert any("as a quote" in e for e in errors)


def test_an_estimate_or_reviewer_text_without_its_label_is_rejected(built, ctx):
    package = _package(built, "op-15ec59d214c4")
    d = render.Doc(package).t("h_purpose", "nl", "bullet").v("/estimates/window/total_usd/base", "usd").t("nl")
    d.t("bullet").v("/reviewer_cases/0/documented_issue").t("nl")
    trace = {"kind": "checklist", "artifact": "checklist.md", "opportunity_id": "op-15ec59d214c4",
             "segments": d.segments}
    errors = validate.validate_artifact(d.text(), trace, package, ctx)
    assert any("not labelled as a hypothesis" in e for e in errors)
    assert any("not labelled as a reviewer assertion" in e for e in errors)


def test_personal_data_or_a_saving_claim_in_rendered_text_is_rejected(built, ctx):
    package = copy.deepcopy(_package(built, "op-15ec59d214c4"))
    package["reviewer_cases"][0]["documented_issue"] += " Write to ops@example.com or call 713-555-0100."
    package["limitations"].append("this procedure saves the team a day each month")
    markdown, trace = render.render("sop", package)
    errors = validate.validate_artifact(markdown, trace, package, ctx)
    assert any("privacy check" in e and "email_address" in e for e in errors)
    assert any("phone_number" in e for e in errors)
    assert any("claims a saving" in e for e in errors)
    # The same package also fails its own checks.
    assert any("privacy check failed" in e for e in validate.validate_package(package, ctx))


def test_a_missing_or_extra_artifact_kind_is_rejected(built, ctx):
    packages, artifacts = built[1], built[2]
    result = validate.validate_all(packages, artifacts[1:], ctx)
    assert result["status"] == "rejected"
    assert any("differ from the configured kinds" in e for e in result["errors"])
    result = validate.validate_all(packages[1:], artifacts, ctx)
    assert any("has no evidence package" in e for e in result["errors"])


# --- CLI, cache and outputs --------------------------------------------------------


def _run(tmp: Path, *extra: str) -> tuple[int, dict, str]:
    import contextlib
    import io

    out = io.StringIO()
    args = ["--analysis-dir", str(ANALYSIS), "--manual-dir", str(MANUAL), "--inventory", str(INVENTORY),
            "--corpus", str(CORPUS), "--output-dir", str(tmp), *extra]
    with contextlib.redirect_stdout(out):
        code = cli.main(args)
    return code, json.loads(out.getvalue()), out.getvalue()


def _hashes(directory: Path) -> dict[str, str]:
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.rglob("*")) if p.is_file()}


def test_cli_generates_then_skips_and_never_touches_the_analysis(inputs, tmp_path):
    before = _hashes(ANALYSIS) | {"manual/" + k: v for k, v in _hashes(MANUAL).items()}
    code, result, _ = _run(tmp_path)
    assert code == 0 and result["status"] == "generated"
    assert result["excluded"] == [{"opportunity_id": EXCLUDED,
                                   "failed_rules": ["min_incidents", "min_validated_event_quotes"]}]
    written = _hashes(tmp_path)
    assert "manifest.json" in written and "selection.json" in written and "validation.json" in written
    assert len([k for k in written if k.endswith(".md")]) == 6
    assert len([k for k in written if k.endswith(".trace.json")]) == 6
    assert len([k for k in written if k.endswith("evidence_package.json")]) == 3

    code, result, _ = _run(tmp_path)
    assert code == 0 and result["status"] == "up_to_date"
    assert _hashes(tmp_path) == written

    code, result, _ = _run(tmp_path, "--validate")
    assert code == 0 and result["status"] == "valid", result["errors"]
    assert _hashes(tmp_path) == written
    assert before == _hashes(ANALYSIS) | {"manual/" + k: v for k, v in _hashes(MANUAL).items()}


def test_a_tampered_artifact_is_rejected_on_disk_and_regenerated(inputs, tmp_path):
    _run(tmp_path)
    target = tmp_path / "op-15ec59d214c4" / "sop.md"
    original = target.read_text(encoding="utf-8")
    target.write_text(original.replace("Hours over the observed window | 3.67", "Hours over the observed window | 9.99"),
                      encoding="utf-8")
    code, result, _ = _run(tmp_path, "--validate")
    assert code == 1 and any("differs from its manifest hash" in e for e in result["errors"])

    code, result, _ = _run(tmp_path)
    assert code == 0 and result["status"] == "generated"
    assert target.read_text(encoding="utf-8") == original


def test_an_unlisted_file_in_the_output_is_rejected(inputs, tmp_path):
    _run(tmp_path)
    (tmp_path / "op-15ec59d214c4" / "extra.md").write_text("unvalidated\n", encoding="utf-8")
    code, result, _ = _run(tmp_path, "--validate")
    assert code == 1 and any("not listed in the manifest" in e for e in result["errors"])


def test_changed_inputs_invalidate_the_cache(inputs, tmp_path, monkeypatch):
    _run(tmp_path)
    monkeypatch.setitem(ARTIFACT_CONFIG, "content_rules", ARTIFACT_CONFIG["content_rules"] + ["one more rule"])
    code, result, _ = _run(tmp_path, "--validate")
    assert code == 1 and any("inputs changed" in e for e in result["errors"])
    code, result, _ = _run(tmp_path)
    assert result["status"] == "generated"


def test_changed_effort_file_invalidates_the_cache_and_is_rejected(inputs, tmp_path):
    manual = tmp_path / "manual"
    shutil.copytree(MANUAL, manual)
    out = tmp_path / "out"
    args = ["--analysis-dir", str(ANALYSIS), "--manual-dir", str(manual), "--inventory", str(INVENTORY),
            "--corpus", str(CORPUS), "--output-dir", str(out)]
    assert cli.main(args) == 0
    written = _hashes(out)
    effort = manual / "effort_assumptions.csv"
    effort.write_text(effort.read_text(encoding="utf-8").replace("triage,5,10,15", "triage,5,12,15"),
                      encoding="utf-8")
    # The new minutes disagree with opportunities.json: the run is rejected and nothing changes.
    assert cli.main(args) == 1
    assert _hashes(out) == written


def test_a_rejected_run_writes_nothing(inputs, tmp_path, monkeypatch):
    monkeypatch.setitem(render.TEXT, "est_proven", "- Savings validated in operation: proven savings of all of it.")
    out = tmp_path / "out"
    code, result, _ = _run(out)
    assert code == 1 and result["status"] == "rejected" and result["written"] is False
    assert any("claims a saving" in e for e in result["errors"])
    assert not out.exists() or not any(out.iterdir())
