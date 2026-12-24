import pytest

from observation_agent.relations import extract_relations


def test_explicit_deal_replacement_across_subject_and_body():
    email = {
        "subject": "deal 593683",
        "own_text": (
            "This is the deal we made for El Paso last Friday "
            "to replace deal 312341. Julie needs a price added."
        ),
    }

    result = extract_relations(email, "mailbox_01/logistics/2103.")

    assert len(result) == 1
    assert result[0]["relation"] == "replaces"
    assert result[0]["source_entity"] == "593683"
    assert result[0]["target_entity"] == "312341"
    assert result[0]["status"] == "stated"
    # The replacing deal comes from the subject, so the link is inferred.
    assert result[0]["basis"] == "inferred"
    fields = {span["role"]: span["field"] for span in result[0]["evidence"]}
    assert fields == {"source": "subject", "target": "own_text"}


def test_proposed_deal_replacement():
    email = {
        "subject": "Three Rivers Issues",
        "own_text": (
            "Is there another deal to replace deal #401114 "
            "or should this deal be extended into January?"
        ),
    }

    result = extract_relations(email)

    assert len(result) == 1
    assert result[0]["relation"] == "replacement_requested"
    assert result[0]["source_entity"] is None
    assert result[0]["target_entity"] == "401114"
    assert result[0]["status"] == "requested"
    assert result[0]["basis"] == "hypothesis"


def test_expired_deal_replacement_question():
    email = {
        "subject": "Contract Needed at Meter 5952",
        "own_text": (
            "Deal 41737 expired 12/31/99, "
            "is there a new deal to replace it?"
        ),
    }

    result = extract_relations(email)

    assert len(result) == 1
    assert result[0]["relation"] == "replacement_requested"
    assert result[0]["target_entity"] == "41737"
    assert result[0]["status"] == "requested"
    assert result[0]["basis"] == "hypothesis"


def test_no_relation_without_replacement_language():
    email = {
        "subject": "Deal 115495",
        "own_text": "Deal 115495 was at meter 426622.",
    }

    assert extract_relations(email) == []


def test_preserve_source_file():
    email = {
        "subject": "deal 593683",
        "own_text": "Deal 593683 was made to replace deal 312341.",
    }

    result = extract_relations(email, "mailbox_01/logistics/2103.")

    assert result[0]["source_file"] == "mailbox_01/logistics/2103."


def test_contract_replacement_pending_signature():
    email = {
        "subject": (
            "Ravenmoor Oil Company, Meters 098-3907 & 098-6662"
        ),
        "own_text": (
            "The contract covering meters 098-3907 and 098-6662 "
            "executed by Thornbury Enterprises, Ltd. was terminated "
            "effective 2/28/2001. A replacement contract to cover "
            "these points effective 3/1/2001 was subsequently sent "
            "to Ravenmoor Oil Company, Ltd., but Ravenmoor has not yet "
            "executed and returned the replacement contract."
        ),
    }

    result = extract_relations(email, "mailbox_01/logistics/85.")

    contract_relations = [
        item for item in result
        if item.get("entity_type") == "contract"
    ]

    assert len(contract_relations) == 2

    replacement = next(
        item for item in contract_relations
        if item["relation"] == "replaces"
    )

    assert replacement["source_entity"] == "Ravenmoor Oil Company, Ltd."
    assert replacement["target_entity"] == "Thornbury Enterprises, Ltd."
    assert replacement["status"] == "pending_signature"


def test_contract_replacement_does_not_claim_execution():
    email = {
        "subject": "Contract replacement",
        "own_text": (
            "A replacement contract was sent to Ravenmoor Oil Company, Ltd., "
            "but Ravenmoor has not yet executed and returned it."
        ),
    }

    result = extract_relations(email)

    assert not any(
        item.get("entity_type") == "contract"
        and item.get("status") not in ("sent", "pending_signature")
        for item in result
    )


def test_contract_replacement_found_in_forwarded_body():
    email = {
        "subject": "Ravenmoor Oil Company, Ltd.",
        "own_text": "Please read the forwarded email below.",
        "body": (
            "The contract covering meters 098-3907 and 098-6662 "
            "executed by Thornbury Enterprises, Ltd. was terminated "
            "effective 2/28/2001. A replacement contract to cover "
            "these points effective 3/1/2001 was subsequently sent "
            "to Ravenmoor Oil Company, Ltd., but Ravenmoor has not yet "
            "executed and returned the replacement contract."
        ),
    }

    result = extract_relations(email, "mailbox_01/logistics/85.")

    replacement = next(
        item for item in result
        if item.get("entity_type") == "contract"
        and item["relation"] == "replaces"
    )

    assert replacement["source_entity"] == "Ravenmoor Oil Company, Ltd."
    assert replacement["target_entity"] == "Thornbury Enterprises, Ltd."
    assert replacement["status"] == "pending_signature"
    assert {span["field"] for span in replacement["evidence"]} == {"body"}


# --- Evidence classification and failure cases ---------------------------


