"""Every read of a raw corpus file goes through MailboxMap.real_file().

Runtime checks on the three readers (opportunities.Sources, the artifact
fingerprint, the dashboard's raw_file_check through Sources.file) and a static
check that no other module builds a path into the corpus.
"""
import ast
from pathlib import Path

import pytest

from observation_agent import corpus_paths
from observation_agent.analysis import opportunities as op
from observation_agent.artifacts import cli as artifacts_cli
from observation_agent.corpus_paths import MailboxMap

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "observation_agent"
ORIGINALS = ("oscar-o", "papa-p")  # fictitious mailbox directory names
MID = "<m1@example.com>"


def make_corpus(tmp_path):
    corpus = tmp_path / "corpus"
    for name in ORIGINALS:
        (corpus / name / "inbox").mkdir(parents=True)
        (corpus / name / "inbox" / "1.").write_bytes(
            f"Message-ID: {MID}\r\nSubject: x\r\n\r\nbody of {name}\r\n".encode())
    (tmp_path / "outside.txt").write_bytes(b"Message-ID: <outside@x>\r\n\r\nsecret\r\n")
    return corpus


def sources(corpus, paths=("mailbox_01/inbox/1.", "mailbox_02/inbox/1.")):
    return op.Sources(corpus, [{"path": p, "message_id": MID, "own_text": "", "subject": "x"} for p in paths])


@pytest.fixture
def spy(monkeypatch):
    calls = []
    real = MailboxMap.real_file

    def wrapped(self, corpus_dir, public_path):
        result = real(self, corpus_dir, public_path)
        calls.append((public_path, result))
        return result

    monkeypatch.setattr(MailboxMap, "real_file", wrapped)
    return calls


# --- valid public paths resolve ------------------------------------------------

def test_valid_public_paths_resolve_to_the_right_file(tmp_path, spy):
    corpus = make_corpus(tmp_path)
    s = sources(corpus)
    assert b"body of oscar-o" in s.raw("mailbox_01/inbox/1.")
    assert b"body of papa-p" in s.raw("mailbox_02/inbox/1.")
    assert s.check_message_id("mailbox_02/inbox/1.", MID) == "match"
    assert [p for p, _ in spy] == ["mailbox_01/inbox/1.", "mailbox_02/inbox/1."]


# --- everything else is refused, without echoing it -------------------------------

def bad_paths(tmp_path):
    corpus = tmp_path / "corpus"
    return [
        "oscar-o/inbox/1.",                         # original path
        "papa-p/inbox/1.",
        "mailbox_01/../papa-p/inbox/1.",            # traversal
        "mailbox_01/inbox/../../../outside.txt",
        "../outside.txt",
        str(corpus / "oscar-o" / "inbox" / "1."),   # absolute, original
        str(tmp_path / "outside.txt"),              # absolute, arbitrary
        "/etc/passwd",
        "mailbox_07/inbox/1.",                      # unknown pseudonym
        "unknown/inbox/1.",
        "mailbox_01",
        "",
    ]


def test_sources_refuse_original_absolute_traversal_and_unknown_paths(tmp_path):
    corpus = make_corpus(tmp_path)
    s = sources(corpus)
    for bad in bad_paths(tmp_path):
        assert s.file(bad) is None, bad
        with pytest.raises(op.OpportunityError) as info:
            s.raw(bad)
        message = str(info.value)
        for name in ORIGINALS:
            assert name not in message
        assert str(tmp_path) not in message
        assert "outside" not in message and "passwd" not in message


def test_a_missing_file_under_a_public_path_names_the_public_path_only(tmp_path):
    corpus = make_corpus(tmp_path)
    with pytest.raises(op.OpportunityError) as info:
        sources(corpus).raw("mailbox_01/inbox/99.")
    assert "mailbox_01/inbox/99." in str(info.value)
    for name in ORIGINALS:
        assert name not in str(info.value)


def test_no_fallback_reads_the_file_when_the_resolver_refuses(tmp_path, monkeypatch):
    corpus = make_corpus(tmp_path)
    read = []
    original_read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: read.append(self) or original_read(self))
    s = sources(corpus)
    for bad in bad_paths(tmp_path):
        with pytest.raises(op.OpportunityError):
            s.raw(bad)
    assert read == []


