# ADR-0026: Pipeline agent loop — a deterministic verifier closes the edit → build → test → retry loop

- Date: 2026-11-11
- Status: **Proposed (draft), deferred by user 2026-11-11.** Nothing is implemented and nothing will be built now; the user will revisit this after the KDC course, when deciding to build an agent separately (see the addendum). Every value marked *proposed* is a recommendation, not a decision.
- Risk: HIGH (unattended `claude -p` with edit permission on a real project tree, a new controller entry point next to the safety net; ambiguity is HIGH per `autonomy-policy.md`)
- Source: handoff note from a claude.ai conversation (2026-11-11), investigated against this repo at `006b3d0` and the local machine on the same day

## Context

Today a human closes the loop: the session edits, the human reads the result and gives the next instruction. The goal is a second mode where a deterministic verifier judges each attempt and its failure summary goes back to the model, until the verifier passes or a stop condition fires.

What the investigation found, including where the handoff note's assumptions do not match the repo:

- **The Claude install is 1-CLI (ADR-0023).** There is no Architect/Builder split and no HANDOFF/RESULT bus in `~/.claude`. The orchestrator (`orchestrate.py`, `orchestrator/`) is kept in this repo for the Codex target and runs from the source tree (`config._resolve_hooks_dir` prefers the dev path).
- **The orchestrator already has most of the machinery, but no deterministic verifier.**
  - `vendors._run`: subprocess with timeout, Windows Job Object tree termination, prompt on stdin (the `.CMD` shim hits cmd.exe's 8191-char limit).
  - `vendors.ClaudeBackend`: `claude -p --output-format text --permission-mode acceptEdits`.
  - `controller.collect_changeset` + `safety.scan`: before/after snapshot delta judged by the real `scope_check` and `secret_scan` handlers, fail-closed, fence pinned through `CLAUDE_SCOPE_FENCE`; witness fingerprint; handoff tamper stop; content-free receipts in `logs/build-audit.jsonl`.
  - `build` (`run_from_handoff`) is single-shot. The legacy `run` loop iterates, but its judge is an LLM Architect review, it is experimental, and it refuses real HIGH work.
  - Missing: running the project's build and tests from the controller, feeding a failure summary into the next turn, and total time/cost limits.
- **Hooks in an interactive session are not a scope boundary.** `scope_check` is permanently `dryrun` for the fence (only always-block paths are blocked), it does not see Bash/PowerShell writes, and native Windows has no sandbox (ADR-0024). `secret_scan` and `shell_guard` are `enforce`.
- **"5-zone criticality gradient" does not exist in this repo** (no match for `zone`/`criticality` outside test residue). The repo's vocabulary is Risk LOW/HIGH, the `scope` fence (whitelist), and `scope_protect.json` always-block. The zone table below is a candidate mapping, not an existing rule. Its original definition has to come from the user.
- **Target project facts (Duckov_Like):** `EngineAssociation` is **5.7**, not 5.6; this machine has UE 5.5 and 5.7 only. `InventoryCoreTests` (Editor module) holds 74 `IMPLEMENT_SIMPLE_AUTOMATION_TEST` cases under `Duckov.InventoryCore.*`; the project's last recorded full regression is 133 tests, 0 failed (2026-10-19, project worklog — not re-run here). So tests exist and no "write tests first" phase is needed for the first scope.
- **The project already measured the commands and their traps** (its `CLAUDE.md` §6 and worklogs):
  - Build: `Build.bat DuckovLikeEditor Win64 Development -Project=<absolute> -WaitMutex -NoHotReload`. A relative `-Project` fails; exit 0 is not success — `Result: Succeeded` is.
  - Tests: `UnrealEditor-Cmd.exe <uproject> -unattended -nop4 -nosplash -NullRHI -ExecCmds="Automation RunTests <filter>" -TestExit="Automation Test Queue Empty" -ReportExportPath=<dir> -abslog=<log>`.
  - `-ExecCmds="...;Quit"` (the form in the handoff note) does **not** terminate an unattended editor; the process stays forever.
  - Real-RHI editor automation needs `-nocefaccelpaint`.
  - The report is `<dir>/index.json` with `succeeded`, `failed`, `notRun`, `inProcess` and per-test `fullTestPath`, `state`, `entries`.
- **`claude` 2.1.322 `--help`** lists `-p`, `--output-format text|json|stream-json`, `--permission-mode`, `--permission-prompts host|none`, `--tools`, `--allowedTools`/`--disallowedTools`, `--max-budget-usd` (print mode only), `--session-id`, `--resume`, `--no-session-persistence`, `--json-schema`. It does not list `--max-turns`. `--bare` and `--safe-mode` skip hooks.

## Decision (proposed)

Add a `loop` subcommand to the existing orchestrator: the `build` path plus a deterministic verifier stage and bounded retry. The controller, not the model, runs the build and tests, decides pass/fail, and enforces the limits.

```text
goal file (pinned) + project loop config (pinned)
  → preflight (engine paths, no editor running on the project, baseline test run green)
  → attempt k: claude -p turn (edit tools only)
      → delta net: scope fence + secret_scan + witness + tamper   ── block → STOP (no retry)
      → build                                                    ── fail → summary → attempt k+1
      → automation tests                                         ── fail → summary → attempt k+1
      → all pass → report → STOP (PASSED)
  → limits reached / no progress / infra failure → STOP, report to the human
```

### 1. Target and first scope (proposed)

- Project: Duckov_Like (UE 5.7), in place on the user's current branch. No worktree and no branch switch: a UE worktree means a full rebuild, the project's `CLAUDE.md` rules it out, and ADR-0009 already dropped Builder worktrees.
- Test filter: `Duckov.InventoryCore` with `-NullRHI`. Pure Model module, no UMG dependency, no assets, about 22 s for 85 tests in an existing report. Widget/asset tests in the `DuckovLike` module (some need real RHI) are out of the first scope.
- A loop task is stated as **acceptance tests that already exist and currently fail** plus a short goal text. The human (or an interactive session the human reviewed) writes those tests before the loop starts. The loop only writes implementation.

### 2. Verifier — what counts as PASS

All of the following, judged by the controller from artifacts created in this attempt:

1. **Net:** every changed path is inside the fence, no `secret_scan` hit, witness fingerprint unchanged (no commit/stash/exclude tricks), goal file and loop config byte-identical to what was dispatched.
2. **Build:** exit code 0 **and** `Result: Succeeded` in this attempt's UBT output **and** no `error C####` / `LNK####` diagnostics.
3. **Tests:** a fresh `index.json` exists in this attempt's report directory, `failed == 0`, `notRun == 0`, `inProcess == 0`, `succeeded >= baseline count from preflight`, and every test path named in the config's `required_tests` is present with `state == Success`. The editor process exited inside the timeout and no `UnrealEditor*` process is left.

Why the test files are read-only for the loop: a model improves only toward what the verifier checks. If it may edit the tests, deleting or weakening one is the cheapest way to pass. The count floor and `required_tests` cover the same hole from the report side.

PASS means the verifier passed. It is not an independent review, not human acceptance, and it grants no commit. `succeededWithWarnings` is reported, not failed.

### 3. Stop conditions (proposed defaults)

| Condition | Default | Result |
|---|---|---|
| Attempts | 5 (same as `Config.max_cycles`) | `MAX_ATTEMPTS` |
| Total wall clock | 60 min | `TIMEOUT` |
| Per step | model turn 15 min, build 15 min, tests 10 min | step fails as `timeout`; the process tree is killed |
| No progress | same failure signature (error codes + files, or failing test set) on 2 consecutive attempts, or an empty delta | `NO_PROGRESS` |
| Net block | scope / secret / witness / tamper | `NET_BLOCKED`, immediately, no retry |
| Infra failure | engine path missing, editor already open, crash with no report | one retry of the step, then `INFRA`; never fed to the model as a code failure |
| Cost | `--max-budget-usd` per `claude -p` call | Measured 2026-11-11 under subscription auth (see addendum): the limit is enforced and the call ends with `error_max_budget_usd`, exit 1. It is checked after a model response, so a call overshoots by up to one response. The amount is an API list-price equivalent, not a subscription charge. |

On any stop the tree is left as it is (no rollback; block is refusal, as in the existing net). The report says which attempt left which edits. A clean baseline for the fenced paths keeps `git restore <fence>` a cheap discard.

### 4. Failure feedback format

The next prompt gets a summary, never a log. Hard cap: 60 lines / 4 KB.

- **Build failure:** unique diagnostics as `<repo-relative file>(<line>): error <code>: <message>`, source order, first 20, then `… +N more`. Diagnostics from engine headers collapse to one line each. The first error comes first because later ones are often cascades.
- **Test failure:** totals line (`succeeded/failed/notRun`), then per failed test (max 10) the `fullTestPath` and up to 3 error entries with message and `file:line` from `index.json`.
- **Attempt history:** one line per earlier attempt (`#2 build: C2065 ×3 in InventoryGrid.cpp`) so the model does not oscillate between two wrong fixes.
- **Paths:** repo-relative; absolute paths (user name) are stripped.
- The summary text passes `secret_scan` before it is put in a prompt or written to the attempt record.
- Full logs stay on disk under the project's ignored `Saved/` (UE's own location) and the path is given, so the model can read more with `Read` when the summary is not enough.

