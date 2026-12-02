# dinner-harness

[한국어](README.md) | **English**

## At a glance

- **What**: a personal development harness built while using AI coding agents (Claude Code, Codex) on real work, to stop out-of-scope edits and unverified "done" reports, and to cut wasted tokens and context. Safety guardrails are never traded for token savings (ADR-0028).
- **Core features**: verification and approval scaled by change risk (LOW/HIGH), a fresh-context independent review agent, and hooks that block scope violations, secret exposure and dangerous shell commands up front.
- **History**: started as a single Claude Code session → added a 2-CLI structure to cut subscription cost (Claude design/review, Codex implementation, HANDOFF/RESULT file handoff, git delta checks before and after each turn) → now 1-CLI (Claude) by default, with 2-CLI kept as an optional path.
- **Evidence**: structural decisions are recorded as ADRs (`docs/architecture/`), each stating its token/context impact (measured or estimated); per-role models are chosen by comparing quality, cost and time on public benchmarks, and actual usage is measured with `py -3 token_report.py`.
- **Use**: used directly on personal projects and professional development.

Source of truth for a Claude-first personal harness (ADR-0023). Main owns requirements, decomposition,
design, integration and final responsibility. Delegate useful bounded implementation to named native
roles; do small work directly when context-transfer/review overhead is greater. Choose by uncertainty,
impact, verifiability and dependencies, not file count or a delegation quota. General independent review
uses `code-reviewer`; naming a `default` task "review" does not select the reviewer profile.
Route and handoff contracts live in agent routing: the Claude install gets the
[Claude rendering](content/rules/agent-routing.claude.md) without Codex/headless material, Codex gets the
[shared source](content/rules/agent-routing.md), and `test_agent_routing_split.py` keeps their shared lines in line (ADR-0028 D6).
The Codex target and the codex_only/hybrid presets remain optional compatibility paths.

## Start with Claude

Python, Git and the Claude Code CLI are required; no Codex CLI or Codex home is needed.
Edit repository source rather than generated homes. Windows examples (use your Python executable
instead of py -3 on other platforms):

```text
py -3 check.py --target claude --no-install
py -3 install.py --target claude --dest "C:/temp/dinner-harness-claude"
py -3 refresh.py --target claude
```

`refresh.py` only previews unless given `--apply`. Inspect the temporary output (seven hooks registered and no
`builder_guard` in `settings.json`, rendered `CLAUDE.md`, `rules/agent-routing.md` being the Claude rendering) before a
separately authorized live install:

```text
py -3 install.py --target claude --allow-live
py -3 check.py --target claude
claude --model claude-fable-5-2 --effort high
```

`check.py --target claude` checks the catalog, README parity, hidden Unicode, install drift and leftovers, and ends with
the user-level `settings.json` main model/effort as information only, never a failure (ADR-0028 D3).

The Claude install is 1-CLI: the orchestrator, `routing.toml`, roles, `rules/_mode`, HANDOFF/RESULT
templates and two-cli/routing references are not installed (the orchestrator, routing, roles and
references stay for the Codex target; `_mode` and the HANDOFF/RESULT templates are source-only; the
`delegate` skill was deleted on 2026-11-18). The Claude adapter has no retire logic, so those files from older installs,
plus `claude-direct.cmd`, `dh*.cmd`, `watch-builder.ps1`, the `builder_guard` files and the settings
`orchestrate.py` allow rule, may remain in `~/.claude`. `check.py --target claude` reports the leftover
files but never deletes them. Remove leftover `rules/` files by hand: Claude Code auto-loads them.
Permission rules dropped from the template (the `orchestrate.py` allow rule and retired deny globs,
listed under `retired_permission_rules` in `harness.toml`) survive the settings merge; check.py reports
them as leftovers, and you remove them from `settings.json` by hand.
Per-machine environment facts (CLI tools, console encoding, computer-use quirks) are not installed.
If needed, copy the installed `~/.claude/templates/machine-env.example.md` to
`~/.claude/rules/machine-env.md` and fill in facts verified on that machine; install never touches
that local file and check.py does not report it as a leftover.
For Codex, run `install.py --target codex` separately; `--target all` is supported only by
`check.py` and `refresh.py`. A plain `claude` session is the direct-edit
session. App users select the interactive model in the supported model picker. Routing updates do
not change an already open session.

