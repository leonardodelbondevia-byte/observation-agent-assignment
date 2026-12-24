"""Generate, validate and cache the operational artifacts.

    python -m observation_agent.artifacts             # generate into output/artifacts/ (skipped when current)
    python -m observation_agent.artifacts --force     # regenerate even when current
    python -m observation_agent.artifacts --validate  # re-check what is on disk; writes nothing

Generation builds every package and artifact in memory and validates all of
them before writing. If any check fails, nothing is written and the exit
status is 1. The cache key is a digest of every input: the analysis outputs
and their manifest, the effort assumptions, the inventory, each cited raw
file, the code of this stage (and of analysis/opportunities.py, whose checks
it reuses) and its configuration. When the key and every output file match
the manifest, nothing is regenerated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from observation_agent.artifacts import package as pkg
from observation_agent.artifacts import render, validate
from observation_agent.artifacts.config import ARTIFACT_CONFIG, SCHEMA_VERSION
from observation_agent.corpus_paths import CorpusPathError, MailboxMap

PACKAGE_DIR = Path(__file__).resolve().parent
CODE_FILES = sorted(PACKAGE_DIR.glob("*.py")) + [PACKAGE_DIR.parent / "analysis" / "opportunities.py",
                                                PACKAGE_DIR.parent / "corpus_paths.py"]
MANIFEST = "manifest.json"


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def code_digest() -> str:
    digest = hashlib.sha256()
    for path in CODE_FILES:
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def fingerprint(inputs: dict, packages: list[dict], inventory: Path, corpus: Path) -> dict:
    cited = sorted({c["path"] for p in packages for c in p["citations"]})
    raw = {}
    try:
        mailboxes = MailboxMap.from_corpus(corpus)
    except CorpusPathError:
        mailboxes = None
    for path in cited:
        try:
            file = mailboxes.real_file(corpus, path) if mailboxes else None
        except CorpusPathError:
            file = None
        raw[path] = _sha256_file(file) if file is not None and file.is_file() else None
    parts = {
        "analysis_and_manual": inputs["hashes"],
        "inventory_sha256": _sha256_file(inventory),
        "cited_raw_files": raw,
        "code": code_digest(),
        "config": ARTIFACT_CONFIG,
    }
    parts["digest"] = hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()
    return parts


def _current(output_dir: Path, digest: str) -> bool:
    path = output_dir / MANIFEST
    if not path.is_file():
        return False
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    if manifest.get("inputs", {}).get("digest") != digest:
        return False
    for rel, sha in manifest.get("outputs", {}).items():
        file = output_dir / rel
        if not file.is_file() or _sha256_file(file) != sha:
            return False
    return True


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def build(inputs: dict, records: list[dict], corpus: Path,
          ctx: validate.Context | None = None) -> tuple[list[dict], list[dict], list, dict]:
    """(selection report, packages, artifacts, validation report), all in memory."""
    report, packages = pkg.build_packages(inputs)
    artifacts = []
    for package in packages:
        for kind in package["selection"]["artifact_kinds"]:
            markdown, trace = render.render(kind, package)
            artifacts.append((package["opportunity"]["opportunity_id"], markdown, trace))
    ctx = ctx or validate.Context(inputs, records, corpus)
    selected = [r["opportunity_id"] for r in report if r["selected"]]
    result = validate.validate_all(packages, artifacts, ctx, expected_ids=selected)
    return report, packages, artifacts, result


def output_files(report: list[dict], packages: list[dict], artifacts: list, result: dict) -> dict[str, str]:
    files = {
        "selection.json": _json({
            "schema_version": SCHEMA_VERSION,
            "selection_rules": ARTIFACT_CONFIG["selection"],
            "opportunities": report,
        }),
        "validation.json": _json({"schema_version": SCHEMA_VERSION, **result}),
    }
    for package in packages:
        files[f"{package['opportunity']['opportunity_id']}/evidence_package.json"] = _json(package)
    for opportunity_id, markdown, trace in artifacts:
        files[f"{opportunity_id}/{trace['artifact']}"] = markdown
        files[f"{opportunity_id}/{trace['artifact'].removesuffix('.md')}.trace.json"] = _json(trace)
    return dict(sorted(files.items()))


def generate(analysis_dir: Path, manual_dir: Path, inventory: Path, corpus: Path, output_dir: Path,
             force: bool = False) -> dict:
    inputs = pkg.load_inputs(analysis_dir, manual_dir)
    report, packages = pkg.build_packages(inputs)
    prints = fingerprint(inputs, packages, inventory, corpus)
    selected = [r["opportunity_id"] for r in report if r["selected"]]
    if not force and _current(output_dir, prints["digest"]):
        return {"status": "up_to_date", "output_dir": str(output_dir), "selected": selected}

    records = validate.read_records(inventory)
    ctx = validate.Context(inputs, records, corpus)
    report, packages, artifacts, result = build(inputs, records, corpus, ctx)
    if result["status"] != "valid":
        return {"status": "rejected", "written": False, "errors": result["errors"]}

    files = output_files(report, packages, artifacts, result)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "inputs": prints,
        "outputs": {rel: hashlib.sha256(text.encode("utf-8")).hexdigest() for rel, text in files.items()},
    }
    manifest_text = _json(manifest)
    # Every file to publish, the manifest included, passes the privacy checks before anything is written.
    publish = {rel: text.encode("utf-8") for rel, text in files.items()} | {MANIFEST: manifest_text.encode("utf-8")}
    privacy_errors = validate.check_published_files(publish, packages, ctx)
    if privacy_errors:
        return {"status": "rejected", "written": False, "errors": privacy_errors}
    previous = {}
    if (output_dir / MANIFEST).is_file():
        try:
            previous = json.loads((output_dir / MANIFEST).read_text(encoding="utf-8")).get("outputs", {})
        except json.JSONDecodeError:
            previous = {}
    for rel in sorted(set(previous) - set(files)):
        stale = (output_dir / rel).resolve()
        if output_dir.resolve() in stale.parents and stale.is_file():
            stale.unlink()
            if not any(stale.parent.iterdir()) and stale.parent != output_dir.resolve():
                stale.parent.rmdir()
    for rel, text in files.items():
        _write(output_dir / rel, text)
    # Written last: an interrupted run never leaves a manifest that claims success.
    _write(output_dir / MANIFEST, manifest_text)
    return {
        "status": "generated",
        "output_dir": str(output_dir),
        "selected": selected,
        "excluded": [{"opportunity_id": r["opportunity_id"], "failed_rules": r["failed_rules"]}
                     for r in report if not r["selected"] and r["rank_tier"] in ARTIFACT_CONFIG["selection"]["rank_tiers"]],
        "artifacts": [f"{oid}/{t['artifact']}" for oid, _, t in artifacts],
        "checks": result["checks"],
        "published_files_privacy_checked": len(publish),
    }


def load_written(output_dir: Path) -> tuple[dict, list[dict], list]:
    """The manifest, packages and artifacts on disk. Raises on a missing file."""
    manifest = json.loads((output_dir / MANIFEST).read_text(encoding="utf-8"))
    packages, artifacts = [], []
    for rel in manifest["outputs"]:
        if rel.endswith("/evidence_package.json"):
            packages.append(json.loads((output_dir / rel).read_text(encoding="utf-8")))
        elif rel.endswith(".trace.json"):
            trace = json.loads((output_dir / rel).read_text(encoding="utf-8"))
            opportunity_id = rel.split("/", 1)[0]
            # Only a known artifact file next to its trace is read; any other name is left to the checks.
            expected = rel.rsplit("/", 1)[1].removesuffix(".trace.json") + ".md"
            if not isinstance(trace, dict) or trace.get("artifact") != expected \
                    or expected not in render.ARTIFACT_FILES.values():
                artifacts.append((opportunity_id, "", {"kind": None, "artifact": None, "segments": []}))
                continue
            markdown = (output_dir / opportunity_id / expected).read_text(encoding="utf-8")
            artifacts.append((opportunity_id, markdown, trace))
    return manifest, packages, artifacts


def validate_written(analysis_dir: Path, manual_dir: Path, inventory: Path, corpus: Path, output_dir: Path) -> dict:
    """Re-check the artifacts on disk against the sources. Writes nothing."""
    errors = []
    if not (output_dir / MANIFEST).is_file():
        return {"status": "rejected", "errors": [f"no {MANIFEST} in {output_dir}"]}
    manifest = json.loads((output_dir / MANIFEST).read_text(encoding="utf-8"))
    listed = set(manifest.get("outputs", {})) | {MANIFEST}
    for file in sorted(p for p in output_dir.rglob("*") if p.is_file()):
        rel = file.relative_to(output_dir).as_posix()
        if rel not in listed:
            errors.append(f"{rel} is not listed in the manifest (unvalidated file)")
        elif rel != MANIFEST and _sha256_file(file) != manifest["outputs"][rel]:
            errors.append(f"{rel} differs from its manifest hash")
    for rel in manifest.get("outputs", {}):
        if not (output_dir / rel).is_file():
            errors.append(f"{rel} is missing")
    if errors:
        return {"status": "rejected", "errors": errors}

    inputs = pkg.load_inputs(analysis_dir, manual_dir)
    report, current_packages = pkg.build_packages(inputs)
    if fingerprint(inputs, current_packages, inventory, corpus)["digest"] != manifest["inputs"]["digest"]:
        errors.append("the inputs changed since the artifacts were generated; regenerate them")
    _, packages, artifacts = load_written(output_dir)
    ctx = validate.Context(inputs, validate.read_records(inventory), corpus)
    selected = [r["opportunity_id"] for r in report if r["selected"]]
    result = validate.validate_all(packages, artifacts, ctx, expected_ids=selected)
    errors += result["errors"]
    on_disk = {rel: (output_dir / rel).read_bytes() for rel in sorted(listed)}
    errors += validate.check_published_files(on_disk, packages, ctx)
    checks = dict(result["checks"], published_files_privacy_checked=len(on_disk))
    return {"status": "valid" if not errors else "rejected", "errors": errors, "checks": checks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate and validate the operational artifacts (no model).")
    parser.add_argument("--analysis-dir", type=Path, default=Path("data/analysis"))
    parser.add_argument("--manual-dir", type=Path, default=Path("data/manual"))
    parser.add_argument("--inventory", type=Path, default=Path("data/cache/inventory.jsonl"))
    parser.add_argument("--corpus", type=Path, default=Path("corpus"))
    parser.add_argument("--output-dir", type=Path, default=Path("output/artifacts"))
    parser.add_argument("--force", action="store_true", help="regenerate even when the outputs are current")
    parser.add_argument("--validate", action="store_true", help="re-check the outputs on disk; writes nothing")
    args = parser.parse_args(argv)
    for path, what in ((args.inventory, "inventory (run observation-ingest first)"),
                       (args.corpus, "corpus directory")):
        if not path.exists():
            parser.error(f"{what} not found: {path}")
    try:
        if args.validate:
            result = validate_written(args.analysis_dir, args.manual_dir, args.inventory, args.corpus,
                                      args.output_dir)
            ok = result["status"] == "valid"
        else:
            result = generate(args.analysis_dir, args.manual_dir, args.inventory, args.corpus, args.output_dir,
                              force=args.force)
            ok = result["status"] in ("generated", "up_to_date")
    except pkg.PackageError as error:
        print(f"artifacts not generated: {error}", file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0 if ok else 1
