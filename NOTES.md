# Implementation Notes

## 1. Architecture and execution

The solution combines a deterministic Python pipeline with a Claude Code agent workflow.

The deterministic pipeline inventories and processes the 3,240-message archive, identifies recurring patterns, calculates opportunity estimates, validates evidence, and generates the main analysis outputs.

The agent workflow is operated through the `observation-observe` CLI and Claude Code. It processes the archive in bounded batches rather than relying on one model context window.

The workflow has five stages:

1. **Observe:** inspect assigned message batches and propose evidence-backed observations.
2. **Synthesize:** consolidate validated observations into distinct recurring processes.
3. **Draft:** prepare operational documents from validated evidence packages.
4. **Review:** inspect proposed outputs for privacy issues.
5. **Publish:** generate and verify the final observation outputs.

Deterministic code remains responsible for parsing, calculations, evidence matching, validation, privacy rules, and output integrity. Agent responses are proposals and are not accepted without programmatic checks.

## 2. Claude Code orchestration and delegation

I used four specialized Claude Code subagents:

- **Batch Observer:** analyzes one prepared batch and proposes recurring-work observations supported by verbatim message excerpts.
- **Process Synthesizer:** consolidates validated observations into distinct processes and records unresolved questions.
- **Artifact Drafter:** creates SOPs, checklists, email templates, and reconciliation templates from validated evidence packages.
- **Privacy Reviewer:** performs a read-only review for personal or commercial identifiers that deterministic scans may miss.

The orchestration was human-supervised. I ran `observation-observe next`, copied the generated task instructions to the corresponding Claude Code subagents, and collected their responses through `observation-observe collect`.

The CLI controlled task preparation, stage progression, answer collection, validation, persistence, and publication eligibility. Claude Code executed the delegated agent tasks. The CLI did not independently launch model sessions.

The published execution ledger records 104 dispatch events and 96 accepted responses across the workflow. Accepted responses include 82 batch observations, one synthesis, six drafts, four privacy reviews, and three events without a recorded agent role. The ledger records the four agent roles, but individual session identifiers were not captured (`agent_id` is null).

Tasks are content-addressed using the input and instruction digests. Completed work can therefore be reused when its inputs and instructions remain unchanged. Changes to upstream results invalidate dependent work.

## 3. Context management and validation

The archive is divided into bounded batches. Each observation task receives only its assigned batch and the relevant agent instructions. This avoids loading the full archive into a single model context and makes evidence review more manageable.

The stages are deliberately separated:
- Observers propose observations but do not calculate business estimates.
- The synthesizer uses validated observations and their identifiers.
- Drafters receive evidence packages rather than the full archive.
- Reviewers inspect proposed publication text for privacy concerns.

The deterministic validation layer checks response contracts, evidence references, verbatim quotations, privacy rules, and artifact requirements before accepting results.

This separation reduces unsupported claims and prevents model-generated calculations or unverified quotations from becoming published facts.

## 4. Results and validation

The published observation report contains 110 recurring-process candidates based on an archive of 3,240 inventoried messages.

The report estimates 15.7 hours of monthly handling effort and US$1,334.55 per month across identified opportunities. These figures are hypotheses based on assumed handling times, not measured savings.

The published Observe output includes:
- `report.md`
- `opportunities.json`
- `coverage.json`
- `manifest.json`
- Six operational drafts
- `run_log.jsonl`

The manifest records SHA-256 hashes for published outputs.

The deterministic `observation-run` pipeline completed successfully in approximately 10.6 seconds in the recorded full run. It is separate from the Claude Code `/observe` workflow. The former performs deterministic analysis; the latter coordinates agent-assisted observation, synthesis, drafting, and review.

The full automated test suite passed 1,563 tests. The recorded pipeline completed all six stages, including artifact and privacy validation.

## 5. Limitations and lessons learned

- Agent execution required human coordination to dispatch tasks to Claude Code subagents and collect their responses.
- The execution ledger records task events and agent roles but does not provide complete session-level provenance.
- The ledger does not establish that tasks were executed simultaneously; dispatch events alone are not proof of parallel execution.
- Estimated time and financial savings are hypotheses and require measurement with process owners.
- Occurrence counts represent validated evidence found, not necessarily every occurrence in the archive.
- Process ownership is not consistently attributable from the available evidence.
- The six operational drafts require review by process owners before production use.
- Privacy scans and human review reduce publication risk but cannot guarantee detection of every personal or commercial identifier.

The main design lesson was to keep model reasoning separate from deterministic verification. Agents are useful for identifying patterns and drafting operational material, while code provides repeatable checks, evidence validation, and controlled publication.

## 6. What I would improve with one additional week

1. Capture Claude Code session identifiers and link each session to its task, response, and validation result.
2. Improve orchestration so task dispatch and response collection require less manual coordination.
3. Add explicit execution metadata to distinguish sequential and parallel work.
4. Calibrate time and financial estimates using measured handling times.
5. Review the six operational drafts with process owners and validate missing operational details.
6. Expand dashboard drill-downs for evidence, process frequency, bottlenecks, and confidence.
7. Add end-to-end tests covering the complete Claude Code orchestration workflow.
