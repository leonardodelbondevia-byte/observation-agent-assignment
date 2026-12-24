from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from observation_agent.corpus_paths import PATH_SCHEME, CorpusPathError, MailboxMap
from observation_agent.parser import PARSER_VERSION, parse_message

# Bodies above this many characters are flagged as oversized; analysis_text()
# truncates them so a single message cannot blow a subagent's context budget.
OVERSIZED_CHARS = 40_000

DEFAULT_CORPUS = Path("corpus")
DEFAULT_OUTPUT = Path("data/cache/inventory.jsonl")

_SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd)\s*:\s*)+", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")
_FOLDER_SEPARATOR = re.compile(r"[\\/]+")


def content_key(record: dict) -> str | None:
    """Identity of a message independent of the mailbox/folder it was filed in.

    The same email filed in two folders (inbox and sent items, two people's
    archives) differs in Message-ID and X-* headers but not in sender,
    timestamp, subject and body. Without a parseable date there is no safe
    way to tell a copy from a recurring message with identical text, so such
    records only deduplicate on exact bytes.
    """
    if record.get("date") is None or not record.get("from"):
        return None

    subject = _SUBJECT_PREFIX.sub("", record.get("subject", "")).strip().lower()
    body = _WHITESPACE.sub(" ", record.get("body", "")).strip()
    material = json.dumps(
        [sorted(record["from"]), record["date"], subject, body],
        ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def assign_duplicates(records: list[dict]) -> None:
    """Group copies of the same message; the first path in sort order is canonical.

    Two records are the same message when their bytes match or their
    content_key matches (union of both relations).
    """
    valid = [r for r in records if "sha256" in r]
    parent = list(range(len(valid)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first_seen: dict[tuple[str, str], int] = {}
    for i, record in enumerate(valid):
        for key in (("sha", record["sha256"]), ("content", record.get("content_key"))):
            if key[1] is None:
                continue
            if key in first_seen:
                parent[find(i)] = find(first_seen[key])
            else:
                first_seen[key] = i

    groups: dict[int, list[int]] = {}
    for i in range(len(valid)):
        groups.setdefault(find(i), []).append(i)

    for members in groups.values():
        members.sort(key=lambda i: valid[i]["path"])
        canonical = valid[members[0]]["path"]
        for position, i in enumerate(members):
            valid[i]["duplicate"] = position > 0
            valid[i]["duplicate_of"] = canonical if position > 0 else None
            valid[i]["copies"] = len(members)


def neutral_folder(x_folder: str | None) -> str | None:
    """Last segment of an X-Folder header only.

    The leading segments name the archive's owner; the last one is the folder
    the message was filed in ("Inbox", "Sent Items", ...).
    """
    if not x_folder:
        return None
    segments = [s.strip() for s in _FOLDER_SEPARATOR.split(x_folder) if s.strip()]
    return segments[-1] if segments else None


def analysis_text(record: dict, limit: int = OVERSIZED_CHARS) -> str:
    """Text to hand to a model: the sender's own words, capped at `limit` chars.

    Citations must still be checked against the full body, never this text.
    """
    text = record.get("own_text") or record.get("body", "")
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n[... truncated: {omitted} more characters in the source file ...]"


def _load_previous(output: Path) -> dict[str, dict]:
    previous: dict[str, dict] = {}
    if not output.exists():
        return previous
    with output.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                item = json.loads(line)
                previous[item["path"]] = item
    return previous


def ingest(corpus: Path, output: Path) -> dict:
    corpus = corpus.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    previous = _load_previous(output)

    records = []
    errors = []
    cache_hits = 0
    processed = 0

    mailboxes = MailboxMap.from_corpus(corpus)
    paths = sorted(p for p in corpus.rglob("*") if p.is_file())
    # Public paths only from here on: the original directory names stay in memory.
    public = [mailboxes.public_path(p.relative_to(corpus).as_posix()) for p in paths]

    for path, relative in zip(paths, public):

        try:
            raw = path.read_bytes()
            content_hash = hashlib.sha256(raw).hexdigest()
            cached = previous.get(relative)

            if (
                cached
                and cached.get("sha256") == content_hash
                and cached.get("parser_version") == PARSER_VERSION
                and cached.get("path_scheme") == PATH_SCHEME
                and "error" not in cached
            ):
                record = cached.copy()
                cache_hits += 1
            else:
                record = parse_message(raw)
                processed += 1

            # Derived fields are cheap and depend on ingest-level rules, so they
            # are recomputed every run instead of trusted from the cache.
            # Path first keeps key order identical for fresh and cached records.
            mailbox = relative.split("/", 1)[0]
            record = {"path": relative, "mailbox": mailbox, **record}
            record["path_scheme"] = PATH_SCHEME
            # X-Origin names the archive's owner and X-Folder's leading segments
            # repeat it: keep only the public mailbox and the folder itself.
            record["x_origin"] = mailbox if record.get("x_origin") else None
            record["x_folder"] = neutral_folder(record.get("x_folder"))
            record["content_key"] = content_key(record)
            record["oversized"] = record["body_chars"] > OVERSIZED_CHARS

            records.append(record)

        except (OSError, ValueError) as exc:
            # The exception type only: OS error messages carry the real file path.
            error = {"path": relative, "error": type(exc).__name__}
            records.append(error)
            errors.append(error)

    assign_duplicates(records)

    temp = output.with_suffix(output.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as file:
        for item in records:
            file.write(json.dumps(item, ensure_ascii=False) + "\n")
    temp.replace(output)

    valid = [item for item in records if "sha256" in item]
    unique = [item for item in valid if not item["duplicate"]]
    date_status = Counter(item["date_status"] for item in unique)

    return {
        "total_files": len(paths),
        "processed": processed,
        "cache_hits": cache_hits,
        "unique_messages": len(unique),
        "duplicate_files": len(valid) - len(unique),
        "dates_missing": date_status.get("missing", 0),
        "dates_invalid": date_status.get("invalid", 0),
        "oversized": sum(item["oversized"] for item in unique),
        "errors": len(errors),
        "inventory": str(output),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse the corpus into a JSONL inventory.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    if not args.corpus.is_dir():
        parser.error(f"corpus directory not found: {args.corpus}")

    try:
        summary = ingest(args.corpus, args.output)
    except CorpusPathError as exc:
        print(f"ingestion stopped: {exc}", file=sys.stderr)
        return 1
    json.dump(summary, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