## Workflow and policy

Request → necessary exploration/short plan → direct or delegated implementation → project verification →
useful independent review → report. Ordinary work needs no HANDOFF/RESULT/CHALLENGE or Builder mode.
Do not delegate based on file count or downgrade a task solely because of risk.
Parallel writers require explicit ownership, isolation and parent integration; avoid concurrent
implementation in the same tree.

HIGH changes retain independent review and human acceptance. Existing local implementation
authority does not grant commit/push/deploy permission. Preserve the user's branch and baseline
dirty tree. Distinguish self-review, actual deterministic execution and independent review;
unperformed review is not_run. Add specialists only for distinct unresolved risks.

## Models

[content/routing.toml](content/routing.toml) is the profile SSOT; claude_only is the default.
The basis is the VulcanBench Frontier v4 Fable 5.2 result (2026-11-13) recorded in
[ADR-0023](docs/architecture/ADR-0023-claude-only-default.md) addendum 2026-11-17 (23 tasks, one attempt per cell,
implementation-only, review roles extrapolated); it is a usage policy, not a proven optimum.

| Role | Model / effort | Meaning |
|---|---|---|
| Main / architect | Claude Fable 5.2 / high | Interactive recommendation, selected separately (native `architect`/`planner` too) |
| Small clear delegation | Claude Fable 5.2 / medium | Selected headless LOW (same cost as low, higher score) |
| General delegation | Claude Fable 5.2 / medium | NORMAL/native implementation (agent frontmatter `model: fable`, `effort: medium`) |
| Complex/HIGH implementation | Claude Fable 5.2 / xhigh | HIGH compute, higher cost and time accepted |
| Important independent review | Claude Fable 5.2 / high | Fresh-context reviewer (frontmatter `effort: high`) |
| HIGH design challenge | Claude Fable 5.2 / high | Separate read-only invocation |

On a subscription, Fable has its own weekly usage limit. When it runs out, switch the main session to
Opus 5.5 in the app or CLI; native agents pin `model: fable` in frontmatter, so they do not follow the
main model and fail with an API error. Pass `model: "opus"` on the Agent call, or set
`CLAUDE_CODE_SUBAGENT_MODEL=opus` together with `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` so frontmatter
models are ignored (`CLAUDE_CODE_SUBAGENT_MODEL` alone ranks below frontmatter and has no effect).

Claude native agents do not read `routing.toml`; they use their frontmatter: implementation specialists
`effort: medium`; `architect`, `planner`, `code-reviewer`, `cpp-reviewer`, `tdd-guide` and `performance-analyst` `effort: high`.
`[native_agents]` in `routing.toml` is the mapping used to generate Codex native agents and points at the same values
(`builder_normal`/`reviewer`/`architect`). Native agents do not select a profile by LOW/HIGH. Headless resolves the selected gates' risk/compute. These instructions are not an automatic scheduler.
Risk and compute differ. Static profile validity, CLI capability and actual account model access
are separate evidence; unknown access stays unknown. Never silently fallback across vendors or billing methods. A subscription does
not imply included API usage. codex_only (GPT-6.1 Sol xhigh) and hybrid stay selectable.

### Fixed context: app vs CLI (ADR-0028 D7)

First-call size measured in this repo on 2026-12-02 (small samples; client version, model and the D6 install are mixed,
so treat these as estimates):

| Surface | First call |
|---|---|
| Desktop app Code tab | 99.0–102.0K |
| Interactive terminal CLI (`claude`) | 77.6K (n=1), 21–24K less per call than the app |
| Print mode (`claude -p`) | 65.1–69.6K, 61.3K without MCP |
| Print mode after turning six connectors off (client 2.1.334) | 48.1K (no-MCP control 47.6K) |

