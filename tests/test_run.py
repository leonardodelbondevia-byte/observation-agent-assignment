"""observation-run: order, stop on failure, caches, check mode, logs and privacy.

Synthetic tests replace the stages with fakes (no corpus text; "Jane Doe" and
"ops@example.com" are fictitious). The real-data tests run the real stages
with the real corpus and manual files as read-only inputs and every output
(inventory, analysis, artifacts, logs) in pytest's temporary directories; they
skip when the inventory is absent. No model, no network.
"""

from __future__ import annotations

import hashlib
import io
import json
import tomllib
import types
from pathlib import Path

import pytest

from observation_agent import run as runner
from observation_agent.analysis import opportunities as op

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
NAMES = {"firsts": {"jane"}, "lasts": {"doe"}, "pairs": {("jane", "doe")}}
SECRET = "Jane Doe"


def _records(log_path: Path) -> list[dict]:
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]


def _steps(log_path: Path) -> dict[str, dict]:
    return {r["step"]: r for r in _records(log_path) if r["event"] == "step"}


def _hashes(*paths: Path) -> dict[str, str]:
    out = {}
    for base in paths:
        files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
        out.update({p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files})
    return out


# --- pure ----------------------------------------------------------------------------


def test_entry_point_is_added_and_existing_commands_are_kept():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["observation-run"] == "observation_agent.run:main"
    assert scripts["observation-ingest"] == "observation_agent.ingest:main"
    assert scripts["observation-analyze"] == "observation_agent.analysis.pipeline:main"
    assert scripts["observation-artifacts"] == "observation_agent.artifacts.cli:main"


def test_gate_keeps_identifiers_and_message_ids_and_withholds_personal_text():
    assert runner.gate("mailbox_01/logistics/1.", NAMES) == "mailbox_01/logistics/1."
    assert runner.gate("x <1.JavaMail.u@thyme> y", NAMES) == "x <1.JavaMail.u@thyme> y"
    assert runner.gate(f"ask {SECRET}", NAMES) == "[withheld: attested_name_pair, first_name_token]"
    assert runner.gate("write to ops@example.com", NAMES) == "[withheld: email_address]"
    assert runner.gate("user@host", NAMES) == "[withheld: at_sign_outside_message_id]"
    assert runner.gate({"a": [f"{SECRET}", 3]}, NAMES) == {"a": ["[withheld: attested_name_pair]", 3]}
    # Without a name dictionary only identifier-like strings survive.
    assert runner.gate("mailbox_01/logistics/1.", None) == "mailbox_01/logistics/1."
    assert runner.gate("free text here", None) == "[withheld: no name dictionary]"


def test_log_refuses_fields_outside_its_allow_list(tmp_path):
    log = runner.RunLog(tmp_path, "t")
    with pytest.raises(ValueError):
        log.write({"event": "step", "body": "raw text"})


