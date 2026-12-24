# Build assignment: an observation agent

You are given a company's email archive. Build a system that reads all of it, works out where that company is losing time, proves every claim it makes, and puts the result on a dashboard. It should also act on what it finds rather than only describing it.

Claude Code is the runtime here. The thing you deliver runs inside it and is driven by it. That is the exercise.

## The corpus

A subset of the Enron email archive, 3,240 messages, at `corpus/` in this repo. It is raw. Some messages have no usable date. Some are duplicated. One is enormous. The formatting is inconsistent because it came off a real mail server in 2002.

It is about thirty times larger than a single context window. Everything about this assignment follows from that.

## What it has to do

One command, and the system:

1. Reads every message in the corpus. Not a sample.

2. Identifies the recurring processes at that company: the work that happens over and over, who touches it, how often, and where it stalls.

3. Ranks the automation opportunities. Each one carries an estimate of hours per month and dollars per month at a blended $85/hour.

4. Cites everything. Every process and every opportunity traces back to specific messages, each carrying a verbatim quote. A claim that cannot name its evidence does not ship. I will pull claims at random and check them against the raw files.

5. Acts. For the opportunities above a threshold you choose, produce a drafted artifact someone could use the next morning: a written SOP, a draft email, a checklist, a template. You decide what is worth producing, and you defend that decision in your notes.

6. Serves a dashboard on localhost. Ranked opportunities, the running dollar total, and drill-through on every claim. If I cannot click a number and land on the message it came from, the dashboard is not finished. It should look like something I would put in front of a client president.

## Constraints

- No paid API keys and no API spend, yours or mine. It runs on your Claude Code subscription. Wanting to buy tokens means the design went wrong somewhere.
- A full run completes unattended in under 30 minutes.
- Re-running against an unchanged corpus does not repeat finished work.
- Anything that has to be exactly right is deterministic code rather than a model call. Parsing, deduplication, the hours and dollars arithmetic, citation validation, the server. I will check whether a model was left holding any of it.
- Tests pass without invoking a model at all.
- Python or TypeScript for the deterministic parts.
- Everything runs locally.

## What to send back

- The repo.
- Your `.claude/` directory exactly as you used it. CLAUDE.md, subagents, skills, hooks, slash commands, settings, whatever you built.
- `NOTES.md`, two pages at most. How you drove Claude Code. What you handed to subagents and why. How you budgeted their context. What you ran in parallel. Where Claude Code got it wrong and how you caught it before it reached the output. What you would build next with another week.
- In those notes, tell me where your system is most likely to be wrong, and what it took on faith because you had no way to check it.
- The output of one real run: the report, the dashboard, the run logs, and the drafted artifacts.

Push all of it to your own repo and send me the link.

---

## Implementation: deterministic email analysis

Everything above this line is the assignment brief. This section documents the implementation: ingestion, metadata analysis, body extraction, operational cases, consolidated opportunities, drafted artifacts and the dashboard. It uses no model, no network and no paid API.

### Installation

Python 3.11 or later. The package has no runtime dependencies; `[dev]` adds pytest and jsonschema for the tests.

```bash
python -m venv .venv
. .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -e '.[dev]'
```

This installs five console scripts: `observation-run`, `observation-ingest`, `observation-analyze`, `observation-artifacts` and `observation-dashboard`. Run them from the repository root (the folder that holds `corpus/` and `scripts/privacy_audit.py`), or pass `--root PATH`; `observation-run` and `observation-dashboard` refuse to start anywhere else. Without installing, every command also runs as `python -m observation_agent.<module>` with `PYTHONPATH=src`.

Quick start, from a fresh clone:

```bash
observation-run                      # ingest, analyze, verify, audit, draft and validate the artifacts
observation-dashboard --port 8000    # then open http://127.0.0.1:8000/
```

### One command

```bash
python -m observation_agent.run            # or observation-run after pip install -e .
python -m observation_agent.run --check    # read-only: verify, audit, validate; writes only the log
python -m observation_agent.run --force    # rerun the analysis and regenerate the artifacts
python -m observation_agent.run --details  # SENSITIVE: exception messages and audit details on stderr only
```

The command runs six stages in this order, each through the function that already exists:

1. ingestion (`ingest.ingest`);
2. analysis (`pipeline.analyze`);
3. verification of the analysis against its manifest (`pipeline.verify`, which writes nothing);
4. privacy audit of `opportunities.json` (`scripts/privacy_audit.py`);
5. artifact generation (`artifacts.cli.generate`);
6. validation and privacy audit of the written artifacts.

Every stage keeps its own cache, so a rerun over an unchanged corpus repeats no finished work. A failed stage stops the run: the stages after it are reported as `not_run`, and the exit status is 1. An out-of-date report in `docs/` is a warning, not a failure; the command never rewrites `docs/`.

Each run writes `output/logs/run-<UTC time>.jsonl`, one line per stage plus a start and an end record. The log holds:

- statuses, counts, durations and rule names;
- the opportunity and artifact identifiers;
- paths relative to the repository root.

It never holds corpus text, reviewer text, quotes, mailbox names, absolute paths or exception messages; an exception is logged by its type only. Every value derived from the data passes the production privacy rules, with Message-IDs masked, or is withheld. `--details` output never reaches the log.

The individual commands below still work on their own.

### Running it

```bash
python -m observation_agent.ingest                # corpus/ -> data/cache/inventory.jsonl
python -m observation_agent.analysis.pipeline     # inventory + corpus/ -> data/analysis/
python -m observation_agent.analysis.pipeline --verify   # regenerate in a temp dir, compare with the manifest
python -m pytest                                  # no model or network needed
```