The app adds the built-in browser, session and task UI tools and a longer system prompt. Over a 140-call session the CLI
saves about 0.30–0.34M weighted tokens. Turning six claude.ai connectors off saved about 4–7K per call in print mode;
interactive CLI and app sessions after that change are not measured yet (not_run). Source:
[ADR-0028](docs/architecture/ADR-0028-token-context-economy.md) D7. The harness does not change app or account settings.
How the user runs it:

- Long coding-only sessions run in the terminal CLI; the app is for work that needs the browser pane, artifacts, parallel
  sessions or remote follow.
- claude.ai connectors (Gmail, Calendar, Drive, Figma, Canva, Docs) stay off while coding and are switched on when needed
  (Figma for UMG work, Docs to read documentation). In the CLI, toggle them per project with `/mcp` (stored in
  `~/.claude.json`). Desktop-app local sessions ignore that, so connect or disconnect them at claude.ai (account-wide).
- Check the effect with the first-call value from `py -3 token_report.py`.

## Optional dispatch and safety (Codex target only)

This path is not part of the Claude 1-CLI install; only the Codex target installs it. The headless and
challenge profiles above apply here only; Claude delegation uses native subagents (`model: fable` plus `effort`).
Use [headless challenge/build](content/rules/two-cli-reference.md) for substantial bounded delegation
or controller scope/secret and baseline/delta checks. Explicit
[Architect](content/roles/ROLE_ARCHITECT.md)/[Builder](content/roles/ROLE_BUILDER.md) contracts do not
restrict the default inline session. run is legacy/experimental, not the default entrypoint.

JSONL events provide thread/error/usage observation; final schema JSON is the result contract.
Review RESULT plus actual delta. BUILT and Builder panel=PASS do not establish independent review
or acceptance. Recovery is read-only; no-op or output-format failures must not force new edits.
Partial edits after failure/timeout are inspected without blanket rollback.

Native hooks can deny supported tool calls but are not containment for all I/O.
Controller delta checks serve a different purpose; inline does not automatically have equivalent
scope enforcement. Keep strict-scope tasks on the required path.
See dated [coverage](CODEX-COVERAGE.md) and historical [recon](CODEX-RECON.md) evidence.

## Sources

[CLAUDE.md](content/instructions/CLAUDE.md) and [AGENTS](assets/codex/AGENTS.md) hold concise Claude and Codex defaults.
[rules](content/rules) hold the risk/routing contracts: the Claude install puts `agent-routing.md` (the Claude rendering)
and `autonomy-policy.md` in `~/.claude/rules/`, which Claude Code auto-loads every session; `routing-reference.md` and
`two-cli-reference.md` are Codex-only and `_mode` is source-only. [roles](content/roles) are the Codex Architect/Builder
contracts (not in the Claude install).
[skills](content/skills) hold skill bodies and frontmatter: the Claude install copies them as-is (including
`disable-model-invocation`); the Codex adapter rewrites them with `name` and `description` only.
[agents](content/agents) (frontmatter `model: fable` plus `effort`) and [specialist references](content/docs/specialists)
preserve engine knowledge; [templates](content/templates) provide self-contained project instructions, engine/ADR
templates, `machine-env.example.md` and `mcp.json`; [assets/claude](assets/claude) holds the Claude hooks
(handlers, launchers, lib), `settings.json.template` and the installed README;
[manifest](harness.toml) and the [Claude](adapters/claude.py)/[Codex](adapters/codex.py) adapters generate selected targets;
the [orchestrator](orchestrator) is the optional headless path (Codex target). Root tools: `install.py` (install),
`refresh.py` (preview/apply), `check.py` (drift and catalog), `token_report.py` (read-only token/context/edits report over
local Claude Code transcripts, ADR-0028 D0). `.claude/agents/implementer.md` is a general `implementer` pilot used only in
this repo (ADR-0028 D5); it is not installed.