# --- synthetic stages ----------------------------------------------------------------


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Every stage succeeds without touching real data; tests override one stage."""
    paths = runner.Paths.from_root(tmp_path, corpus=tmp_path / "corpus")
    paths.corpus.mkdir()
    paths.analysis.mkdir(parents=True)
    (paths.analysis / "opportunities.json").write_text(json.dumps({"status": "built", "opportunities": []}))
    calls = []

    def record(name, value):
        def f(*args, **kwargs):
            calls.append(name)
            return value() if callable(value) else value
        return f

    monkeypatch.setattr(runner.ingest_mod, "ingest", record("ingest", {"total_files": 2, "errors": 0}))
    monkeypatch.setattr(runner.pipeline, "analyze", record("analyze", {"status": "up_to_date"}))
    monkeypatch.setattr(runner.pipeline, "verify", record("verify", {"status": "verified", "outputs": {}}))
    monkeypatch.setattr(runner.artifacts_cli, "generate", record("generate", {"status": "up_to_date", "selected": []}))
    monkeypatch.setattr(runner.artifacts_cli, "validate_written",
                        record("validate", {"status": "valid", "errors": [], "checks": {}}))
    audit = types.SimpleNamespace(
        audit=record("audit", ({"passed": True, "flagged_strings": 0}, {"flagged": []})),
        markdown=lambda report: "report",
        audit_artifacts=record("audit_artifacts", ({"passed": True, "manifest_present": True}, {"flagged": []})),
        markdown_artifacts=lambda report: "artifact report",
    )
    monkeypatch.setattr(runner, "load_audit", lambda root: audit)
    paths.docs.mkdir()
    (paths.docs / "privacy_audit.md").write_text("report\n")
    (paths.docs / "privacy_audit_artifacts.md").write_text("artifact report\n")
    return types.SimpleNamespace(paths=paths, calls=calls, audit=audit, monkeypatch=monkeypatch)


def test_stages_run_in_order_and_succeed(fake):
    code, summary, log_path = runner.run(fake.paths, stderr=io.StringIO())
    assert code == 0 and summary["status"] == "ok"
    assert [s["step"] for s in summary["steps"]] == list(runner.STEPS)
    assert fake.calls == ["ingest", "analyze", "verify", "audit", "generate", "validate", "audit_artifacts"]
    events = [r["event"] for r in _records(log_path)]
    assert events == ["run_start"] + ["step"] * 6 + ["run_end"]
    assert log_path.parent == fake.paths.logs


def test_check_mode_skips_every_writing_stage(fake):
    code, summary, _ = runner.run(fake.paths, check=True, stderr=io.StringIO())
    assert code == 0
    assert {s["step"]: s["status"] for s in summary["steps"]} == {
        "ingest": "skipped", "analyze": "skipped", "verify_analysis": "ok", "privacy_audit": "ok",
        "artifacts": "skipped", "validate_artifacts": "ok"}
    assert "ingest" not in fake.calls and "analyze" not in fake.calls and "generate" not in fake.calls


def test_a_failed_ingest_stops_everything_after_it(fake):
    fake.monkeypatch.setattr(runner.ingest_mod, "ingest", lambda *a, **k: {"total_files": 2, "errors": 1})
    code, summary, _ = runner.run(fake.paths, stderr=io.StringIO())
    statuses = [s["status"] for s in summary["steps"]]
    assert code == 1 and statuses == ["failed"] + ["not_run"] * 5
    assert fake.calls == []


def test_an_exception_stops_the_run_and_its_message_is_never_logged(fake):
    def boom(*args, **kwargs):
        raise op.OpportunityError(f"published field 'x' trips the privacy check: ['first_name_token: {SECRET}']")

    fake.monkeypatch.setattr(runner.pipeline, "analyze", boom)
    err = io.StringIO()
    code, summary, log_path = runner.run(fake.paths, stderr=err)
    assert code == 1
    steps = _steps(log_path)
    assert steps["analyze"]["status"] == "failed" and steps["analyze"]["error_type"] == "OpportunityError"
    assert all(steps[s]["status"] == "not_run" for s in runner.STEPS[2:])
    assert "verify" not in fake.calls and "generate" not in fake.calls
    assert SECRET not in log_path.read_text(encoding="utf-8") and SECRET not in err.getvalue()
    assert SECRET not in runner.format_summary(summary)

    # --details prints the message to stderr only; the log still does not hold it.
    err = io.StringIO()
    code, _, log_path = runner.run(fake.paths, details=True, stderr=err)
    assert code == 1 and SECRET in err.getvalue() and "SENSITIVE" in err.getvalue()
    assert SECRET not in log_path.read_text(encoding="utf-8")


def test_a_failed_privacy_audit_blocks_the_artifacts(fake):
    fake.audit.audit = lambda *a, **k: ({"passed": False, "flagged_strings": 1, "flags_by_rule": {"name_like_pair": 1}},
                                        {"flagged": [{"field": "name", "text": SECRET}]})
    err = io.StringIO()
    code, summary, log_path = runner.run(fake.paths, details=True, stderr=err)
    steps = _steps(log_path)
    assert code == 1 and steps["privacy_audit"]["status"] == "failed"
    assert steps["artifacts"]["status"] == "not_run" and steps["validate_artifacts"]["status"] == "not_run"
    assert "generate" not in fake.calls and "validate" not in fake.calls
    assert steps["privacy_audit"]["metrics"]["flags_by_rule"] == {"name_like_pair": 1}
    assert SECRET in err.getvalue() and SECRET not in log_path.read_text(encoding="utf-8")


def test_rejected_artifacts_block_their_validation(fake):
    errors = ["op-x/sop.md: line 3 fails the privacy check: ['email_address']"]
    fake.monkeypatch.setattr(runner.artifacts_cli, "generate",
                             lambda *a, **k: {"status": "rejected", "written": False, "errors": errors})
    code, summary, log_path = runner.run(fake.paths, stderr=io.StringIO())
    steps = _steps(log_path)
    assert code == 1 and steps["artifacts"]["status"] == "failed"
    assert steps["validate_artifacts"]["status"] == "not_run" and "validate" not in fake.calls
    # Without a name dictionary (no inventory), free-text errors are withheld from the log.
    assert steps["artifacts"]["errors"] == ["[withheld: no name dictionary]"]


def test_invalid_written_artifacts_fail_the_run(fake):
    fake.monkeypatch.setattr(runner.artifacts_cli, "validate_written",
                             lambda *a, **k: {"status": "rejected", "errors": ["op-x/sop.md is missing"], "checks": {}})
    code, summary, _ = runner.run(fake.paths, stderr=io.StringIO())
    assert code == 1 and summary["steps"][-1]["status"] == "failed"


def test_stale_audit_reports_are_warnings_not_failures(fake):
    (fake.paths.docs / "privacy_audit.md").write_text("an older report\n")
    code, summary, _ = runner.run(fake.paths, stderr=io.StringIO())
    assert code == 0 and summary["status"] == "ok_with_warnings"
    audit_step = next(s for s in summary["steps"] if s["step"] == "privacy_audit")
    assert audit_step["status"] == "warning" and "out of date" in audit_step["warnings"][0]


def test_cli_prints_the_summary_and_returns_the_status(fake, capsys):
    # The root check needs the project markers; the audit itself is a fake.
    (fake.paths.root / "scripts").mkdir()
    (fake.paths.root / "scripts" / "privacy_audit.py").write_text("# placeholder\n")
    code = runner.main(["--root", str(fake.paths.root), "--corpus", str(fake.paths.corpus), "--check"])
    out = capsys.readouterr().out
    assert code == 0 and "observation-run check: ok" in out and "validate_artifacts" in out


# --- real stages, outputs in temporary directories ------------------------------------


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    base = tmp_path_factory.mktemp("run")
    paths = runner.Paths.from_root(ROOT, inventory=base / "cache" / "inventory.jsonl", analysis=base / "analysis",
                                   artifacts=base / "artifacts", logs=base / "logs")
    first = runner.run(paths, stderr=io.StringIO())
    return types.SimpleNamespace(paths=paths, base=base, first=first)


def test_real_full_run_completes_every_stage(real):
    code, summary, log_path = real.first
    assert code == 0, summary
    assert summary["status"] == "ok", summary
    steps = _steps(log_path)
    assert steps["ingest"]["metrics"]["total_files"] == 3240 and steps["ingest"]["metrics"]["errors"] == 0
    assert steps["analyze"]["metrics"]["result"] == "analyzed"
    assert steps["verify_analysis"]["metrics"]["status"] == "verified"
    assert steps["privacy_audit"]["metrics"]["passed"] is True
    assert steps["artifacts"]["metrics"]["result"] == "generated"
    assert steps["validate_artifacts"]["metrics"]["validation"] == "valid"
    assert steps["validate_artifacts"]["metrics"]["audit"]["passed"] is True
    # The outputs match the versioned ones: same inventory and analysis as the repository.
    assert (real.paths.inventory.read_bytes() == INVENTORY.read_bytes())
    assert (real.paths.analysis / "opportunities.json").read_bytes() == \
        (ROOT / "data" / "analysis" / "opportunities.json").read_bytes()


def test_real_rerun_reuses_every_cache(real):
    before = _hashes(real.paths.analysis, real.paths.artifacts)
    code, summary, log_path = runner.run(real.paths, stderr=io.StringIO())
    steps = _steps(log_path)
    assert code == 0
    assert steps["ingest"]["metrics"]["processed"] == 0 and steps["ingest"]["metrics"]["cache_hits"] == 3240
    assert steps["analyze"]["metrics"]["result"] == "up_to_date"
    assert steps["artifacts"]["metrics"]["result"] == "up_to_date"
    assert _hashes(real.paths.analysis, real.paths.artifacts) == before


def test_real_check_mode_writes_only_its_log(real):
    before = _hashes(real.paths.inventory, real.paths.analysis, real.paths.artifacts)
    logs_before = set(real.paths.logs.iterdir())
    code, summary, log_path = runner.run(real.paths, check=True, stderr=io.StringIO())
    assert code == 0 and summary["status"] == "ok"
    assert _hashes(real.paths.inventory, real.paths.analysis, real.paths.artifacts) == before
    assert set(real.paths.logs.iterdir()) - logs_before == {log_path}


def test_real_logs_hold_no_corpus_text_absolute_path_or_personal_data(real):
    names = runner.build_names(real.paths.inventory, real.paths.corpus)
    texts = [p.read_text(encoding="utf-8") for p in sorted(real.paths.logs.glob("*.jsonl"))]
    joined = "\n".join(texts)
    assert str(real.base) not in joined and str(Path.home()) not in joined and str(ROOT) not in joined
    for text in texts:
        for record in map(json.loads, text.splitlines()):
            for value in _strings(record):
                masked = runner._MESSAGE_ID.sub(" ", value)
                assert not runner.privacy.text_rules(masked, names), value
    doc = json.loads((ROOT / "data" / "analysis" / "opportunities.json").read_text(encoding="utf-8"))
    quotes = {e["quote"]["text"] for o in doc["opportunities"] for e in o["evidence"] if e["quote"]}
    cases = json.loads((ROOT / "data" / "analysis" / "cases.json").read_text(encoding="utf-8"))["cases"]
    reviewer = {c["manual"]["documented_issue"] for c in cases} | {c["manual"]["requested_action"] for c in cases}
    assert not any(q in joined for q in quotes if len(q) > 12)
    assert not any(t in joined for t in reviewer)
    assert "mailboxes" not in joined  # summary.json mailbox names are never copied into the log


def _strings(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, str):
        yield node


# --- root check -----------------------------------------------------------------------


def _tree(directory: Path) -> list[str]:
    return sorted(p.relative_to(directory).as_posix() for p in directory.rglob("*"))


def test_outside_the_project_root_the_command_exits_2_and_creates_nothing(tmp_path):
    """Run the real command as a subprocess from an empty directory, without --root."""
    import os
    import subprocess
    import sys

    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-m", "observation_agent.run"], cwd=cwd, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "is not the project root" in result.stderr and "--root" in result.stderr
    assert "corpus/" in result.stderr and "scripts/privacy_audit.py" in result.stderr
    assert result.stdout == ""
    assert _tree(cwd) == []  # no output/, no logs, nothing

    # The same with --root pointing at a directory that has only one of the markers.
    partial = tmp_path / "partial"
    (partial / "corpus").mkdir(parents=True)
    result = subprocess.run([sys.executable, "-m", "observation_agent.run", "--root", str(partial), "--check"],
                            cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 2 and "scripts/privacy_audit.py" in result.stderr
    assert _tree(partial) == ["corpus"] and _tree(cwd) == []


def test_missing_root_markers_reads_only(tmp_path):
    assert runner.missing_root_markers(tmp_path) == ["corpus/", "scripts/privacy_audit.py"]
    assert _tree(tmp_path) == []
    assert runner.missing_root_markers(ROOT) == []


def test_from_another_directory_with_root_the_command_runs(tmp_path, monkeypatch, capsys):
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    monkeypatch.chdir(tmp_path)
    code = runner.main(["--root", str(ROOT), "--check", "--log-dir", str(tmp_path / "logs")])
    out = capsys.readouterr().out
    assert code == 0 and "observation-run check: ok" in out
    assert [p.parent.name for p in (tmp_path / "logs").glob("run-*.jsonl")] == ["logs"]
    assert _tree(tmp_path) == ["logs", next(p for p in _tree(tmp_path) if p.startswith("logs/"))]
