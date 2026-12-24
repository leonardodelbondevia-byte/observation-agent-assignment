"""Public mailbox identifiers: deterministic, order preserving, never reversible from outputs."""
import pytest

from observation_agent.corpus_paths import CorpusPathError, MailboxMap, is_pseudonym

NAMES = ["delta-q", "alpha-x", "charlie-z", "bravo-y"]  # fictitious directory names


def make_corpus(tmp_path, names=NAMES):
    corpus = tmp_path / "corpus"
    for name in names:
        (corpus / name / "inbox").mkdir(parents=True)
        (corpus / name / "inbox" / "1.").write_bytes(b"x")
    return corpus


def test_pseudonyms_follow_the_sorted_order_of_the_original_names():
    m = MailboxMap(NAMES)
    assert m.pseudonyms == ("mailbox_01", "mailbox_02", "mailbox_03", "mailbox_04")
    assert [m.public_path(f"{n}/inbox/1.") for n in sorted(NAMES)] == [
        "mailbox_01/inbox/1.", "mailbox_02/inbox/1.", "mailbox_03/inbox/1.", "mailbox_04/inbox/1."]


def test_mapping_is_deterministic_whatever_the_listing_order():
    assert MailboxMap(NAMES).public_path("charlie-z/a") == MailboxMap(reversed(NAMES)).public_path("charlie-z/a")


def test_sorting_public_paths_reproduces_the_order_of_original_paths():
    m = MailboxMap(NAMES)
    originals = sorted(f"{n}/{folder}/{i}." for n in NAMES for folder in ("inbox", "sent") for i in (1, 10, 2))
    assert [m.public_path(p) for p in originals] == sorted(m.public_path(p) for p in originals)


def test_round_trip_through_the_corpus(tmp_path):
    corpus = make_corpus(tmp_path)
    m = MailboxMap.from_corpus(corpus)
    for name in NAMES:
        public = m.public_path(f"{name}/inbox/1.")
        assert m.real_file(corpus, public) == corpus / name / "inbox" / "1."


@pytest.mark.parametrize("bad", [
    "alpha-x/inbox/1.",          # original name
    "mailbox_09/inbox/1.",       # unknown pseudonym
    "mailbox_01",                # no file part
    "mailbox_01/",               # empty segment
    "mailbox_01//1.",
    "mailbox_01/../alpha-x/1.",  # traversal
    "mailbox_01/./1.",
    "/mailbox_01/inbox/1.",      # absolute
    "mailbox_01\\inbox\\1.",     # backslash
    "",
])
def test_real_file_refuses_anything_but_a_public_path(tmp_path, bad):
    corpus = make_corpus(tmp_path)
    with pytest.raises(CorpusPathError):
        MailboxMap.from_corpus(corpus).real_file(corpus, bad)


def test_public_path_refuses_files_outside_known_mailboxes():
    m = MailboxMap(NAMES)
    for bad in ("unknown/inbox/1.", "alpha-x", "alpha-x/"):
        with pytest.raises(CorpusPathError):
            m.public_path(bad)


def test_errors_and_repr_never_show_an_original_name(tmp_path):
    corpus = make_corpus(tmp_path)
    m = MailboxMap.from_corpus(corpus)
    texts = [repr(m), str(m)]
    for bad in ("alpha-x/inbox/1.", "mailbox_01/../bravo-y/inbox/1."):
        with pytest.raises(CorpusPathError) as info:
            m.real_file(corpus, bad)
        texts.append(str(info.value))
    with pytest.raises(CorpusPathError) as info:
        m.public_path("unknown/inbox/1.")
    texts.append(str(info.value))
    for text in texts:
        for name in NAMES:
            assert name not in text


def test_layouts_that_cannot_keep_the_order_are_refused():
    with pytest.raises(CorpusPathError):
        MailboxMap(["ab", "ab-c"])  # "ab-c/x" sorts before "ab/x"
    with pytest.raises(CorpusPathError):
        MailboxMap([])
    with pytest.raises(CorpusPathError):
        MailboxMap([f"box{i:03d}" for i in range(100)])
    with pytest.raises(CorpusPathError):
        MailboxMap(["mailbox_02", "zeta"])  # a public name in the wrong position


def test_a_corpus_already_using_public_names_maps_to_itself():
    m = MailboxMap(["mailbox_01", "mailbox_02"])
    assert m.public_path("mailbox_02/inbox/1.") == "mailbox_02/inbox/1."


def test_a_loose_file_at_the_corpus_root_is_refused(tmp_path):
    corpus = make_corpus(tmp_path)
    (corpus / "loose.txt").write_bytes(b"x")
    with pytest.raises(CorpusPathError):
        MailboxMap.from_corpus(corpus)


def test_is_pseudonym():
    assert is_pseudonym("mailbox_01")
    assert not is_pseudonym("mailbox_1")
    assert not is_pseudonym("alpha-x")
