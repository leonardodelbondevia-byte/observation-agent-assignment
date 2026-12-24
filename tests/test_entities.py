import pytest

from observation_agent.entities import extract_email_entities, extract_entities


def test_extract_meter():
    result = extract_entities("HPL Meter #337573 Brown Common Point")

    assert len(result) == 1
    assert result[0]["entity_type"] == "meter"
    assert result[0]["entity_id"] == "337573"


def test_extract_deal():
    result = extract_entities("Deal #929737 was at this meter.")

    assert len(result) == 1
    assert result[0]["entity_type"] == "deal"
    assert result[0]["entity_id"] == "929737"


def test_extract_deal_without_space():
    result = extract_entities("Sale to Sempra-Deal#301311.")

    assert len(result) == 1
    assert result[0]["entity_id"] == "301311"


def test_extract_contract():
    result = extract_entities("Purchase Contract #61160086 tied to Deal #387364.")

    assert len(result) == 2
    assert result[0]["entity_type"] == "contract"
    assert result[0]["entity_id"] == "61160086"
    assert result[1]["entity_type"] == "deal"
    assert result[1]["entity_id"] == "387364"


def test_preserve_source_evidence():
    text = "Deal #929737 was at this meter during April 2000."

    result = extract_entities(text, "mailbox_01/logistics/2017.")

    assert result[0]["source_file"] == "mailbox_01/logistics/2017."
    assert result[0]["evidence"] == "Deal #929737"
    assert result[0]["context"] in text
    assert text[result[0]["start"]:result[0]["end"]] == result[0]["evidence"]


def test_repeated_references_are_preserved():
    result = extract_entities("Deal #929737 expired. Deal #929737 was extended.")

    assert len(result) == 2
    assert all(item["entity_id"] == "929737" for item in result)


def test_ignore_unrelated_numbers():
    result = extract_entities("The volume was 1,075 MMBtu on May 1, 2000.")

    assert result == []


def test_empty_text():
    assert extract_entities("") == []


def test_extract_email_entities_from_subject_and_body():
    email = {
        "subject": "HPL Meter #995708 TEXAS CITY",
        "own_text": "Deal #929737 was at this meter.",
    }

    result = extract_email_entities(email, "mailbox_01/logistics/2017.")

    assert len(result) == 2

    meter = next(item for item in result if item["entity_type"] == "meter")
    deal = next(item for item in result if item["entity_type"] == "deal")

    assert meter["entity_id"] == "995708"
    assert meter["source_field"] == "subject"

    assert deal["entity_id"] == "929737"
    assert deal["source_field"] == "own_text"


def test_extract_email_entities_without_subject():
    email = {
        "subject": "",
        "own_text": "Deal #929737 was extended.",
    }

    result = extract_email_entities(email, "email.txt")

    assert len(result) == 1
    assert result[0]["entity_id"] == "929737"
    assert result[0]["source_field"] == "own_text"


def test_spans_resolve_in_their_named_field():
    email = {
        "subject": "Re: Meter #995708",
        "own_text": "  Deal #929737 and Contract #61160086.",
    }

    for item in extract_email_entities(email, "f"):
        field_text = email[item["source_field"]]
        assert field_text[item["start"]:item["end"]] == item["evidence"]
        assert item["basis"] == "observed"


def test_quoted_chain_is_not_scanned():
    email = {
        "subject": "FW:",
        "own_text": "See below.",
        "body": "See below.\n-----Original Message-----\nDeal #929737",
    }

    assert extract_email_entities(email, "f") == []


def test_unlabelled_short_number_after_label_is_ignored():
    # Deal numbers need at least four digits.
    assert extract_entities("deal 12 and meter 7") == []


def test_rejects_non_text_input():
    with pytest.raises(TypeError, match="str"):
        extract_entities(None)


def test_email_rejects_non_text_field():
    with pytest.raises(TypeError, match="subject"):
        extract_email_entities({"subject": b"Deal #929737"}, "f")