### 5. Permission scope

The model turn gets file tools only — proposed `--tools "Read,Edit,Write,Grep,Glob"`, `--permission-mode acceptEdits`, `--permission-prompts none`. No Bash/PowerShell: the controller runs the build and tests, so the model does not need a shell, and removing it removes the write path that `scope_check` cannot see. The cost is that the model cannot compile on its own inside a turn; each compile check is one attempt. Exposing `run_build`/`run_tests` to the model (MCP or one allowlisted wrapper) is a later step.

Two layers enforce the fence:

- **Before the edit:** the `claude -p` child gets `CLAUDE_SCOPE_WHITELIST_MODE=enforce` and the pinned `CLAUDE_SCOPE_FENCE`, so the `scope_check` hook blocks an out-of-fence `Edit`/`Write`. This env reaching the hook in print mode is to be verified in gate 0.
- **After the turn:** the existing delta net in enforce, fail-closed.

Candidate zone table (see Context — "5-zone" is not an existing rule here):

| Zone | Paths (Duckov_Like, first scope) | Loop may |
|---|---|---|
| Z0 writable | `Source/InventoryCore/**` | edit |
| Z1 acceptance | `Source/InventoryCoreTests/**` | read only |
| Z2 structural (project HIGH) | `*.Build.cs`, `*.Target.cs`, `*.uproject`, `Config/**`, `Content/**`, other modules | read only; needing a change here is a stop reason, reported to the human |
| Z3 governance | `CLAUDE.md`, `AGENTS.md`, `docs/**`, the goal file, the loop config | read only; tamper-checked |
| Z4 harness and VCS | `~/.claude/**` (always-block), `.git/**`, credentials | no access beyond what the hooks already allow |