def test_the_artifact_fingerprint_resolves_through_the_resolver(tmp_path, spy):
    corpus = make_corpus(tmp_path)
    inventory = tmp_path / "inventory.jsonl"
    inventory.write_text("{}\n", encoding="utf-8")
    packages = [{"citations": [{"path": "mailbox_02/inbox/1."}, {"path": "oscar-o/inbox/1."},
                               {"path": "mailbox_01/../papa-p/inbox/1."}]}]
    parts = artifacts_cli.fingerprint({"hashes": {}}, packages, inventory, corpus)
    raw = parts["cited_raw_files"]
    assert raw["mailbox_02/inbox/1."] is not None
    # Refused paths are recorded as missing, never read.
    assert raw["oscar-o/inbox/1."] is None
    assert raw["mailbox_01/../papa-p/inbox/1."] is None
    assert [p for p, _ in spy] == ["mailbox_02/inbox/1."]


def test_resolver_errors_never_contain_an_original_name(tmp_path):
    corpus = make_corpus(tmp_path)
    m = MailboxMap.from_corpus(corpus)
    for bad in bad_paths(tmp_path):
        with pytest.raises(corpus_paths.CorpusPathError) as info:
            m.real_file(corpus, bad)
        for name in ORIGINALS:
            assert name not in str(info.value)


# --- static: no other module reaches into the corpus --------------------------------

CORPUS_NAMES = {"corpus", "corpus_dir"}
PATH_METHODS = {"joinpath", "rglob", "glob", "iterdir", "open", "read_bytes", "read_text"}


def _is_corpus(node) -> bool:
    if isinstance(node, ast.Name):
        return node.id in CORPUS_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in CORPUS_NAMES
    return False


def corpus_accesses(text: str) -> list[int]:
    """Lines where code joins onto, lists or reads a variable named corpus/corpus_dir."""
    lines = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and _is_corpus(node.left):
            lines.append(node.lineno)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in PATH_METHODS and _is_corpus(node.func.value)):
            lines.append(node.lineno)
    return lines


def python_sources():
    files = sorted(SRC.rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py"))
    return {f.relative_to(ROOT).as_posix(): f.read_text(encoding="utf-8") for f in files}


def test_the_static_check_detects_a_direct_join():
    assert corpus_accesses("f = corpus / path\n") == [1]
    assert corpus_accesses("f = self.corpus_dir / path\n") == [1]
    assert corpus_accesses("f = corpus.joinpath(p)\n") == [1]
    assert corpus_accesses('"""corpus/ -> data"""\nx = "corpus/"\n') == []


def test_only_the_resolver_and_ingestion_build_paths_into_the_corpus():
    allowed = {"src/observation_agent/corpus_paths.py", "src/observation_agent/ingest.py"}
    offenders = {name: corpus_accesses(text) for name, text in python_sources().items() if name not in allowed}
    assert {name: lines for name, lines in offenders.items() if lines} == {}


def test_ingestion_reads_the_corpus_only_to_build_public_records():
    text = (SRC / "ingest.py").read_text(encoding="utf-8")
    # The one enumeration of the corpus, immediately turned into public paths.
    assert text.count("corpus.rglob(") == 1
    assert "mailboxes.public_path(" in text
    assert '"path": relative' in text and "relative.split(" in text


def test_every_reader_of_raw_files_uses_the_resolver():
    texts = python_sources()
    assert "self.file(path)" in texts["src/observation_agent/analysis/opportunities.py"]
    assert "real_file(self.corpus_dir, path)" in texts["src/observation_agent/analysis/opportunities.py"]
    assert "mailboxes.real_file(corpus, path)" in texts["src/observation_agent/artifacts/cli.py"]
    assert "self.sources.file(path)" in texts["src/observation_agent/dashboard/data.py"]
    for name in ("src/observation_agent/artifacts/validate.py", "src/observation_agent/dashboard/data.py",
                 "scripts/privacy_audit.py"):
        assert "Sources(" in texts[name], name


def test_the_unused_file_parser_is_never_called():
    # parser.parse_email(path) reads any path; nothing may use it to reach the corpus.
    callers = {name for name, text in python_sources().items()
               if "parse_email(" in text and name != "src/observation_agent/parser.py"}
    assert callers == set()
