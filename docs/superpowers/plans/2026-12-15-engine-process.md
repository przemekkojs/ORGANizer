# Organ Engine: execution process (plans 2-8, including 7b)

Mandatory. Where a plan says otherwise about models, commits or reporting, this file wins.

## Models

| Role | Model | Effort |
|---|---|---|
| Controller (the session itself) | Sonnet 5.5 | medium |
| Implementer | Sonnet 5.5; Haiku 5.5 for docs-only tasks | medium (high only where the task's **Model:** line says so) |
| Per-task reviewer | Sonnet 5.5, fresh context | medium |
| Final whole-branch review | Opus 5.5 | high |

Opus is used only for the final review and never writes code; Sonnet fixes its findings. No Fable. Name model and effort in every subagent dispatch.

## Branches

- Work on `engine/plan-<N>`, created from `feature/organ-engine`. If it already exists on `origin`, check it out, pull and resume.
- Plans this one depends on (see the index) must already be merged into `feature/organ-engine`. If not, stop and ask.

## After every task (review passed)

1. Write `docs/superpowers/progress/plan-<N>/task-<M>.md`, at most 20 lines: status, commits, files, decisions and deviations, test result, what the next task needs to know.
2. Update `docs/superpowers/progress/plan-<N>/README.md`: one row per task (status) and "Next step".
3. Commit and `git push -u origin engine/plan-<N>`.

If the session has to stop mid-task, commit and push what exists (`wip:`) and record the state in the README.

## Resuming

Read the plan, this file and `progress/plan-<N>/README.md`, then continue from "Next step". Do not redo finished tasks.

## After the last task

Final review, fixes, test gate, then open the pull request at once, without asking: `gh pr create --base feature/organ-engine --head engine/plan-<N>`, with a short body. Never merge it, never force-push, push no other branch, never commit sample audio.

## Communication

Controller and subagents write short, specific messages, reports and code comments: facts, file names, results. No long descriptions.
