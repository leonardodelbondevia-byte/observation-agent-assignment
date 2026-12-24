"""Publication guards: original mailbox names and reviewed terms never reach a published surface."""
import csv
import json
import re
from pathlib import Path

import pytest

from observation_agent import commercial_ids
from observation_agent import privacy_guard as pg
from observation_agent.analysis import opportunities as op
from observation_agent.corpus_paths import MailboxMap, is_pseudonym
from observation_agent.dashboard import data as dash
from observation_agent.run import RunLog

ROOT = Path(__file__).resolve().parent.parent
ORIGINALS = ("romeo-r", "sierra-s2")  # fictitious mailbox directory names
FAKE_TERM = "zorblax"                 # fictitious reviewed term for the unit tests
FAKE_HASHES = frozenset({pg.term_hash(FAKE_TERM)})


# --- guard rules -----------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "romeo-r/inbox/1.", "ROMEO-R", "Romeo_R", "romeo r", "path sierra-s2/sent", "x-origin: SIERRA-S2",
])
def test_original_mailbox_names_are_found_in_any_form(text):
    assert pg.Guard(ORIGINALS).findings(text) == [pg.ORIGINAL_MAILBOX_RULE]


@pytest.mark.parametrize("text", ["romeo-rx", "xromeo-r", "mailbox_01/inbox/1.", "romeo", "sierra-s"])
def test_longer_or_partial_words_do_not_match(text):
    assert pg.Guard(ORIGINALS).findings(text) == []


def test_reviewed_terms_are_found_by_hash_only():
    assert pg.reviewed_term_found("sent to Zorblax Ltd.", FAKE_HASHES)
    assert pg.reviewed_term_found("zorblax_oil_1_2", FAKE_HASHES)
    assert not pg.reviewed_term_found("zorblaxes", FAKE_HASHES)
    assert pg.mask_reviewed_terms("Zorblax and zorblax", FAKE_HASHES) == "[withheld] and [withheld]"


def test_guard_repr_never_shows_the_names():
    assert all(n not in repr(pg.Guard(ORIGINALS)) for n in ORIGINALS)


def test_the_register_holds_hashes_and_no_term_it_withholds():
    for entry in pg.REVIEWED_TERMS:
        assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        for value in entry.values():
            assert not pg.reviewed_term_found(value), entry["id"]


def test_mask_published_withholds_spans_and_keeps_their_place():
    items = [{"path": "mailbox_01/a", "message_id": "<1@x>", "value": {"source_entity": "Zorblax Oil Company"},
              "evidence": [{"field": "body", "start": 10, "end": 30, "text": "sent to Zorblax Oil", "role": "s"},
                           {"field": "body", "start": 40, "end": 50, "text": "harmless", "role": "t"}]}]
    masked, counts = pg.mask_published(items, FAKE_HASHES)
    span = masked[0]["evidence"][0]
    assert span == {"field": "body", "start": 10, "end": 30, "text": None, "role": "s",
                    "text_status": "withheld_privacy"}
    assert list(span) == ["field", "start", "end", "text", "role", "text_status"]
    assert masked[0]["evidence"][1]["text"] == "harmless"
    assert masked[0]["value"]["source_entity"] == "[withheld] Oil Company"
    assert counts == {"spans_withheld": 1, "strings_masked": 1}
    assert items[0]["evidence"][0]["text"] == "sent to Zorblax Oil"  # the input is not modified


# --- production gates ------------------------------------------------------------------

def names_with_guard():
    return {"firsts": set(), "lasts": set(), "pairs": set(), "guard": pg.Guard(ORIGINALS)}


def test_privacy_findings_block_original_names_on_every_surface():
    block, _ = op.privacy_findings("see romeo-r folder", names_with_guard())
    assert pg.ORIGINAL_MAILBOX_RULE in block


