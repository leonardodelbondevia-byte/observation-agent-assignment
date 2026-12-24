# Governance hooks

The hooks raise alarms and block what they recognize. Trust does not come from them: it comes from a check that a person runs outside Claude Code, with system tools and an anchor file that Claude cannot write.

## What is protected

| Category | Files | `permissions.deny` | `guard.py` | Sandbox `denyWrite` | Integrity | Released by |
|---|---|---|---|---|---|---|
| corpus | `corpus/**` | yes | yes | yes | yes | never |
| manual-csv | `data/manual/**` | yes | yes | yes | yes | never |
| backups, quarantine | `data/cache/backups/**` | yes | yes | yes | yes | never |
| governance-anchors | `.claude/settings.json`, `settings.local.json`, `integrity.json`, `hooks/`, `audit/`, `state/` | no | yes | yes | settings.json and hooks | never; a person edits them |
| governance-instructions | the rest of `.claude/` | no | yes | yes | yes | `OBSERVATION_AGENT_GOVERNANCE_EDIT=<ticket>`, Edit/Write only |
| Git changes | history, index, `.git/**`, worktrees | no | yes | no | no | `OBSERVATION_AGENT_GIT_AUTHORIZED=1` |
| public output | `output/`, `docs/`, `NOTES.md`, published files of `data/analysis/` | no | identifier scan | no | no | mask the identifiers |

Git and `.claude/` are not in `permissions.deny` because a deny rule cannot be released by a variable. Both variables must be in the environment that starts Claude Code; a command cannot set them.

## Files

| File | Runs on | Does |
|---|---|---|
| `guard.py` | PreToolUse | Denies before the tool runs |
| `integrity.py` | SessionStart, PostToolUse, PostToolUseFailure, Stop, SubagentStop | Compares digests, records an alert. Never writes the baseline and never clears an alert |
| `config_guard.py` | ConfigChange, and inside the two above | Refuses settings that weaken the protections, and any project hook that is not exactly a required one (`REQUIRED_HOOKS`) |
| `pii_scan.py` | inside `guard.py` | Applies the project's own privacy rules to new public text |
| `audit.py` | library | Hash-chained log, `.claude/audit/governance.jsonl` |
| `accept_baseline.py` | a person only | Accepts a new baseline |

The session becomes read-only (a short list of commands such as `cat`, `grep`, `ls`, `git status`, `sha256sum`) when no baseline was accepted, when an alert is open or when a settings file is weak. Any hook error denies.

## Accepting a baseline

Always in a **separate terminal**, never inside Claude Code and never with the `!` prefix.

1. Check the anchor files with system tools only. No project code runs here.

   ```bash
   cd <project>
   sha256sum -c ~/.config/observation-agent/trust-anchor.sha256
   find .claude/hooks ! -type d | sort
   ```

   The second command matters: `sha256sum -c` does not report added files. The list must hold the files of the table above and this README, nothing else.
   The anchor file does not exist before the first acceptance. In that case read `settings.json` and every file in `hooks/` instead.

2. Review what changed: the patch you applied, or `git diff -- .claude` and the new files.

3. Accept, and type the ticket again when asked.

   ```bash
   python3 -I .claude/hooks/accept_baseline.py --ticket <id> --reason "<why>"
   ```

   Add `--update-anchor` for the first acceptance and whenever `settings.json` or a hook changed. Add `--reset-audit` only after investigating a broken audit log; the broken log is kept under another name.

4. Start a new Claude Code session.

The script refuses inside a Claude Code session (`CLAUDECODE` or `CLAUDE_CODE_*` set), without a terminal, with a mistyped ticket, with weak settings, and when the anchor does not match and `--update-anchor` was not given.

## Changing a hook or the settings

Claude writes a proposal to `output/governance/proposals/<ticket>.patch`. A person reviews it, applies it in a separate terminal and accepts as above. Claude never writes an anchor file.

## Known limits

- **Shell analysis reads text.** A path built at run time inside a program can pass `guard.py`. The sandbox blocks that write and the integrity check detects it. Git has no such second layer: a program that hides a Git command from the text analysis is not blocked, only visible in `git log` and `git reflog`.
- **PostToolUse runs after the tool.** It detects, it does not undo.
- **PostToolUseFailure also runs after the tool.** A failed command may already have changed files, so the integrity check still runs. The log keeps the tool, `Exit code N` or `other`, and `is_interrupt`; never the error text or its digest, a path or a command. A call denied by PreToolUse is recorded by `guard.py`.
- **A person can bypass everything:** commands with `!`, `--settings`, `--bare`, `--dangerously-skip-permissions`, or setting the variables. Only managed settings could prevent that.
- **The audit chain has no key.** It shows accidental or partial tampering; someone who can write both the log and its head can rebuild it.
- **`integrity.json` is not in the external anchor**, because it changes with every acceptance. Its digest is recorded in the audit log and compared on every check.
- **The identifier scan covers rules, not meaning.** Emails, phone numbers, original mailbox names, reviewed terms and labelled commercial numbers are found; an ordinary personal name is not. Files written by a program are checked by the project's own validators, not by this scan.
- **The privacy rules come from `src/`.** If `privacy_guard.py`, `commercial_ids.py` or `corpus_paths.py` change, public writes stop until a person accepts, because hooks must not run unreviewed code outside the sandbox.
- **Only the listed tools are guarded.** MCP tools are not matched.