Only Z0 is in the fence. Z1–Z4 need no separate mechanism: anything outside the fence blocks.

The loop never passes `--bare`, `--safe-mode`, `--dangerously-skip-permissions` or `bypassPermissions`, and never commits, pushes or switches branches.

### 6. Relation to `secret_scan`

- The PreToolUse hook (enforce) fires inside the `claude -p` turn exactly as in an interactive session — which is why the hook-skipping flags above are forbidden. To be confirmed on 2.1.322 in gate 0; `ClaudeBackend`'s docstring states it, the orchestrator README still calls the real backend a scaffold.
- After each turn the controller re-runs `secret_scan` over the delta with the fail-closed environment (`CLAUDE_HOOK_FAILS_CLOSED=1`), as `build` does today.
- Receipts stay content-free (hashes, codes, durations). The failure summary is the one place log text is reused, so it is scanned first (§4).
- `learning_log` does not see the controller's build (it is not a Claude tool call). The loop writes its own per-attempt record; feeding that into `learnings-review` is a follow-up, not part of this ADR.

## Implementation guidelines (plan only — nothing is built until the user accepts)

Files, all in this repo; run from the source tree, not installed into `~/.claude` (no `harness.toml` change):

| File | Input | Output |
|---|---|---|
| `orchestrator/verifiers/ue.py` — `run_build`, `run_automation_tests` | loop config (engine root, uproject, target/platform/config, filter, timeouts), attempt directory | `StepResult {status: pass\|fail\|infra\|timeout, exit_code, duration_s, artifacts, diagnostics[]}` |
| same file — `summarize_failures` | `StepResult`s + attempt history | summary text within the §4 cap (pure function over log text and `index.json`) |
| `orchestrator/pipeline.py` — `run_loop` | `Config` + loop config + goal file | `Outcome {PASSED\|MAX_ATTEMPTS\|TIMEOUT\|NO_PROGRESS\|NET_BLOCKED\|INFRA}`, `attempts.jsonl`, final report |
| `orchestrate.py` — `loop` subcommand | `--repo`, `--handoff <goal file>`, `--loop-config <file>`, `--backend mock\|real`, limit overrides | exit 0 only on `PASSED` |
| `orchestrator/tests/test_ue_verifier.py`, `test_pipeline.py` | fixture UBT logs and `index.json`, mock backend, fake verifier | offline unittest |
| target repo: `pipeline.toml` (name proposed) | — | engine root, build target, test filter, `required_tests`, fence, limits |

