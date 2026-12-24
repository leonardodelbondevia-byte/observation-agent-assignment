---
name: observe
description: Run the agent-assisted observation workflow over the email corpus, validate results and publish outputs.
disable-model-invocation: true
---

# /observe

## Preconditions
- Confirm that the SessionStart integrity check passed. If the project is locked, stop.
- Run `.venv/bin/python -m observation_agent.run` to refresh and validate the deterministic pipeline.
- Do not modify the corpus, manual data, backups or governance controls.

## Workflow
The Observe workflow is separate from `observation-run`.

Its stages run in this order:
1. `observe` — batch-observer
2. `synthesize` — process-synthesizer
3. `draft` — artifact-drafter
4. `review` — privacy-reviewer
5. `publish`

## Agent orchestration
- Run `observation-observe plan` to plan work across the corpus.
- Run `observation-observe next -n 10` to retrieve tasks and their prompts.
- The CLI prepares tasks; it does not start agents or call models.
- Dispatch each task to the appropriate Claude Code subagent in `.claude/agents/`.
- Save each response to the answer file specified by the task.
- Run `observation-observe collect` to validate and accept or reject responses.
- Repeat dispatch and collection until the workflow reaches `publish`.
- When available, pass agent identity using `collect --agent ID=AGENT_ID`. Never invent an agent ID.
- Use `observation-observe status` to inspect progress.
- If a task reaches its retry limit, inspect the refusal and explicitly use `observation-observe retry ID` before attempting it again.

## State and resumability
- State is stored under `data/cache/observe/`.
- Completed work is reused when its task content and instructions remain unchanged.
- The plan checks the corpus inventory hash. If the inventory changes, create a new plan.
- The ledger records dispatch, acceptance, refusal, retry and publication events.
- Do not describe the workflow as fully autonomous: Claude Code coordinates agent execution.

## Publication
- Publish only after all workflow stages are complete:
  `observation-observe publish`
- Verify the published output:
  `observation-observe verify`
- Verification checks the published artifacts and does not rewrite them.
- The dashboard is started separately:
  `.venv/bin/python -m observation_agent.dashboard`

## Safety and reporting
- Never edit `corpus/`, `data/manual/`, `data/cache/backups/` or governance controls.
- Never use paid APIs.
- Treat hours and dollar values as estimates based on assumptions, not measured savings.
- Keep drafts clearly identified as drafts requiring human review.
- Report completed and pending tasks, refusals, retries, dropped evidence, validation results and known limitations.
- Report agent session IDs only when they were actually recorded.
