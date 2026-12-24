"""One command for the whole pipeline: ``observation-run``.

    observation-run              # ingest, analyze, verify, audit, artifacts, validate (each stage keeps its cache)
    observation-run --force      # rerun the analysis and regenerate the artifacts even when current
    observation-run --check      # read-only: verify the analysis, audit, validate the artifacts; writes only the log
    observation-run --details    # SENSITIVE: also print exception messages and audit details to stderr

This module only orchestrates. Every stage is the existing function:
ingest.ingest, pipeline.analyze, pipeline.verify, the audits of
scripts/privacy_audit.py, artifacts.cli.generate and artifacts.cli.validate_written.
A failed critical stage stops the run: later stages are reported as not_run
and the exit status is 1.

Logs (output/logs/run-<UTC time>.jsonl) hold statuses, counts, durations,
rule names and relative paths only. Every record keeps only allow-listed
fields, and every string in it passes the production privacy rules (with
Message-IDs masked) or is withheld; without a name dictionary, free text is
withheld. Exception messages are never logged, only their type: some of them
quote the text that tripped a rule. ``--details`` output goes to stderr only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from observation_agent import commercial_ids
from observation_agent import ingest as ingest_mod
from observation_agent.analysis import opportunities as op
from observation_agent.analysis import pipeline
from observation_agent.artifacts import cli as artifacts_cli
from observation_agent.artifacts import privacy
from observation_agent.corpus_paths import CorpusPathError, MailboxMap
from observation_agent.privacy_guard import NO_MAILBOXES, Guard

STEPS = ("ingest", "analyze", "verify_analysis", "privacy_audit", "artifacts", "validate_artifacts")
CHECK_SKIPS = {"ingest": "check mode: ingestion rewrites the inventory",
               "analyze": "check mode: the analysis writes its outputs",
               "artifacts": "check mode: generation writes the artifacts"}
_MESSAGE_ID = re.compile(r"<[^<>\s]+@[^<>\s]+>")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:/\-]*$")
SENSITIVE_BANNER = ("=" * 72 + "\nSENSITIVE - local inspection only. May contain personal names from the corpus.\n"
                    "Do not save, paste or version this output.\n" + "=" * 72)


@dataclass
class Paths:
    root: Path
    corpus: Path
    inventory: Path
    analysis: Path
    manual: Path
    artifacts: Path
    docs: Path
    logs: Path

    @classmethod
    def from_root(cls, root: Path, **overrides) -> "Paths":
        root = Path(root)
        defaults = {
            "corpus": root / "corpus", "inventory": root / "data" / "cache" / "inventory.jsonl",
            "analysis": root / "data" / "analysis", "manual": root / "data" / "manual",
            "artifacts": root / "output" / "artifacts", "docs": root / "docs", "logs": root / "output" / "logs",
        }
        defaults.update({k: Path(v) for k, v in overrides.items() if v is not None})
        return cls(root=root, **defaults)

    def rel(self, path: Path) -> str:
        """A path relative to the root, never an absolute one (it would name the user's home)."""
        try:
            return Path(path).resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return f"outside-root/{Path(path).name}"


@dataclass
class Step:
    name: str
    status: str = "not_run"           # ok | warning | skipped | failed | not_run
    duration_s: float = 0.0
    metrics: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    reason: str | None = None
    error_type: str | None = None


# --- privacy gate for everything logged or printed as a summary ---------------------


def gate(value, names: dict | None):
    """Return ``value`` with every string either kept (it passes the production
    rules once Message-IDs are masked) or replaced by a withheld marker naming
    the rules. Without a name dictionary only identifier-like strings are kept."""
    if isinstance(value, dict):
        return {str(k): gate(v, names) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [gate(v, names) for v in value]
    if isinstance(value, str):
        masked = _MESSAGE_ID.sub(" ", value)
        if names is None:
            return value if _IDENTIFIER.match(masked) and "@" not in masked else "[withheld: no name dictionary]"
        rules = privacy.text_rules(masked, names)
        return value if not rules else f"[withheld: {', '.join(rules)}]"
    return value


def build_names(inventory: Path, corpus: Path) -> dict | None:
    """The production name dictionary (same sources as the pipeline), or None."""
    try:
        records = [json.loads(line) for line in inventory.read_text(encoding="utf-8").splitlines() if line.strip()]
        sources = op.Sources(corpus, records)
        return op.publication_names(sources, records)
    except (OSError, ValueError, KeyError, op.OpportunityError):
        return None


class RunLog:
    """JSONL log, one gated record per event, written as the run goes."""

    def __init__(self, directory: Path, run_id: str, corpus: Path | None = None):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"run-{run_id}.jsonl"
        self.names: dict | None = None
        # From the first record on, even before a name dictionary exists.
        try:
            self.guard = Guard(MailboxMap.from_corpus(corpus).original_ids()) if corpus is not None else NO_MAILBOXES
        except CorpusPathError:
            self.guard = NO_MAILBOXES

    # Fields that can carry values derived from the data. The other fields of a
    # record are written by this module: statuses, step names, durations, fixed
    # reasons and warnings, exception type names and relative paths.
    GATED = ("metrics", "errors", "paths")
    CODE_FIELDS = frozenset({"event", "run_id", "mode", "index", "step", "status", "duration_s", "reason",
                             "warnings", "error_type", "log", "steps"})

    def write(self, record: dict) -> None:
        unknown = set(record) - set(self.GATED) - self.CODE_FIELDS
        if unknown:
            raise ValueError(f"log field not allowed: {sorted(unknown)}")
        safe = {k: (gate(v, self.names) if k in self.GATED else v) for k, v in record.items()}
        line = json.dumps(safe, ensure_ascii=False, sort_keys=True)
        # Last check on the whole line, code-written fields included: no original
        # mailbox name and no reviewed term ever reaches the log.
        if self.guard.findings(line) or op.guard_findings(line, self.names or {}) or commercial_ids.findings(line):
            line = json.dumps({k: safe[k] for k in ("event", "run_id", "index", "step", "status") if k in safe}
                              | {"reason": "record withheld by the publication guard"}, sort_keys=True)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")


def load_audit(root: Path):
    """scripts/privacy_audit.py, the single source of the audit logic."""
    path = root / "scripts" / "privacy_audit.py"
    spec = importlib.util.spec_from_file_location("privacy_audit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- stages ------------------------------------------------------------------------


def _pick(source: dict, keys) -> dict:
    return {k: source[k] for k in keys if k in source}


def stage_ingest(paths: Paths, opts) -> Step:
    step = Step("ingest")
    if not paths.corpus.is_dir():
        step.status, step.reason = "failed", f"corpus directory not found: {paths.rel(paths.corpus)}"
        return step
    summary = ingest_mod.ingest(paths.corpus, paths.inventory)
    step.metrics = _pick(summary, ("total_files", "processed", "cache_hits", "unique_messages", "duplicate_files",
                                   "dates_missing", "dates_invalid", "oversized", "errors"))
    step.status = "ok" if summary.get("errors", 1) == 0 else "failed"
    if step.status == "failed":
        step.reason = "files could not be parsed"
    return step


def stage_analyze(paths: Paths, opts) -> Step:
    step = Step("analyze")
    result = pipeline.analyze(paths.inventory, paths.analysis, force=opts.force, manual_dir=paths.manual,
                              corpus_dir=paths.corpus)
    step.metrics = {"result": result.get("status")}
    step.metrics.update(_pick(result, ("features_reused", "features_computed", "evidence_citations_checked")))
    if "opportunities" in result:
        step.metrics["opportunities"] = _pick(result["opportunities"], ("status", "count", "validation"))
    doc = json.loads((paths.analysis / "opportunities.json").read_text(encoding="utf-8"))
    step.metrics["opportunities_status"] = doc.get("status")
    step.metrics["opportunities_count"] = len(doc.get("opportunities", []))
    if doc.get("status") != "built":
        step.status, step.reason = "failed", "opportunities.json was not built against the raw corpus"
    else:
        step.status = "ok"
    return step


def stage_verify(paths: Paths, opts) -> Step:
    step = Step("verify_analysis")
    result = pipeline.verify(paths.inventory, paths.analysis, manual_dir=paths.manual, corpus_dir=paths.corpus)
    step.metrics = _pick(result, ("status", "regenerated_manifest_identical"))
    outputs = result.get("outputs", {})
    if isinstance(outputs, dict):
        step.metrics["outputs_checked"] = len(outputs)
    step.status = "ok" if result.get("status") == "verified" else "failed"
    if step.status == "failed":
        step.reason = "the analysis outputs do not match their manifest"
    return step


def _report_current(doc_path: Path, text: str) -> bool:
    return doc_path.is_file() and doc_path.read_text(encoding="utf-8") == text + "\n"


def stage_privacy_audit(paths: Paths, opts, audit_module, details: list) -> Step:
    step = Step("privacy_audit")
    report, found = audit_module.audit(paths.analysis / "opportunities.json", paths.inventory, paths.corpus,
                                       paths.analysis / "manifest.json")
    step.metrics = _pick(report, ("strings_checked", "identifier_and_path_strings_checked", "fields_checked",
                                  "flagged_strings", "flags_by_rule", "evidence_items", "passed"))
    if found.get("flagged"):
        details.append({"audit": "opportunities.json", "flagged": found["flagged"]})
    if not report.get("passed"):
        step.status, step.reason = "failed", "opportunities.json failed the privacy audit"
        return step
    step.status = "ok"
    if not _report_current(paths.docs / "privacy_audit.md", audit_module.markdown(report)):
        step.status = "warning"
        step.warnings.append("docs/privacy_audit.md is out of date: "
                             "python scripts/privacy_audit.py --markdown > docs/privacy_audit.md")
    return step


def stage_artifacts(paths: Paths, opts) -> Step:
    step = Step("artifacts")
    result = artifacts_cli.generate(paths.analysis, paths.manual, paths.inventory, paths.corpus, paths.artifacts,
                                    force=opts.force)
    step.metrics = {"result": result.get("status"), "selected": result.get("selected", [])}
    step.metrics.update(_pick(result, ("excluded", "artifacts", "published_files_privacy_checked")))
    if result.get("status") == "rejected":
        step.status, step.reason = "failed", "artifact validation rejected the run; nothing was written"
        step.errors = list(result.get("errors", []))  # sanitized by the validator; gated again when logged
    else:
        step.status = "ok"
    return step


def stage_validate_artifacts(paths: Paths, opts, audit_module, details: list) -> Step:
    step = Step("validate_artifacts")
    result = artifacts_cli.validate_written(paths.analysis, paths.manual, paths.inventory, paths.corpus,
                                            paths.artifacts)
    step.metrics = {"validation": result.get("status")}
    checks = result.get("checks", {})
    step.metrics.update(_pick(checks, ("packages_checked", "artifacts_checked", "quotes_checked",
                                       "quotes_found_in_raw_file", "figures_checked", "segments_checked",
                                       "published_files_privacy_checked")))
    step.errors = list(result.get("errors", []))
    report, found = audit_module.audit_artifacts(paths.artifacts, paths.inventory, paths.corpus)
    step.metrics["audit"] = _pick(report, ("files_on_disk", "files_listed_in_manifest", "files_audited",
                                           "flagged_items", "flags_by_rule", "passed"))
    step.metrics["audit"]["unlisted_files"] = len(report.get("unlisted_files", []))
    step.metrics["audit"]["missing_files"] = len(report.get("missing_files", []))
    step.metrics["audit"]["hash_mismatches"] = len(report.get("hash_mismatches", []))
    step.metrics["pending_review"] = [_pick(p, ("id", "status", "place")) for p in report.get("pending_review", [])]
    if found.get("flagged"):
        details.append({"audit": "output/artifacts", "flagged": found["flagged"]})
    if result.get("status") != "valid" or not report.get("passed"):
        step.status, step.reason = "failed", "the artifacts failed validation or the privacy audit"
        return step
    step.status = "ok"
    if report.get("manifest_present") and not _report_current(paths.docs / "privacy_audit_artifacts.md",
                                                              audit_module.markdown_artifacts(report)):
        step.status = "warning"
        step.warnings.append("docs/privacy_audit_artifacts.md is out of date: python scripts/privacy_audit.py "
                             "--artifacts --markdown > docs/privacy_audit_artifacts.md")
    return step


# --- orchestration -----------------------------------------------------------------


def run(paths: Paths, check: bool = False, force: bool = False, details: bool = False,
        stderr=None) -> tuple[int, dict, Path]:
    """Run every stage in order. Returns (exit status, summary, log path)."""
    stderr = stderr or sys.stderr
    opts = argparse.Namespace(force=force)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    log = RunLog(paths.logs, run_id, paths.corpus)
    mode = "check" if check else ("force" if force else "full")
    started = time.monotonic()
    log.write({"event": "run_start", "run_id": run_id, "mode": mode,
               "paths": {k: paths.rel(getattr(paths, k)) for k in
                         ("corpus", "inventory", "analysis", "manual", "artifacts", "docs", "logs")}})

    sensitive: list = []
    steps: list[Step] = []
    failed = False
    audit_module = None
    for index, name in enumerate(STEPS, 1):
        if failed:
            step = Step(name, status="not_run", reason="an earlier critical stage failed")
        elif check and name in CHECK_SKIPS:
            step = Step(name, status="skipped", reason=CHECK_SKIPS[name])
        else:
            begin = time.monotonic()
            try:
                if name in ("privacy_audit", "validate_artifacts") and audit_module is None:
                    audit_module = load_audit(paths.root)
                if name == "ingest":
                    step = stage_ingest(paths, opts)
                elif name == "analyze":
                    step = stage_analyze(paths, opts)
                elif name == "verify_analysis":
                    step = stage_verify(paths, opts)
                elif name == "privacy_audit":
                    step = stage_privacy_audit(paths, opts, audit_module, sensitive)
                elif name == "artifacts":
                    step = stage_artifacts(paths, opts)
                else:
                    step = stage_validate_artifacts(paths, opts, audit_module, sensitive)
            except Exception as error:  # noqa: BLE001 - every failure stops the run; its message is not logged
                step = Step(name, status="failed", error_type=type(error).__name__,
                            reason="the stage raised an exception (message withheld; rerun with --details)")
                if details:
                    sensitive.append({"stage": name, "exception": type(error).__name__, "message": str(error)})
            step.duration_s = round(time.monotonic() - begin, 3)
            if step.status == "failed":
                failed = True
        if log.names is None and paths.inventory.is_file() and step.status in ("ok", "warning"):
            log.names = build_names(paths.inventory, paths.corpus)
        steps.append(step)
        record = {"event": "step", "index": index, "step": step.name, "status": step.status,
                  "duration_s": step.duration_s, "metrics": step.metrics, "errors": step.errors,
                  "warnings": step.warnings, "reason": step.reason, "error_type": step.error_type}
        log.write(record)
        stderr.write(f"[{index}/{len(STEPS)}] {step.name}: {step.status}"
                     f"{' (' + step.reason + ')' if step.reason and step.status != 'ok' else ''}\n")

    status = "failed" if failed else ("ok_with_warnings" if any(s.status == "warning" for s in steps) else "ok")
    summary = {
        "run_id": run_id, "mode": mode, "status": status,
        "duration_s": round(time.monotonic() - started, 3),
        "log": paths.rel(log.path),
        "steps": [{"step": s.name, "status": s.status, "duration_s": s.duration_s, "reason": s.reason,
                   "warnings": s.warnings, "error_type": s.error_type, "errors": len(s.errors)} for s in steps],
    }
    log.write({"event": "run_end", **summary})
    if details and sensitive:
        stderr.write(SENSITIVE_BANNER + "\n" + json.dumps(sensitive, indent=2, ensure_ascii=False) + "\n")
    return (1 if failed else 0), summary, log.path


def format_summary(summary: dict) -> str:
    lines = [f"observation-run {summary['mode']}: {summary['status']} in {summary['duration_s']} s",
             f"log: {summary['log']}", ""]
    for s in summary["steps"]:
        note = s["reason"] if s["status"] not in ("ok",) and s["reason"] else ""
        if s["warnings"]:
            note = "; ".join(s["warnings"])
        lines.append(f"  {s['step']:<20} {s['status']:<9} {s['duration_s']:>7.3f} s  {note}".rstrip())
    return "\n".join(lines)


ROOT_MARKERS = ("corpus/", "scripts/privacy_audit.py")


def missing_root_markers(root: Path) -> list[str]:
    """The project markers absent from ``root``. Reads only; creates nothing."""
    root = Path(root)
    missing = []
    if not (root / "corpus").is_dir():
        missing.append("corpus/")
    if not (root / "scripts" / "privacy_audit.py").is_file():
        missing.append("scripts/privacy_audit.py")
    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the whole observation pipeline (no model, no network).")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="read-only: verify the analysis, audit, validate the artifacts; writes only the log")
    mode.add_argument("--force", action="store_true", help="rerun the analysis and regenerate the artifacts")
    parser.add_argument("--details", action="store_true",
                        help="SENSITIVE: print exception messages and audit details to stderr; never logged")
    for name in ("corpus", "inventory", "analysis-dir", "manual-dir", "artifacts-dir", "docs-dir", "log-dir"):
        parser.add_argument(f"--{name}", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    # Checked before anything is created: an invalid root gets no log directory or file.
    missing = missing_root_markers(args.root)
    if missing:
        parser.error(
            f"{args.root} is not the project root: missing {', '.join(missing)}. "
            "Run observation-run from the repository root, or pass --root PATH_TO_THE_REPOSITORY."
        )
    paths = Paths.from_root(args.root, corpus=args.corpus, inventory=args.inventory, analysis=args.analysis_dir,
                            manual=args.manual_dir, artifacts=args.artifacts_dir, docs=args.docs_dir,
                            logs=args.log_dir)
    code, summary, _ = run(paths, check=args.check, force=args.force, details=args.details)
    print(format_summary(summary))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