Domain skills read relevant UE references without forcing delegation. Important review uses
concrete evidence rather than fixed judge counts. Nine skills (`arch-review`, `changelog`, `cli-update`,
`codebase-onboarding`, `eval-harness`, `harness-review`, `hotfix`, `tech-debt`, `walkthrough`) carry
`disable-model-invocation: true`: they stay out of the model's skill listing and run only when the user types `/name`
(ADR-0028 D6). `test_hidden_skills.py` checks that this set does not overlap agent `skills:` preloads or `route_nudge` guidance.
Learning logs are redacted (collected by default on Claude, opt-in on Codex).

Hooks the Claude install registers (7) and the default Codex install:

| Hook | Event | Role | Codex |
|---|---|---|---|
| `secret_scan` | PreToolUse (Edit, Write, NotebookEdit, Bash, PowerShell) | Block secret exposure | Registered |
| `scope_check` | PreToolUse (Edit, Write, NotebookEdit) | `~/.claude` protected paths, HANDOFF scope | Registered |
| `shell_guard` | PreToolUse (Bash, PowerShell) | Destructive shell commands, git hook bypass | Registered |
| `suggest_compact` | PreToolUse (Edit, Write) | Advisory compaction timing | Not registered |
| `learning_log` | PostToolUse, PostToolUseFailure (Bash, PowerShell) | Redacted record of failed commands | Not registered (opt-in) |
| `route_nudge` | UserPromptSubmit | Inline routing, risk and language reminders; UE domain consult hints | Not registered |
| `context_nudge` | UserPromptSubmit | Injects a `/clear`/`/compact` hint when growth since the session's first call passes SOFT 120K / HARD 150K (fail-open, ADR-0028 D2c) | Not registered |

Prefer native compaction. The Claude install sets `CLAUDE_CODE_AUTO_COMPACT_WINDOW=300000`, so compaction fires near 267K
instead of the 400K default (ADR-0028 D2b). The env var outranks `/autocompact` and `autoCompactWindow`; on a 200K-context
model compaction stays near the model default, so neither SOFT nor HARD is likely to be reached.
`hooks/statusline/context_status.py` (D2a) is installed but not wired to the user-owned `statusLine`.
Experimental context management is not enabled automatically.

Use actual UE/Unity/Python/project build and test procedures. No universal 80% coverage, fixed
timer, mandatory diagram or three-file briefing applies to every edit.
Legacy CLAUDE.md hash curation proves provenance, not Codex behavioral or generated-output validity.
Historical ADR/capability observations remain dated records.


## What's inside

Source catalog. The manifest and generated checks determine Codex installation coverage.

### Skills (30)

- `adversarial-review`
- `arch-review` — user-invoked only (`/arch-review`)
- `asset-authoring`
- `asset-gen-tools`
- `autonomous-loop`
- `bp`
- `changelog` — user-invoked only (`/changelog`)
- `cli-update` — user-invoked only (`/cli-update`)
- `codebase-onboarding` — user-invoked only (`/codebase-onboarding`)
- `eval-harness` — user-invoked only (`/eval-harness`)
- `gas`
- `goal-driven-execution`
- `harness-review` — user-invoked only (`/harness-review`)
- `hotfix` — user-invoked only (`/hotfix`)
- `iterative-retrieval`
- `learnings-review`
- `perf-profile`
- `repl`
- `scope-check`
- `search-first`
- `simplicity-first`
- `strategic-compact`
- `surgical-changes`
- `tech-debt` — user-invoked only (`/tech-debt`)
- `think-before-coding`
- `ue`
- `ue-umg-review`
- `umg`
- `verification-loop`
- `walkthrough` — user-invoked only (`/walkthrough`)

### Agents (13)

- `architect`
- `code-reviewer`
- `cpp-build-resolver`
- `cpp-reviewer`
- `gameplay-programmer`
- `network-programmer`
- `performance-analyst`
- `planner`
- `tdd-guide`
- `tools-programmer`
- `ui-programmer`
- `unity-specialist`
- `unreal-specialist`

### Hooks (7)

- `context_nudge`
- `learning_log`
- `route_nudge`
- `scope_check`
- `secret_scan`
- `shell_guard`
- `suggest_compact`