def test_privacy_findings_block_the_registered_term_without_a_guard(monkeypatch):
    monkeypatch.setattr(pg, "REVIEWED_HASHES", FAKE_HASHES)
    monkeypatch.setattr(pg.reviewed_term_found, "__defaults__", (FAKE_HASHES,))
    block, _ = op.privacy_findings("contract sent to Zorblax", {"firsts": set(), "lasts": set(), "pairs": set()})
    assert pg.REVIEWED_TERM_RULE in block


def test_the_opportunity_gate_checks_identifier_fields_with_the_guard():
    names = names_with_guard()
    op.privacy_gate({"opportunities": [{"path": "mailbox_01/inbox/1.", "case_id": "c1"}]}, names)
    with pytest.raises(op.OpportunityError) as info:
        op.privacy_gate({"opportunities": [{"path": "romeo-r/inbox/1."}]}, names)
    assert "romeo" not in str(info.value).lower()
    with pytest.raises(op.OpportunityError):
        op.privacy_gate({"evidence": [{"quote": {"text": "from sierra-s2"}}]}, names)


def test_the_dashboard_gate_checks_identifier_fields_with_the_guard():
    names = names_with_guard()
    dash.privacy_gate({"path": "mailbox_02/sent/3.", "mailbox": "mailbox_02"}, names)
    for bad in ({"path": "sierra-s2/sent/3."}, {"mailbox": "ROMEO-R"}, {"mailboxes": ["romeo_r"]}):
        with pytest.raises(dash.DashboardError) as info:
            dash.privacy_gate(bad, names)
        assert all(n not in str(info.value).lower() for n in ORIGINALS)


def test_a_quote_with_the_registered_term_is_withheld(tmp_path, monkeypatch):
    monkeypatch.setattr(pg.reviewed_term_found, "__defaults__", (FAKE_HASHES,))
    corpus = tmp_path / "corpus"
    (corpus / "box").mkdir(parents=True)
    text = "The contract went to Zorblax Oil on Monday"
    (corpus / "box" / "1.").write_bytes(b"Message-ID: <m1@x>\r\nSubject: x\r\n\r\n" + text.encode())
    sources = op.Sources(corpus, [{"path": "mailbox_01/1.", "message_id": "<m1@x>", "own_text": text, "subject": "x"}])
    names = {"firsts": set(), "lasts": set(), "pairs": set(), "guard": pg.Guard(["box"])}
    quote, status = op.make_quote(sources, names, "mailbox_01/1.", "own_text", 0, len(text), text, False)
    assert quote is None and status == "withheld_privacy"


# --- run log ---------------------------------------------------------------------------

def test_the_run_log_never_writes_an_original_name(tmp_path):
    corpus = tmp_path / "corpus"
    for name in ORIGINALS:
        (corpus / name).mkdir(parents=True)
    log = RunLog(tmp_path / "logs", "r1", corpus)
    log.write({"event": "step", "step": "ingest", "status": "error", "reason": "failed on romeo-r/inbox/1.",
               "warnings": ["see SIERRA-S2"]})
    log.write({"event": "step", "step": "ingest", "status": "ok", "metrics": {"path": "mailbox_01/inbox/1."}})
    text = log.path.read_text(encoding="utf-8").lower()
    assert all(n not in text and n.replace("-", "_") not in text for n in ORIGINALS)
    first, second = map(json.loads, log.path.read_text(encoding="utf-8").splitlines())
    assert first["reason"] == "record withheld by the publication guard"
    assert second["metrics"]["path"] == "mailbox_01/inbox/1."


# --- the real manual files and register -------------------------------------------------------

def manual_rows(name):
    return list(csv.DictReader(open(ROOT / "data" / "manual" / name, encoding="utf-8", newline="")))


def test_manual_source_paths_are_public_and_resolve_in_the_corpus():
    corpus = ROOT / "corpus"
    mapping = MailboxMap.from_corpus(corpus)
    count = 0
    for row in manual_rows("opportunity_evidence.csv"):
        for token in filter(None, (p.strip() for p in row["source_paths"].split(";"))):
            assert is_pseudonym(token.split("/")[0])
            assert mapping.real_file(corpus, token).is_file()
            count += 1
    assert count == 42


