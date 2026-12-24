"""PreToolUse hook: decide before a tool runs. Exit 0 allows, exit 2 denies.

- Protected data (corpus, reviewer CSVs, backups, quarantine): never writable.
- Governance anchors (settings, hooks, integrity.json, audit, state): never
  writable, whatever variable or permission mode is set.
- Governance instructions (CLAUDE.md, agents, skills): Edit/Write only, and only
  with a ticket in OBSERVATION_AGENT_GOVERNANCE_EDIT. Never through a shell.
- Git commands that change the repository: only with
  OBSERVATION_AGENT_GIT_AUTHORIZED=1.
- New public output: no personal or commercial identifiers.
- Session locked (no accepted baseline, open alert, weak settings): only a short
  list of read-only shell commands.

Both variables are read from this process, which Claude Code starts; a command
cannot set them for it. Any error denies.

The shell analysis reads command text. It is prevention for the usual and the
indirect forms, not a proof: code that builds a path at run time is stopped by
the sandbox and detected by the integrity check.
"""
from __future__ import annotations

import fnmatch
import glob
import itertools
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import audit  # noqa: E402
import integrity  # noqa: E402
import pii_scan  # noqa: E402

GIT_VAR = "OBSERVATION_AGENT_GIT_AUTHORIZED"
GOVERNANCE_VAR = "OBSERVATION_AGENT_GOVERNANCE_EDIT"
EDIT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash", "Monitor"})
WORKTREE_TOOLS = frozenset({"EnterWorktree", "ExitWorktree"})
_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class Denied(Exception):
    def __init__(self, rule: str, category: str | None = None, detail: str = ""):
        super().__init__(rule)
        self.rule, self.category, self.detail = rule, category, detail


def git_authorized() -> bool:
    return os.environ.get(GIT_VAR) == "1"


def governance_ticket() -> str | None:
    value = os.environ.get(GOVERNANCE_VAR, "")
    return value if _TICKET.match(value) else None


def session_id(payload: dict) -> str | None:
    value = str(payload.get("session_id") or "")[:8]
    return value if re.fullmatch(r"[A-Za-z0-9-]{1,8}", value) else None


# --- paths --------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    rel: str | None          # relative to the project, None if outside
    category: str | None

    @property
    def label(self) -> str:
        """What the audit log may show: no path inside protected data, no odd name."""
        if self.rel is None:
            return "<outside>"
        if self.category in integrity.DATA_CATEGORIES:
            return f"<{self.category}>"
        return self.rel if re.fullmatch(r"[\w./-]{1,200}", self.rel) else "<unprintable>"


_SEVERITY = {integrity.ANCHORS: 2, integrity.INSTRUCTIONS: 1, integrity.GIT_DIR: 1, None: 0}


def _relative(root: Path, path: str) -> str | None:
    base = str(root)
    return "" if path == base else path[len(base) + 1:] if path.startswith(base + "/") else None


def locate(root: Path, name, cwd=None) -> Target:
    """Where an Edit/Write target lands, by its spelling and through symlinks."""
    if not isinstance(name, str) or not name or "\0" in name:
        raise Denied("invalid_path")
    path = os.path.normpath(os.path.join(cwd if isinstance(cwd, str) and cwd else str(root), os.path.expanduser(name)))
    options = [Target(rel, integrity.classify(rel) if rel is not None else None)
               for rel in (_relative(root, path), _relative(root, os.path.realpath(path)))]
    if any(o.rel is None for o in options):
        protected = [o for o in options if o.category]
        return protected[0] if protected else Target(None, None)
    return max(options, key=lambda o: 3 if o.category in integrity.DATA_CATEGORIES else _SEVERITY[o.category])


# --- shell lexer --------------------------------------------------------------------

UNKNOWN = "\x00"       # a value only known at run time
_VAR = re.compile("\x01([^\x02]*)\x02")


@dataclass
class Command:
    words: list = field(default_factory=list)
    writes: list = field(default_factory=list)   # redirection targets
    reads: list = field(default_factory=list)
    stdin: list = field(default_factory=list)    # heredoc and here-string text
    piped: bool = False


class ParseError(ValueError):
    pass


def _matching(text: str, start: int, closer: str = ")") -> int:
    """Index of the bracket that closes the one opened just before ``start``."""
    opener = {")": "(", "}": "{"}[closer]
    depth, i = 1, start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 1
        elif c == "'":
            i = text.find("'", i + 1)
            if i < 0:
                break
        elif c == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                if text[i] == "\\":
                    i += 1
                elif text.startswith("$(", i):
                    i = _matching(text, i + 2)
                i += 1
        elif c == opener:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ParseError("unbalanced")


