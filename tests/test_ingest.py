import json

from observation_agent import ingest as ingest_module
from observation_agent.ingest import OVERSIZED_CHARS, analysis_text, ingest


def write_mail(path, *, sender="alice@example.com", date="Tue, 20 Nov 2001 17:48:09 -0800",
               subject="Test", body="Hello Bob!\n", message_id="<1@x>", folder="Inbox"):
    path.parent.mkdir(parents=True, exist_ok=True)
    date_line = f"Date: {date}\n" if date else ""
    path.write_text(
        f"Message-ID: {message_id}\n"
        f"{date_line}"
        f"From: {sender}\n"
        "To: bob@example.com\n"
        f"Subject: {subject}\n"
        f"X-Folder: {folder}\n\n"
        f"{body}",
        encoding="utf-8",
    )


def read_inventory(output):
    return {
        item["path"]: item
        for item in map(json.loads, output.read_text(encoding="utf-8").splitlines())
    }


def test_ingest_and_incremental_cache(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "one")
    output = tmp_path / "cache" / "inventory.jsonl"

    first = ingest(corpus, output)
    assert first["total_files"] == 1
    assert first["processed"] == 1
    assert first["cache_hits"] == 0
    first_bytes = output.read_bytes()

    second = ingest(corpus, output)
    assert second["processed"] == 0
    assert second["cache_hits"] == 1
    # Re-running against an unchanged corpus rewrites an identical inventory.
    assert output.read_bytes() == first_bytes

    records = read_inventory(output)
    assert list(records) == ["box/one"]
    assert records["box/one"]["subject"] == "Test"
    assert records["box/one"]["mailbox"] == "box"


def test_paths_are_relative_and_portable(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "one")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)

    text = output.read_text(encoding="utf-8")
    assert str(tmp_path) not in text


def test_changed_file_and_parser_version_invalidate_cache(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "one")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)

    write_mail(corpus / "box" / "one", body="Changed\n")
    assert ingest(corpus, output)["processed"] == 1

    monkeypatch.setattr(ingest_module, "PARSER_VERSION", 999)
    assert ingest(corpus, output)["cache_hits"] == 0


def test_byte_identical_copies_are_duplicates(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "a" / "1")
    write_mail(corpus / "b" / "1")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    records = read_inventory(output)
    assert summary["unique_messages"] == 1
    assert summary["duplicate_files"] == 1
    assert records["a/1"]["duplicate"] is False
    assert records["b/1"]["duplicate"] is True
    assert records["b/1"]["duplicate_of"] == "a/1"
    assert records["a/1"]["copies"] == 2


def test_same_message_in_inbox_and_sent_is_one_message(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "inbox" / "1", message_id="<1@x>", folder="Inbox")
    write_mail(corpus / "box" / "sent" / "9", message_id="<2@x>", folder="Sent Items")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    records = read_inventory(output)
    assert summary["unique_messages"] == 1
    assert records["box/sent/9"]["duplicate_of"] == "box/inbox/1"


def test_normalized_content_duplicate_is_detected(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "inbox" / "1", message_id="<1@x>",
               subject="Meter recap", body="Volumes tie.\n\nThanks,\nMike\n")
    write_mail(corpus / "box" / "sent" / "1", message_id="<2@x>",
               subject="RE: Meter recap", body="Volumes   tie.\nThanks,\n  Mike\n\n")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    records = read_inventory(output)
    assert records["box/inbox/1"]["sha256"] != records["box/sent/1"]["sha256"]
    assert summary["unique_messages"] == 1
    assert records["box/sent/1"]["duplicate_of"] == "box/inbox/1"


def test_sha_and_normalized_matches_form_one_group(tmp_path):
    # Regression: a SHA-256-only pass must not overwrite a content-based match.
    corpus = tmp_path / "corpus"
    write_mail(corpus / "a" / "1")
    write_mail(corpus / "b" / "1")  # byte-identical to a/1
    write_mail(corpus / "c" / "1", message_id="<other@x>", body="Hello   Bob!\n\n")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    records = read_inventory(output)
    assert summary["unique_messages"] == 1
    assert summary["duplicate_files"] == 2
    assert records["b/1"]["duplicate_of"] == "a/1"
    assert records["c/1"]["duplicate_of"] == "a/1"
    assert {records[p]["copies"] for p in ("a/1", "b/1", "c/1")} == {3}


def test_normalized_duplicates_survive_a_cached_rerun(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "inbox" / "1", message_id="<1@x>")
    write_mail(corpus / "box" / "sent" / "1", message_id="<2@x>", subject="RE: Test")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)

    second = ingest(corpus, output)
    assert second["cache_hits"] == 2
    assert second["unique_messages"] == 1
    assert read_inventory(output)["box/sent/1"]["duplicate_of"] == "box/inbox/1"


def test_derived_fields_are_recomputed_for_cached_records(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "1", body="first\n", message_id="<1@x>")
    write_mail(corpus / "box" / "2", body="second\n", message_id="<2@x>")
    output = tmp_path / "inventory.jsonl"
    assert ingest(corpus, output)["unique_messages"] == 2

    # A changed dedup rule must apply even when every record comes from cache.
    monkeypatch.setattr(ingest_module, "content_key", lambda record: "same")
    second = ingest(corpus, output)
    assert second["cache_hits"] == 2
    assert second["unique_messages"] == 1


def test_recurring_message_with_new_date_is_not_a_duplicate(tmp_path):
    corpus = tmp_path / "corpus"
    days = ["Mon, 06 Mar 2000", "Tue, 07 Mar 2000", "Wed, 08 Mar 2000"]
    for number, day in enumerate(days, start=1):
        write_mail(
            corpus / "box" / str(number),
            date=f"{day} 04:35:00 -0800",
            message_id=f"<{number}@x>",
            subject="Calpine Daily Gas Nomination",
            body="Same volumes as yesterday, no changes to the path.\n",
        )
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    assert summary["unique_messages"] == 3
    assert summary["duplicate_files"] == 0


def test_same_text_at_a_different_time_of_day_is_not_a_duplicate(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "1", date="Mon, 06 Mar 2000 04:35:00 -0800", message_id="<1@x>")
    write_mail(corpus / "box" / "2", date="Mon, 06 Mar 2000 16:35:00 -0800", message_id="<2@x>")
    output = tmp_path / "inventory.jsonl"

    assert ingest(corpus, output)["unique_messages"] == 2


def test_undated_messages_only_dedupe_on_exact_bytes(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "1", date=None, message_id="<1@x>")
    write_mail(corpus / "box" / "2", date=None, message_id="<2@x>")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    assert summary["unique_messages"] == 2
    assert summary["dates_missing"] == 2


def test_oversized_body_is_flagged_and_truncated_for_analysis(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "big", body="x" * (OVERSIZED_CHARS + 500) + "\n")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    record = read_inventory(output)["box/big"]
    assert summary["oversized"] == 1
    assert record["oversized"] is True
    assert len(record["body"]) == OVERSIZED_CHARS + 500  # full text kept for citations

    text = analysis_text(record)
    assert text.startswith("x" * OVERSIZED_CHARS)
    assert "truncated: 500 more characters" in text