def test_manual_files_hold_no_original_name_and_no_reviewed_term():
    guard = pg.Guard(MailboxMap.from_corpus(ROOT / "corpus").original_ids())
    for name in ("opportunity_evidence.csv", "opportunity_groups.csv", "effort_assumptions.csv"):
        assert guard.findings((ROOT / "data" / "manual" / name).read_text(encoding="utf-8")) == [], name


def local_case_id(public_id: str) -> str:
    """The local reviewer case id behind a public one: built in memory from the local manual
    file, so that no meter number of a case id is written in this file."""
    rows = manual_rows("opportunity_evidence.csv")
    table = commercial_ids.public_case_ids((r["case_id"], r["case_name"]) for r in rows)
    (case_id,) = [r["case_id"] for r in rows if table.get(r["case_id"], r["case_id"]) == public_id]
    return case_id


def test_the_masked_case_joins_its_group():
    evidence = {r["case_id"] for r in manual_rows("opportunity_evidence.csv")}
    groups = {r["case_id"]: r["primary_group"] for r in manual_rows("opportunity_groups.csv")}
    case_id = local_case_id("masked_counterparty_m1_m2")
    assert case_id in evidence
    assert set(groups) == evidence
    assert groups[case_id] == "contract_deal_coverage"


def test_the_registered_hash_matches_one_word_of_the_corpus():
    words = set()
    for file in (ROOT / "corpus").rglob("*"):
        if file.is_file():
            words |= {w.lower() for w in re.findall(r"[A-Za-z]+", file.read_bytes().decode("latin-1"))}
    # Each registered term is one distinct word of the corpus: a hash that matched
    # nothing would withhold nothing, and two terms must not share a hash.
    matched = {pg.term_hash(w) for w in words} & pg.REVIEWED_HASHES
    assert len(pg.REVIEWED_HASHES) == len(pg.REVIEWED_TERMS) == 2
    assert matched == pg.REVIEWED_HASHES
    assert sum(1 for w in words if pg.term_hash(w) in pg.REVIEWED_HASHES) == len(pg.REVIEWED_HASHES)


def test_both_pending_words_are_withheld_in_the_reviewer_text():
    rows = {r["case_id"]: r for r in csv.DictReader(open(ROOT / "data" / "manual" / "opportunity_evidence.csv",
                                                         newline="", encoding="utf-8"))}
    issue = rows[local_case_id("masked_counterparty_m1_m2")]["documented_issue"]
    assert issue.startswith("The [withheld] contract ended")    # rt-2, the word naming the contract
    assert "sent to the counterparty" in issue                  # rt-1, the counterparty word
    assert not pg.reviewed_term_found(issue)
    assert {t["id"]: (t["classification"], t["decision"]) for t in pg.REVIEWED_TERMS} == {
        "rt-1": ("pending_review", "withhold"), "rt-2": ("pending_review", "withhold")}


# --- tests/ hold no real corpus address or name ---------------------------------------------

_ADDRESS = re.compile(r"(?<![\w.'+-])[\w.'+-]+@[\w-]+(?:\.[\w-]+)+")


def test_no_test_file_holds_an_address_of_the_corpus():
    corpus_addresses = set()
    for file in (ROOT / "corpus").rglob("*"):
        if file.is_file():
            corpus_addresses |= {a.lower() for a in _ADDRESS.findall(file.read_bytes().decode("latin-1"))}
    assert len(corpus_addresses) > 1000              # coverage: the corpus was actually read
    found = {f.name: n for f in sorted((ROOT / "tests").glob("*.py"))
             if (n := sum(1 for a in _ADDRESS.findall(f.read_text(encoding="utf-8")) if a.lower() in corpus_addresses))}
    assert found == {}                               # counts only: never the addresses


