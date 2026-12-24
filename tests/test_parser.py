import re
from pathlib import Path

import pytest

from observation_agent.corpus_paths import MailboxMap
from observation_agent.parser import (
    extract_addresses,
    parse_date,
    parse_date_fields,
    parse_email,
    split_own_text,
)

CORPUS = Path(__file__).resolve().parent.parent / "corpus"


def test_extract_addresses():
    result = extract_addresses(
        "Jordan Sample <jordan@example.com>, casey@example.org"
    )
    assert result == ["jordan@example.com", "casey@example.org"]


def test_parse_invalid_date():
    assert parse_date("not a date") is None


def test_date_fields_distinguish_missing_from_invalid():
    assert parse_date_fields(None)["date_status"] == "missing"

    invalid = parse_date_fields("Tues, 32 Febuary 2001 25:61:00")
    assert invalid["date_status"] == "invalid"
    assert invalid["date"] is None
    assert invalid["date_raw"] == "Tues, 32 Febuary 2001 25:61:00"

    ok = parse_date_fields("Tue, 20 Nov 2001 17:48:09 -0800 (PST)")
    assert ok["date_status"] == "ok"
    assert ok["date_utc"] == "2001-11-21T01:48:09+00:00"


def test_split_own_text_drops_quoted_chain():
    body = (
        "Thanks, done.\n\n"
        " -----Original Message-----\n"
        "From: \tTester, Sam\nSubject: old\n\nquoted text"
    )
    assert split_own_text(body) == "Thanks, done."

    forwarded = (
        "FYI\n---------------------- Forwarded by Alex Q Sample/HOU/ECT "
        "on 03/06/2000 ---------------------------\nolder text"
    )
    assert split_own_text(forwarded) == "FYI"
    assert split_own_text("no quote here") == "no quote here"


def test_parse_email_from_bytes(tmp_path):
    path = tmp_path / "1."
    path.write_text(
        "Message-ID: <1@x>\n"
        "From: Alice <Alice@Example.com>\n"
        "To: bob@example.com\n"
        "Subject: Test\n\n"
        "Hello Bob!\n",
        encoding="utf-8",
    )
    result = parse_email(path)

    assert result["from"] == ["alice@example.com"]
    assert result["date_status"] == "missing"
    assert result["body"] == "Hello Bob!"
    assert result["body_chars"] == len("Hello Bob!")


_ADDRESS = re.compile(rb"[\w.'+-]+@[\w-]+(?:\.[\w-]+)+")


def with_test_addresses(raw: bytes) -> bytes:
    """The message with every address replaced, in order of first appearance, by
    personNN@example.com (RFC 2606), so no real address is written in this file."""
    seen: dict[bytes, bytes] = {}

    def swap(m):
        key = m.group().lower()
        seen.setdefault(key, b"person%02d@example.com" % (len(seen) + 1))
        return seen[key]

    return _ADDRESS.sub(swap, raw)


@pytest.mark.skipif(not CORPUS.is_dir(), reason="corpus not present")
def test_parse_real_email(tmp_path):
    # A real message read through the resolver, like every other read of a raw
    # file, then parsed from a copy whose addresses are fictitious.
    raw = MailboxMap.from_corpus(CORPUS).real_file(CORPUS, "mailbox_01/logistics/611.").read_bytes()
    copy = tmp_path / "611."
    copy.write_bytes(with_test_addresses(raw))
    result = parse_email(copy)

    assert result["subject"] == "Out of the Office"
    assert result["from"] == ["person01@example.com"]
    assert "person02@example.com" in result["to"]
    assert len(result["to"]) == 12
    assert all(a.endswith("@example.com") for a in result["from"] + result["to"])
    assert result["date"] is not None
    assert "Texas Operations" in result["body"]
    assert len(result["sha256"]) == 64