- Reuse, do not reimplement: `vendors._run`, `collect_changeset`, `safety.scan`, witness fingerprint, `BuildAudit`. The goal file reuses the HANDOFF shape (first ` ```scope ` fence is the operative fence), so `scope_check` needs no change.
- Model turn (to be confirmed in gate 0), prompt on stdin, cwd = target repo, stateless per attempt:

  ```text
  claude -p --output-format json --model claude-opus-5-5 --effort medium
         --permission-mode acceptEdits --permission-prompts none
         --tools "Read,Edit,Write,Grep,Glob" --no-session-persistence
  ```

  Model and effort follow `content/routing.toml` `builder_normal`.
- Gates: **G0** flag and hook smoke on a scratch repo (hooks fire in `-p`; fence env reaches `scope_check`; `--tools` restriction holds; what `--output-format json` returns; `--max-budget-usd` behaviour) → **G1** verifier functions with fixture tests → **G2** loop with mock backend and fake verifier (every stop condition has a test) → **G3** one real run on Duckov_Like with a seeded failing acceptance test → independent review (`code-reviewer`) → user acceptance.
- No BAT launcher and no scheduler entry in the first version: run by hand from a terminal. If scheduled runs are chosen later, the launcher follows the argument-less absolute-path BAT pattern of `hooks/launchers/*.cmd`.

## Consequences

- **Positive:** the loop's judge is the project's own build and tests; limits are enforced by code, not by a prompt; the existing net is reused unchanged; each attempt leaves a record (attempt count to green, step durations, failure classes) that can be reported as measured numbers.
- **Negative / trade-offs:** stateless attempts re-read the code each time; no shell means one attempt per compile check; the loop is only as good as the acceptance tests the human supplies; the net remains detection, not containment (ADR-0007 threat model) — smaller here because the turn has no shell, but not zero.
- **Follow-ups (not in this ADR):** asset import validation and bot-play QA from the handoff note; exposing verifier steps to the model as tools; scheduler runs; `learnings-review` intake; re-evaluating the Agent SDK route after the course.

## Alternatives considered

- **Stop-hook loop inside one `claude -p` session** (a Stop hook runs the verifier and blocks the stop with the failure text). Least code and the session keeps its context. Rejected for the first version: the limits and the verifier would live in a global hook under the always-block `hooks/` tree and fire in every session unless env-gated, there is no per-attempt delta judgement, and context grows without bound. The blocking semantics were not verified in this investigation.
- **In-session skill loop** (`autonomous-loop` calling the same verifier scripts). The model judges its own stopping, limits are advisory, and it is not unattended. The verifier functions stay usable from an interactive session, so this remains the interactive counterpart rather than a competitor.
- **Extending the legacy `run` loop.** Its judge is an LLM review and it rejects real HIGH work; ADR-0022 marks it experimental.
- **Claude Agent SDK / API loop.** Deferred by the handoff note; the verifier and summary functions here do not depend on which engine drives the turn.

## Open questions (block acceptance)

1. Where is "5-zone criticality gradient" defined? It is not in this repo; §5 is a candidate mapping.
2. First target and scope: Duckov_Like `InventoryCore` + `Duckov.InventoryCore` filter as proposed, or something else?
3. Is "the human supplies failing acceptance tests; the loop may not touch tests" acceptable as the first task shape?
4. Limits: 5 attempts / 60 min / per-step timeouts as proposed? Is there a cost ceiling to honour (subscription vs API billing)?
5. Where does the final report go: outside the repo with the receipts (proposed) or `RESULT.md` in the target repo?
6. Unattended means what for now: hand-started from a terminal (proposed) or a scheduler?
7. What should be kept for the portfolio: this ADR, `attempts.jsonl` summaries, failure cases? Only measured values are recorded.

## Addendum 2026-11-11: user responses, deferral, and the budget measurement

The user answered the open questions the same day. Recorded as stated; items the user did not decide stay open.

- **Deferred.** The user is not changing the harness now. This loop is to be taken up after the KDC course, when the user decides to build an agent separately with what was learned there. Until then this document is a parked draft; no gate above should be started.
- **Long-term goal (user's statement).** Write a design document and have the game produced from it start to finish, including asset production, QA and balancing. The loop in this ADR covers one stage of that (code: edit → build → test). The other stages need their own verifiers and are not designed here:
  - design document → task list with acceptance criteria: no objective verifier; human approval;
  - assets: import validation is objective (import success, polygon/texture budgets, naming, LOD, collision, material slots); "looks right" is a human judgement;
  - QA: automation tests, crashes and log errors from bot play are objective; "plays right" is a human judgement;
  - balancing: objective only when the design document gives numeric targets and the game can be simulated headless.
- **Q1 (5-zone).** The user no longer remembers the definition. A local search (this repo, the other repos under the same parent directory, Claude project memory) found nothing. §5's table stays a candidate; the fence + Risk LOW/HIGH vocabulary is what exists.
- **Q3 (tests read-only).** The user asked for the reason; not decided. The rule's intent is narrower than "the agent never writes tests": *an attempt may not modify the thing that judges it.* For the end-to-end goal the agent has to write tests too, so the workable form is two separate steps — tests are derived from the acceptance criteria first and frozen (hash-pinned, human-reviewed where it matters), then implementation attempts run against them and cannot edit them.
- **Q4 (cost limit) — measured.** `claude` 2.1.322, auth `claude.ai` / subscription `max`, no `ANTHROPIC_API_KEY`, `--model haiku`, run in an empty scratch directory:

  | Run | `--max-budget-usd` | Result |
  |---|---|---|
  | single response | 5 | `success`, exit 0, `total_cost_usd` 0.0143 |
  | single response | 0.001 | `error_max_budget_usd`, exit 1, `total_cost_usd` 0.1808, `num_turns` 1 |
  | three sequential `Read`s requested | 0.03 | `error_max_budget_usd`, exit 1, `total_cost_usd` 0.1805, `num_turns` 1 (stopped before the second step) |

  So the flag works under subscription auth and `--output-format json` reports `total_cost_usd`, `modelUsage` and `subtype`. The check runs after a response, never mid-response: the first response always completes, and its cost alone ranged from 0.014 to 0.18 here depending on prompt-cache state. A per-call limit below about one uncached response therefore stops every call after its first response. Not tested: whether edits made in the last response before the stop are kept, and behaviour with larger models.
- **Q5 (report location) — decided.** The final report goes inside the target repo under `docs/`, not outside it. This supersedes the "outside the repo" proposal in the open questions. Consequence for the design: the controller writes that file, the model does not, and the path is scope-exempt but still secret-scanned, the same treatment `RESULT.md` gets today.
- **Q2, Q6, Q7.** Not decided separately; they follow the deferral.