def test_no_test_file_holds_a_first_and_last_name_of_the_corpus_headers():
    inventory = ROOT / "data" / "cache" / "inventory.jsonl"
    if not inventory.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    records = [r for r in (json.loads(x) for x in inventory.read_text(encoding="utf-8").splitlines() if x.strip())
               if "sha256" in r]
    names = op.publication_names(op.Sources(ROOT / "corpus", records), records)
    pairs = {(a.lower(), b.lower()) for a, b in names["pairs"]}
    assert len(pairs) > 100                          # coverage: the dictionary was built
    found = {f.name: n for f in sorted((ROOT / "tests").glob("*.py"))
             if (n := len(attested_names(f.read_text(encoding="utf-8"), pairs)))}
    assert found == {}


_FIRST_LAST = re.compile(r"\b([A-Z][a-z'-]+)(?: [A-Z]\.?)? ([A-Z][a-z'-]+)\b")   # "First [M] Last"
_LAST_FIRST = re.compile(r"\b([A-Z][a-z'-]+), ([A-Z][a-z'-]+)\b")                # "Last, First"


def attested_names(text: str, pairs: set) -> list[int]:
    """Offsets of names written the way headers write them, in the corpus dictionary."""
    hits = [m.start() for m in _FIRST_LAST.finditer(text) if (m[1].lower(), m[2].lower()) in pairs]
    return hits + [m.start() for m in _LAST_FIRST.finditer(text) if (m[2].lower(), m[1].lower()) in pairs]


def test_the_name_check_reads_both_header_forms():
    pairs = {("jane", "doe")}
    assert len(attested_names("Jane Doe; Jane Q Doe; Doe, Jane", pairs)) == 3
    assert attested_names("Doe Jane; Jane, Doe; Janet Doe", pairs) == []


def test_no_source_or_script_holds_a_reviewed_term():
    for file in sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py")):
        assert not pg.reviewed_term_found(file.read_text(encoding="utf-8")), file.name


# --- every publishable file ---------------------------------------------------------------

LOCAL_ONLY = {"messages.jsonl", "threads.jsonl", "participants.json", "relationships.json", "subjects.json",
              "frequency.json", "process_candidates.json"}
ABSOLUTE = re.compile(r"(/home/|/Users/|/tmp/|/mnt/|[A-Za-z]:\\\\)")


def publishable_files() -> dict[str, list[Path]]:
    """What the repository publishes, by group: never corpus/, data/cache/ or the local-only outputs."""
    groups = {
        "code": sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py")),
        "static": sorted((ROOT / "src" / "observation_agent" / "dashboard" / "static").iterdir()),
        "tests": sorted((ROOT / "tests").glob("*.py")),
        "docs": [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))],
        "manual": sorted((ROOT / "data" / "manual").glob("*.csv")),
        "analysis": sorted(p for p in (ROOT / "data" / "analysis").iterdir() if p.name not in LOCAL_ONLY),
        "artifacts": sorted(p for p in (ROOT / "output" / "artifacts").rglob("*") if p.is_file()),
        "logs": sorted((ROOT / "output" / "logs").glob("*.jsonl")),
    }
    return groups


def test_no_publishable_file_holds_an_original_name_a_reviewed_term_or_an_absolute_path():
    guard = pg.Guard(MailboxMap.from_corpus(ROOT / "corpus").original_ids())
    groups = publishable_files()
    # Coverage first: an empty group would let the scan pass on nothing.
    assert {name: len(files) for name, files in groups.items() if not files} == {}
    assert len(groups["analysis"]) == 10 and len(groups["artifacts"]) == 18
    findings = {}
    for files in groups.values():
        for path in files:
            text = path.read_text(encoding="utf-8")
            rules = guard.findings(text) + (["absolute_path"] if ABSOLUTE.search(text) and path.suffix != ".py" else [])
            if rules:
                findings[str(path.relative_to(ROOT))] = rules
    assert findings == {}
