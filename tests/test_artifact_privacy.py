"""Privacy of the published artifacts: shared checks, validator gate, read-only audit.

Pure tests use a synthetic name dictionary ("Jane Doe", "ops@example.com" and
"713-555-0100" are fictitious). Real-data tests read output/artifacts/, the
inventory and the corpus, write only to pytest's temporary directories, and
skip when the inventory is absent. No model, no network.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

from observation_agent.artifacts import cli, privacy, render, validate
from observation_agent.artifacts import package as pkg
from observation_agent.artifacts.config import ARTIFACT_CONFIG

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "output" / "artifacts"
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
CORPUS = ROOT / "corpus"
ANALYSIS = ROOT / "data" / "analysis"
MANUAL = ROOT / "data" / "manual"
DOCS = ROOT / "docs"
REPORT = DOCS / "privacy_audit_artifacts.md"
NAMES = {"firsts": {"jane"}, "lasts": {"doe"}, "pairs": {("jane", "doe")}}
EMAIL, PHONE = "ops@example.com", "713-555-0100"


def _load_audit():
    spec = importlib.util.spec_from_file_location("privacy_audit", ROOT / "scripts" / "privacy_audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- shared checks, synthetic ----------------------------------------------------


def test_findings_carry_rule_names_never_text():
    assert privacy.rule_names(["attested_name_pair: Jane Doe"], ["first_name_token: Jane"]) == [
        "attested_name_pair", "first_name_token"]
    findings, details, checked = privacy.json_findings({"note": f"ask Jane Doe at {EMAIL}"}, NAMES)
    assert checked == 2  # the key and the value
    assert findings == [{"where": "/note", "rules": ["attested_name_pair", "email_address", "first_name_token"]}]
    assert "Jane" not in json.dumps(findings) and EMAIL not in json.dumps(findings)
    assert details[0]["text"] == f"ask Jane Doe at {EMAIL}"  # details only, for --details


def test_json_checks_keys_identifiers_and_paths_and_skips_at_sign_only_in_message_id():
    doc = {"path": "box/Jane Doe/1.", "case_id": "a@b", "message_id": "<1.JavaMail.x@thyme>",
           "Jane Doe": 1, "case_ids": ["Jane Doe"]}
    where = {f["where"]: f["rules"] for f in privacy.json_findings(doc, NAMES)[0]}
    assert where["/path"] == ["attested_name_pair", "first_name_token"]
    assert where["/case_id"] == [privacy.AT_SIGN_RULE]
    assert where["/Jane Doe"] == ["attested_name_pair"]  # a key
    assert where["/case_ids/0"] == ["attested_name_pair"]
    assert "/message_id" not in where
    assert privacy.json_findings({"other": "<1.JavaMail.x@thyme>"}, NAMES)[0][0]["rules"] == [privacy.AT_SIGN_RULE]


def test_markdown_masks_only_the_exact_message_ids():
    mid = "<1.JavaMail.x@thyme>"
    text = "\n".join([
        f"- `mailbox_01/1.` · `{mid}` · case `hoff_heller`",   # clean once the Message-ID is masked
        "- case `hoff_heller` Jane Doe",                       # a name next to a case id is not masked
        "- `<2.JavaMail.x@thyme>` unknown id",                 # not a package Message-ID
        "- path `box/x@y/1.`",
    ])
    findings, _, lines = privacy.markdown_findings(text, {mid}, NAMES)
    assert lines == 4
    assert findings == [{"where": "line 2", "rules": ["attested_name_pair", "first_name_token"]},
                        {"where": "line 3", "rules": [privacy.AT_SIGN_RULE]},
                        {"where": "line 4", "rules": [privacy.AT_SIGN_RULE]}]


def test_traces_may_hold_only_template_keys_and_pointers():
    good = {"schema_version": 1, "artifact": "sop.md", "kind": "sop", "opportunity_id": "op-0123456789ab",
            "package": "evidence_package.json", "segments": [{"t": "nl"}, {"v": "/citations/0/path", "f": "code"}]}
    assert privacy.trace_findings(good) == ([], 2)
    for segment in ({"t": "Hello Jane"}, {"v": "/a b", "f": "text"}, {"v": "/a", "f": "nope"},
                    {"v": "/a", "f": "text", "x": "free text"}, "free text"):
        bad = copy.deepcopy(good)
        bad["segments"].append(segment)
        assert privacy.trace_findings(bad)[0] == [{"where": "/segments/2", "rules": ["trace_segment_not_key_or_pointer"]}]
    extra = dict(good, note="free text")
    assert privacy.trace_findings(extra)[0] == [{"where": "/", "rules": ["trace_unexpected_fields"]}]
    assert privacy.trace_findings(dict(good, opportunity_id="Jane Doe"))[0][0]["rules"] == ["trace_unexpected_value"]


def test_review_layer_counts_what_the_blocking_rules_skip_without_blocking():
    after_colon = "Issue (reviewer assertion): Jane reported the flow."
    lone_surname = "Ask Doe about it."
    # The production rules are unchanged: neither text is blocked...
    assert privacy.text_rules(after_colon, NAMES) == []
    assert privacy.text_rules(lone_surname, NAMES) == []
    # ...and the review layer counts both.
    assert privacy.review_tokens(after_colon, NAMES) == ["Jane"]
    assert privacy.review_tokens(lone_surname, NAMES) == ["Doe"]
    assert privacy.review_tokens("Meter flowed in May.", {"firsts": {"may"}, "lasts": set(), "pairs": set()}) == []


def test_render_errors_do_not_echo_values():
    with pytest.raises(render.RenderError) as error:
        render.FORMATS["int"]("Jane Doe")
    assert "Jane" not in str(error.value)


# --- real data ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def audit_module():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    return _load_audit()


@pytest.fixture(scope="module")
def real_report(audit_module):
    return audit_module.audit_artifacts(ARTIFACTS)


@pytest.fixture(scope="module")
def ctx():
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    inputs = pkg.load_inputs(ANALYSIS, MANUAL)
    return validate.Context(inputs, validate.read_records(INVENTORY), CORPUS)


def _hashes(*dirs: Path) -> dict[str, str]:
    return {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for d in dirs for p in sorted(d.rglob("*")) if p.is_file()}


def _copy(tmp_path: Path) -> Path:
    target = tmp_path / "artifacts"
    shutil.copytree(ARTIFACTS, target)
    return target


def _rehash(directory: Path, rel: str) -> None:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    manifest["outputs"][rel] = hashlib.sha256((directory / rel).read_bytes()).hexdigest()
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def test_real_artifacts_pass_and_the_report_matches_the_current_output(real_report, audit_module):
    report, details = real_report
    assert report["passed"] and report["flagged_items"] == 0 and details["flagged"] == []
    assert report["files_on_disk"] == report["files_listed_in_manifest"] == report["files_audited"] == 18
    assert report["files_by_type"] == {"json": 6, "markdown": 6, "trace": 6}
    assert report["message_ids_masked"] == 39
    assert report["artifacts_manifest_sha256"] == hashlib.sha256((ARTIFACTS / "manifest.json").read_bytes()).hexdigest()
    assert REPORT.read_text(encoding="utf-8") == audit_module.markdown_artifacts(report) + "\n"


def test_the_ambiguous_words_are_withheld_pending_review(real_report):
    # pending-1: the word naming the contract (rt-2); pending-2: the counterparty word (rt-1).
    # Neither classification is confirmed, so both words are withheld from every published
    # output; the case keeps its place under a neutral id.
    from observation_agent.privacy_guard import reviewed_term_found

    pending = real_report[0]["pending_review"]
    assert [(p["id"], p["status"], p["reviewed_term"], p["place"]) for p in pending] == [
        ("pending-1", "withheld_pending_review", "rt-2", "present"),
        ("pending-2", "withheld_pending_review", "rt-1", "present"),
    ]
    assert real_report[0]["publication_guard"]["reviewed_term_findings"] == 0
    package = json.loads((ARTIFACTS / "op-d0dcaf3a104b" / "evidence_package.json").read_text(encoding="utf-8"))
    cases = json.loads((ANALYSIS / "cases.json").read_text(encoding="utf-8"))["cases"]
    published = next(c for c in package["reviewer_cases"] if c["case_id"] == "masked_counterparty_m1_m2")
    source = next(c for c in cases if c["case_id"] == "masked_counterparty_m1_m2")
    assert published["documented_issue"] == source["manual"]["documented_issue"]  # the artifact matches the analysis
    for path in [*ARTIFACTS.rglob("*"), ANALYSIS / "cases.json", ANALYSIS / "case_links.jsonl",
                 ANALYSIS / "extractions.jsonl", ANALYSIS / "opportunities.json"]:
        if path.is_file():
            assert not reviewed_term_found(path.read_text(encoding="utf-8")), path.name


def test_reports_hold_no_corpus_name(real_report):
    import re

    text = json.dumps(real_report[0]) + REPORT.read_text(encoding="utf-8")
    assert not re.search(r"[\w.'+-]+@[\w-]+", text)  # no address or Message-ID; the rule text names "@" alone
    assert "documented_issue\": \"" not in text and "quote\": {" not in text


def test_the_audit_is_read_only(audit_module, tmp_path):
    before = _hashes(ARTIFACTS, ANALYSIS, DOCS)
    audit_module.audit_artifacts(ARTIFACTS)
    assert _hashes(ARTIFACTS, ANALYSIS, DOCS) == before


def test_unlisted_missing_and_changed_files_fail_and_extra_files_are_audited(audit_module, tmp_path):
    directory = _copy(tmp_path)
    (directory / "op-15ec59d214c4" / "notes.md").write_text(f"Write to {EMAIL}\n", encoding="utf-8")
    (directory / "op-d0dcaf3a104b" / "checklist.md").unlink()
    target = directory / "op-dd59952ffae0" / "checklist.md"
    target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    report, _ = audit_module.audit_artifacts(directory)
    assert not report["passed"]
    assert report["unlisted_files"] == ["op-15ec59d214c4/notes.md"]
    assert report["missing_files"] == ["op-d0dcaf3a104b/checklist.md"]
    assert report["hash_mismatches"] == ["op-dd59952ffae0/checklist.md"]
    assert {"file": "op-15ec59d214c4/notes.md", "where": "line 1", "rules": ["email_address"]} in report["flagged"]
    assert EMAIL not in json.dumps(report)


def test_personal_data_in_any_published_file_fails_without_being_echoed(audit_module, tmp_path, capsys):
    directory = _copy(tmp_path)
    selection = json.loads((directory / "selection.json").read_text(encoding="utf-8"))
    selection["opportunities"][0]["name"] += f" {EMAIL}"
    (directory / "selection.json").write_text(json.dumps(selection, indent=2) + "\n", encoding="utf-8")
    validation = json.loads((directory / "validation.json").read_text(encoding="utf-8"))
    validation["note"] = f"call {PHONE}"
    (directory / "validation.json").write_text(json.dumps(validation, indent=2) + "\n", encoding="utf-8")
    trace_rel = "op-15ec59d214c4/sop.trace.json"
    trace = json.loads((directory / trace_rel).read_text(encoding="utf-8"))
    trace["segments"].append({"t": "Jane Doe"})
    (directory / trace_rel).write_text(json.dumps(trace) + "\n", encoding="utf-8")
    for rel in ("selection.json", "validation.json", trace_rel):
        _rehash(directory, rel)

    report, details = audit_module.audit_artifacts(directory)
    flagged = {(f["file"], tuple(f["rules"])) for f in report["flagged"]}
    assert ("selection.json", ("email_address",)) in flagged
    assert ("validation.json", ("phone_number",)) in flagged
    assert (trace_rel, ("trace_segment_not_key_or_pointer",)) in flagged
    assert not report["passed"]
    serialized = json.dumps(report) + audit_module.markdown_artifacts(report)
    assert EMAIL not in serialized and PHONE not in serialized and "Jane Doe" not in serialized
    assert any(EMAIL in d["text"] for d in details["flagged"])

    assert audit_module.main(["--artifacts", "--artifacts-dir", str(directory), "--details"]) == 1
    out, err = capsys.readouterr()
    assert EMAIL not in out and PHONE not in out
    assert EMAIL in err and "SENSITIVE" in err

    result = cli.validate_written(ANALYSIS, MANUAL, INVENTORY, CORPUS, directory)
    assert result["status"] == "rejected"
    assert any(e.startswith("selection.json: privacy check failed") for e in result["errors"])
    assert any(e.startswith("validation.json: privacy check failed") for e in result["errors"])
    assert not any(EMAIL in e or PHONE in e or "Jane" in e for e in result["errors"])


def test_validator_errors_never_repeat_the_triggering_text(ctx):
    inputs = ctx.inputs
    _, packages = pkg.build_packages(inputs)
    package = copy.deepcopy(packages[0])
    package["reviewer_cases"][0]["documented_issue"] += f" Write to {EMAIL} or call {PHONE}."
    package["limitations"].append("this procedure saves the team a day each month")
    markdown, trace = render.render("sop", package)
    errors = validate.validate_artifact(markdown, trace, package, ctx) + validate.validate_package(package, ctx)
    assert any("email_address" in e for e in errors) and any("phone_number" in e for e in errors)
    assert any("claims a saving (forbidden pattern" in e for e in errors)
    joined = "\n".join(errors)
    assert EMAIL not in joined and PHONE not in joined and "saves the team" not in joined


def test_a_manifest_that_would_publish_personal_data_is_rejected_before_writing(ctx, tmp_path, monkeypatch):
    monkeypatch.setitem(ARTIFACT_CONFIG, "content_rules", ARTIFACT_CONFIG["content_rules"] + [f"ask {EMAIL}"])
    out = tmp_path / "out"
    result = cli.generate(ANALYSIS, MANUAL, INVENTORY, CORPUS, out)
    assert result["status"] == "rejected" and result["written"] is False
    assert result["errors"] and all(e.startswith("manifest.json: privacy check failed") for e in result["errors"])
    assert EMAIL not in json.dumps(result)
    assert not out.exists() or not any(out.iterdir())


def test_validate_checks_every_published_file(tmp_path):
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    result = cli.validate_written(ANALYSIS, MANUAL, INVENTORY, CORPUS, ARTIFACTS)
    assert result["status"] == "valid", result["errors"]
    assert result["checks"]["published_files_privacy_checked"] == 18


# --- coverage gaps closed after the final review -----------------------------------


def test_validate_rejects_a_listed_file_that_is_missing_on_disk(tmp_path):
    """--validate (cli.validate_written), not only the audit, fails on a listed file absent from disk."""
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    directory = _copy(tmp_path)
    rel = "op-d0dcaf3a104b/checklist.md"
    assert rel in json.loads((directory / "manifest.json").read_text(encoding="utf-8"))["outputs"]
    (directory / rel).unlink()
    result = cli.validate_written(ANALYSIS, MANUAL, INVENTORY, CORPUS, directory)
    assert result["status"] == "rejected"
    assert result["errors"] == [f"{rel} is missing"]


def test_personal_data_inside_a_case_id_is_rejected_in_the_package_and_the_markdown(ctx):
    """The case_id value itself is checked: in the package (every string) and in the
    rendered Markdown, where only exact Message-IDs are masked. The previous
    validator blanked case ids in Markdown lines, so this would have passed there."""
    _, packages = pkg.build_packages(ctx.inputs)
    package = copy.deepcopy(packages[0])
    synthetic = f"case {EMAIL} {PHONE}"
    package["reviewer_cases"][0]["case_id"] = synthetic
    package_errors = validate.validate_package(package, ctx)
    assert any("privacy check failed at /reviewer_cases/0/case_id" in e and "email_address" in e
               and "phone_number" in e for e in package_errors)

    markdown, trace = render.render("sop", package)
    assert synthetic in markdown  # rendered through the /reviewer_cases/0/case_id pointer
    markdown_errors = validate.validate_artifact(markdown, trace, package, ctx)
    assert any("fails the privacy check" in e and "email_address" in e and "phone_number" in e
               for e in markdown_errors)
    joined = "\n".join(package_errors + markdown_errors)
    assert EMAIL not in joined and PHONE not in joined and synthetic not in joined


def test_a_text_value_that_differs_from_the_recomputation_is_not_echoed(ctx, records_for_ctx):
    """'package value differs' names the check, never the text on either side."""
    _, packages = pkg.build_packages(ctx.inputs)
    secret = f"Call {PHONE} or write to {EMAIL}"

    # The package side holds the sensitive text.
    package = copy.deepcopy(packages[0])
    activity = package["proposed_action"]["activities"][0]
    activity["purpose"] = secret
    errors = validate.validate_package(package, ctx)
    assert f"purpose of {activity['activity']}: package value differs from the recomputed value" in "\n".join(errors)
    assert not any(PHONE in e or EMAIL in e or secret in e for e in errors)

    # The source side (the effort CSV) holds it.
    changed = copy.deepcopy(ctx.inputs)
    row = next(r for r in changed["effort_rows"] if r["activity"] == activity["activity"])
    row["justification"] = secret
    local = validate.Context(changed, records_for_ctx, CORPUS)
    errors = validate.validate_package(packages[0], local)
    assert any(e.endswith(f"purpose of {activity['activity']}: package value differs from the recomputed value")
               for e in errors)
    assert not any(PHONE in e or EMAIL in e or secret in e for e in errors)


@pytest.fixture(scope="module")
def records_for_ctx():
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    return validate.read_records(INVENTORY)
