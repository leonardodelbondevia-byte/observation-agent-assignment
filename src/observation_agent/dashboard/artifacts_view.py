"""The generated artifacts, as the dashboard lists and serves them.

Validation is not repeated here: the status comes from
artifacts.cli.validate_written, the function behind ``observation-artifacts
--validate``. This module only decides what may be shown:

- only documents listed in output/artifacts/manifest.json are listed;
- the bytes of each document are read once, at start, and kept only when
  their SHA-256 matches the manifest; those bytes are what is served;
- content is served only when validate_written reports ``valid``;
- each document passes the dashboard's privacy gate before it is served.
  Message-IDs cited by the opportunity's own evidence package are split
  into ``message_id`` segments (an identifier field, as everywhere in the
  dashboard); everything else stays text and is checked in full, so any
  other address withholds the document;
- a URL never reaches the file system: documents are looked up by
  (opportunity id, file name) in what was loaded at start.

Unlisted files are reported by count only: their names are not trusted text.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable

from observation_agent.artifacts.render import ARTIFACT_FILES

MANIFEST = "manifest.json"
PACKAGE = "evidence_package.json"
DOC_KINDS = {file: kind for kind, file in ARTIFACT_FILES.items()}
_OPPORTUNITY = re.compile(r"^op-[0-9a-f]{12}$")
_MESSAGE_ID = re.compile(r"<[^<>\s]+@[^<>\s]+>")
WITHHELD = "[withheld by the privacy check]"
LIMITATIONS = [
    "Artifacts are proposed drafts generated without a model from the evidence packages. They are not existing "
    "procedures: they name no owner, set no deadline and validate no saving.",
    "Content is checked when the dashboard starts: only bytes whose SHA-256 matches the manifest are served, and "
    "only while the artifact validation reports valid. Restart the dashboard after regenerating the artifacts.",
    "Evidence packages and traces are validation data. They are listed with their integrity, not opened here.",
    "The privacy check is partial: it uses the names in the corpus headers and does not detect names that "
    "appear only in bodies, nicknames or lone surnames.",
]
STATUS_TEXT = {
    "available": "Validated and served.",
    "missing": "Listed in the manifest but not on disk.",
    "hash_mismatch": "The file on disk differs from its manifest hash; its content is not served.",
    "validation_failed": "The artifact validation did not pass; no content is served until it does.",
    "withheld_privacy": "The content tripped the dashboard's privacy check; it is not served.",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def segments(line: str, allowed_ids: set[str]) -> list[dict]:
    """A line split into text and the Message-IDs its package cites; any other
    address-like text stays in a text segment, where the privacy gate sees it."""
    out, pos = [], 0
    for m in _MESSAGE_ID.finditer(line):
        if m.group(0) not in allowed_ids:
            continue
        if m.start() > pos:
            out.append({"text": line[pos:m.start()]})
        out.append({"message_id": m.group(0)})
        pos = m.end()
    if pos < len(line):
        out.append({"text": line[pos:]})
    return out


class ArtifactsView:
    def __init__(self, artifacts_dir: Path, opportunity_names: dict[str, str],
                 validate: Callable[[], dict], passes_privacy: Callable[[object], bool]):
        self.dir = Path(artifacts_dir)
        self.names = opportunity_names
        self.passes_privacy = passes_privacy
        self.documents: dict[tuple[str, str], dict] = {}
        self.content: dict[tuple[str, str], list[list[dict]]] = {}
        self.packages: list[dict] = []
        manifest_path = self.dir / MANIFEST
        self.available = manifest_path.is_file() and not manifest_path.is_symlink()
        if not self.available:
            self.manifest, self.validation = {"outputs": {}}, {"status": "unavailable", "errors": [], "checks": {}}
            self.on_disk = set()
            return
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.validation = validate()
        self.on_disk = {p.relative_to(self.dir).as_posix() for p in self.dir.rglob("*")
                        if p.is_file() and not p.is_symlink()}
        outputs = self.manifest.get("outputs", {})
        snapshot = {rel: self._read(rel, digest) for rel, digest in outputs.items()}
        cited = {}
        for rel, (data, integrity) in snapshot.items():
            op_id, _, file = rel.partition("/")
            if file == PACKAGE and _OPPORTUNITY.match(op_id):
                self.packages.append({"opportunity_id": op_id, "file": file, "integrity": integrity})
                if integrity == "match":
                    cited[op_id] = {c["message_id"] for c in json.loads(data).get("citations", [])
                                    if c.get("message_id")}
        for rel, (data, integrity) in sorted(snapshot.items()):
            op_id, _, file = rel.partition("/")
            if file not in DOC_KINDS or not _OPPORTUNITY.match(op_id):
                continue
            status = {"missing": "missing", "mismatch": "hash_mismatch"}.get(integrity)
            lines = None
            if status is None and self.validation.get("status") != "valid":
                status = "validation_failed"
            if status is None:
                lines = [segments(line, cited.get(op_id, set())) for line in data.decode("utf-8").splitlines()]
                status = "available" if self.passes_privacy({"lines": lines}) else "withheld_privacy"
            if status == "available":
                self.content[(op_id, file)] = lines
            self.documents[(op_id, file)] = {
                "opportunity_id": op_id, "opportunity_name": self.names.get(op_id), "kind": DOC_KINDS[file],
                "file": file, "sha256": outputs[rel], "integrity": integrity, "status": status,
                "status_text": STATUS_TEXT[status], "lines": len(lines) if status == "available" else None,
                "href": f"/api/artifact/{op_id}/{file}" if status == "available" else None,
            }

    def _read(self, rel: str, digest: str) -> tuple[bytes | None, str]:
        path = self.dir / rel
        if not path.is_file() or path.is_symlink():
            return None, "missing"
        data = path.read_bytes()
        return data, ("match" if _sha256(data) == digest else "mismatch")

    def _errors(self) -> list[str]:
        return [e if self.passes_privacy({"error": e}) else WITHHELD for e in self.validation.get("errors", [])]

    def summary(self) -> dict:
        listed = set(self.manifest.get("outputs", {})) | {MANIFEST}
        return {
            "available": self.available,
            "validation": {"status": self.validation.get("status"), "errors": self._errors(),
                           "checks": self.validation.get("checks", {}), "source": "observation-artifacts --validate"},
            "documents": [self.documents[k] for k in sorted(self.documents)],
            "packages": sorted(self.packages, key=lambda p: p["opportunity_id"]),
            "files_listed": len(listed),
            "files_on_disk": len(self.on_disk),
            "missing_files": sorted(rel for rel in self.manifest.get("outputs", {}) if rel not in self.on_disk),
            "hash_mismatches": sorted(f"{d['opportunity_id']}/{d['file']}" for d in self.documents.values()
                                      if d["integrity"] == "mismatch")
                               + sorted(f"{p['opportunity_id']}/{p['file']}" for p in self.packages
                                        if p["integrity"] == "mismatch"),
            "unlisted_files": len(self.on_disk - listed),
            "status_text": STATUS_TEXT,
            "limitations": LIMITATIONS,
        }

    def document(self, opportunity_id: str, file: str) -> dict | None:
        """One served document, or None (the caller answers 404)."""
        key = (opportunity_id, file)
        if key not in self.content:
            return None
        meta = self.documents[key]
        return {**{k: meta[k] for k in ("opportunity_id", "opportunity_name", "kind", "file", "sha256", "status")},
                "validation": self.validation.get("status"), "lines": self.content[key]}

    def served(self):
        return sorted(self.content)
