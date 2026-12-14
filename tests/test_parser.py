from pathlib import Path

import pytest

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
        "Lisa Csikos <lisa@example.com>, daren@example.com"
    )
    assert result == ["lisa@example.com", "daren@example.com"]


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
        "From: \tPena, Matt\nSubject: old\n\nquoted text"
    )
    assert split_own_text(body) == "Thanks, done."

    forwarded = (
        "FYI\n---------------------- Forwarded by Daren J Farmer/HOU/ECT "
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


@pytest.mark.skipif(not CORPUS.is_dir(), reason="corpus not present")
def test_parse_real_email():
    result = parse_email(CORPUS / "farmer-d/logistics/611.")

    assert result["subject"] == "Out of the Office"
    assert result["from"] == ["brenda.herod@enron.com"]
    assert "lisa.csikos@enron.com" in result["to"]
    assert result["date"] is not None
    assert "Texas Operations" in result["body"]
    assert len(result["sha256"]) == 64