`observation-analyze` is the same command as a console script, available after `pip install -e .` (`pip install -e '.[dev]'` adds pytest and jsonschema for the tests). Options: `--inventory PATH`, `--output-dir PATH`, `--manual-dir PATH` (default `data/manual`), `--no-manual` (skip the case files; the case outputs are written empty), `--corpus PATH` (default `corpus`), `--no-corpus`, `--force`, `--verify` (see [Privacy and regeneration](#privacy-and-regeneration)).

`--corpus` points at the raw messages. Opportunity citations are checked against them: the Message-ID header must match, and every quote must appear in the raw file (after quoted-printable decoding when needed). The run stops if the directory is missing, a cited file is missing, or a Message-ID does not match; a quote that does not appear in the raw file is not published (see [Opportunities](#opportunities)). `--no-corpus` skips these checks; `opportunities.json` is then written with `"status": "skipped"` and no opportunities, and the manifest records `raw_corpus_checked: false`, so a later run with the corpus is never treated as up to date.

The analysis reads the inventory, the files in `data/manual/` and, for the opportunity checks, the raw files in `corpus/`, and never writes to any of them. A full run over the 3,240-file corpus, extraction, cases and opportunities included, takes about three seconds.

### Modules (`src/observation_agent/analysis/`)

| Module | What it computes | Kind of finding |
|---|---|---|
| `normalize.py` | Subject normalization (RE/FW stripped), subject templates (dates, months, weekdays, numbers masked), body fingerprints, subject words, singular/plural merging of subject words | helpers |
| `loader.py` | One analysis message per unique email, with the paths of all its duplicate copies; date quality (`ok`, `missing`, `invalid`, `outlier`) | observed |
| `participants.py` | Per-address sent/To/Cc counts, counterparts, X-From display names, first and last seen; directed sender-to-recipient edges, flagged when reciprocal; domains; mailbox anchors (the address present in more than half of a mailbox's messages) | observed |
| `participants.py` (aliases) | Address pairs that may belong to one person, with the signals and counter-evidence behind each; never merged | inferred |
| `subjects.py` | Recurring normalized subjects, recurring templates, recurring subject words (singular and plural counted together) | observed |
| `frequency.py` | Monthly volume (UTC) by mailbox, weekday and hour of day (sender's local time), monthly series for the busiest senders | observed |
| `threads.py` | Conversation threads and their ordered message sequences, with time between steps and response times (hours until the next message from a different sender, which may be a forward rather than an answer) | inferred |
| `patterns.py` | Candidate process patterns from recurrence | inferred |
| `extract.py` | Runs the body extractors (see [Body extraction](#body-extraction)) over the inventory text, maps their results to one schema, validates every span | observed, inferred or hypothesis per record |
| `cases.py` | Links the hand-curated cases in `data/manual/` to messages, threads, extractions and candidates; checks their claims (see [Operational cases](#operational-cases)) | reviewer assertion, with checks and links |
| `opportunities.py` | Consolidates the case groups and selected recurring patterns into ranked opportunities, with frequency, effort and automatable effort as hypotheses, and checks every citation against the raw files (see [Opportunities](#opportunities)) | inferred, hypothesis |
| `pipeline.py` | Orchestration, caching, citation and span checks, outputs, CLI | - |

### Observed facts and inferences

Every finding has `finding_type: "observed"` or `"inferred"`.

- **Observed** findings are counts and dates taken directly from headers. They carry no confidence score, because there is nothing to be unsure about beyond the parsing.
- **Threads are inferred.** The corpus has no `In-Reply-To` or `References` headers, so threads are rebuilt by a fixed rule. An original message (no RE/FW prefix and no quoted chain in its body) starts a new thread. A continuation joins the most recent thread with the same normalized subject that shares a participant and was active within 30 days. Continuations are replies, forwards, and messages whose body quotes an earlier one: Lotus Notes forwards often keep the subject unchanged and only add a "Forwarded by" block. Each thread records the method, whether its root is an original message, and a confidence: `high` when it is, `medium` when the thread starts with a continuation whose original is not in the corpus, `low` for messages without a subject or usable date.
- **Process candidates are inferred.** There are three detectors:
  - `recurring_subject_template`: the same subject template in at least 3 separate threads starting on at least 3 distinct days (replies to one thread count once, and a same-day burst is not recurrence).
  - `repeated_body_template`: the same body text, apart from dates and numbers, on at least 3 distinct days.
  - `subject_term_family`: one subject word shared by at least 8 threads and 3 templates, at least 2 of which recur on their own. Confidence is capped at `medium`. A plural joins its singular ("deals" into "deal") only when both forms occur in the corpus, by fixed suffix rules with a short list of words that are not plurals ("gas", "news", "status"). The forms are listed under `term_forms`.

  Cadence is measured once and used for both the label and the "regular spacing" confidence point, so the two cannot disagree. Gaps between distinct start days are counted in business days, so a Friday-to-Monday gap counts as one. With at least 5 distinct days and an interval CV of at most 0.6, spacing is `regular` and gets a band (`daily`, `weekly`, `every two weeks`, `monthly`, `every few months`). Otherwise the label is `irregular`, or `too few occurrences to judge`, with the number of days, the span and the median gap, and no band. When a label contains a frequency word ("daily", "weekly", "monthly"), `stated_frequency` records whether the observed spacing matches it. The word in the subject is never taken as evidence of a schedule.

  A candidate's label is always text from the messages. The analysis never names a department, owner or purpose. Each candidate has separate `observed` metrics (occurrences, months, spacing between occurrences, core participants, response times, share of templated bodies), an `inference` sentence, and a `confidence` with a numeric score and the reason for every point. Mailbox anchors never earn the "stable participant" point: they appear in most messages of their mailbox because of how the archive was collected. The thresholds are written into `process_candidates.json` under `criteria`.

### Traceability

Every finding cites its messages as `{"path", "message_id"}`, with the path relative to `corpus/`. Large aggregates (participants, relationships, domains, mailbox anchors, months, weekdays, hours, sender series) use that compact form. Threads, subjects and candidates also include date and subject. `messages.jsonl` maps each path to its duplicate copies and thread.

Before writing outputs, the pipeline checks every citation: the path must be an analyzed message, and the Message-ID must match the inventory. If any citation fails, the run stops. The real run checks 81,405 citations in the metadata outputs (recorded in `summary.json`), plus 1,157 citations and 1,703 text spans in the extraction outputs (recorded in `extraction_summary.json`), and 621 citations and 404 text spans in the case outputs (recorded in `case_summary.json`). The opportunity stage checks its 222 citations against the raw files in `corpus/` and against the inventory (recorded under `validation` in `opportunities.json`). These counts are kept separate so that `summary.json` is unaffected by extraction and cases.

### Incremental and deterministic

- Outputs are sorted with explicit tie-breakers and contain no timestamps, so an unchanged inventory produces byte-identical files.
- `manifest.json` records the inventory hash, the SHA-256 of each file in `data/manual/` (`manual_inputs`), a code version, the pattern `criteria`, the `extraction_config`, the `case_config` and the hash of each output. The code version is a digest of every analysis module (`extract.py` included), `parser.py` (whose quote marker both analysis and extraction use) and the body extractors `entities.py`, `relations.py`, `extraction.py` and `evidence.py`. If all of these match, the run is skipped. Changing the inventory, a manual file, any of that code, the criteria, the extraction or case config, or any output file triggers a rerun. `cases.py` is covered by the code version because it is an analysis module.
- Per-message features are cached in `messages.jsonl`. The cache key is the message sha256 plus a digest of the feature code (`normalize.py`, `loader.py`, `parser.py`), so a cache from older code is never reused.

### Outputs (`data/analysis/`)

"In Git" says whether the file is versioned. Files marked "local" hold addresses, names, subjects or communication graphs from the corpus. They are listed in `.gitignore`, regenerated by the pipeline, and checked against `manifest.json` (see [Privacy and regeneration](#privacy-and-regeneration)).

| File | In Git | Contents |
|---|---|---|
| `summary.json` | yes | Corpus statistics, split into `observed` and `inferred` |
| `report.md` | yes | Readable summary that names no person: participants by rank and domain, templates, alias counts, top 20 candidates with evidence |
| `messages.jsonl` | local | One line per unique message: features, date quality, duplicate paths, thread |
| `threads.jsonl` | local | One line per thread: sequence, response times, reconstruction notes |
| `participants.json` | local | Addresses, domains, mailbox anchors and alias candidates |
| `relationships.json` | local | Directed sender-to-recipient edges |
| `subjects.json` | local | Recurring subjects, templates and words |
| `frequency.json` | local | Monthly (UTC), weekday and hour (sender's local time) buckets, sender series; undated messages listed separately with their raw Date header |
| `process_candidates.json` | local | Criteria and ranked candidates, with their participants |
| `extractions.jsonl` | yes | One line per confirmed extraction (entity, relation or flow volume) in the unified schema below |
| `flow_review.jsonl` | yes | Flow-like text in no recognized format, and rejected flow lines. Listed for review only; no values |
| `extraction_summary.json` | yes | Extraction counts, the extraction config, and the number of spans and citations validated. No volume totals |
| `cases.json` | yes | One record per hand-curated case: the reviewer's text, resolved citations, claim checks, volume comparisons, support status and its reasons, event and restatement messages |
| `case_links.jsonl` | yes | One line per link between a case and a message, thread, extraction, candidate or other case, marked as evidence or context, with confidence and reasons |
| `case_summary.json` | yes | Case counts, the case config, the manual file hashes, the effort assumptions (marked unused here; `opportunities.py` uses them), and the number of spans and citations validated. No hours or dollars: those are in `opportunities.json` |
| `opportunities.json` | yes | Ranked opportunities from the reviewer's case groups and selected recurring patterns: frequency, effort (low, base, high), automatable effort as a hypothesis, citations checked against the raw files, participants by role and domain. Proven savings are always null. Schema: `src/observation_agent/analysis/opportunities.schema.json` |
| `manifest.json` | yes | Inventory and manual file hashes, code version, configurations, and the SHA-256 of every output, local ones included |

### Privacy and regeneration

The corpus is a subset of the Enron email archive, supplied with this assignment in `corpus/`. It holds the names, email addresses, phone numbers and, in a few messages, home addresses of real people. This repository is meant to be private and shared only with the people evaluating it.

The analysis outputs do not add to what is published:

- **Not versioned:** the seven aggregated outputs marked "local" above. They profile individual addresses (activity, counterparts, inferred aliases) in ways the raw messages do not, so they stay on the machine that runs the pipeline. `data/cache/` (the inventory, with full message bodies) is not versioned either.
- **Versioned:** code, tests, `data/manual/effort_assumptions.csv`, the summaries, the extraction, case and opportunity outputs, the report and the manifest. Extraction, case and opportunity records cite messages by corpus path and Message-ID with short verbatim spans (at most 116 characters in the current outputs; `opportunities.json` allows up to 200), which the citation requirement needs.
- **Not versioned either: the two reviewer case files** (`data/manual/opportunity_evidence.csv` and `data/manual/opportunity_groups.csv`). They hold the meter, contract and deal numbers that the case claims are checked against, so they stay on the machine that runs the pipeline; `cases.json` publishes their content with those numbers masked. Without them a clone cannot rebuild or verify the case and opportunity outputs: `observation-run --check` fails on the manual inputs.
- **Commercial identifiers are masked.** Meter, contract and deal numbers read `[METER_ID]`, `[CONTRACT_ID]` and `[BUSINESS_ID]` in every versioned output, artifact and dashboard response, and a reviewer case id carries `m1`, `m2` where it held a meter number. See [Commercial identifiers](#commercial-identifiers).
- **`opportunities.json` names no person.** Participants appear by role and domain only, names are group names or masked subject templates, and excluded recurring patterns are listed by id and reason, without their labels. Its quotes pass a privacy check first (see [Opportunities](#opportunities)); that check is a partial protection, not anonymization. A read-only audit of the whole file can be reproduced with `python scripts/privacy_audit.py` (after ingestion); `docs/privacy_audit.md` holds its aggregate result. A result with no flags does not guarantee that no personal data is published.
- **`report.md` names no person.** Participants appear by rank and domain only, possible aliases are counted but not listed, and any address in a candidate's reasons is reduced to its domain ("[address at calpine.com]"). Citations keep the path and Message-ID. The full per-address findings are in `participants.json` and `process_candidates.json`, which are local.
- **Corpus paths carry public mailbox identifiers** (`mailbox_01` to `mailbox_04`), not the names of the archive directories. See [Public mailbox identifiers](#public-mailbox-identifiers-and-checking-a-citation).

Nothing is lost by not versioning the local outputs. Ingestion and analysis are deterministic: a fresh ingest of `corpus/` reproduces the inventory byte for byte, and the pipeline then reproduces every output byte for byte. To check a clone against the versioned manifest:

```bash
python -m observation_agent.ingest                           # corpus/ -> data/cache/inventory.jsonl
python -m observation_agent.analysis.pipeline --verify       # writes nothing; exit status 1 on any mismatch
python -m observation_agent.analysis.pipeline                # writes the local outputs into data/analysis/
```

`--verify` regenerates every output in a temporary directory and checks:

- the inventory hash, the manual file hashes, the code version, the four configurations (criteria, extraction, case and opportunity) and whether the raw corpus was checked, against the manifest;
- the SHA-256 of every regenerated output, local ones included;
- that the regenerated manifest is byte-identical to the versioned one;
- that every output present in `data/analysis/` matches the manifest.

Local outputs that are absent, as in a fresh clone, are reported as absent, not as failures.

### Public mailbox identifiers and checking a citation

Each top-level directory of `corpus/` is one person's archive, named after that person. Ingestion records every message under a public path instead, such as `mailbox_02/logistics/1963.`, and every output, artifact, dashboard response and log uses that public path. The public identifiers are assigned in the sorted order of the corpus directories, so every sort, duplicate tie-break and thread is the same as with the original names. The mapping is recomputed from `corpus/` each time it is needed (`src/observation_agent/corpus_paths.py`) and is never written to any file or log. It is a pseudonymization of path identifiers, not anonymization: message texts and quotes are unchanged, and anyone who holds the corpus can recompute the mapping.

Every read of a raw file goes through one resolver, `MailboxMap.real_file()`, which accepts only `mailbox_NN/<folder>/<file>` and refuses original names, absolute paths and `..`. A publication guard (`src/observation_agent/privacy_guard.py`) blocks any original directory name, in any case and with `-`, `_` or a space, in every published output, artifact, dashboard response and log line.

**Checking a citation against the raw files.** A citation is a public path plus a Message-ID. The Message-ID is the key into `corpus/`: it is unique to one file, except for one pair of byte-identical copies, where the folder and file name of the public path tell them apart. To find the raw message:

```bash
grep -rlF '<Message-ID from the citation>' corpus/
```

The folder and file name after the mailbox (`logistics/1963.` above) are the same in the public path and in the file found. Quotes are verbatim and can be searched in that file: `raw_check` records how each was found (`literal` for all 204 published quotes in the current output; the check also accepts a match after quoted-printable decoding). The dashboard runs the same check itself: a message page reports whether the Message-ID matches the raw file and whether each quote is found in it.

**Reviewed terms.** A word a reviewer marked for withholding is registered in `privacy_guard.REVIEWED_TERMS` by a salted SHA-256 only, never by the word. Quotes that contain it are not published, text spans that contain it are published with `text: null` and `text_status: withheld_privacy` (path, Message-ID, field and offsets stay, so the span still points at its place in the message), and other strings have the word replaced by `[withheld]`. All checks run on the unmasked records first, and the counts of what was masked are in `extraction_summary.json` and `case_summary.json` under `publication_masking`. Two terms are registered (`rt-1`, `rt-2`): a word that names a contract counterparty and a word that names a contract; each may be an organization or contract name or a family name; their reviewer case is `masked_counterparty_m1_m2`. The hash only hides the word from casual reading: anyone who holds the corpus can test its words against it.

### Commercial identifiers

Meter, contract and deal numbers are masked in every published copy: `data/analysis/` (versioned files), `output/artifacts/`, `docs/`, the run logs and every dashboard response, search included. Two layers stay separate:

- **Internal validation.** Every check runs first on the original records: the raw file through the corpus resolver, the inventory offsets, the Message-ID, the case claims and the volumes. Nothing about a check is weakened.
- **Publication.** `commercial_ids.PublicMask` then writes the copies. A number is masked by its context, never by its length alone: in free text only when a label introduces it (`meter`, `meters`, `mtr`, `deal`, `deal ticket`, `contract`, `track id`; lists such as "meters 4410 and 4411" and the dashed form "098-4410" are masked whole; after a meter label 2 or 3 digits are enough, as in "Meter 512", while every other label needs 4 or more), or after a number sign with 5 or more digits ("#555123", as `[BUSINESS_ID]`). In structured fields it goes by the declared type: a case claim of type `meter` or `identifier`, an entity's `identifier`, a relation's deal numbers, a context link's `meter`. A number followed by a unit (MMBtu, Mcf, Dth, %) or a decimal part is a quantity and stays. Dates, amounts, volumes, percentages, counts, months, paths, Message-IDs and record ids are not touched.

A span or quote whose text changed keeps its path, Message-ID, field and offsets and gets `text_status: masked_commercial`. The artifact validator and the dashboard read the original text back from the inventory at those offsets, check that masking it gives the published text, and run the raw-file check on the original; the original is held in memory only. Markers name the category only: two different meters both read `[METER_ID]`. A per-identifier token would need either a stored table or a hash of a short number, which anyone can reverse by trying every number, so neither is published. Reviewer case ids replace a meter number stated in the case name by `m1`, `m2` (its position in the name); the table from old to new id is built in memory from the local manual file and never written.

The pipeline refuses to write a versioned output that still holds a labelled number or an original case id. `scripts/privacy_audit.py` (both modes) counts the markers and every digit group that equals a number labelled as an identifier anywhere in the inventory (paths, Message-IDs, record ids, hashes, dates and years set aside); that count must be zero. Limits: the corpus in `corpus/` is versioned and holds every original number; any path and offsets lead to the original for whoever holds the corpus, by design; record ids are digests of the record's content, original number included, so a determined reader without the corpus could test candidate numbers against them; and an identifier written with no label and no number sign is not recognized as one in free text (the audit's count covers only numbers labelled somewhere in the corpus).

#### Organization and place names in case ids and quotes

Each name was looked at on its own; none is treated as personal data by rule, and none was masked by this step. Case ids and group names keep them because they name the facility, delivery point or counterparty the case is about, which a reader needs to follow the evidence.

| Public case id | What the name is, read in context | Decision |
|---|---|---|
| `southern_union_lockhart`, `rusk_lone_star`, `texaco_fee`, `south_katy`, `sarco_lateral_m1`, `meter_m1`, `hpl_m1`, `bammel_m1`, `enerfin_m1`, `four_square_m1`, `texoma_gsu_m1`, `teco_m1`, `el_campo_m1`, `butane_m1`, `texoma_tejas_m1`, `mt_belvieu_m1`, `pasadena_m1`, `texas_city_m1`, `hungerford_m1` | a company, pipeline, plant, gas unit, town or county | kept |
| `wellhead_meters_m1_m2` | a generic description | kept |
| `masked_counterparty_m1_m2` | its two uncertain words are reviewed terms `rt-1` and `rt-2`, withheld everywhere | withheld (pending review) |
| `hoff_heller`, `hughes_1_cmp`, `crow_oconnor_m1`, `brown_common_point_m1`, `decker_m1`, `tatton_m1` | lease, well, farm or delivery-point names that read like family names; the data does not show whether a person is meant | kept, **pending a reviewer's decision**; not masked by presumption |

One validated quote context on a message page names a gas company (the counterparty of `four_square_m1`); it is an organization and is kept.

### Manually curated source material (`data/manual/`)

These files were written by hand. The pipeline reads them read-only through `cases.py` and never writes, recreates or updates them. Their SHA-256 hashes are stored in the manifest, so editing one triggers a rerun, and they are hashed again after reading, so a file changed during a run stops it.

| File | Contents |
|---|---|
| `opportunity_evidence.csv` | One row per reviewed case: the source message paths, the exception type, the documented issue, the requested action, the outcome, the assessed automation potential and the evidence status |
| `opportunity_groups.csv` | The group assigned to each case in `opportunity_evidence.csv`, joined by `case_id` |
| `effort_assumptions.csv` | Low, base and high minute estimates for each handling activity, all marked `hypothesis` |

The first two files hold meter, contract and deal numbers and the case ids built from them, so they are kept local (listed in `.gitignore`); their content is published in `cases.json` with those numbers masked (see [Commercial identifiers](#commercial-identifiers)). `effort_assumptions.csv` holds no identifier and is versioned.

Before any case is built, the loader checks the exact columns of each file, that every `case_id` is unique and has exactly one group, and that every effort row has integer minutes with `low <= base <= high` and `estimate_type: hypothesis`. A malformed file stops the run before any output is written.

How to read them:

- **Opportunity classifications are preliminary.** The automation potential and the grouping of each case reflect a reviewer's judgement of a small sample. They have not been validated against the full corpus or by the people who did the work.
- **Effort estimates are unvalidated hypotheses.** No minute value was measured from the data, timed, or confirmed by anyone involved. `case_summary.json` carries them with `used_in_calculations: false`; `opportunities.py` uses them to estimate hours and dollars. Those figures are hypotheses, not measured or proven savings, and no ROI is claimed.
- Before any of these figures supports a decision, the estimates should be replaced with measured or confirmed values.

### Operational cases

`analysis/cases.py` links each case in `opportunity_evidence.csv` to the rest of the analysis. Four levels stay distinct:

| Level | Source | Nature |
|---|---|---|
| Message | inventory | observed |
| Thread | `threads.jsonl` | inferred, with a reconstruction confidence |
| Operational case | `data/manual/` | reviewer assertion (`finding_type: "reviewer_assertion"`), never a fact |
| Recurring process | `process_candidates.json` | inferred |

**Citations.** Each path in `source_paths` is resolved to an analyzed message and its Message-ID. A path that names a removed duplicate copy resolves to the kept copy (`resolution: "duplicate_copy"`), and the path as written stays in `cited_path`. A path that does not resolve is kept with `resolved: false` and `reason: "citation_unresolved"`, the case becomes `inconclusive`, and the run continues. The original `source_paths` text is kept in `manual_source_paths`.

**Claim checks.** Only claims that can be checked deterministically are checked, against the cited messages only:

- `meter`: numbers after "Meter"/"Meters" in `case_name` (the case's anchor);
- `volume_mmbtu`: numbers followed by "MMBtu" in `documented_issue`;
- `identifier`: standalone 5-9 digit numbers (deals, contracts, track IDs) in `documented_issue`, `requested_action` and `outcome`;
- `date`: listed with `result: "not_checked"`.

Each claim records where it was found (`found_own_text`, `found_quoted_only`, `not_found`), every matching span with its field and offsets, and a confidence. `high` needs a label, a unit or a matching extraction; `medium` a literal number of 5 or more digits or a formatted volume; `low` covers quoted-only text and short bare numbers ("10", "6884"), which occur in too many unrelated places to count on their own. The subject counts as the sender's own text only in an original message: the subject of a reply or forward is inherited, and so is the subject of a message that quotes another cited message (Lotus Notes forwards keep the subject without a prefix).

**Volumes.** Each volume claim is compared with the flows extracted from the sender's own text of the cited messages: `consistent`, `conflict` or `no_extraction`. The manual value and every extracted total are both kept, and on a conflict neither is chosen. Flows found in quoted text are listed in `quoted_flows_excluded` and never compared, added or counted.

**Support status.**

- `supported`: every checkable claim was found in the sender's own text at medium or high confidence, with no volume conflict.
- `partially_supported`: some claim was found only in quoted text, only by a weak match, not at all, or conflicts with an extracted volume.
- `inconclusive`: a citation did not resolve, no anchor meter was found, or the case has no checkable claim.

`supported` means only that the checkable claims were found in the available evidence. It does not prove the process, does not mean the requested action was completed, and does not confirm the manually entered outcome. Every case states this in `support_scope`. `outcome_review` keeps the outcome text, flags with `claims_completion` whether it asserts that something was done, and is always `machine_verified: false`: no deterministic check of an outcome exists. No status is derived from an outcome, a requested action or a question, and relation hypotheses keep `evidence_status: "hypothesis"`.

**Events and restatements.** A cited message is an `event` when the case's claims or an own-text flow appear in its own text, and a `restatement` when its claim evidence is only quoted or it quotes another cited message. A restatement is never counted as a new event or volume. For example, `mailbox_01/logistics/1106.` repeats `mailbox_01/logistics/1090.` in `crow_oconnor_m1`.

**Links** (`case_links.jsonl`). Each link has a type, a target, a confidence with its reasons, `is_evidence`, and its evidence:

| Link type | Evidence? | Confidence |
|---|---|---|
| `cited_message` | yes | `curated`: cited by the reviewer; path and Message-ID resolved |
| `entity` | yes if the case names the identifier, otherwise no | `high` if named by the case, otherwise `low` |
| `relation` | yes | `high`/`medium`/`low` for observed/inferred/hypothesis; at most `medium` when quoted |
| `flow` | yes for own text; no for quoted text | `high` for own text; `low` for quoted text |
| `thread` | no (a thread only groups messages) | the thread's reconstruction confidence |
| `thread_context_message` | no | always `low` |
| `identifier_context_message` | no | always `low`: another message outside the case's threads that names the anchor meter in its own text |
| `process_candidate` | no | the candidate's confidence, `low` for subject-word families; a cited message belongs to the pattern, and the case is not the process |
| `case_overlap` | no | always `low` |

Context links never contribute to `support_status`, `event_messages`, volumes or event counts. Two cases that share a message, meter, contract or deal get a `case_overlap` link in each direction listing what they share. They are never merged or treated as the same case.

**Validation.** Before writing, the pipeline:

- checks every case and link citation like any other;
- checks every claim and link span against the stored inventory text, including its quoted-text flag;
- checks that every link target exists;
- checks that context links are never evidence and are at their required confidence;
- checks that event and restatement messages are cited messages;
- checks that unresolved citations leave the case `inconclusive`;
- checks that no outcome is machine-verified;
- checks that volumes are compared only with own-text flows.

Any failure stops the run.

Results of the real run (27 cases, 42 cited paths, all resolved):

| | Count |
|---|---:|
| `supported` / `partially_supported` / `inconclusive` | 21 / 5 / 1 |
| Volume comparisons: consistent / conflict / no extraction | 7 / 2 / 8 |
| Claims found in own text: meters / volumes / identifiers | 23 / 17 / 8 |
| Identifiers found only in quoted text | 2 |
| Dates not checked | 37 |
| Outcomes claiming completion / machine-verified | 8 / 0 |
| Links: evidence / context | 128 / 175 |
| Case pairs that overlap (never merged) | 1 |

The volume conflicts are `rusk_lone_star` (30,287 MMBtu manual, 16,529 extracted from the daily lines) and `bammel_m1` (13,043 manual, 577 extracted). The weak matches are the 4-digit meters of `masked_counterparty_m1_m2`, `teco_m1` and `wellhead_meters_m1_m2`. `hughes_1_cmp` names no meter, volume or identifier, so it is `inconclusive`. `crow_oconnor_m1` and `sarco_lateral_m1` share two cited messages and both meters, and remain separate cases.

### Opportunities

`opportunities.py` turns each group of reviewer cases into one `exception_handling` opportunity, and each recurring subject or body pattern that passes a fixed filter into one `recurring_process` opportunity. Everything is computed in Python; no model is involved. The configuration (`OPPORTUNITY_CONFIG`) is written into the output and the manifest.

- **Incident.** One reviewer case with at least one resolved event citation, dated by its earliest event message. This is a definition over a curated sample; it does not establish that each case is an independent operational incident. Messages, threads and incidents are counted separately; only incidents enter the arithmetic.
- **Effort.** Minutes per incident are the four activities in `effort_assumptions.csv` (all hypotheses). Window effort = incidents × minutes; hours = minutes / 60; dollars = hours × 85. Arithmetic is exact (Decimal) and rounded once, half up, to 2 places; dollars come from exact hours, so displayed hours × 85 can differ from displayed dollars by a few cents.
- **Automatable effort is a hypothesis.** A reviewer tag such as `detect_missing_deal` maps by prefix to an activity. The prefix does not prove the activity can be automated, and no automation rate is applied, so the figure is an upper bound.
- **Monthly figures need a frequency rule.** A heuristic, configurable rule (at least 6 incidents, 6 active months, and no month above 50% of incidents) must pass before a monthly rate or monthly value is computed. Otherwise the monthly fields are null with the reason. In the current corpus no group passes, so only window figures (the documented incidents over the observed period) are reported, and `totals.monthly` is null.
- **Four quantities are kept apart:** estimated total effort, potentially automatable effort (hypothesis), potential financial savings (the automatable effort in dollars, hypothesis) and proven savings. `savings.proven` is always null: nothing has been validated in operation.
- **Recurring patterns** have no effort assumption, so they are listed and ranked but never quantified. Excluded candidates are listed by id and reason only.
- **Citation roles** are published as `cases.py` gave them: `event`, `restatement` or `no_claim_evidence` (the path and Message-ID resolve, but none of the case's claims is in the message). Recurring patterns cite `occurrence` messages.
- **`shared_evidence` and `overlap` differ.** `shared_evidence` lists every message an opportunity cites that another opportunity also cites, whatever its role. `overlap` counts only the threads a recurring pattern shares with the *incident threads* of a case group, which are the threads of event citations, and names the group where they are counted. A restatement, a `no_claim_evidence` message or any other context message can appear in `shared_evidence` without creating an overlap. Two case groups never overlap: each incident is a case, and each case belongs to exactly one group.
- **Ranking.** Monthly-quantified first, then window-only, then unquantified; within a tier by base potential value, then recurrence (a frequency that passes the rule, then active months), confidence and evidence. Every opportunity carries its `rank_reasons`.
- **Citations are checked against the raw files.** For every cited message, the Message-ID header in `corpus/` and the inventory must both match the citation; a missing file or a Message-ID mismatch stops the run before any output is written. A quote must match the inventory at its offsets, or the run stops the same way. It must also appear in the raw file (read as text, line endings normalized, or after quoted-printable decoding); a quote that does not is dropped, not published, and counted in `validation.quotes_failed_raw_check` (0 in the current output).
- **Privacy (partial protection).** Names are collected from the X-From, X-To, X-cc and X-bcc headers and from first.last addresses. A quote is withheld if it contains an email address, a phone number, a name pair from that list, or a word that looks like a first name. Any other published free text that trips these rules stops the run; identifiers, paths, Message-IDs, group keys, reviewer tags and the configuration block are not checked by this gate. `scripts/privacy_audit.py` checks every published string, those included, and its aggregate result is in `docs/privacy_audit.md`. This is not anonymization: names that appear only in bodies, nicknames and lone surnames are not detected, and the check also withholds some harmless quotes (for example "Energy Market Report", because "Market" occurs as a first name in the headers).

### Operational artifacts

`src/observation_agent/artifacts/` drafts usable artifacts for the top opportunities. It runs after the pipeline, reads `data/analysis/opportunities.json`, `cases.json` and `manifest.json`, `data/manual/effort_assumptions.csv`, the inventory and `corpus/`, and writes only to `output/artifacts/`. It sits outside `analysis/`, so it does not change the analysis code version or manifest. No model is involved.

```bash
python -m observation_agent.artifacts              # generate (skipped when every input is unchanged)
python -m observation_agent.artifacts --force      # regenerate anyway
python -m observation_agent.artifacts --validate   # re-check what is on disk; writes nothing; exit 1 on any failure
```

**Threshold.** An opportunity gets artifacts only when all four rules pass (`ARTIFACT_CONFIG["selection"]` in `artifacts/config.py`, also written to `selection.json`):

- its rank tier is `quantified_monthly` or `quantified_window_only`, so the pipeline estimated its effort;
- its effort status is `estimated`;
- it has at least 3 incidents;
- it has at least 3 event citations with a validated verbatim quote.

Dollar value is not a rule, because every figure is an unvalidated hypothesis. In the current outputs, 4 opportunities are `quantified_window_only` and 3 pass. `op-5d29650ad7be` (1 incident, no validated quote) fails the last two rules, and `selection.json` records why.

**Outputs.** For each selected opportunity, `output/artifacts/<opportunity_id>/` holds:

- `evidence_package.json`: identifiers, the problem as the reviewer cases and their checks describe it, the proposed handling activities, the estimates (hypotheses), assumptions, limitations, every citation with its validated quote, and the hashes of the source files;
- one artifact per configured kind, in Markdown (SOP and checklist; email template and checklist; reconciliation template and checklist);
- a `.trace.json` for each artifact.

`selection.json`, `validation.json` and `manifest.json` sit at the top of `output/artifacts/`.

**Traced content.** Each artifact is a sequence of segments. A segment is either fixed template text (`render.TEXT`, which holds no digit and names no owner, deadline or policy) or a package value reached by a JSON pointer. The trace records the sequence. The validator rebuilds the artifact from the trace and the package and compares the result byte for byte, so every number, quote and reviewer sentence leads back to its place in the package.

**Validation.** Before anything is written, the validator checks the following. Any failure rejects the run: nothing is written and the exit status is 1.

- `opportunities.json` and `cases.json` match their manifest.
- Each package equals a fresh build from the analysis outputs.
- Every citation is one of the opportunity's citations in `opportunities.json`. Its Message-ID matches the raw file and the inventory, and its quote appears in the inventory at its offsets and verbatim in the raw file.
- Every figure is recomputed from the effort CSV, the incidents and the 85 USD rate. The monthly and proven-saving fields must be null.
- Every published string passes the pipeline's privacy rules.
- Estimates sit under a heading or on a line that calls them hypotheses.
- Reviewer text is labelled as a reviewer assertion.
- Every digit lies inside a package value.
- No sentence claims a saving without a negation.

**Privacy.** Generation and `--validate` check every file to publish, the manifest included, with the production rules (see [Opportunities](#opportunities)) plus an `@` outside a Message-ID:

- in JSON, every string is checked, keys, identifiers and paths included;
- in Markdown, every line is checked after masking only the exact Message-IDs of the packages;
- traces may hold only template keys and pointers.

Errors name the file, the field or line and the rule, never the text. `python scripts/privacy_audit.py --artifacts` audits every file in `output/artifacts/`, read-only. Files the manifest does not list, missing files and hash mismatches fail the audit. Its aggregate result is in `docs/privacy_audit_artifacts.md`.

A non-blocking review layer counts capitalized name-dictionary words in positions the rules skip: sentence starts, text after a colon and lone surnames. One case is listed there as an undecided manual decision. As elsewhere, this is a partial protection, not anonymization.

**Cache.** `manifest.json` records a digest of every input: the analysis outputs and their manifest, the effort CSV, the inventory, each cited raw file, the stage's code (plus `analysis/opportunities.py`) and its configuration. It also records the SHA-256 of every output. When all of them match, the run is skipped.

### Dashboard

```bash
observation-dashboard                 # http://127.0.0.1:8000/
observation-dashboard --port 8770     # another port
```

The dashboard is a read-only page served by the Python standard library on `127.0.0.1` only. It reads the inventory, `corpus/`, `data/analysis/` and `output/artifacts/`, and writes nothing. It needs the inventory (`observation-run` or `observation-ingest` creates it); without it, it stops with a message and exit status 1. Stop it with Ctrl+C.

Before it serves anything, it builds every API response and runs each one through the same privacy rules as the pipeline, plus a ban on `@` outside identifier fields. One failure stops the start; on success it prints how many responses passed (349 in the current run). Every response is checked again when served. The page loads only its own files (no CDN, fonts or analytics), sends a strict Content-Security-Policy and refuses to be framed.

**Sections.** The navigation bar holds six sections. Every number keeps a label saying what kind of figure it is: *Observed* (counted from the headers), *Inferred* (rebuilt by a rule, such as threads), *Estimate*, *Hypothesis*, *Unavailable*, *Fixed rule*, or *Computed by the dashboard*. Each section shows its own limitations.

| Section | Route | What it shows |
|---|---|---|
| Overview | `#/` | Project at a glance (messages, threads, process candidates, opportunities, selected for artifacts) and the funnel between them on a log scale. Then the window effort figures, the ranked case groups and recurring patterns with filters, and incidents per month. |
| Opportunities | `#/opportunities` | All 16 opportunities with type, count, confidence, estimate and their drafted artifacts, or the selection rule they did not pass. Each one opens its detail page, with the arithmetic, the frequency rule, its months and every cited message. |
| Impact | `#/impact` | Estimated handling hours, estimated handling cost and the automation hypothesis, as three separate cards with low, base and high values per case group. Monthly value, proven savings and return on investment are shown as *Not available*, with the reason. |
| Response intervals | `#/intervals` | Hours between consecutive dated messages of a reconstructed thread, when the sender changes. Shows a histogram, the median and P90, a split by reconstruction confidence, and a per-opportunity table. |
| Artifacts | `#/artifacts` | The result of `observation-artifacts --validate`, the integrity of every file against the artifact manifest, and the drafts of each selected opportunity. A draft opens as a page in which every cited Message-ID links to its message. |
| Methodology | `#/method` | Definitions, the effort assumptions, the frequency rule, the privacy rules and the known limits. |

Clicking a figure leads to the opportunity, then the month, then the cited message, shown with its verified quote, path and Message-ID. The header search finds opportunities, cases and cited messages. `#/report` is a printable executive summary. The page has a light and a dark theme: it follows the system setting until the theme button is used, and the choice is remembered in the browser. The palette is checked so every chart series reaches 3:1 against its background and text reaches 4.5:1, and series stay apart under simulated red-green colour blindness. Tests guard the ratios and the separation in both themes. Every chart has a *Show as table* view.

**Main figures in the current run.** These are what the dashboard shows. Each one is an estimate or a description of this archive, never a measured result.

| Figure | Value | Kind |
|---|---|---|
| Unique messages / files read | 3,237 / 3,240 | observed |
| Reconstructed threads | 2,744 (367 with more than one message) | inferred |
| Process candidates / opportunities / selected for artifacts | 95 / 16 (4 case groups, 12 recurring patterns) / 3 | inferred; fixed rule |
| Estimated handling effort, Dec 1999 – Dec 2001 (25 months) | 17.33 h base, $1,473.33 (range $736.67 – $2,578.33) | estimate |
| Potentially automatable effort, same window | $1,246.67 (range $623.33 – $2,174.58), an upper bound | hypothesis |
| Monthly value, proven savings, ROI | not calculated; none reported; not reported | unavailable |
| Response intervals | n = 175 in 132 threads; median 5.53 h; P90 124.7 h | computed by the dashboard |

**What the dashboard computes itself.** It computes only the response-interval statistics and the funnel counts. Everything else is read from the pipeline outputs as published. The interval statistics follow fixed sample rules:

- A median needs n ≥ 10 and a P90 needs n ≥ 20; below that the cell reads *Not computed* and shows n.
- P90 uses the nearest-rank method.
- No opportunity has 10 intervals (the largest has 4), so no per-opportunity statistic is shown.

**Limitations shown on the screens.**

- **An interval is not a processing time.** It is the time between two messages; the next message may be a forward rather than an answer.
- **Hours and dollars are hypotheses.** They come from unvalidated minutes per activity over a curated sample of 27 reviewer cases. No group passes the monthly frequency rule, so there is no monthly figure, and nothing is a proven saving or a return on investment.
- **The archive is partial.** Threads are rebuilt without reply headers, and four mailboxes are not the company's full traffic.
- **Drafts are proposals.** They name no owner, set no deadline and validate no saving.

**Privacy.**

- No API response has a sender, recipient, email address or subject field, and no corpus header (From, To, Cc, Subject) is served as a field. A message page's header is limited to the path, mailbox, date and Message-ID.
- Subject text can still appear inside published text: a quote taken from the subject field, on opportunity and message pages, is usually the whole subject line, and a case page lists claim evidence found in a subject. These pass the same privacy rules as every other quote.
- Opportunities show participants by role and domain only.
- Recurring patterns are named by their masked subject templates, as `opportunities.json` publishes them.
- A message page exists only for a cited message. It shows the published quote, which may be a subject line, with at most 160 characters of context on each side, never the full body. The context is withheld whole if any part trips a privacy rule, and quotes the pipeline withheld stay withheld.
- Artifact text is served only while its SHA-256 matches the manifest, the artifact validation passes and the privacy rules pass. A file outside the manifest is counted, never shown.
- The server log records the method and path, never query strings.

These are partial protections, not anonymization: corpus paths still carry mailbox names, and the name checks miss nicknames and lone surnames (see [Privacy and regeneration](#privacy-and-regeneration)).

### Checks

Run from the repository root. Every one of them is read-only apart from `observation-run --check`, which writes only its log file.

```bash
python -m pytest -q                                     # whole test suite; no model or network
observation-run --check                                 # verify + audits + artifact validation in one command
observation-analyze --verify                            # regenerate the analysis in a temp dir, compare with the manifest
observation-artifacts --validate                        # re-check every drafted artifact on disk
python scripts/privacy_audit.py                         # audit of opportunities.json
python scripts/privacy_audit.py --artifacts             # audit of every file in output/artifacts/
python scripts/privacy_audit.py --markdown | cmp - docs/privacy_audit.md
python scripts/privacy_audit.py --artifacts --markdown | cmp - docs/privacy_audit_artifacts.md
```

The two `cmp` lines confirm that the reports in `docs/` still describe the current outputs. The dashboard's privacy self-check runs on every start. The test suite (`tests/test_dashboard*.py`) also runs it over every response, and some tests start the server on a free local port.

### Body extraction

`analysis/extract.py` runs three extractors over the message text stored in the inventory, as part of every pipeline run. It calls them unchanged and maps their results to one schema. Only unique messages are read; duplicate copies are skipped.

| Module (`src/observation_agent/`) | What it extracts | Fields read |
|---|---|---|
| `entities.py` | Meter, deal and contract numbers, only when their label precedes them ("Deal #287564") | subject, sender's own text |
| `relations.py` | Deal replacements, contract terminations and replacement contracts | deals: subject and own text; contracts: full body, quoted spans flagged |
| `extraction.py` | Flow volumes in MMBtu: daily "date volume" lines, a single-date sentence, or a period total | own text; the full body only when the own text has no recognized flow, quoted spans flagged |
| `evidence.py` | Shared evidence spans, the three evidence statuses, quote boundary, input checks | - |

Each line of `extractions.jsonl` is one record:

```json
{
  "record_id": "ex-<12 hex>",
  "path": "mailbox_01/logistics/2103.",
  "message_id": "<...JavaMail.evans@thyme>",
  "extraction_type": "entity | relation | flow",
  "subtype": "meter | deal | contract | replaces | terminated | replacement_requested | daily_entries | single_date_flow | period_total",
  "value": {},
  "evidence_status": "observed | inferred | hypothesis",
  "in_quoted_text": false,
  "evidence": [{"role": "...", "field": "subject | own_text | body", "start": 0, "end": 0, "text": "...", "in_quoted_text": false}],
  "extractor": {"module": "relations", "schema_version": 1}
}
```

- `value` holds `{entity_type, identifier}` for entities; `{relation, entity_type, identifier_kind, source_entity, target_entity, relation_status}` for relations; and `{flow_type, entries, flow_date, period_start, period_end, total_volume_mmbtu, total_basis, flow_days}` for flows, where each daily entry points at its span with `evidence_index`. A value the text does not give stays `null`: a replacement whose new deal is not named keeps `source_entity: null` with `relation_status: "source_unresolved"`, and a period total keeps `flow_days: null`.
- `total_basis` says whether a flow total was `stated` in the email or `computed` by summing its lines.
- `evidence_status`:
  - `observed`: one span of text states it ("Deal 555555 was made to replace deal 444444").
  - `inferred`: it links separate spans, for example a deal number in the subject with "this is the deal … to replace deal 525876" in the body.
  - `hypothesis`: the text asks for it and does not report it. A question is never recorded as something that happened, even without a question mark or after a leading clause ("If so, is there another deal to replace deal #417145 …").
- `record_id` is a digest of the record's path, type, value, status and every span's position, so it is stable across runs and distinct for records with the same value at different spans. Records are sorted by path, field, first offset, type and id.

**Provenance.** Every record cites its source path and Message-ID. Every span names the inventory field it was read from, and `record[field][start:end] == text` holds exactly. Before any output is written, the pipeline checks every span against the stored inventory text, checks every quoted-text flag against the message's quote boundary, and checks every path and Message-ID like any other citation. One failure stops the run.

**Quoted evidence is not a new event.** A span with `in_quoted_text: true` lies in a quoted or forwarded chain: someone other than the sender of the cited message wrote it, usually in an earlier message that may itself be in the corpus. It must never be presented as the sender's own statement, and it must never be counted as a new event or a new volume. For example, `mailbox_01/logistics/1963.` forwards the same 577 MMBtu that `mailbox_01/logistics/1961.` reports; adding both would double the volume. Any count or total must exclude records with `in_quoted_text: true`, or match them to the original message first.

**Unrecognized flow formats are listed, not extracted.** When a message contains flow-like text ("MMBtu", or "flow"/"flowed" followed by a number in the same sentence) but no recognized format, it is listed in `flow_review.jsonl` as `flow_format_unrecognized`, with the cue spans and no value. Lines the flow extractor rejects (an impossible date, for example) are listed there as `flow_line_rejected` with the reason. Review items are kept apart from `extractions.jsonl` and must never contribute to a volume total, an opportunity figure or any savings estimate.

Results of the real run (3,237 unique messages):

| Extraction | Count |
|---|---:|
| Entities: meter / deal / contract | 465 / 349 / 13 |
| Relations: replaces / terminated / replacement requested | 2 / 1 / 2 |
| Flows: daily entries / single date / period total | 9 / 1 / 1 |
| Records with quoted evidence | 3 |
| Messages flagged with an unrecognized flow format | 314 (206 with cues in the sender's own text, 108 only in quoted chains) |

Every extraction is an input for review. None of them authorizes a change to a deal, contract or nomination; any such action needs human approval. Extractions do not feed any hour or dollar figure. The only such figures are the hypotheses in `opportunities.json` (see [Opportunities](#opportunities)); no measured effort data exists, no proven saving or ROI is claimed, and recurrence counts and cadence describe what this archive kept, not how often work was done.

### Known limitations

- **Thread reconstruction is approximate.** With no reply headers, two unrelated conversations with the same subject and overlapping participants within 30 days will merge. A reply with neither a prefix nor a quoted chain starts a new thread, and a continuation that shares no participant with its original is not joined to it.
- **Some duplicates survive ingestion.** 28 messages in `mailbox_01` are filed twice, once in the Lotus Notes export and once in the ExMerge export, with identical text but Date headers 10 or 11 hours apart. Two more pairs, across mailboxes, are 4 hours apart. Ingestion's content key includes the timestamp, so these copies are not collapsed. They add to counts and can show up inside one thread as pairs exactly 10 or 11 hours apart. The fix belongs in ingestion.
- **UTC months.** Monthly buckets use UTC, so a message sent late on the last evening of a month (Pacific time) falls into the next month. This affects 11 messages in the corpus.
- **Address aliases are flagged, never merged.** No header states that two addresses are one person, so every count stays per address. `participants.json` lists `alias_candidates`, which are inferred pairs with evidence for each signal. `medium` needs an Exchange recipient name in the sender's own X-From (fictitious example: `CN=Jdoe` → `jdoe@example.com`) or two senders under the same full name. A display-name pattern alone (`q..doe` from "Jane Q Doe") stays `low`. Either address appearing on the same message as the other, or a local part that fits several senders, keeps a pair at `low`. Recipients have no display names in the inventory, so an address that never sends can only be linked through someone else's X-From. The address-form rules (`first.last`, `initial+last`, `m..last`) follow this corpus's conventions and are not general.
- **Cadence describes this archive.** A subject that says "daily" but appears 17 times in 16 months is labeled irregular. This shows what the mailboxes kept, which may be only part of what was sent.
- **The corpus is four mailboxes.** Every count describes what those mailboxes kept, not the company's full email traffic. The spacing between occurrences is the spacing observed in this archive, not a confirmed schedule.
- **Recurrence is not the same as a business process.** "lunch", "golf" and "out of the office" recur too, and some subject-word families are generic ("enron", "texas"). Candidates are inputs for the next stage to judge, not conclusions.
- **Candidates overlap.** The same messages can support a template candidate, a body-template candidate and several word families. Counts must not be added up across candidates.
- **Opportunity figures are small, window-only hypotheses.** They add up the incidents in a curated sample of 27 cases over the observed period; no group passes the monthly frequency rule, and the effort minutes are unvalidated. They are not a run rate, a measured saving or an ROI.
- **Some opportunity evidence has no quote.** 11 cited messages in the case groups have no quote: 9 hold no validated span, and 2 hold only numeric spans (daily flow lines with no word), which are not published as quotes. 7 subject quotes of recurring patterns are withheld by the privacy check. Each of these items still cites its path and Message-ID.
- **Template masking is pattern-based.** Identifiers that are not numeric (for example counterparty names inside a subject) are not masked, so the same activity can be split across several templates. The term families partly make up for this.
- **Flow formats cover few messages.** Three phrasings are recognized, and 11 messages match one of them. 314 messages carry flow-like text in another format, such as "the above meter has recorded flow of 16 Mmbtus" or month-range tables. They are listed in `flow_review.jsonl` and not extracted. New formats should be added only after reviewing that list.
- **The unrecognized-format flag is broad.** It fires on any "MMBtu" and on "flow" followed by a number in the same sentence, so some flagged messages are not flow reports (for example "flowing until the 2nd"). It extracts nothing, so a false flag costs review time only.
- **Quoted evidence repeats other messages.** Records and review items with `in_quoted_text: true` usually restate an earlier message. They are not new events or volumes; see [Body extraction](#body-extraction).
- **Entity extraction favors precision.** Only labeled numbers are extracted; dashed meter numbers ("098-8025") and plural lists ("meters 098-8025 and 098-5764") are missed. Each mention is a separate record, so a number mentioned twice in one message appears twice.
- **Relation extraction is narrow.** Five relations are found in the corpus. The patterns follow this corpus's wording and are not general.
- **Case checks cover only checkable claims.** Meters, MMBtu volumes and identifiers are checked; dates (37 claims), exception types, requested actions and outcomes are not. A `supported` case is not a proven process, a completed action or a confirmed outcome.
- **Literal matching is strict.** A volume that equals the sum of the daily lines but is not written in the message is `not_found` (with a `consistent` comparison), and 4-digit meters without a label match only weakly. Both are recorded rather than upgraded.
- **`claims_completion` is a text pattern.** It flags outcomes that say "confirmed", "created" or "completed" without "not_" in front. It is a flag for review, never a verification.
- **Restatement detection needs a literal quote.** A cited message restates another only when it quotes that message's own text verbatim (whitespace and case normalized, 40 characters or more). A quote that was reflowed or edited is not detected.
- **Out-of-thread context covers anchor meters only.** Deals and contracts named by a case do not produce context links to other messages.
- **The dashboard was inspected in headless Chrome only.** Desktop (1440 px) and mobile (390 px) views were checked in both themes from screenshots and the rendered page. No physical phone, other browser or screen reader was tested.
- **Tritanopia separation is lower.** The chart series are checked for red-green colour blindness. For blue-yellow colour blindness, the orange and aqua series sit closer (ΔE 5.0 in light mode, 3.9 for magenta and aqua in dark), so the legend order and the *Show as table* view carry identity there.
- **The manual data describes 27 cases from one mailbox folder.** Case counts, groups and statuses describe this reviewed sample, not the company's full set of exceptions.
