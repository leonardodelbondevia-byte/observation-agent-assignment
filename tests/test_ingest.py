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
    assert list(records) == ["mailbox_01/one"]
    assert records["mailbox_01/one"]["subject"] == "Test"
    assert records["mailbox_01/one"]["mailbox"] == "mailbox_01"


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
    assert records["mailbox_01/1"]["duplicate"] is False
    assert records["mailbox_02/1"]["duplicate"] is True
    assert records["mailbox_02/1"]["duplicate_of"] == "mailbox_01/1"
    assert records["mailbox_01/1"]["copies"] == 2


def test_same_message_in_inbox_and_sent_is_one_message(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "inbox" / "1", message_id="<1@x>", folder="Inbox")
    write_mail(corpus / "box" / "sent" / "9", message_id="<2@x>", folder="Sent Items")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    records = read_inventory(output)
    assert summary["unique_messages"] == 1
    assert records["mailbox_01/sent/9"]["duplicate_of"] == "mailbox_01/inbox/1"


def test_normalized_content_duplicate_is_detected(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "inbox" / "1", message_id="<1@x>",
               subject="Meter recap", body="Volumes tie.\n\nThanks,\nMike\n")
    write_mail(corpus / "box" / "sent" / "1", message_id="<2@x>",
               subject="RE: Meter recap", body="Volumes   tie.\nThanks,\n  Mike\n\n")
    output = tmp_path / "inventory.jsonl"
    summary = ingest(corpus, output)

    records = read_inventory(output)
    assert records["mailbox_01/inbox/1"]["sha256"] != records["mailbox_01/sent/1"]["sha256"]
    assert summary["unique_messages"] == 1
    assert records["mailbox_01/sent/1"]["duplicate_of"] == "mailbox_01/inbox/1"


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
    assert records["mailbox_02/1"]["duplicate_of"] == "mailbox_01/1"
    assert records["mailbox_03/1"]["duplicate_of"] == "mailbox_01/1"
    assert {records[p]["copies"] for p in ("mailbox_01/1", "mailbox_02/1", "mailbox_03/1")} == {3}


def test_normalized_duplicates_survive_a_cached_rerun(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "inbox" / "1", message_id="<1@x>")
    write_mail(corpus / "box" / "sent" / "1", message_id="<2@x>", subject="RE: Test")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)

    second = ingest(corpus, output)
    assert second["cache_hits"] == 2
    assert second["unique_messages"] == 1
    assert read_inventory(output)["mailbox_01/sent/1"]["duplicate_of"] == "mailbox_01/inbox/1"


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

    record = read_inventory(output)["mailbox_01/big"]
    assert summary["oversized"] == 1
    assert record["oversized"] is True
    assert len(record["body"]) == OVERSIZED_CHARS + 500  # full text kept for citations

    text = analysis_text(record)
    assert text.startswith("x" * OVERSIZED_CHARS)
    assert "truncated: 500 more characters" in text


# --- public mailbox identifiers ------------------------------------------------

OWNERS = ("kilo-k", "juliet-j")  # fictitious archive directory names


def write_owned_mail(path, owner, **kwargs):
    write_mail(path, folder=f"\\{owner.title()}_Archive\\Notes Folders\\Sent Items", **kwargs)
    text = path.read_text(encoding="utf-8").replace("X-Folder:", f"X-Origin: {owner.upper()}\nX-Folder:", 1)
    path.write_text(text, encoding="utf-8")


def test_inventory_holds_public_mailboxes_only(tmp_path):
    corpus = tmp_path / "corpus"
    for i, owner in enumerate(OWNERS):
        write_owned_mail(corpus / owner / "sent" / "1", owner, message_id=f"<{i}@x>", body=f"Body {i}\n")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)

    text = output.read_text(encoding="utf-8").lower()
    for owner in OWNERS:
        assert owner not in text
        assert owner.split("-")[0] + "_archive" not in text
    records = read_inventory(output)
    # juliet-j sorts before kilo-k.
    assert records["mailbox_01/sent/1"]["message_id"] == "<1@x>"
    assert records["mailbox_02/sent/1"]["message_id"] == "<0@x>"
    for path, record in records.items():
        assert record["mailbox"] == path.split("/")[0]
        assert record["x_origin"] == record["mailbox"]
        assert record["x_folder"] == "Sent Items"
        assert record["path_scheme"] == "mailbox_pseudonym_v1"


def test_duplicate_of_uses_public_paths(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / OWNERS[0] / "1")
    write_mail(corpus / OWNERS[1] / "1")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)
    records = read_inventory(output)
    assert records["mailbox_02/1"]["duplicate_of"] == "mailbox_01/1"


def test_error_records_hold_the_exception_type_only(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    write_mail(corpus / OWNERS[0] / "1")

    def broken(raw):
        raise ValueError(f"cannot parse {corpus / OWNERS[0] / '1'}")

    monkeypatch.setattr(ingest_module, "parse_message", broken)
    output = tmp_path / "inventory.jsonl"
    assert ingest(corpus, output)["errors"] == 1
    text = output.read_text(encoding="utf-8")
    assert OWNERS[0] not in text and str(tmp_path) not in text
    assert read_inventory(output)["mailbox_01/1"]["error"] == "ValueError"


def test_a_cache_from_the_old_path_scheme_is_not_reused(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "1")
    output = tmp_path / "inventory.jsonl"
    ingest(corpus, output)
    stale = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    for item in stale:
        item.pop("path_scheme")
    output.write_text("".join(json.dumps(i) + "\n" for i in stale), encoding="utf-8")
    assert ingest(corpus, output)["cache_hits"] == 0


def test_a_file_outside_any_mailbox_stops_ingestion(tmp_path, capsys):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "box" / "1")
    write_mail(corpus / "loose")
    assert ingest_module.main(["--corpus", str(corpus), "--output", str(tmp_path / "inv.jsonl")]) == 1
    assert not (tmp_path / "inv.jsonl").exists()
    assert "loose" not in capsys.readouterr().err
