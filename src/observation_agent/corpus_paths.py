"""Public mailbox identifiers and the only route from a public path to a raw file.

The corpus keeps each person's archive in a top-level directory named after
that person. Those directory names never leave this module: ingestion records
every message under a public path (``mailbox_01/inbox/12.``), and everything
downstream (analysis, artifacts, dashboard, audit) cites and resolves messages
by that public path only.

The mapping is recomputed from the corpus directory listing every time it is
needed and is never written anywhere: not to the inventory, not to an output,
not to a log. Whoever holds the corpus can recompute it; nobody else gets a
table. It is a pseudonymization of path identifiers, not anonymization: the
message texts are unchanged, and anyone holding the corpus can reverse it.

Pseudonyms follow the sorted order of the original names, so every sort by
path, every duplicate tie-break and every thread reconstruction gives the same
result under public paths as under the original ones. The map refuses to build
if that guarantee cannot hold.
"""
from __future__ import annotations

import re
from pathlib import Path

PREFIX = "mailbox_"
WIDTH = 2
MAX_MAILBOXES = 10 ** WIDTH - 1
PATH_SCHEME = "mailbox_pseudonym_v1"
_PSEUDONYM = re.compile(rf"^{PREFIX}\d{{{WIDTH}}}$")


class CorpusPathError(ValueError):
    """A corpus layout or a path that cannot be mapped safely.

    Messages never contain an original mailbox name.
    """


def is_pseudonym(name: str) -> bool:
    return bool(_PSEUDONYM.match(name))


class MailboxMap:
    """Original top-level corpus directory <-> public mailbox identifier."""

    __slots__ = ("_to_public", "_to_original")

    def __init__(self, names):
        originals = sorted(set(names))
        if not originals:
            raise CorpusPathError("the corpus has no mailbox directory")
        if len(originals) > MAX_MAILBOXES:
            raise CorpusPathError(f"more than {MAX_MAILBOXES} mailbox directories")
        for name in originals:
            if not name or name.startswith(".") or "/" in name or "\\" in name:
                raise CorpusPathError("a mailbox directory name is empty, hidden or contains a separator")
        # Order of "name/..." paths must equal order of names, or sorting public
        # paths would not reproduce the order of original paths (e.g. "ab" and
        # "ab-c": "ab-c/x" < "ab/x" although "ab" < "ab-c").
        if sorted(originals, key=lambda n: n + "/") != originals:
            raise CorpusPathError("mailbox directory names whose path order differs from their name order")
        public = [f"{PREFIX}{i:0{WIDTH}d}" for i in range(1, len(originals) + 1)]
        for name, pseudonym in zip(originals, public):
            # A corpus whose directories already carry public names maps to itself;
            # any other use of the public form would make two names ambiguous.
            if is_pseudonym(name) and name != pseudonym:
                raise CorpusPathError("a mailbox directory already uses a public name for a different position")
        self._to_public = dict(zip(originals, public))
        self._to_original = dict(zip(public, originals))

    @classmethod
    def from_corpus(cls, corpus_dir: Path) -> "MailboxMap":
        corpus_dir = Path(corpus_dir)
        if not corpus_dir.is_dir():
            raise CorpusPathError("corpus directory not found")
        entries = list(corpus_dir.iterdir())
        if any(not e.is_dir() for e in entries if not e.name.startswith(".")):
            raise CorpusPathError("the corpus has a file outside any mailbox directory")
        return cls(e.name for e in entries if e.is_dir() and not e.name.startswith("."))

    def __repr__(self) -> str:  # never shows the mapping
        return f"MailboxMap({len(self._to_public)} mailboxes)"

    __str__ = __repr__

    def __len__(self) -> int:
        return len(self._to_public)

    @property
    def pseudonyms(self) -> tuple[str, ...]:
        return tuple(self._to_original)

    def public_path(self, real_relative: str) -> str:
        """Public form of a corpus-relative path. Used by ingestion only."""
        head, sep, rest = real_relative.partition("/")
        if not sep or not rest or head not in self._to_public:
            raise CorpusPathError("a corpus file is not inside a known mailbox directory")
        return f"{self._to_public[head]}/{rest}"

    def real_file(self, corpus_dir: Path, public_path: str) -> Path:
        """The raw file for a public path. The only way from a citation to the corpus.

        Refuses anything that is not ``<known pseudonym>/<relative path>``:
        original names, absolute paths, empty segments, '.', '..' and backslashes.
        """
        if not isinstance(public_path, str) or "\\" in public_path or "\0" in public_path:
            raise CorpusPathError("not a public corpus path")
        parts = public_path.split("/")
        if len(parts) < 2 or parts[0] not in self._to_original:
            raise CorpusPathError("not a public corpus path")
        if any(p in ("", ".", "..") for p in parts[1:]):
            raise CorpusPathError("not a public corpus path")
        corpus_dir = Path(corpus_dir)
        file = corpus_dir.joinpath(self._to_original[parts[0]], *parts[1:])
        try:
            file.resolve().relative_to(corpus_dir.resolve())
        except ValueError:
            raise CorpusPathError("not a public corpus path") from None
        return file

    def original_ids(self) -> frozenset[str]:
        """Original directory names, in memory only, for the leak guards."""
        return frozenset(self._to_public)
