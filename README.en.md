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
See [agent routing](content/rules/agent-routing.md) for route and handoff contracts.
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

Inspect the temporary output (no `builder_guard` in `settings.json`, rendered `CLAUDE.md`) before a
separately authorized live install:

```text
py -3 install.py --target claude --allow-live
py -3 check.py --target claude
claude --model claude-fable-5-2 --effort high
```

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

Native implementation specialists currently map to `builder_normal`; they do not automatically select
LOW/HIGH. Headless resolves the selected gates' risk/compute. These instructions are not an automatic scheduler.
Risk and compute differ. Static profile validity, CLI capability and actual account model access
are separate evidence; unknown access stays unknown. Never silently fallback across vendors or billing methods. A subscription does
not imply included API usage. codex_only (GPT-6.1 Sol xhigh) and hybrid stay selectable.

### Fixed context: app vs CLI (ADR-0028 D7)

Measured in this repo on 2026-12-02, the first call is 61–70K tokens in the terminal CLI (`claude -p`) and 99–102K in the
desktop app's Code tab. The app adds about 30–35K tokens per call (built-in browser, session and task UI tools, app system
prompt), about 10% of a long session. The harness does not change app or account settings. How the user runs it:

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

[CLAUDE.md](content/instructions/CLAUDE.md) and [AGENTS](assets/codex/AGENTS.md) hold concise Claude and Codex defaults;
[rules](content/rules) and [roles](content/roles) hold on-demand contracts;
[skills](content/skills) provide portable procedures;
[agents](content/agents) and [specialist references](content/docs/specialists) preserve engine knowledge;
[templates](content/templates) provide self-contained project instructions;
[manifest](harness.toml) and the [Claude](adapters/claude.py)/[Codex](adapters/codex.py) adapters generate selected targets.

Domain skills read relevant UE references without forcing delegation. Important review uses
concrete evidence rather than fixed judge counts. Learning logs are redacted. The Claude install
registers `suggest_compact` (advisory) and `learning_log`; the default Codex install registers neither.
Prefer native compaction; experimental context management is optional.

Use actual UE/Unity/Python/project build and test procedures. No universal 80% coverage, fixed
timer, mandatory diagram or three-file briefing applies to every edit.
Legacy CLAUDE.md hash curation proves provenance, not Codex behavioral or generated-output validity.
Historical ADR/capability observations remain dated records.


## What's inside

Source catalog. The manifest and generated checks determine Codex installation coverage.

### Skills (30)

- `adversarial-review`
- `arch-review`
- `asset-authoring`
- `asset-gen-tools`
- `autonomous-loop`
- `bp`
- `changelog`
- `cli-update`
- `codebase-onboarding`
- `eval-harness`
- `gas`
- `goal-driven-execution`
- `harness-review`
- `hotfix`
- `iterative-retrieval`
- `learnings-review`
- `perf-profile`
- `repl`
- `scope-check`
- `search-first`
- `simplicity-first`
- `strategic-compact`
- `surgical-changes`
- `tech-debt`
- `think-before-coding`
- `ue`
- `ue-umg-review`
- `umg`
- `verification-loop`
- `walkthrough`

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
