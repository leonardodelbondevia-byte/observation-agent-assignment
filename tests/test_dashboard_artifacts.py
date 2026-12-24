"""Dashboard, stage 4: the generated artifacts.

Every test works on a copy of output/artifacts in pytest's temporary
directory; the real artifacts are only read. Synthetic personal data
("Jane Doe", ops@example.com, 713-555-0100) is fictitious. Tests that need
the inventory or the artifacts skip without them. No model, no network
beyond 127.0.0.1.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from observation_agent.artifacts import cli as artifacts_cli
from observation_agent.dashboard import data as dash
from observation_agent.dashboard.artifacts_view import ArtifactsView, segments
from observation_agent.dashboard.server import build_server, route

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "output" / "artifacts"
ANALYSIS = ROOT / "data" / "analysis"
MANUAL = ROOT / "data" / "manual"
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
CORPUS = ROOT / "corpus"
NAMES = {"firsts": {"jane"}, "lasts": {"doe"}, "pairs": {("jane", "doe")}}
SYNTHETIC = ("Jane Doe", "ops@example.com", "713-555-0100")
DOC = "op-15ec59d214c4/sop.md"

pytestmark = pytest.mark.skipif(not (ARTIFACTS / "manifest.json").is_file(), reason="no artifacts generated")


def passes(payload) -> bool:
    try:
        dash.privacy_gate(payload, NAMES)
    except dash.DashboardError:
        return False
    return True


def real_validate(directory: Path):
    return lambda: artifacts_cli.validate_written(ANALYSIS, MANUAL, INVENTORY, CORPUS, directory)


@pytest.fixture
def copy(tmp_path) -> Path:
    target = tmp_path / "artifacts"
    shutil.copytree(ARTIFACTS, target)
    return target


def view(directory: Path, validate=None) -> ArtifactsView:
    names = {"op-15ec59d214c4": "a", "op-d0dcaf3a104b": "b", "op-dd59952ffae0": "c"}
    return ArtifactsView(directory, names, validate or (lambda: {"status": "valid", "errors": [], "checks": {}}),
                         passes)


def rewrite_manifest_hash(directory: Path, rel: str) -> None:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    manifest["outputs"][rel] = hashlib.sha256((directory / rel).read_bytes()).hexdigest()
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def all_text(v: ArtifactsView) -> str:
    return json.dumps([v.summary()] + [v.document(*k) for k in v.served()], ensure_ascii=False)


# --- pure --------------------------------------------------------------------------------


def test_segments_split_only_the_cited_message_ids():
    cited = {"<1.JavaMail.u@thyme>"}
    assert segments("see <1.JavaMail.u@thyme> now", cited) == [
        {"text": "see "}, {"message_id": "<1.JavaMail.u@thyme>"}, {"text": " now"}]
    # An uncited address stays text, where the gate sees it.
    assert segments("write <ops@example.com>", cited) == [{"text": "write <ops@example.com>"}]
    assert not passes({"lines": [segments("write <ops@example.com>", cited)]})
    assert segments("", cited) == []


# --- integrity, using copies -----------------------------------------------------------------


def test_intact_copy_serves_every_listed_document_byte_for_byte(copy):
    v = view(copy)
    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    listed_docs = sorted(rel for rel in manifest["outputs"] if rel.endswith(".md"))
    assert sorted(f"{d['opportunity_id']}/{d['file']}" for d in v.summary()["documents"]) == listed_docs
    for op_id, file in v.served():
        lines = v.document(op_id, file)["lines"]
        rebuilt = ["".join(s.get("text", s.get("message_id", "")) for s in line) for line in lines]
        assert rebuilt == (copy / op_id / file).read_text(encoding="utf-8").splitlines()
    s = v.summary()
    assert s["missing_files"] == [] and s["hash_mismatches"] == [] and s["unlisted_files"] == 0
    assert {p["integrity"] for p in s["packages"]} == {"match"}


def test_missing_file_is_reported_and_not_served(copy):
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    (copy / DOC).unlink()
    v = view(copy, real_validate(copy))
    s = v.summary()
    assert s["validation"]["status"] == "rejected" and DOC in s["missing_files"]
    doc = next(d for d in s["documents"] if f"{d['opportunity_id']}/{d['file']}" == DOC)
    assert doc["status"] == "missing" and doc["href"] is None
    # The validator rejected the run, so no other document is served either.
    assert v.served() == []
    assert {d["status"] for d in s["documents"]} == {"missing", "validation_failed"}


def test_extra_file_is_counted_without_its_name_and_blocks_content(copy):
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    extra = copy / "op-15ec59d214c4" / "Jane Doe notes.md"
    extra.write_text("Owner Jane Doe, ops@example.com, 713-555-0100\n", encoding="utf-8")
    v = view(copy, real_validate(copy))
    s = v.summary()
    assert s["unlisted_files"] == 1 and s["validation"]["status"] == "rejected"
    assert v.served() == []
    text = all_text(v)
    assert not any(x in text for x in SYNTHETIC)
    assert "[withheld by the privacy check]" in s["validation"]["errors"]
    with pytest.raises(LookupError):
        route_document(v, "op-15ec59d214c4", "Jane Doe notes.md")


def test_hash_mismatch_is_reported_and_not_served(copy):
    with (copy / DOC).open("a", encoding="utf-8") as f:
        f.write("\nan edit after validation\n")
    v = view(copy)  # even with a validator that says valid, the bytes do not match
    s = v.summary()
    doc = next(d for d in s["documents"] if f"{d['opportunity_id']}/{d['file']}" == DOC)
    assert doc["integrity"] == "mismatch" and doc["status"] == "hash_mismatch" and doc["href"] is None
    assert DOC in s["hash_mismatches"] and ("op-15ec59d214c4", "sop.md") not in v.served()
    assert "an edit after validation" not in all_text(v)


def test_personal_data_in_a_document_is_withheld_even_with_a_matching_hash(copy):
    with (copy / DOC).open("a", encoding="utf-8") as f:
        f.write("\nEscalate to Jane Doe at ops@example.com or 713-555-0100.\n")
    rewrite_manifest_hash(copy, DOC)
    v = view(copy)  # a validator that says valid: the dashboard's own gate must still hold
    doc = next(d for d in v.summary()["documents"] if f"{d['opportunity_id']}/{d['file']}" == DOC)
    assert doc["integrity"] == "match" and doc["status"] == "withheld_privacy" and doc["lines"] is None
    assert ("op-15ec59d214c4", "sop.md") not in v.served()
    assert not any(x in all_text(v) for x in SYNTHETIC)
    if INVENTORY.is_file():
        # The real validator rejects the same file, so the run would not even reach the gate.
        assert artifacts_cli.validate_written(ANALYSIS, MANUAL, INVENTORY, CORPUS, copy)["status"] == "rejected"


def test_an_uncited_address_in_a_document_withholds_it(copy):
    with (copy / DOC).open("a", encoding="utf-8") as f:
        f.write("\nSee <123.JavaMail.someone@elsewhere>.\n")
    rewrite_manifest_hash(copy, DOC)
    v = view(copy)
    assert ("op-15ec59d214c4", "sop.md") not in v.served()


def test_a_symlinked_document_is_never_followed(copy, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_bytes((copy / DOC).read_bytes())
    (copy / DOC).unlink()
    (copy / DOC).symlink_to(outside)
    v = view(copy)
    doc = next(d for d in v.summary()["documents"] if f"{d['opportunity_id']}/{d['file']}" == DOC)
    assert doc["status"] == "missing" and ("op-15ec59d214c4", "sop.md") not in v.served()


def test_no_manifest_means_no_artifacts_not_an_error(tmp_path):
    v = view(tmp_path / "none")
    s = v.summary()
    assert s["available"] is False and s["documents"] == [] and s["validation"]["status"] == "unavailable"


def route_document(v: ArtifactsView, op_id: str, file: str):
    found = v.document(op_id, file)
    if found is None:
        raise LookupError(file)
    return found


# --- real dashboard: reuse of the validator, routes and URL safety ---------------------------------


@pytest.fixture(scope="module")
def board():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    return dash.Dashboard(ROOT)


@pytest.fixture(scope="module")
def server(board):
    srv = build_server(board, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def http(base, path):
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path), timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_status_is_the_artifact_validators_own(board):
    s = route(board, "/api/artifacts")
    expected = artifacts_cli.validate_written(ANALYSIS, MANUAL, INVENTORY, CORPUS, ARTIFACTS)
    assert s["validation"]["status"] == expected["status"] == "valid"
    assert s["validation"]["checks"] == expected["checks"]
    assert s["files_listed"] == s["files_on_disk"] and s["unlisted_files"] == 0
    assert {d["status"] for d in s["documents"]} == {"available"}
    assert s["limitations"]


def test_every_served_document_is_in_the_self_check(board):
    names = [name for name, _ in board.all_responses()]
    assert "artifacts" in names
    assert sum(1 for n in names if n.startswith("artifact op-")) == len(board.artifacts.served()) == 6


@pytest.mark.parametrize("path", [
    "/api/artifact/op-15ec59d214c4/../manifest.json",
    "/api/artifact/op-15ec59d214c4/..%2fmanifest.json",
    "/api/artifact/op-15ec59d214c4/%2e%2e%2f%2e%2e%2fpyproject.toml",
    "/api/artifact/op-15ec59d214c4/evidence_package.json",
    "/api/artifact/op-15ec59d214c4/sop.trace.json",
    "/api/artifact/op-15ec59d214c4/SOP.md",
    "/api/artifact/op-15ec59d214c4/email_template.md",
    "/api/artifact/op-000000000000/sop.md",
    "/api/artifact/op-15ec59d214c4/sop.md/",
    "/api/artifact/op-15ec59d214c4",
    "/api/artifact//etc/passwd",
    "/api/artifact/manifest.json",
])
def test_url_paths_cannot_reach_other_files(server, path):
    status, body = http(server, path)
    assert status == 404 and json.loads(body) == {"error": "not found"}


def test_a_listed_document_is_served_over_http(server):
    status, body = http(server, "/api/artifact/op-15ec59d214c4/sop.md")
    doc = json.loads(body)
    assert status == 200 and doc["kind"] == "sop" and doc["validation"] == "valid" and doc["lines"]
    status, body = http(server, "/api/artifacts")
    assert status == 200 and len(json.loads(body)["documents"]) == 6
