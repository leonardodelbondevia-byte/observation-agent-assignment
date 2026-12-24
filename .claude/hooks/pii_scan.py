"""Personal and commercial identifiers in new public output.

The rules are the project's own (``privacy_guard``, ``commercial_ids``,
``corpus_paths``), loaded from ``src/`` and not copied. Hooks run outside the
sandbox, so those modules are only executed when they match the accepted
baseline; otherwise a public write is refused until a person accepts them.

The email and phone patterns are the ones of ``analysis/opportunities.py``,
which is too large to load in a hook; a test keeps the two copies equal.

Results are rule names and counts. The matched text is never shown or stored.

    pii_scan.py FILE...     exit status 1 if any file holds a finding
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import integrity  # noqa: E402

EMAIL = re.compile(r"[\w.'+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-.]\d{4}\b")
PUBLIC_DIRS = ("output/", "docs/")
PUBLIC_FILES = frozenset({"NOTES.md"})
ANALYSIS = "data/analysis/"
# In a shell command the target is not always a plain path, so any mention counts.
PUBLIC_MENTION = re.compile(r"(?<![\w-])(output|docs)/|NOTES\.md|data/analysis")


class ScanUnavailable(RuntimeError):
    """The scan cannot be trusted, so the write must be refused."""


def is_public(root: Path, rel: str) -> bool:
    if rel in PUBLIC_FILES or rel.startswith(PUBLIC_DIRS):
        return True
    return rel.startswith(ANALYSIS) and rel not in _ignored_analysis(root)


def _ignored_analysis(root: Path) -> frozenset[str]:
    """Analysis files that .gitignore keeps local are not public."""
    try:
        lines = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    except OSError:
        return frozenset()
    return frozenset(line.strip().lstrip("/") for line in lines if line.strip().lstrip("/").startswith(ANALYSIS))


def _module(root: Path, name: str):
    spec = importlib.util.spec_from_file_location(f"_rules_{name}", root / f"src/observation_agent/{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Scanner:
    def __init__(self, root: Path):
        try:
            baseline = integrity.load_baseline(root)
        except integrity.BaselineError as error:
            raise ScanUnavailable("baseline_invalid") from error
        if baseline is None:
            raise ScanUnavailable("no_accepted_baseline")
        if integrity.privacy_rules_digest(root) != baseline[integrity.PRIVACY_RULES]:
            raise ScanUnavailable("privacy_rules_changed")
        try:
            self._guard = _module(root, "privacy_guard")
            self._commercial = _module(root, "commercial_ids")
            names = _module(root, "corpus_paths").MailboxMap.from_corpus(root / "corpus").original_ids()
            self._mailboxes = self._guard.mailbox_variants(names)
        except Exception as error:  # the original error may name a mailbox
            raise ScanUnavailable("privacy_rules_failed") from None

    def counts(self, text: str) -> Counter:
        found: Counter = Counter()
        for rule, pattern in (("email_address", EMAIL), ("phone_number", PHONE)):
            found.update((rule, match) for match in pattern.findall(text))
        for index, pattern in enumerate(self._mailboxes):
            found[(self._guard.ORIGINAL_MAILBOX_RULE, index)] += len(pattern.findall(text))
        found[(self._guard.REVIEWED_TERM_RULE, 0)] += sum(
            self._guard.term_hash(word) in self._guard.REVIEWED_HASHES for word in re.findall(r"[A-Za-z]+", text))
        masked: Counter = Counter()
        self._commercial.mask_text(text, masked)
        for kind, number in masked.items():
            found[(self._commercial.RULE, kind)] += number
        return +found

    def new_findings(self, after: str, before: str = "") -> list[str]:
        """Rules with more matches after the change than before it."""
        return sorted({rule for rule, _ in self.counts(after) - self.counts(before)})


def _result_of(tool: str, inputs: dict, before: str) -> str:
    """The text of the file once the tool has run."""
    if tool == "Write":
        return str(inputs.get("content") or "")
    if tool == "NotebookEdit":
        return before + "\n" + str(inputs.get("new_source") or "")
    edits = inputs.get("edits") if tool == "MultiEdit" else [inputs]
    text = before
    for edit in edits if isinstance(edits, list) else []:
        old, new = str(edit.get("old_string") or ""), str(edit.get("new_string") or "")
        if old and old in text:
            text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
        else:
            text += "\n" + new
    return text


def edit_findings(root: Path, tool: str, inputs: dict, rel: str) -> list[str]:
    try:
        before = (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        before = ""
    after = _result_of(tool, inputs, before)
    # The file name is published too.
    return Scanner(root).new_findings(f"{rel}\n{after}", before)


def command_findings(root: Path, command: str) -> list[str]:
    return Scanner(root).new_findings(command)


def main(argv: list[str]) -> int:
    try:
        scanner = Scanner(integrity.ROOT)
    except ScanUnavailable as error:
        print(json.dumps({"error": str(error)}))
        return 2
    status = 0
    for index, name in enumerate(argv, 1):
        totals: Counter = Counter()
        for (rule, _), number in scanner.counts(Path(name).read_text(encoding="utf-8", errors="replace")).items():
            totals[rule] += number
        status = status or int(bool(totals))
        print(json.dumps({"file": index, "findings": dict(sorted(totals.items()))}))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