def _ansi_c(body: str) -> str:
    try:
        return body.encode("latin-1", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:
        return UNKNOWN


def lex(text: str) -> tuple[list[Command], list[str]]:
    """Simple commands of a shell text, and the texts of its substitutions."""
    text = text.replace("\\\n", "")
    commands, nested = [], []
    current = Command()
    word: list[str] | None = None
    pending: str | None = None      # redirection waiting for its target
    heredocs: list[tuple[Command, str, bool, bool]] = []
    i, n = 0, len(text)

    def dollar(i: int) -> int:
        """Read an expansion at text[i] == '$' into ``word``; return the next index."""
        if text.startswith("$(", i):
            end = _matching(text, i + 2)
            nested.append(text[i + 2:end])
            word.append(UNKNOWN)
            return end + 1
        if text.startswith("${", i):
            end = _matching(text, i + 2, "}")
            body = text[i + 2:end]
            if "$(" in body or "`" in body:
                nested.append("echo " + body)
            word.append(f"\x01{body}\x02" if re.fullmatch(r"\w+", body) else UNKNOWN)
            return end + 1
        match = re.match(r"\$(\w+|[@*#?$!-])", text[i:])
        if match:
            word.append(f"\x01{match.group(1)}\x02")
            return i + match.end()
        word.append("$")
        return i + 1

    def end_word() -> None:
        nonlocal word, pending
        if word is None:
            return
        value = "".join(word)
        word = None
        if pending is None:
            current.words.append(value)
        elif pending == "<<<":
            current.stdin.append(value)
        elif pending == "<":
            current.reads.append(value)
        elif pending in ("<<", "<<-"):
            pass
        elif not (pending.endswith("&") and re.fullmatch(r"\d+-?|-", value)):
            current.writes.append(value)
        pending = None

    def end_command(pipe: bool = False) -> None:
        nonlocal current
        end_word()
        if current.words or current.writes or current.stdin or current.reads:
            commands.append(current)
        current = Command(piped=pipe)

    while i < n:
        c = text[i]
        if c == "\n":
            end_command()
            i += 1
            for command, tag, strip, quoted in heredocs:
                lines = []
                while True:
                    if i >= n:
                        raise ParseError("heredoc")
                    stop = text.find("\n", i)
                    stop = n if stop < 0 else stop
                    line = text[i:stop]
                    i = stop + 1
                    if (line.lstrip("\t") if strip else line) == tag:
                        break
                    lines.append(line)
                body = "\n".join(lines)
                command.stdin.append(body)
                if not quoted:
                    for match in re.finditer(r"(?<!\\)\$\(", body):
                        nested.append(body[match.end():_matching(body, match.end())])
                    nested.extend(re.findall(r"(?<!\\)`([^`]*)`", body))
            heredocs = []
            i = min(i, n)
            continue
        if c in " \t\r":
            end_word()
            i += 1
        elif c == "#" and word is None:
            while i < n and text[i] != "\n":
                i += 1
        elif c == "\\":
            if i + 1 >= n:
                raise ParseError("escape")
            word = (word or []) + [text[i + 1]]
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise ParseError("quote")
            word = (word or []) + [text[i + 1:end]]
            i = end + 1
        elif text.startswith("$'", i):
            end = i + 2
            while end < n and text[end] != "'":
                end += 2 if text[end] == "\\" else 1
            if end >= n:
                raise ParseError("quote")
            word = (word or []) + [_ansi_c(text[i + 2:end])]
            i = end + 1
        elif c == '"' or text.startswith('$"', i):
            i += 1 if c == '"' else 2
            word = word or [""]
            while True:
                if i >= n:
                    raise ParseError("quote")
                if text[i] == '"':
                    i += 1
                    break
                if text[i] == "\\" and i + 1 < n:
                    word.append(text[i + 1] if text[i + 1] in '$`"\\' else text[i:i + 2])
                    i += 2
                elif text[i] == "$":
                    i = dollar(i)
                elif text[i] == "`":
                    end = text.find("`", i + 1)
                    if end < 0:
                        raise ParseError("backtick")
                    nested.append(text[i + 1:end])
                    word.append(UNKNOWN)
                    i = end + 1
                else:
                    word.append(text[i])
                    i += 1
        elif c == "$":
            word = word or []
            i = dollar(i)
        elif c == "`":
            end = text.find("`", i + 1)
            if end < 0:
                raise ParseError("backtick")
            nested.append(text[i + 1:end])
            word = (word or []) + [UNKNOWN]
            i = end + 1
        elif c in "<>" and text[i + 1:i + 2] == "(":
            end = _matching(text, i + 2)
            nested.append(text[i + 2:end])
            word = (word or []) + [UNKNOWN]
            i = end + 1
        elif c in "<>" or (c == "&" and text[i + 1:i + 2] == ">"):
            if word is not None and re.fullmatch(r"\d+|\{\w+\}", "".join(word)):
                word = None          # a file descriptor number, not an argument
            end_word()
            operator = re.match(r"&>>|&>|<<<|<<-|<<|<>|<&|<|>>|>\||>&|>", text[i:]).group()
            i += len(operator)
            pending = "<" if operator == "<&" else operator
            if operator in ("<<", "<<-"):
                match = re.match(r"[ \t]*(\\?)(['\"]?)([^\s'\"<>|;&()]+)\2", text[i:])
                if not match:
                    raise ParseError("heredoc")
                heredocs.append((current, match.group(3), operator == "<<-", bool(match.group(1) or match.group(2))))
                i += match.end()
                pending = None
        elif c in ";&|()":
            operator = re.match(r"\|\||&&|\|&|;;&|;;|;&|[;&|()]", text[i:]).group()
            i += len(operator)
            end_command(pipe=operator in ("|", "|&"))
        else:
            word = (word or []) + [c]
            i += 1
    end_command()
    if heredocs:
        raise ParseError("heredoc")
    return commands, nested


# --- shell policy -------------------------------------------------------------------

READERS = frozenset("""
cat head tail less more grep egrep fgrep zgrep rg ls ll wc diff cmp comm stat file sha256sum sha1sum md5sum cksum b2sum sort uniq
cut tr jq echo printf pwd test [ [[ ]] true false : which type du df basename dirname realpath readlink tree nl od xxd
hexdump strings column join paste fold seq date id uname expr let return exit wait read
""".split())
LOCKED_ALLOWED = frozenset("""
cat head tail grep egrep fgrep rg ls wc diff cmp comm stat file sha256sum md5sum cksum cut tr echo printf pwd true false
basename dirname realpath readlink du df nl od cd find git claude
""".split())
DESTROYERS = frozenset("rm rmdir unlink shred chmod chown chgrp chattr setfacl rename mv".split())
COPIERS = frozenset("cp install rsync scp".split())
SHELLS = frozenset("bash sh dash zsh ksh ash fish".split())
KEYWORDS = frozenset("if then else elif fi do done while until { } ! time coproc function select".split())
WRAPPERS = frozenset("""command builtin exec env sudo doas nohup nice ionice stdbuf setsid timeout xargs busybox chronic""".split())
# Wrapper options that take the next word as their value.
_WRAPPER_VALUES = {"env": "uCS", "sudo": "ugpCDhrtTU", "doas": "uC", "nice": "n", "ionice": "cnp", "stdbuf": "ioe",
                   "timeout": "ks", "xargs": "IEdLnPsa", "exec": "a"}
_ASSIGN = re.compile(r"^(\w+)\+?=(.*)$", re.DOTALL)
_INTERPRETER = re.compile(r"^(python|pypy|perl|ruby|node|nodejs|deno|bun|php|lua)[\d.]*$")
MENTION = re.compile(r"(?<![\w-])corpus(?![\w-])|data/manual|data/cache|backups|quarantine|\.claude(?![\w-])|(?<![\w.])\.git(?![\w-])")
_CODE_WRITES = re.compile(
    r"open\s*\([^)]*?,\s*(?:mode\s*=\s*)?[rbuf]*['\"][^'\"]*[wax+]"
    r"|\bos\s*\.\s*(?:remove|unlink|rename|renames|replace|rmdir|removedirs|truncate|chmod|chown|link|symlink|mkdir|makedirs|open|system|popen|exec\w*|spawn\w*)\b"
    r"|\bshutil\b|\bsubprocess\b|\bpty\b"
    r"|\.\s*(?:write_text|write_bytes|unlink|rename|rmdir|touch|mkdir|chmod|symlink_to|hardlink_to|truncate)\s*\("
    r"|getattr\s*\(|__import__|\beval\b|\bexec\b"
    r"|\b(?:write|append|unlink|rm|rename|truncate|copy)\w*Sync\b|\bfs\s*\.|child_process|\bunlink\b|\bsystem\b|File\s*\.\s*(?:write|delete|open)|FileUtils"
    r"|open\s*\(?[^;]*['\"]\s*\+?>")
_READ_GIT = frozenset("""
status diff log show blame annotate grep ls-files ls-tree cat-file rev-parse rev-list describe shortlog name-rev merge-base
check-ignore check-attr for-each-ref count-objects var version help whatchanged diff-tree diff-index diff-files show-ref
show-branch range-diff cherry verify-commit verify-tag
""".split())
_GIT_LISTS = {   # subcommands that only read in these forms
    "branch": re.compile(r"^(-a|-r|-v|-vv|--all|--remotes|--list|--show-current|--contains|--merged|--no-merged|--verbose|--sort=\S+|--format=.*)$"),
    "tag": re.compile(r"^(-l|--list|-n\d*|--sort=\S+|--format=.*)$"),
    "remote": re.compile(r"^(-v|--verbose|show|get-url)$"),
    "stash": re.compile(r"^(list|show)$"), "worktree": re.compile(r"^list$"), "notes": re.compile(r"^(list|show)$"),
    "submodule": re.compile(r"^status$"), "reflog": re.compile(r"^show$"),
    "config": re.compile(r"^(--get|--get-all|--get-regexp|--list|-l|get|list)$"),
}
_GIT_WORD = r"(?:add|am|apply|branch|checkout|cherry-pick|clean|commit|commit-tree|config|fetch|filter-branch|gc|init|merge|mv|notes|prune|pull|push|rebase|reflog|remote|reset|restore|revert|rm|stash|submodule|switch|tag|update-index|update-ref|worktree)"
_CODE_GIT = re.compile(rf"\bgit\b(?:['\"]\s*,\s*['\"]|\s+)(?:-\S+(?:['\"]\s*,\s*['\"]|\s+)(?:\S+(?:['\"]\s*,\s*['\"]|\s+))?)*{_GIT_WORD}\b")
_CODE_CALLS = re.compile(r"\bsubprocess\b|\bos\s*\.\s*(?:system|popen|exec|spawn)|child_process|\bsystem\b|\bPopen\b")
_WEAK_CLAUDE = re.compile(r"^--(settings|setting-sources|bare|safe-mode|dangerously.*|allow-dangerously.*|permission-mode|allowed-?[tT]ools|add-dir|plugin-dir)(=|$)")
MAX_DEPTH = 6


def _braces(word: str) -> list[str]:
    match = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not match:
        return [word]
    out = []
    for option in match.group(1).split(","):
        out += _braces(word[:match.start()] + option + word[match.end():])
        if len(out) > 64:
            break
    return out


class Shell:
    """Policy for one shell tool call. Raises Denied; returns nothing."""

    def __init__(self, root: Path, cwd=None, locked: bool = False):
        self.root = root
        self.locked = locked
        self.cwds = [os.path.normpath(cwd)] if isinstance(cwd, str) and cwd else [str(root)]
        self.vars: dict[str, list[str]] = {
            "PWD": [self.cwds[0]], "HOME": [os.path.expanduser("~")], "CLAUDE_PROJECT_DIR": [str(root)],
            "TMPDIR": [os.environ.get("TMPDIR") or "/tmp"], "CLAUDE_TMPDIR": [os.environ.get("CLAUDE_TMPDIR") or "/tmp"],
        }
        self.aliases: dict[str, str] = {}
        self.text = ""
        self.only_reads = True
        self.bases = {category: str(root / base) for category, base in integrity.DATA_ROOTS.items()}
        self.bases[integrity.ANCHORS] = str(root / ".claude")
        self.bases[integrity.GIT_DIR] = str(root / ".git")

    # path matching

    def expand(self, word: str) -> list[str]:
        out = [""]
        position = 0
        for match in _VAR.finditer(word):
            literal, position = word[position:match.start()], match.end()
            values = self.vars.get(match.group(1), [UNKNOWN])
            out = [o + literal + v for o in out for v in values][:64]
        return list(itertools.chain.from_iterable(_braces(o + word[position:]) for o in out))[:256]

    def _paths(self, word: str) -> list[str]:
        out = []
        for value in self.expand(word):
            options = [value]
            if "=" in value:
                options.append(value.split("=", 1)[1])
            if re.match(r"^-[A-Za-z]\S", value):
                options.append(value[2:])
            for option in options:
                if not option or option.startswith("-") and option is value:
                    continue
                option = os.path.expanduser(re.sub(r"^~[+-]\d*(?=/|$)", ".", option))   # ~+ is the current directory
                for cwd in self.cwds:
                    path = os.path.normpath(os.path.join(cwd, option))
                    out.append(path)
                    if UNKNOWN in path:
                        continue
                    if re.search(r"[*?\[]", path):
                        out += [os.path.realpath(p) for p in itertools.islice(glob.iglob(path), 20)]
                    else:
                        out.append(os.path.realpath(path))
        return out

    def hit(self, word: str, ancestors: bool = False) -> str | None:
        """Protected category a word points into (or, with ancestors, contains)."""
        for path in self._paths(word):
            parts = path.split("/")[1:] if path != "/" else []
            for category, base in self.bases.items():
                root_parts = base.split("/")[1:]
                if len(parts) < len(root_parts) and not ancestors:
                    continue
                if all(fnmatch.fnmatchcase(r, p) for r, p in zip(root_parts, parts)):
                    rel = _relative(self.root, path)
                    return (integrity.classify(rel) if rel else None) or category
        return None

    def deny_hit(self, word: str, ancestors: bool = False) -> None:
        category = self.hit(word, ancestors)
        if category == integrity.GIT_DIR:
            self.git_change()
        elif category:
            raise Denied("shell_write_to_protected_path", category)

    def deny_unknown(self, words: list[str]) -> None:
        """A destructive command whose target is only known at run time."""
        if any(UNKNOWN in v for w in words for v in self.expand(w)) and MENTION.search(self.text):
            raise Denied("shell_write_with_dynamic_target")

    def git_change(self) -> None:
        self.only_reads = False
        if not git_authorized():
            raise Denied("git_change_not_authorized", integrity.GIT_DIR)

    # evaluation

    def check(self, text: str, depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            raise Denied("shell_too_nested")
        if depth == 0:
            self.text = text
        try:
            commands, nested = lex(text)
        except (ParseError, RecursionError):
            raise Denied("shell_not_parseable") from None
        for part in nested:
            self.check(part, depth + 1)
        for command in commands:
            self.command(command, depth)

    def command(self, command: Command, depth: int) -> None:
        for target in command.writes:
            values = self.expand(target)
            if all(v == "/dev/null" for v in values):
                continue
            self.only_reads = False
            if self.locked:
                raise Denied("session_locked")
            self.deny_hit(target)
            self.deny_unknown([target])
        words = list(command.words)
        while words and words[0] in KEYWORDS:
            words.pop(0)
        if words and words[0] == "for":
            if len(words) > 3 and words[2] == "in":
                self.vars[words[1]] = [v for w in words[3:] for v in self.expand(w)][:64] or [UNKNOWN]
            return
        if words and words[0] == "case":
            return
        self.simple(words, command, depth)

    def _assign(self, word: str) -> bool:
        match = _ASSIGN.match(word)
        if match:
            if self.locked:
                raise Denied("session_locked")
            self.vars[match.group(1)] = self.expand(match.group(2))
        return bool(match)

    def _unwrap(self, words: list[str]) -> tuple[list[str], bool]:
        """Drop assignments and wrappers such as env, sudo or xargs."""
        through_xargs = False
        while words:
            if self._assign(words[0]):
                words = words[1:]
                continue
            name = os.path.basename(words[0])
            if name not in WRAPPERS:
                break
            if self.locked:
                raise Denied("session_locked")
            through_xargs = through_xargs or name == "xargs"
            takes_value = _WRAPPER_VALUES.get(name, "")
            words = words[1:]
            while words and words[0].startswith("-") and words[0] != "-":
                option, words = words[0], words[1:]
                if name == "command" and option in ("-v", "-V"):
                    return ["true"], False
                if name == "env" and (option.startswith("-S") or option.startswith("--split-string")):
                    text = option[2:] if option.startswith("-S") and len(option) > 2 else option.partition("=")[2]
                    if not text and words:
                        text, words = words[0], words[1:]
                    words = text.split() + words
                    break
                if option == "--":
                    break
                if len(option) == 2 and option[1] in takes_value and words:
                    words = words[1:]
            if name == "timeout" and words:
                words = words[1:]
        return words, through_xargs

    def simple(self, words: list[str], command: Command, depth: int) -> None:
        words, through_xargs = self._unwrap(words)
        if not words:
            return
        names = self.expand(words[0])
        for name in names:
            if UNKNOWN in name and UNKNOWN in os.path.basename(name):
                raise Denied("shell_dynamic_command_name")
        if len(names) == 1 and " " in names[0] and words[0] != names[0]:   # X="git commit"; $X
            words = names[0].split() + words[1:]
            names = [words[0]]
        for full in names:
            alias = self.aliases.get(full)
            if alias is not None:
                self.aliases = {}
                self.check(alias + " " + " ".join(words[1:]), depth + 1)
                continue
            self.named(full, words[1:], command, depth, through_xargs)

    def named(self, full: str, args: list[str], command: Command, depth: int, through_xargs: bool) -> None:
        name = os.path.basename(full)
        if self.locked:
            self.locked_command(full, name, args)
        joined = " ".join(v for a in args for v in self.expand(a))
        reader = name in READERS or name in ("cd", "pushd", "popd")
        if not reader and "accept_baseline" in f"{full} {joined} {' '.join(command.stdin)}" and name not in ("git", "sed", "awk"):
            raise Denied("acceptance_is_human_only", integrity.ANCHORS)

        if name in ("cd", "pushd"):
            for arg in args[:2]:
                for value in self.expand(arg):
                    if value and not value.startswith("-") and UNKNOWN not in value:
                        for cwd in list(self.cwds):
                            path = os.path.normpath(os.path.join(cwd, os.path.expanduser(value)))
                            if path not in self.cwds and len(self.cwds) < 16:
                                self.cwds.append(path)
            return
        if name in ("export", "declare", "typeset", "local", "readonly"):
            for arg in args:
                self._assign(arg)
            return
        if name == "alias":
            for arg in args:
                match = re.match(r"^([\w-]+)=(.*)$", arg, re.DOTALL)
                if match:
                    self.aliases[match.group(1)] = match.group(2)
            return
        if name in READERS:
            values = [v for a in args for v in self.expand(a)]
            writes = (name == "sort" and any(re.match(r"^(-[a-zA-Z]*o|--output)", v) for v in values)
                      or name == "uniq" and len([v for v in values if not v.startswith("-")]) > 1
                      or name == "tree" and "-o" in values
                      or name == "xxd" and any(v.startswith("-r") for v in values)
                      or name == "rg" and any(v.startswith("--pre") for v in values))
            if writes:
                self.only_reads = False
                for arg in args:
                    self.deny_hit(arg)
            return
        if name == "git":
            return self.git(args)
        self.only_reads = False if name != "find" else self.only_reads
        if name == "claude":
            values = [v for a in args for v in self.expand(a)]
            if any(_WEAK_CLAUDE.match(v) or UNKNOWN in v for v in values):
                raise Denied("nested_session_without_protections")
            return
        if name == "eval":
            return self.check(" ".join(self.expand(a)[0] for a in args), depth + 1)
        if name in ("source", "."):
            return self.script(args[:1], depth)
        if name in SHELLS:
            return self.shell(args, command, depth)
        if _INTERPRETER.match(name):
            return self.interpreter(name, args, command)
        if name == "pytest" or name.startswith("observation-"):
            return      # the project's own entry points read the corpus by name
        if name in DESTROYERS:
            for arg in args:
                self.deny_hit(arg, ancestors=True)
            if name == "mv" and args:
                self.into(args[:-1], args[-1:])
            self.deny_unknown(args)
            if through_xargs and MENTION.search(self.text):
                raise Denied("shell_write_with_dynamic_target")
            return
        if name in COPIERS:
            return self.copy(name, args)
        if name == "find":
            return self.find(args, command, depth)
        if name in ("sed", "awk", "gawk", "mawk"):
            return self.stream_editor(name, args)
        if name == "patch":
            return self.patch(args, command)
        if "/" in full and "/" != full[-1]:
            self.script([full], depth, only_shell=True)
        for arg in args:
            self.deny_hit(arg)
        self.deny_unknown(args)
        if through_xargs and MENTION.search(self.text):
            raise Denied("shell_write_with_dynamic_target")
        # An unknown program may run another one: "strace git commit", "script -c 'rm ...'".
        for index, arg in enumerate(args):
            for value in self.expand(arg):
                inner = os.path.basename(value)
                if inner in DESTROYERS or inner in SHELLS or inner in COPIERS or inner == "git":
                    self.named(inner, args[index + 1:], Command(), depth + 1, False)
                elif re.search(r"\s", value):
                    try:
                        lex(value)
                    except ParseError:
                        continue
                    self.check(value, depth + 1)

    def into(self, sources: list[str], destinations: list[str]) -> None:
        for destination in destinations:
            for source in sources:
                for value in self.expand(source):
                    leaf = os.path.basename(value.rstrip("/"))
                    if leaf and not value.startswith("-"):
                        self.deny_hit(destination.rstrip("/") + "/" + leaf)

    def copy(self, name: str, args: list[str]) -> None:
        plain = [a for a in args if not a.startswith("-")]
        flags = [a for a in args if a.startswith("-")]
        destinations = plain[-1:]
        for index, arg in enumerate(args):
            if name in ("cp", "install") and arg in ("-t", "--target-directory") and index + 1 < len(args):
                destinations = [args[index + 1]]
            elif arg.startswith("--target-directory="):
                destinations = [arg.split("=", 1)[1]]
            elif name in ("cp", "install") and re.match(r"^-[a-su-zA-Z]*t.", arg):
                destinations = [arg[arg.index("t") + 1:]]
        mirror = any(f.startswith(("--delete", "--remove-source-files", "--link", "--symbolic-link")) for f in flags)
        mirror = mirror or name == "cp" and any(re.match(r"^-[a-zA-Z]*[ls]", f) for f in flags)
        for destination in destinations:
            self.deny_hit(destination, ancestors=mirror)
        self.into([p for p in plain if p not in destinations], destinations)
        if mirror:
            for arg in plain:
                self.deny_hit(arg)
        self.deny_unknown(destinations)

    def find(self, args: list[str], command: Command, depth: int) -> None:
        starts = list(itertools.takewhile(lambda a: not a.startswith(("-", "(", "!")), args)) or ["."]
        for index, arg in enumerate(args):
            if arg.startswith("-fprint") or arg == "-fls":
                self.only_reads = False
                for value in args[index + 1:index + 2]:
                    self.deny_hit(value)
            if arg == "-delete":
                self.only_reads = False
                for start in starts:
                    self.deny_hit(start, ancestors=True)
            if arg in ("-exec", "-execdir", "-ok", "-okdir"):
                inner = [a for a in itertools.takewhile(lambda a: a not in (";", "+"), args[index + 1:])]
                program = os.path.basename(self.expand(inner[0])[0]) if inner else ""
                if program not in READERS:
                    self.only_reads = False
                    for start in starts:
                        self.deny_hit(start, ancestors=True)
                self.simple([a.replace("{}", s) for s in starts[:1] for a in inner], Command(), depth + 1)

    def stream_editor(self, name: str, args: list[str]) -> None:
        in_place = any(re.match(r"^(-[a-zA-Z]*i|--in-place)", a) for a in args)
        if in_place:
            for arg in args:
                self.deny_hit(arg)
            self.deny_unknown(args)
        program = " ".join(args)
        if name == "sed":
            given = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-e", "--expression")]
            given += [a.split("=", 1)[1] for a in args if a.startswith("--expression=")]
            program = "\n".join(given or [a for a in args if not a.startswith("-")][:1])
        writes = (re.search(r"(^|[\s;{}/\d$])[wWe](\s|$)|/[gpiImM\d]*[we][gpiImM\d]*(\s|[;}]|$)", program) if name == "sed"
                  else re.search(r">|\|\s*\"|\bsystem\s*\(|\binplace\b", program))
        if writes and MENTION.search(self.text):
            raise Denied("shell_write_with_dynamic_target")
        if name != "sed":
            self.code(program)

    def patch(self, args: list[str], command: Command) -> None:
        for arg in args:
            self.deny_hit(arg)
        texts = list(command.stdin)
        for source in command.reads + args:
            for path in self._paths(source):
                if os.path.isfile(path):
                    texts.append(Path(path).read_text(encoding="utf-8", errors="replace"))
        if not texts or any(MENTION.search(line) for t in texts for line in t.splitlines()
                            if line.startswith(("+++", "---", "rename ", "Index:", "diff "))):
            raise Denied("patch_reaches_protected_path")

    def script(self, names: list[str], depth: int, only_shell: bool = False) -> None:
        """Check the content of a shell script before it runs."""
        for name in names:
            for path in self._paths(name):
                if not os.path.isfile(path) or os.path.getsize(path) > 1 << 20:
                    continue
                text = Path(path).read_text(encoding="utf-8", errors="replace")
                if only_shell and "\0" in text[:4096]:
                    continue        # a binary
                if only_shell and text.startswith("#!") and not re.match(r"^#!.*\b(ba|da|z|k)?sh\b", text):
                    self.script_code(text)
                    continue        # without "#!" the calling shell runs the file itself
                outer, self.text = self.text, self.text + "\n" + text
                self.check(text, depth + 1)
                self.text = outer
                break

    def script_code(self, text: str) -> None:
        if _CODE_CALLS.search(text) and _CODE_GIT.search(text):
            self.git_change()

    def shell(self, args: list[str], command: Command, depth: int) -> None:
        rest = list(args)
        while rest and rest[0].startswith(("-", "+")):
            option = rest.pop(0)
            if option.startswith("--"):
                if option in ("--rcfile", "--init-file") and rest:
                    self.script([rest.pop(0)], depth)
                elif option in ("--version", "--help"):
                    return
                continue
            if "c" in option:
                while rest and rest[0].startswith("-"):
                    rest.pop(0)
                if not rest:
                    return
                for text in self.expand(rest[0]):
                    if UNKNOWN in text:
                        raise Denied("shell_dynamic_script")
                    self.check(text, depth + 1)
                return
            if option in ("-o", "+o", "-O", "+O") and rest:
                rest.pop(0)
        if rest:
            return self.script(rest[:1], depth)
        if command.stdin:
            for text in command.stdin:
                self.check(text, depth + 1)
        elif command.reads:
            self.script(command.reads, depth)
        elif command.piped:
            raise Denied("shell_reads_script_from_pipe")

    def code(self, text: str) -> None:
        """Inline program text: no write near a protected name, no Git change."""
        for name in (GIT_VAR, GOVERNANCE_VAR):
            if name in text:
                raise Denied("authorization_cannot_be_set_by_a_command")
        if "accept_baseline" in text:
            raise Denied("acceptance_is_human_only", integrity.ANCHORS)
        if _CODE_GIT.search(text):
            self.git_change()
        if _CODE_WRITES.search(text) and (MENTION.search(text) or MENTION.search(self.text)):
            raise Denied("inline_code_may_write_to_protected_path")

    def interpreter(self, name: str, args: list[str], command: Command) -> None:
        values = [v for a in args for v in self.expand(a)]
        python = name.startswith(("python", "pypy"))
        inline, script, in_place = [], None, False
        index = 0
        while index < len(values):
            value = values[index]
            if value.startswith("-") and value != "-":
                in_place = in_place or (not python and bool(re.match(r"^-[a-zA-Z0-9]*i", value)))
                if python and value == "-m":
                    return
                match = re.match(r"^-[a-zA-Z0-9]*?c(.*)$" if python else r"^(?:-[a-zA-Z0-9]*?[eEpr](.*)|--eval=?(.*)|--print=?(.*))$",
                                 value, re.DOTALL)
                if match:
                    attached = next((g for g in match.groups() if g), "")
                    inline += [attached] if attached else values[index + 1:index + 2]
                    index += 0 if attached else 1
                    if python:
                        break
                elif python and value in ("-X", "-W"):
                    index += 1
            else:
                script = script or (None if value == "-" else value)
                if script and not inline:
                    break
            index += 1
        if in_place:
            for arg in args:
                self.deny_hit(arg)
            self.deny_unknown(args)
        if script is None or inline:
            inline += command.stdin
            if command.piped and not inline:
                inline.append(self.text)
        for text in inline:
            self.code(text)
        if script and not inline:
            for path in self._paths(script)[:4]:
                if os.path.isfile(path) and os.path.getsize(path) < 1 << 20:
                    self.script_code(Path(path).read_text(encoding="utf-8", errors="replace"))
                    break

    def git(self, args: list[str]) -> None:
        values = [self.expand(a)[0] for a in args]
        index = 0
        while index < len(values) and values[index].startswith("-"):
            option = values[index]
            if option in ("-c", "--config-env") or option.startswith(("--config-env=", "--exec-path=")):
                return self.git_change()       # configuration can run any program
            index += 2 if option in ("-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix") else 1
        rest = values[index:]
        if not rest:
            return
        subcommand, rest = rest[0], rest[1:]
        reads = subcommand in _READ_GIT
        if subcommand in _GIT_LISTS:
            pattern = _GIT_LISTS[subcommand]
            if subcommand == "config":
                reads = bool(rest) and bool(pattern.match(rest[0]))
            elif subcommand in ("branch", "tag"):
                listing = {"--list", "-l", "--contains", "--merged", "--no-merged"} & set(rest)
                reads = all(pattern.match(r) for r in rest) or bool(listing) and all(
                    pattern.match(r) for r in rest if r.startswith("-"))
            else:
                reads = not rest and subcommand in ("remote", "reflog") or bool(rest) and bool(pattern.match(rest[0]))
        writes_file = [r for r in rest if r.startswith("--output")]
        if self.locked and (writes_file or any(r.startswith(("-O", "--open-files", "--ext-diff", "--textconv")) for r in rest)):
            raise Denied("session_locked")
        if writes_file:
            self.only_reads = False
            for position, value in enumerate(rest):
                if value.startswith("--output"):
                    self.deny_hit(value)
                    for following in rest[position + 1:position + 2]:
                        self.deny_hit(following)
        if reads:
            return
        self.git_change()
        # Authorized: Git may record protected files, but not rewrite or delete them.
        if subcommand in ("checkout", "restore", "rm", "mv", "clean", "apply"):
            targets = [r for r in rest if not r.startswith("-")]
            for target in targets:
                category = self.hit(target, ancestors=True)
                if category and category != integrity.GIT_DIR:
                    raise Denied("git_rewrites_protected_path", category)
            if subcommand == "apply" or subcommand == "clean" and not targets:
                raise Denied("git_rewrites_protected_path")

    def locked_command(self, full: str, name: str, args: list[str]) -> None:
        values = [v for a in args for v in self.expand(a)]
        allowed = name in LOCKED_ALLOWED and full in (name, f"/usr/bin/{name}", f"/bin/{name}")
        if name == "claude":
            allowed = allowed and values in (["--version"], ["sandbox", "status"])
        if name == "find":
            allowed = allowed and not any(v.startswith(("-exec", "-ok", "-delete", "-fprint", "-fls")) for v in values)
        if name == "rg":
            allowed = allowed and not any(v.startswith(("--pre", "--hostname-bin")) for v in values)
        if not allowed:
            raise Denied("session_locked")


_SETS_AUTHORIZATION = re.compile(rf"({GIT_VAR}|{GOVERNANCE_VAR})['\"]?\s*\]?\s*\+?=")


def check_shell(root: Path, command, cwd=None, locked: bool = False) -> None:
    if not isinstance(command, str):
        raise Denied("invalid_command")
    if "\0" in command or "\x01" in command or "\x02" in command:
        raise Denied("shell_not_parseable")
    if _SETS_AUTHORIZATION.search(command):
        raise Denied("authorization_cannot_be_set_by_a_command")
    shell = Shell(root, cwd)
    shell.check(command)            # the full policy first: it gives the precise reason
    if locked:
        Shell(root, cwd, locked=True).check(command)
    elif not shell.only_reads and pii_scan.PUBLIC_MENTION.search(command):
        deny_findings(lambda: pii_scan.command_findings(root, command))


def command_label(command) -> str:
    """The name of the first program, if it is a well-known one. Never its arguments."""
    try:
        words, _ = Shell(integrity.ROOT)._unwrap(list(lex(str(command))[0][0].words))
        name = os.path.basename(words[0])
    except (Denied, ParseError, IndexError, RecursionError):
        return "other"
    known = (name in READERS or name in LOCKED_ALLOWED or name in DESTROYERS or name in COPIERS or name in SHELLS
             or name in ("pytest", "tee", "touch", "mkdir", "ln", "sed", "awk") or _INTERPRETER.match(name))
    return name if known else "other"


# --- decision -----------------------------------------------------------------------

def deny_findings(scan) -> None:
    try:
        rules = scan()
    except pii_scan.ScanUnavailable as error:
        raise Denied("privacy_scan_unavailable", detail=str(error)) from None
    if rules:
        raise Denied("identifier_in_public_output", detail=", ".join(rules))


def check_edit(root: Path, tool: str, inputs: dict, cwd=None) -> Target:
    target = locate(root, inputs.get("file_path") or inputs.get("notebook_path"), cwd)
    if target.category in integrity.DATA_CATEGORIES:
        raise Denied("protected_data", target.category)
    if target.rel is None:
        raise Denied("outside_project")
    if target.category == integrity.ANCHORS:
        raise Denied("governance_anchor", target.category)
    if target.category == integrity.INSTRUCTIONS and governance_ticket() is None:
        raise Denied("governance_edit_not_authorized", target.category)
    if target.category == integrity.GIT_DIR and not git_authorized():
        raise Denied("git_change_not_authorized", target.category)
    if pii_scan.is_public(root, target.rel):
        deny_findings(lambda: pii_scan.edit_findings(root, tool, inputs, target.rel))
    return target


HELP = {
    "governance_anchor": "Anchors are changed by a person only. Write a patch to output/governance/proposals/<ticket>.patch instead.",
    "governance_edit_not_authorized": "A person must start the session with the governance variable, and accept the result.",
    "git_change_not_authorized": "A person must start the session with the Git variable, or run the command.",
    "identifier_in_public_output": "Mask the identifiers with the project's own rules before writing.",
    "session_locked": "Only simple read-only commands run until a person accepts a baseline in a separate terminal "
                      "(.claude/hooks/README.md).",
    "shell_not_parseable": "Simplify the command, or put the program in a file.",
}


def decide(root: Path, payload: dict) -> None:
    """Raise Denied, or return to allow."""
    tool = str(payload.get("tool_name") or "")
    inputs = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    cwd = payload.get("cwd")
    reasons = integrity.lock_reasons(root)
    if tool in SHELL_TOOLS:
        try:
            check_shell(root, inputs.get("command"), cwd, locked=bool(reasons))
        except Denied as denied:
            if denied.rule == "session_locked":
                denied.detail = ", ".join(reasons)
            raise
    elif tool in EDIT_TOOLS:
        try:
            target = check_edit(root, tool, inputs, cwd)
        except Denied as denied:
            if denied.rule != "privacy_scan_unavailable" or not reasons:
                raise
            target = None
        if reasons:
            raise Denied("session_locked", detail=", ".join(reasons))
        if target and target.category == integrity.INSTRUCTIONS:
            file = root / target.rel
            audit.append(root, event="pre-tool", tool=tool, decision="allow", category=target.category,
                         path=target.label, ticket=governance_ticket(), session=session_id(payload),
                         sha256_before=integrity.file_sha256(file) if file.is_file() else None)
    elif tool in WORKTREE_TOOLS:
        if not git_authorized():
            raise Denied("git_change_not_authorized", integrity.GIT_DIR)


def main() -> int:
    try:
        payload = integrity.read_payload()
    except Exception:
        print("Denied: the hook input could not be read.", file=sys.stderr)
        return 2
    root = integrity.ROOT
    try:
        decide(root, payload)
        return 0
    except Denied as denied:
        message = f"Denied by the governance guard: {denied.rule}"
        message += f" [{denied.category}]" if denied.category else ""
        message += f" ({denied.detail})" if denied.detail else ""
        print(f"{message}. {HELP.get(denied.rule, '')}".strip(), file=sys.stderr)
        tool = str(payload.get("tool_name") or "")
        inputs = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        try:
            audit.append(root, event="pre-tool", tool=tool if re.fullmatch(r"\w{1,60}", tool) else "other",
                         decision="deny", rule=denied.rule, category=denied.category, session=session_id(payload),
                         command=command_label(inputs.get("command")) if tool in SHELL_TOOLS else None)
        except Exception:
            print("The denial could not be written to the audit log.", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"Denied: the guard failed ({type(error).__name__}).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