def _spans_resolve(email, relation):
    """Every evidence span must re-locate exactly in the field it names."""
    for item in relation["evidence"]:
        text = email.get(item["field"]) or ""
        assert text[item["start"]:item["end"]] == item["text"]


def test_question_is_never_promoted_by_a_deal_in_the_subject():
    email = {
        "subject": "Deal 120000",
        "own_text": "Is there another deal to replace deal #401114?",
    }

    result = extract_relations(email)

    assert [item["relation"] for item in result] == ["replacement_requested"]
    assert result[0]["basis"] == "hypothesis"
    assert result[0]["source_entity"] is None


def test_deal_never_replaces_itself():
    email = {
        "subject": "deal 312341",
        "own_text": "This deal was made to replace deal 312341.",
    }

    result = extract_relations(email)

    assert len(result) == 1
    assert result[0]["source_entity"] is None
    assert result[0]["status"] == "source_unresolved"


def test_ambiguous_subject_is_not_guessed():
    email = {
        "subject": "deal 111111 / deal 222222",
        "own_text": "This is the deal to replace deal 333333.",
    }

    result = extract_relations(email)

    assert result[0]["source_entity"] is None
    assert result[0]["status"] == "source_unresolved"


def test_replacement_stated_in_one_sentence_is_observed():
    email = {
        "subject": "",
        "own_text": (
            "Deal 555555 was made to replace deal 444444. "
            "Deal 777777 was made to replace deal 666666."
        ),
    }

    result = extract_relations(email)

    pairs = {(item["source_entity"], item["target_entity"]) for item in result}
    assert pairs == {("555555", "444444"), ("777777", "666666")}
    assert all(item["basis"] == "observed" for item in result)
    for item in result:
        _spans_resolve(email, item)


def test_deal_relations_ignore_quoted_chain():
    email = {
        "subject": "FW: deal 111111",
        "own_text": "",
        "body": (
            "-----Original Message-----\n"
            "This deal was made to replace deal 222222."
        ),
    }

    assert extract_relations(email) == []


def test_contract_link_across_sentences_is_inferred_and_spans_resolve():
    email = {
        "subject": "Ravenmoor",
        "own_text": "See below.",
        "body": (
            "See below.\n"
            "-----Original Message-----\n"
            "The contract covering meters 098-3907 and 098-6662 "
            "executed by Thornbury Enterprises, Ltd. was terminated "
            "effective 2/28/2001. A replacement contract was "
            "subsequently sent to Ravenmoor Oil Company, Ltd., but Ravenmoor "
            "has not yet executed and returned the replacement contract."
        ),
    }

    result = extract_relations(email)

    replacement = next(item for item in result if item["relation"] == "replaces")
    assert replacement["basis"] == "inferred"
    assert {span["role"] for span in replacement["evidence"]} == {
        "source", "target", "status",
    }
    assert all(span["in_quoted_text"] for span in replacement["evidence"])
    for item in result:
        _spans_resolve(email, item)


def test_pending_signature_elsewhere_in_body_is_not_attached():
    email = {
        "subject": "",
        "body": (
            "A replacement contract was sent to Ravenmoor Oil Company, Ltd., "
            "but we are waiting on pricing."
            + " " * 300
            + "Acme has not yet executed and returned its contract."
        ),
    }

    result = extract_relations(email)

    assert result[0]["status"] == "sent"
    assert result[0]["target_entity"] is None
    assert result[0]["basis"] == "observed"


def test_own_text_used_when_body_missing_is_labelled_as_such():
    email = {
        "subject": "",
        "own_text": (
            "A replacement contract was sent to Ravenmoor Oil Company, Ltd., "
            "but it is unsigned."
        ),
    }

    result = extract_relations(email)

    assert result[0]["evidence"][0]["field"] == "own_text"
    _spans_resolve(email, result[0])


@pytest.mark.parametrize("email", [None, "text", ["subject"]])
def test_rejects_non_mapping_email(email):
    with pytest.raises(TypeError, match="mapping"):
        extract_relations(email)


def test_rejects_non_text_field():
    with pytest.raises(TypeError, match="own_text"):
        extract_relations({"subject": "", "own_text": 42})


def test_question_after_a_leading_clause_without_question_mark():
    # The wording of mailbox_01/logistics/838.: no "?", and the question
    # follows "If so,". It must not become a replacement that happened.
    email = {
        "subject": "1/2000 Meter 3929 Three Rivers Issues",
        "own_text": (
            "Can you please verify that you made this purchase from Swift?  If so, is there "
            "another deal to replace deal #401114 of should this deal be extended into January."
        ),
    }

    result = extract_relations(email)

    assert len(result) == 1
    assert result[0]["relation"] == "replacement_requested"
    assert result[0]["basis"] == "hypothesis"
    assert result[0]["source_entity"] is None


def test_statement_after_a_leading_clause_stays_observed():
    email = {
        "subject": "Fix",
        "own_text": "As agreed, deal 593683 was made to replace deal 312341.",
    }

    result = extract_relations(email)

    assert [(r["relation"], r["basis"], r["source_entity"]) for r in result] == [
        ("replaces", "observed", "593683")
    ]
