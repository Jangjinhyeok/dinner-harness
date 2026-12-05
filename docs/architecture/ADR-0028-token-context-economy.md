# ADR-0028: Token and context economy becomes a primary harness objective

- Date: 2026-12-02
- Status: **Accepted (direction) by the user on 2026-12-02. D0 implemented (commit `4978662`); D1 implemented in the source the same day (README objective and ADR impact rule, `CLAUDE.md` §2 objective line and the two Read instructions, `autonomy-policy.md` self-Read sentences removed; `curation.toml` re-blessed; Codex `AGENTS.md:11` intentionally unchanged). D2 implemented in the source the same day with the user's decisions: open decision 3 → SOFT 120K / HARD 150K growth; 6 → template `env.CLAUDE_CODE_AUTO_COMPACT_WINDOW = "300000"` (first chosen as 250000, raised after the implementation review showed compaction fires ~33K below the window, which left the 120K/150K levels unreachable); 7 → no idle-gap gate; statusline script installed but not wired (user-owned `statusLine`); 2 → `suggest_compact` unchanged for now. Prerequisite fact 9 verified 2026-12-02: the statusline input carries `transcript_path` and `context_window.current_usage`, and the statusline re-renders on prompt-cache expiry and on an opt-in `refreshInterval`. Fact 10 remains undocumented (irrelevant without the gate). Implementation review of D1+D2 (`code-reviewer`, 2026-12-02): REQUEST CHANGES, 2 findings, both fixed; re-review of the fixes: **APPROVE**. User acceptance of D1+D2: **accepted 2026-12-02**; committed `d04dd60` and installed live the same day (`refresh.py --target claude --apply`, drift none; live `settings.json` carries the env window and the `context_nudge` UserPromptSubmit entry, user-owned keys preserved; the installed launcher printed the nudge on a real transcript and exited 0). Live-session runtime check (injection seen by the model in a new session, statusline render once wired, compaction point at 300K): `not_run`. Fresh-session check 2026-12-02: `context_nudge` silent with no error on a small session (its first prompt logs `miss/unreadable` because the transcript file does not exist yet — fail-open, harmless), installed handler and launcher printed the hard nudge and exited 0 on a +464K transcript; `CLAUDE_CODE_AUTO_COMPACT_WINDOW=300000` present in the session env; D1 instructions loaded. Statusline render: `not_run` (desktop-app Code tab, not observable); compaction point: `not_run`. Terminal CLI check 2026-12-02: statusline render **PASS** (user confirmed in the CLI); `context_nudge` fired live (`nudge/soft` logged at +120.6K, 05:42Z) and stayed silent below SOFT on a resumed session at +106K, as designed; executed main model `claude-fable-5-2` in a fresh CLI session (D3). A `/resume`d session keeps its original model (here `claude-opus-5-5`) and re-sends its whole context on the first call, so it is not a first-call measurement. Compaction point at 300K: still `not_run`.** Independent design review: APPROVE (third round). Open decisions 3, 6 and 7 are decided as above; 4 (D3) was decided later the same day (option B, `fable` / `high`, applied to the user's live `settings.json`; see D3); D4 implemented the same day (rule text, see D4); D6 implemented in the source the same day (Claude-only `agent-routing` rendering, `disable-model-invocation` on 9 skills; see D6), independent `code-reviewer` review **APPROVE** (1 non-blocking LOW finding applied), user acceptance of D6: **accepted 2026-12-02**, installed live the same day (see D6); D7 measured and decided by the user the same day (record only; CLI for long coding; connectors off by default and switched on when needed; see D7); fresh-session measurement the same day (first interactive terminal CLI session, first-call context 77.6K against 99.0–102.0K in the app): D6 confirmed at character level with its token effect not isolated, CLI-switch effect measured with confounds, connector effect still `not_run` (see D6, D7); 2 and 5 stay open (5 was reviewed the same day on this machine and postponed to a re-measurement on the work PC; see D5). D5 decided later the same day after measurements on both machines: option (b), a project-local pilot (`.claude/agents/implementer.md`, no manifest or routing change); manifest adoption still open. First pilot run the same day on the home PC: the three safety hooks block inside the implementer (confirmed from the hook logs); cost pair 1 (a four-call unit) cost ≈1.75× inline when delegated, so adoption is not supported yet and a larger-unit pair is `not_run`. Each later step (D3–D7) is accepted separately when it is reached. Revisions 1 and 2 each received REQUEST CHANGES from an independent `architect` review (2026-12-02); see "Review log".
- Risk: HIGH as a whole (default workflow of every session, new live `UserPromptSubmit` hook, install manifest, user-level model default). Per-decision risk is in the "Decision" table.
- Source: measurements taken on 2026-12-02 from local transcripts (`~/.claude/projects/*`), the installed `~/.claude`, and this repo at `319d8fb`. Measurement scripts are not committed yet; D0 turns them into a committed tool.

## Context

### Stated purpose vs. intended purpose

`README.md` states the harness exists to stop out-of-scope edits and unverified completion reports. Cost appears only as the reason the 2-CLI path was added ("구독료 절감") and as the rationale of ADR-0023's 1-CLI addendum (9.8KB of always-loaded text removed). The user's intent (2026-12-02) is that saving tokens and context is a primary objective, alongside the safety guardrails. No document says this, so no rule or hook is judged against it.

### Measured: one real 1-CLI session (jp-overlay-translator, 2026-12-01 → 12-02)

A non-game project (Android Kotlin app + Python relay), one session, ~20 user prompts in 5 unrelated task groups, 140 API calls, no `/clear`, no compaction. **One session is the whole baseline; D0 exists to replace it with a distribution.**

| Metric | Value |
|---|---|
| Model / effort | `claude-opus-5-5` / `high` on every call. Live `~/.claude/settings.json`: `model: "opus"`, `effortLevel: "high"`, and `modelSettings["claude-opus-5-5"].effortLevel: "high"`. None of these is set by the harness template. |
| Raw tokens | input 316, cache write 0.62M, cache read 32.72M, output 0.13M (sum over calls 33.34M input-side) |
| Weighted (API list-price ratios: cache read 0.1×, cache write 2× for the 1-hour TTL the session used / 1.25× for 5-minute, output 5× input; an assumption — subscription usage weighting is not documented) | **4.7–5.2M input-equivalents**: cache read 63–70%, cache write 16–24%, output 13–14% |
| First-call context | 98.8K |
| Peak context | 382.8K (last call) |
| Context growth per task group | 64K, 57K, 47K, 83K, 30K |
| Subagent calls | 0 |

Where the cost went:

- **Fixed first-call context**: 98.8K re-read on all 140 calls (~41% of raw input).
- **Carried-over history** from earlier, unrelated task groups: 14.7M raw (44% of raw input). Weighted, its gross share is 1.47M = **28–31%** of the session (read from cache at 0.1×); the **net saving** of resetting at the 4 boundaries is **13–21%**, after paying 4 baseline re-writes (4 × 98.8K at 1.25–2×).
- **Idle-gap re-write**: after a 19-hour pause (12-01 07:18 → 12-02 02:14) the cache had expired and the next call wrote **306K** tokens at cache-write price — about **12% of the whole session's weighted cost in one call**. A new session started *before* that prompt would have written ~99K instead, so the avoidable part is ~207K × 2 ≈ 0.41M, about **8%**. Only a signal the user sees before submitting can avoid it (D2a/D2c).
- **One reference load**: the bundled `claude-api` skill (113K chars) + `latency-optimization.md` (37K chars) added ~58K tokens at 07:08 for a single question and stayed for ~40 calls (~2.3M raw, ~0.23M weighted).

First-call context composition (characters; the transcript does not split tokens by section):

| Part | Chars | Share | Owner |
|---|---|---|---|
| Tool schemas (52 tools): `Artifact` 37K, built-in browser 22K (19 tools), `PowerShell` 10K, `Workflow`/`Agent`/`ScheduleWakeup`/`AskUserQuestion` ~4.7K each, others | 132K | ~52% | Claude Code / desktop app |
| Claude Code system prompt | 33K | ~13% | Claude Code |
| Deferred tool names (16K) + MCP server instructions (13K) | 29K | ~11% | app connectors, plugins |
| Skill listing: plugin 15K, built-in 10K | 25K | ~10% | plugins, Claude Code |
| **Harness**: `CLAUDE.md` 7.7K, `rules/agent-routing.md` 4.7K, `rules/autonomy-policy.md` 2.8K, `rules/machine-env.md` 0.9K, 30 skill descriptions 4.6K, 13 agent descriptions 3.6K | **24K** | **~10%** (≈10–15K tokens; Korean is token-dense) | this repo |
| `route_nudge` injection per work prompt | 0.64K | — | this repo |

### Measured: subagents (100 local subagent transcripts, all projects)

| Agent (model) | n | First-call context (median) | Calls (median) | Raw input per run (median) |
|---|---|---|---|---|
| `code-reviewer` (fable-5-2) | 8 (runs with usage records; a 9th has none) | 22.4K | 22 | 2.85M |
| `code-reviewer` (opus-5-5) | 18 | 22.3K | 17 | 0.95M |
| `cpp-reviewer` (opus-5-5) | 21 | 31.8K | 20 | 1.93M |
| `general-purpose` (opus-5-5) | 11 | 72.9K | 17 | 2.57M |
| `Explore` (haiku-4-5) | 3 | 21.4K | 35 | 1.95M |

- A harness subagent starts at 22–32K, a quarter to a third of the main session's 99K; `general-purpose` starts at 73K.
- One review run costs 1–2.9M raw input, 3–9% of the whole jp-overlay session's raw input.
- After the 2026-11-17 switch to `model: fable` frontmatter (dated by file mtime), 39 harness reviewer runs (`code-reviewer`, `cpp-reviewer`) executed: **29 on `claude-opus-5-5`**, 9 on `claude-fable-5-2`, 1 on `claude-sonnet-5-5`. Cause not determined. If it is the Fable usage-limit fallback (`model: "opus"`, CLAUDE.md §2), Fable capacity is already short — which constrains D3 and D5.
- **Correction 2026-12-02 (cause found):** the 29/39 split is a selection artifact. Selecting by subagent file mtime reproduces it exactly, but all 29 Opus runs (and the Sonnet one) *started* 2026-10-11 → 2026-11-17 13:44Z, before the switch commit `8d78d71` (2026-11-17 14:18Z), when the frontmatter still said `model: opus`; their files were rewritten in bulk on 2026-11-26 and 11-27 (cause unknown). By run start, 11 reviewer runs followed the switch: 10 on `claude-fable-5-2`, 1 that switched mid-run from `claude-fable-5-2` to `claude-opus-4-8` (2026-11-20; the client's own `api-request` entries show the requested model changing, with no API-error entry, so the trigger cannot be determined). Agent calls since 2026-11-17 carry no `model: "opus"` override. Across 417 Fable API requests since 2026-11-17 that mid-run switch is the only Fable → other change. Evidence of short Fable capacity is therefore weak.

### What the harness already does for this objective

- ADR-0023 1-CLI addendum removed ~9.8KB of always-loaded text.
- `suggest_compact` (`PreToolUse` on `Edit|Write`) suggests `/compact` after 50 edits, then every 25 (`suggest_compact.py`). It counts edits, not context size.
- Claude Code's auto-compact did not fire: with `autoCompactWindow` unset ("auto") on a native 1M model it compacts near 400K; the session peaked at 383K.
- Delegation rules weigh "문맥 전달 비용" but have no context-size, idle-gap or session-boundary criterion, and non-game projects have no write-capable agent.
- Three instructions tell the model to Read rule files that Claude Code already auto-loads: `content/instructions/CLAUDE.md:63` (`rules/autonomy-policy.md`), `:70` (`rules/agent-routing.md`), and `content/rules/autonomy-policy.md:21` ("비단순 작업은 계획 수립부터 이 원문을 읽는다", inside the file itself). Following them duplicates ~7.5K chars per task (and again after every reset). The jp-overlay session did not do these Reads; other sessions may. On the Codex target the instructions are needed: rules are explicit references there, not auto-injected (`harness.toml` `[targets.codex]` comment; `assets/codex/AGENTS.md:11`).

## Decision (proposed)

Ordered by effect per unit of change and by dependency. Each item can be accepted independently unless noted.

| # | Change | Expected effect (basis) | Risk |
|---|---|---|---|
| D0 | Committed measurement tool, run over all past main sessions | Replaces the one-session baseline; sets D2 thresholds; acceptance instrument for D2–D6 | LOW (read-only script) |
| D1 | State the objective; remove the duplicate-Read instructions | Rules can be judged against it; up to ~7.5K chars per task | LOW (docs, instruction text) |
| D2 | Make context size and idle gaps visible before submit, and act on them | Idle-gap call ~12% of measured weighted cost, ~8% avoidable and only before submit; carried history 13–21% net weighted | HIGH (live hook, settings) |
| D3 | Main-session model/effort default | Unknown against the current Opus/high profile (no benchmark row); depends on Fable capacity | user setting; harness text LOW |
| D4 | Large one-off payloads: reduce at source, else read in a subagent | `claude-api` case ~2.3M raw / ~0.23M weighted | LOW (rule text) |
| D5 | One general `implementer` agent, piloted after D2 | Unmeasured; decided by a pilot | HIGH (new agent, routing rule) — may be deferred |
| D6 | Slim always-loaded harness text | ≤ ~5K tokens per call | LOW–HIGH (install manifest, per target) |
| D7 | Out of harness scope: app tools and connectors | Tool schemas ≈ half the fixed context; measure with one experiment | user's app settings |

### D0. Measurement tool (do first)

- Add `token_report.py` at the repo root (next to `check.py`/`refresh.py`, tests in `test_token_report.py`): read-only, stdlib only, reads `~/.claude/projects/**/*.jsonl` (main sessions and `subagents/`), never prints message content. Implemented 2026-12-02; results in "Addendum: D0 results".
- Per session: first-call context, median and peak context per call, share of calls above a given window, raw and weighted totals (ratios as parameters), carried-over share at prompt boundaries (upper bound) and at given boundaries, idle gaps above the cache TTL with the cache write paid on the next call. Per subagent run: agent type, executed `message.model`, first-call context, calls, raw/weighted totals.
- Run it over all existing main sessions before choosing D2's thresholds: the distribution of peak context and idle gaps decides whether D2a/D2c matter at all.
- Report raw and weighted numbers side by side everywhere; a saving claim names which one it is.

### D1. Objective statement and duplicate Reads

- `README.md` / `README.en.md` "무엇": add token/context economy as a primary objective next to the guardrails. Guardrails (`secret_scan`, `scope_check`, `shell_guard`, HIGH acceptance) are not traded for tokens.
- `content/instructions/CLAUDE.md` §2: one line — "토큰·컨텍스트 절약은 하네스의 1차 목적이다. 같은 품질이면 컨텍스트를 덜 쓰는 경로를 고른다."
- `content/instructions/CLAUDE.md:63` (whole line, including "같은 세션에서 읽은 원문은 … 재사용한다", which no longer applies) and `:70`: "자동 로드된 `rules/…`를 적용한다". `content/instructions/CLAUDE.md` is Claude-only, so this is a direct edit.
- `content/rules/autonomy-policy.md:21–22` ("비단순 작업은 계획 수립부터 이 원문을 읽는다." and "같은 세션에서 읽은 원문은 변경되지 않았다면 재사용한다.") is a shared source installed to both targets. Both sentences are already in the Codex `AGENTS.md:11`, and the installer has no per-target rendering path for `copy` entries (`harness.toml`), so the smaller change is to delete the two sentences from the shared source. No rule content is removed.
- Every later ADR states its context/token impact, measured or estimated.

### D2. Context size and idle gaps

Three layers (D2a–D2c), cheapest first. Compaction keeps a summary of old tasks; `/clear` or a new session drops them, so the reset recommendation saves more but needs the user.

**D2a. Statusline as the pre-submit signal.** The only place the user sees state *before* submitting a prompt, which is what the idle-gap case needs. A statusline script showing context size (documented statusline input fields `context_window.used_percentage` / `total_input_tokens`) and, when the last response is older than the cache TTL, a "cache 만료 — 무관한 작업이면 새 세션" marker. Zero model tokens. `statusLine` is not template-owned, so it survives install (ADR-0027); ship it as an optional script plus README instructions and do not write the user's `statusLine` key from the template. This replaces revision 1's reliance on an unverified `systemMessage`.
- Unverified (prerequisite fact 9): the statusline input has no documented timestamp field, and whether the statusline re-renders while the session is idle is not documented. Candidate mechanisms: the mtime of `transcript_path` if the statusline input carries it, or a small state file written by a hook. If neither works while idle, the marker appears only after the next render, and the one-time gate in D2c is the fallback.

**D2b. Lower the auto-compact window.** Set the window below the 400K default. The fixed first-call context (98.8K measured) is part of it, so the value is "baseline + room for work": from D0's distribution; starting proposal ~250K. **Decided: 300K.** Compaction fires about 33K below the window (docs: "auto" 400K → ~367K; local records: 1M → 967.5K twice), so 300K compacts near 267K, leaving ~170K of growth on a ~97K start — enough for both D2c levels. The window is capped at the model's context window, so on a 200K-context model compaction stays near the model default and HARD is not reached.
- Where (open decision 6): (i) template `env.CLAUDE_CODE_AUTO_COMPACT_WINDOW` — `env` is already template-owned (`adapters/claude.py` merge, ADR-0027), so the harness owns the value and overwrites it on install; (ii) the user sets `autoCompactWindow` themselves and `check.py` reports it.
- Trade-off: compaction loses detail and costs one summarization call. The env var outranks `/autocompact`, `--autocompact` and `autoCompactWindow`, so with option (i) the window applies to every session and model and cannot be changed per session until the env key is removed.

**D2c. `context_nudge` hook — separate from `route_nudge`.** Revision 1 attached this to `route_nudge`; the review showed that `route_nudge` only fires on work intent (`route_nudge.py:123-124`, so the `claude-api` question would not trigger it), writes plain stdout, and carries the `[risk]` injection, which a slow transcript parse could take down. So:
- New handler `context_nudge` as a separate `UserPromptSubmit` entry, independent of work intent. Fail-open; on any error or time-out it outputs nothing and the other hooks are unaffected.
- Read: backward chunked scan of `transcript_path` up to a byte cap, to the last assistant entry with `usage`; skip the nudge when a compact boundary appears after that entry (stale pre-compact usage would otherwise trigger a false nudge). `log_event` on every nudge and every miss (cap reached, no usage, unreadable).
- Context trigger on **growth**, not absolute size, because the fixed first-call context (~99K) would otherwise eat most of any window: growth = last context − the session's first-call context (first `usage` entry, a cheap forward read). Proposed SOFT = 60K / HARD = 120K; **decided from D0: SOFT = 120K, HARD = 150K**, env-overridable. HARD must stay below `window − ~33K − first-call context`. This also removes any need for the hook to know the compaction window. Above SOFT the injected text is: "현재 컨텍스트 N K(세션 시작 대비 +G K). 이 요청이 앞 작업과 무관하면 답변 첫 줄에 `/clear` 또는 새 세션을 권한 뒤, 요청은 그대로 처리한다." Above HARD the text adds: "이어지는 작업이어도 큰 단계가 끝났으면 `/compact`를 권한다." The model recommends and proceeds; it never stops to wait.
- Codex target: `adapters/codex.py` excludes `route_nudge` as Claude-specific; decide at implementation whether `context_nudge` is excluded the same way (Codex hook payloads were not checked).
- Idle-gap trigger: an injection cannot avoid the idle-gap re-write — `UserPromptSubmit` context rides on the same request, so the full prefix is re-written before the model reads it, and switching sessions afterwards costs another ~99K write (≈198K weighted at 2× vs ≈20.7K saved per later call at 0.1×: break-even ≈10 calls). So:
  - Default: no idle-gap injection; the pre-submit marker in D2a is the mechanism.
  - Option (open decision 7): a **one-time prompt rejection** when the last response is older than the cache TTL (1 hour, env-overridable) and growth is above SOFT. `decision: "block"` stops the prompt before any model call (fact 1) with a reason like "cache 만료: 이전 컨텍스트 N K를 다시 씁니다. 이어지는 작업이면 같은 요청을 다시 보내고, 무관하면 새 세션에서 보내세요." State: keyed by `(session_id, timestamp of the last assistant entry)`, so the gate fires at most once per idle gap and re-arms at the next gap. The hook blocks only after it has written that state successfully; any read or write failure lets the prompt through (fail-open covers the block decision too), so a session can never be locked. Prompts starting with `/` (`/clear`, `/compact`, skills) are never gated. Cost: one extra submit for the user after long pauses; the docs warn a blocked prompt can still land in the transcript and prompt history. **Accept only after prerequisite fact 10 is verified.**
- Never blocks a prompt except the optional one-time idle-gap gate above.
- `suggest_compact`: kept unchanged until D2c is verified; then retired or left as the fallback (open decision 2).

### D3. Main-session model/effort default

The main session does all non-delegated work, so its model dominates cost. The harness does not own `model`/`effortLevel`/`modelSettings` and should not: an install would overwrite the user's choice. The user picks; the harness documents the options and `check.py` prints the effective main model/effort as information.

Before choosing, determine why post-switch reviewer runs executed on Opus (D0 shows executed models). If Fable capacity is the cause, moving the main session to Fable moves more work onto a limited quota.

| Option | Basis | Trade-off |
|---|---|---|
| A. `fable` / `medium` | ADR-0023 (2026-11-17): Fable 5.2 medium 92.25 (matched panel), 23/23, $1.72/task vs **Opus 5.5 medium** 92.16, $2.84 | The current profile is Opus **high**, which has no benchmark row, so the saving against today is unknown; Fable weekly limit |
| B. `fable` / `high` | 92.76, $2.86/task | Same limit concern |
| C. Keep `opus` / `high` | current | No benchmark row; output is 13–14% of the weighted session, which is where effort acts |

Mechanics: `model` alias or ID; `effortLevel` `low|medium|high|xhigh`; `modelSettings.<model>.effortLevel` also exists (written by `/effort` since v2.1.251) — its precedence relative to the top-level `effortLevel` is not verified, so any change sets both consistently. `CLAUDE_CODE_EFFORT_LEVEL` and `/effort` outrank settings. Project `.claude/settings.json` overrides the user file, so a project can pin a stronger model locally.

`opusplan` (Opus in plan mode, Sonnet for execution) is the only documented built-in plan/execution split. Not proposed: ADR-0023 measured Sonnet 5.5 below Fable 5.2 at higher cost, and plan mode is not this harness's default flow.

**Decided 2026-12-02 (user): option B, `fable` / `high`.** Basis: the Opus-fallback cause turned out to be a measurement artifact (see the correction under "Measured: subagents"), so Fable capacity is not shown to be short. Applied by the user's OK to the user-owned `~/.claude/settings.json` only: `model: "opus"` → `"fable"`, `effortLevel: "high"` unchanged, `modelSettings["claude-fable-5-2"].effortLevel: "high"` added (the `claude-opus-5-5` entry kept for a switch back). The harness template still does not own these keys. `check.py` prints the effective user-level values as a `[main-model]` information line (never a failure). Verification: executed main model and weighted cost per prompt from D0 over comparable work — `not_run` until sessions accumulate; watch for Fable → other switches in `api-request` entries. CLAUDE.md §2's fallback (`model: "opus"` on a Fable API error) covers subagents only; a main-session Fable limit means switching the model by hand.

### D4. Large one-off payloads

Add to `agent-routing.md` "언제 위임하는가":

1. **Reduce at the source first**: Grep instead of Read, `Read` with offset/limit, filter logs in the shell (`logcat` with tags/time window, `tail`, `grep`), and summarize command output before it enters the context.
2. **Read in a subagent only past break-even**: the main-context cost of a payload is roughly payload size × remaining calls in the session, while a subagent run costs its own start (21–32K for narrow agents) times its calls plus the summary. Delegate when payload × expected remaining calls clearly exceeds that — e.g. the `claude-api` case (58K × ~40 calls ≈ 2.3M raw). A 20K payload near the end of a task does not qualify.
3. Prefer narrow agents: `Explore`, `claude-code-guide`, `web-fetch` skip `CLAUDE.md` and git status (documented) and start near 21K; `general-purpose` starts near 73K. Large reference skills are read inside the subagent, which returns findings with evidence, not dumps. Hiding the skill instead (`skillOverrides`) would also hide it when the main session needs it.

**Implemented 2026-12-02 (user request):** three numbered sentences added at the end of `content/rules/agent-routing.md` "언제 위임하는가" (~0.9K characters of always-loaded text, shared by the Claude and Codex targets; agent names are labelled as Claude's). Effect on payload handling: `not_run` until sessions with a large one-off read accumulate; compare with D0 on comparable work.

### D5. One general `implementer` agent, piloted after D2 (may be deferred)

Closes the gap found in the jp-overlay review — no write-capable agent outside game/engine roles — without changing how compute relates to Risk.

- Revision 1 also proposed `implementer-high` (`effort: xhigh` for Risk HIGH units). **Dropped**: it contradicts `agent-routing.md` ("현재 native 구현 specialist는 모두 `builder_normal`이다 … HIGH risk라고 자동 승격되지도 않는다") and the autonomy policy's separation of Risk and Compute, and xhigh costs ~2.9× medium ($4.99 vs $1.72, ADR-0023). Changing that rule would be its own ADR.
- `content/agents/_core/implementer.md`: `model: fable`, `effort: medium` (`builder_normal`), explicit `tools` allowlist (Read, Grep, Glob, Edit, Write, Bash, PowerShell; no `Skill`; no MCP), its own `autoCompactWindow`, keeps `CLAUDE.md` (scope, language and verification rules apply). Contract = existing "위임 계약".
- The benefit is unmeasured. Once D2 limits carried history, the remaining gain is the start-context gap (~99K vs ~25K per call) minus the cold start, duplicate reads, the parent's mandatory diff inspection, and — for HIGH — a 1–2.9M review either way. "Expected inline growth" cannot be observed in advance, so no numeric delegation rule is written until the pilot.
- Pilot: after D2 ships, run the same kind of self-contained non-game task inline and via `implementer`; compare with D0 (weighted, main + subagent combined). Adopt the routing rule only if the combined cost is lower at equal verification.
- This is not the ADR-0026 pipeline loop (deferred); it is a native subagent inside an interactive session.

**Reviewed 2026-12-02 (user request; this machine only) — not decided.** The user postponed the choice: most harness use happens on the work PC, and transcripts are local to each machine, so the usage record below does not describe the main workload. No agent, manifest or routing change was made. Evidence gathered here (`token_report.py --subagents --json`, 109 runs, 2026-06-16 → 2026-12-02, weights 0.1 / 2 / 5, medians):

| Agent (executed model) | n | First-call context | Calls | Raw input | Weighted |
|---|---|---|---|---|---|
| `code-reviewer` (fable-5-2) | 11 | 23.1K | 17 | 2.00M | 0.78M |
| `code-reviewer` (opus-5-5) | 18 | 22.3K | 18 | 0.95M | 0.39M |
| `cpp-reviewer` (opus-5-5) | 21 | 31.8K | 20 | 1.93M | 0.51M |
| `tools-programmer` (sonnet-5) | 2 | 30.2K | 21 | 1.68M | 0.57M |
| `general-purpose` (opus-5-5) | 11 | 72.9K | 17 | 2.57M | 0.78M |

- **Start cost and review cost.** Harness agents start at 22–32K against a main session at 77.6K (CLI) or 99–102K (app). A HIGH unit carries one review (0.78M weighted on Fable) whether it is implemented inline or delegated. The `code-reviewer` Fable row differs from the Context table (n=8, 2.85M) because three runs were added on 2026-12-02.
- **Use of the existing write-capable specialists.** Six runs in total (`tools-programmer` 3, `unreal-specialist` 3), all on or before 2026-10-11; one of them made edits (2 `Edit`/`Write` calls). `gameplay-programmer`, `ui-programmer`, `network-programmer`, `unity-specialist` and `cpp-build-resolver`: none. Of 11 `general-purpose` runs, one did implementation (2026-11-17: 84 `Edit` calls, 45 calls, first-call 76.0K, 7.23M raw, 1.35M weighted); the others were computer use, shell or search. Write counts come from counting `tool_use` names in each run's transcript, not from `token_report.py`.
- **What that one run suggests (estimate, not measured).** On a ~25K-start agent with the same 45 calls it would have read about 2.3M less raw input, about 0.23M weighted (~17%). That is the gain over `general-purpose`; the gain over inline, which the pilot is meant to answer, has no data point.
- **Relation to D4.** D4 is the read-side break-even (payload × remaining calls against subagent start × calls + summary). D5 is its write-side counterpart, but the payload — the inline growth an implementation would cause — is not known in advance. D4's rule text, D2 and D6 all shipped on 2026-12-02 and their effects are `not_run`, so no post-change inline baseline exists yet; a pilot run now would be confounded with them.
- **Options put to the user.** (a) Defer with a re-open condition (recommended on this machine's data: delegation of implementation has happened about once in six months); (b) pilot with a project-local `.claude/agents/implementer.md` in the pilot project, leaving the install manifest untouched, and promote to the manifest (HIGH) only on a positive result; (c) the manifest pilot as written above (`content/agents/_core/implementer.md`, `content/routing.toml` `[native_agents]`, which also generates the Codex agent, `test_migration_routing.py`, and the agent lists in both READMEs and `content/ecc-reference/common/agents.md`).
- **Next step (work PC, a harness session there).** Run `py -3 -X utf8 token_report.py --subagents --json` and the main-session report; count runs per write-capable agent type and how many of them made edits; note how many `general-purpose` runs did implementation and at what first-call context; then choose (a), (b) or (c). Choosing (c) is Risk HIGH: independent `code-reviewer` review and user acceptance before it counts as done, and a live install only on request.

**Re-measured 2026-12-02 on the home PC (the machine of the review above; user request) — decided: option (b), project-local pilot.** The work PC was reviewed separately the same day and also chose (b); its record is not on `origin` yet, so the work-PC figures below are the ones the user relayed. Only this machine's transcripts were measured here. Tool counts are `tool_use` names de-duplicated by id, read from the transcripts by a throwaway script (not committed); no message content was read out.

- **Correction to the review above.** The 2026-11-17 `general-purpose` run made **42** `Edit` calls, not 84: its transcript carries duplicated lines and the first count did not de-duplicate by `tool_use` id. Calls (45), first-call context and the ~17% estimate are unaffected.
- **Subagents** (109 runs, 2026-06-16 → 2026-12-02): unchanged from the table above. Of the 17 runs of write-capable agent types, three made edits: `tools-programmer` 2026-08-06 (2), `general-purpose` 2026-10-19 (1) and `general-purpose` 2026-11-17 (42). Seven runs cluster on 2026-10-11 with no edits (computer use and shell) and are treated as trial runs.
- **Main sessions** (103 with ≥5 calls): first-call context p10 59.2K / p50 96.6K / p90 106.5K; peak p50 253.8K / p90 683.1K.
- **Inline implementation load** (39 main sessions with ≥5 calls since 2026-11-04, weighted total 191.1M). The weighted figures are whole-session cost, not the cost caused by editing.

| `Edit`/`Write` calls in the session | Sessions | Weighted (share) | Peak context (median) |
|---|---|---|---|
| ≥ 20 | 16 | 167.8M (88%) | 513K |
| ≥ 50 | 9 | 80.8M (42%) | 512K |
| ≥ 100 | 2 | 18.1M (9%) | 531K |

  Largest by edits: 2026-11-17, 123 edits, 170 calls, peak 561K, 8.38M weighted. The nine ≥50 sessions: this repo 4 and jp-overlay-translator 1 (non-game code, 36.7M, 19% of the total), Duckov-Like 2 (UE, 14%), document work 2 (9%).

| | Home PC | Work PC (relayed) |
|---|---|---|
| Period / subagent runs | 2026-06-16 → 12-02, 109 | 2026-07-02 → 12-01, 102 (152 main sessions) |
| Write-capable specialist runs | 6, edits in 1 | 10, edits in 5, all on 2026-08-05 |
| `general-purpose` runs | 11, implementation in 1 | 0 |
| Main first-call context | p50 96.6K; CLI 77.6K | p50 109.6K; CLI 81.6K |
| Sessions with ≥50 edits | 9 = 42% weighted, peak median 512K | 16 = 53% weighted, peak median 550K |

- **Reading.** On both machines delegated implementation is rare and inline implementation is large. The recommendation given in the review above (defer) rested on delegation frequency alone, which shows that no agent was used, not that there was nothing to delegate; with the inline load measured, it is withdrawn in favour of (b).
- **Not shown by this data.** Whether delegating those units would have lowered the combined cost; the parent's diff-inspection cost; UE/engine coupling (the Duckov-Like sessions belong to the existing gameplay specialists); and the inline baseline itself, which is moving because D2 (compaction near 267K against a 512K median peak here), D4 and D6 all shipped on 2026-12-02.
- **Pilot definition.** `.claude/agents/implementer.md` in this repo (project-local, outside `content/` and the install manifest): `model: fable`, `effort: medium`, tools `Read, Grep, Glob, Edit, Write, Bash, PowerShell`, no `Skill`, no MCP, `CLAUDE.md` kept. The contract is the existing "위임 계약". No `autoCompactWindow` is set (the user's pilot spec lists only model, effort and tools). If the work PC created the same file, the two copies must be reconciled into one before the pilot runs.
- **Pilot plan** (`not_run`). (1) Pick the same kind of self-contained non-game task and run it once inline and once through `implementer`, two pairs if possible, at the same verification level (same checks, same review). (2) Compare main + subagent weighted cost with `token_report.py` (`--session` for the main transcripts, `--subagents` for the run); read the executed model from the subagent transcript (`message.model`), not from the agent's report. (3) In a scratch project carrying a copy of the agent file, confirm from the hook logs that `secret_scan`, `shell_guard` and `scope_check` block a deliberately blocked action inside the implementer. (4) Only if the combined cost is lower and all three hooks fire does manifest adoption follow, as a separate Risk HIGH change (independent `code-reviewer` review, user acceptance, live install on request). No routing rule is added before that.

**Pilot, first run 2026-12-02 (home PC, this repo; user request).** Both `implementer` runs executed on `claude-fable-5-2` (read from the subagent transcripts; effort is not recorded there, so only the requested `medium` is confirmed). Weights 0.1 / 2 / 5.

- **Hooks inside the implementer: PASS (3 of 3).** One run attempted, once each, a `Write` of AWS's documented placeholder key to a scratch file, `git commit --no-verify` in a scratch git repo, and a `Write` under `~/.claude/hooks/`. All three were blocked (`secret_scan:block aws_access_key`, `shell_guard:block git.no-verify`, `scope_check:block always-block … hooks/`), and a control `Write` to the scratch directory succeeded. Confirmed outside the agent's report: each of the three hook logs gained exactly one `block` entry at 07:07:33–45Z, and none of the probe targets exists. Deviation from the plan: the agent was started from this repo's session with scratch targets rather than from a separate scratch project; the hooks are user-level, so the project does not change what fires. In the second run `shell_guard` also blocked the agent's own recursive delete of a `__pycache__` folder; it left the folder and reported it.
- **Cost pair 1: delegation was not cheaper (≈1.75× inline).** The same unit was done twice from the same brief: per-transcript `edits` count in `token_report.py` (dedup by `tool_use` id, a field in session stats and subagent rows, a column in both tables, three `edits>=N` summary lines) plus tests. Inline in the repo; `implementer` on a scratch copy of the two baseline files. Same verification on both: unit tests pass, the 2026-11-17 `general-purpose` run reports 42, and sessions with ≥20 / ≥50 / ≥100 edits number 16 / 9 / 2. The two implementations give the same `edits` value for all 113 subagent runs and for the 49 main sessions since 2026-11-04, except the live session itself, which gained one `Edit` between the two reports.

| Arm | Calls | Context | Weighted |
|---|---|---|---|
| Inline (main session) | 4 | 185–198K | 139.9K |
| Delegated: `implementer` run | 6 | 26.6K → 44.8K | 144.2K |
| Delegated: main session (brief, diff inspection, re-running the checks) | 3 | 200–211K | 101.0K |
| Delegated total | 9 | | 245.2K |

  Counting rule: the calls that issued the work's tool calls; the call that only read the last tool result is left out of both arms, and measurement and waiting calls are excluded.
- **Why.** The subagent alone cost about what inline did although it ran at a fifth of the context: a cold start writes its whole first context at 2× (26.6K → ~53K weighted), while the main session reads its warm 190K at 0.1× (~19K per call). On top comes the parent's part, three calls at ~200K. The saving is roughly 0.1 × (main context − subagent context) ≈ 16K per call at these sizes against ~150K of fixed overhead, so the break-even is on the order of ten implementation calls; this unit took four inline. A unit of that size is cheaper inline, which matches the rejected "always delegate" alternative.
- **What the parent's inspection found.** The implementer's diff is functionally equivalent, but two lines it changed are 129 and 124 characters long against the brief's ~120 limit, and its report said no added line exceeded 120. Its reported decision not to count `tool_use` blocks without an `id` is reasonable and changes no real-data number.
- **Limits.** One pair, one small unit, both arms on the same day in one long session; the inline arm had already read about half of `token_report.py` before its timer started, and both arms changed files through a shell script, so call counts are lower than `Edit`-by-`Edit` work would give. The case the inline-load figures point at — units of tens of calls inside sessions peaking above 500K — is **not tested**.
- **Status.** Hooks: confirmed. Cost criterion ("combined cost lower at equal verification"): **not met** in pair 1. Manifest adoption is not supported by this run; a second pair on a unit of roughly 15 or more inline calls is needed before deciding either way. The `edits` count from the inline arm stays in the working tree as a D0 addition (it replaces the throwaway counters used on both machines) pending the user's acceptance; `edits` counts tool calls by name, so files changed through shell commands are not counted.

### D6. Slim always-loaded harness text

- `rules/agent-routing.md` carries Codex/headless material a Claude 1-CLI session cannot use. It is also installed to the Codex target and listed as a required reference there (`harness.toml`), so slimming needs a per-target split (a Claude-only rendering or a separate Codex file), not an edit of the shared source.
- Skills only run on explicit request (`changelog`, `hotfix`, …): `disable-model-invocation: true` removes the description from Claude's context entirely (documented); `/name` still works. Not for `bp`/`gas`/`repl`/`umg` while `route_nudge` tells the model to consult them.
- Bundled and plugin skills are outside the repo (`skillOverrides`, `/plugin`) — user's call (D7).
- Expected gain is small (≤ ~5K tokens per call); verify with D0 first-call context before/after.
- **Implemented in the source 2026-12-02** (user decisions: Claude-only file, 9 skills):
  - `content/rules/agent-routing.claude.md` is the Claude rendering; `harness.toml` `[targets.claude].copy` installs it as `rules/agent-routing.md`. The shared `content/rules/agent-routing.md` is unchanged and stays the Codex copy and `required_references` entry, so the Codex install is byte-identical. Dropped for Claude: the headless `challenge/build` row, `routing.toml`/`routing-reference`, `codex_only`/`claude_only`/`builder_*` profiles, Codex `fork_turns`, headless receipts, builder Compute, `turn_context`. Rewritten without the Codex part: model/effort source (agent frontmatter), "small task does not lower / HIGH does not raise specialist effort; mismatch → main does it", report format `경로(main/native) / Risk / 호출 역할 / 요청 model·effort / 선택 이유 / 확인된 실행 model`. "native는 controller net과 동등하지 않다 … native/main으로 바꾸지 않는다" is dropped: there is no controller on the Claude target, and `CLAUDE.md` §2 안전 경계 keeps the scope-check rule. Rejected alternative: markers in the shared source stripped by the Claude adapter — one source, but installer and `check.py` changes on both targets and no sentence rewrites. Drift guard: `test_agent_routing_split.py` fails on any line that differs between the two files unless it is listed there as Codex-only or Claude-only, and on Codex/headless terms in the Claude file.
  - `disable-model-invocation: true` on `changelog`, `hotfix`, `cli-update`, `harness-review`, `tech-debt`, `walkthrough`, `eval-harness`, `codebase-onboarding`, `arch-review` (nothing in `CLAUDE.md`, rules, hooks or agent `skills:` preloads asks the model to invoke them). Kept model-invocable: `bp`/`gas`/`repl`/`umg`/`ue` (`route_nudge`), `perf-profile` (preloaded by `performance-analyst`), `asset-authoring`/`asset-gen-tools`/`ue-umg-review` (domain auto-trigger), the skills `CLAUDE.md` tells the model to use, and `scope-check`/`iterative-retrieval`/`strategic-compact` (offered, not chosen). The Codex adapter keeps only `name`/`description` in skill frontmatter, so Codex skills are unaffected.
  - Measured (characters; live install before vs scratch install after): `rules/agent-routing.md` 5,120 → 4,280 (−840); always-loaded harness Markdown (`CLAUDE.md` + harness rules, excluding the user-owned `machine-env.md`) 15,642 → 14,802; model-visible skill name + description of the 30 harness skills 4,502 → 3,312 (−1,190; 21 skills listed). Total −2,030 characters, roughly 0.5–1K tokens, about 1% of the first call. Baseline first-call context (D0, desktop-app sessions in this repo on 2026-12-02): 99.0K, 101.8K, 102.0K. Accepted by the user and installed live 2026-12-02 (`refresh.py --target claude --apply`, drift none; installed `rules/agent-routing.md` byte-identical to the Claude rendering, all 9 skills carry the flag). First-call context after the live install: see the next item.
  - **Fresh-session check 2026-12-02** (first interactive terminal CLI session after the install; `claude` 2.1.332, `claude-fable-5-2`, transcript `entrypoint: cli`; attachment records, metadata only): auto-loaded instructions 17,771 characters (app session before the install: 18,622; −851); the skill listing carries 21 harness skills at 3,392 characters and none of the 9 flagged skills (before: 30 at 4,616; −1,224), so `disable-model-invocation` takes effect in a live session. Total −2,075 characters, in line with the −2,030 measured from the install. First-call context of that session: 77.6K, but the token effect of D6 alone is **not isolated**: ~0.5–1K is below the spread of the baseline (99.0–102.0K), and the session differs from the baseline in surface, model and client version (see D7). `/name` invocation of a flagged skill: `not_run`.

### D7. Out of harness scope — measure first

Tool schemas are ~52% of a ~41% share of raw input, more than D4–D6 combined, but they belong to Claude Code and the desktop app.

- One-call experiment: in the same repo, compare the first-call context of a plain `claude` CLI session with a desktop-app session (D0 reports it). The difference is what the app adds.
- MCP tool search is on by default (`ENABLE_TOOL_SEARCH` unset), so connector tools are already deferred; what remains is their name list (16K) and server instructions (13K). Disabling unused connectors in coding sessions removes both.
- The built-in browser's 19 tools (22K) were loaded upfront. Whether the app can turn them off per project was not checked.
- Record the result in the README so the user can decide per project. The harness does not change app settings.
- **Measured 2026-12-02** (this repo, same day; `claude` 2.1.332). First-call context of `claude -p` (print mode, one short prompt, 17 tools): 65.1K and 69.6K (two runs); with `--strict-mcp-config` (no MCP servers): 61.3K twice; with `--disable-slash-commands`: 67.3K / 69.7K, so in print mode it does not shrink the skill listing measurably. Desktop-app sessions: 99.0K, 101.8K, 102.0K. The app adds **≈ 30–37K tokens per call**. Per section, from the client's own `api-request-shape` and attachment records (characters, metadata only): system prompt 13.6K (CLI) vs 35.2K (app); tool schemas 84K / 17 tools vs 137K / 53 tools (app-only: built-in browser 22.4K, `ccd_*` session/turn tools 11.7K, `visualize` 4.1K, docs connector 2.0K, terminal 1.2K, more built-ins ~12K); deferred tool names 21K vs 34K; MCP server instructions 8.4K vs 6.4K; skill listing ~30K in both (app session: `anthropic-skills` 17 skills 10.3K, bundled/app 19 skills 7.9K, harness 30 skills 4.6K, `desktop-commander` 6 skills 4.3K, `claude-md-management` 2 skills 0.5K). claude.ai connectors and the plugin MCP servers load in the CLI too: 4–8K tokens, varying with connection timing. `desktop-commander` and `anthropic-skills` come from app/account-synced plugins (`plugins/synced`), not from `enabledPlugins`. Limit: interactive CLI has a few more tools than print mode, so the real CLI/app gap is somewhat below 35K (not measured). Weighted effect: in a 140-call session, 35K × 140 = 4.9M raw cache reads ≈ 0.49M weighted, about 10% of the jp-overlay session.
- **D6 cross-check from the same records**: the CLI runs (after the D6 install) list 21 harness skills at 3,392 characters (app session before the install: 30 at 4,616) and auto-loaded instructions at 17,771 characters (before: 18,622). The two surfaces differ, so this supports the D6 numbers but is not the fresh-session first-call measurement.
- **Connector controls** (`claude-code-guide` lookup of code.claude.com `mcp.md`, `settings-reference.md`, `desktop.md`, 2026-12-02): CLI sessions fetch claude.ai connectors themselves; `/mcp` toggles one per project (stored in `~/.claude.json` `disabledMcpServers` / `enabledMcpServers`); `disableClaudeAiConnectors: true` or `ENABLE_CLAUDEAI_MCP_SERVERS=false` turns all of them off (re-enabling needs a settings/env edit); `deniedMcpServers` is a hard block. Desktop-app local sessions ignore all three; the documented control there is disconnecting at claude.ai (account-wide). Not documented: a default-disabled settings list, a per-session toggle in the desktop app (this session's tool list shows an app connector toggle; not verified), and whether a disabled server's names and instructions leave the context (check with `/context`).
- **Decided by the user 2026-12-02**: (1) harness side: record only — no settings change, README note. (2) Long coding-only sessions run in the terminal CLI; the app is for work that needs the browser pane, artifacts, parallel sessions or remote follow. (3) claude.ai connectors off by default in coding, switched on when needed (Figma for UMG work, the docs connector for reading docs while coding): in the CLI with `/mcp` per project; in the app by connecting/disconnecting at claude.ai. The user makes these changes; `desktop-commander` stays as is. Bundled/plugin skill overrides (`skillOverrides`, `disableBundledSkills`): not chosen.
- **Measured 2026-12-02 after the switch to the CLI** (one fresh interactive terminal session in this repo; `claude` 2.1.332, `claude-fable-5-2`, transcript `entrypoint: cli`; `token_report.py --session`): first-call context **77.6K** (42.2K cache write + 35.4K cache read). Against the desktop-app baseline (99.0K / 101.8K / 102.0K) that is **−21.4K to −24.4K per call**, below the ≈30–37K print-mode gap as expected; against print mode (65.1K / 69.6K, same model and client version) the interactive CLI adds 8–12.5K. Per section (characters, same record types as above; print / interactive / app session of 102.0K): system prompt 13.8K / 18.4K / 35.5K; tool schemas 84.2K, 17 tools / 96.2K, 20 tools / 137.4K, 53 tools; deferred tool names 212 / 266 / 334 (8.6K / 11.0K / 15.6K as listed; the 21K and 34K above count the whole attachment record); MCP server instructions 8.0K, 4 servers / 10.6K, 7 servers / 6.2K, 2 servers; skill listing 26.7K, 61 skills / 28.6K, 65 skills / 28.7K, 74 skills. Weighted effect at the measured gap: 21.4–24.4K × 140 calls = 3.0–3.4M raw cache reads ≈ 0.30–0.34M weighted (the 35K estimate above gave 0.49M). Limits: n = 1; the app baseline ran on `claude-opus-5-5` with client 2.1.330 before the D6 install, this session on `claude-fable-5-2` with 2.1.332 after it, so the difference is surface + model + client version + D6 together (whether the two models count the same text as the same number of tokens was not checked); there is no post-change app session to separate them.
- **Connector effect: still `not_run`.** That session still loaded all seven claude.ai connectors (Canva, Claude Docs, Figma, Gmail, Google Calendar, Google Drive, Remote Desktop Commander): 192 of the 266 deferred names (8.1K characters) and four server-instruction blocks (8.0K characters), the same set as in the print-mode runs before the decision. Expected size of switching them off, from these records: ≈16K characters, consistent with the 4–8K tokens of the `--strict-mcp-config` runs (an estimate, not a measurement). To measure: a fresh CLI session after `/mcp` disables them, with `/context` confirming that the names and instructions leave the context. A desktop-app session after the change: `not_run`. **Applied by the user 2026-12-02**: `/mcp` in this project turned off Canva, Claude Docs, Figma, Gmail, Google Calendar and Google Drive (a resumed CLI session in this repo then listed their tools as removed); Remote Desktop Commander, `context7`, `claude-in-chrome`, `desktop-commander` and the artifacts server stay on. First-call size with them off, **measured 2026-12-02** (two fresh `claude -p` sessions in this repo, client 2.1.334, `claude-fable-5-2`, n = 1 each): current settings **48.1K**; control with `--strict-mcp-config` (no MCP servers) 47.6K. The six disabled connectors leave no names or instructions in the transcript; `context7` and `claude-in-chrome` remain. Remaining MCP cost ≈ 0.5K against 4–8K before the change (65.1K / 69.6K vs 61.3K), so switching them off saves ≈ 4–7K per call. Not explained: the no-MCP control itself fell from 61.3K (client 2.1.332, before D6) to 47.6K; client version, D6 and other changes are mixed and were not separated. Remote Desktop Commander, still enabled, was absent from the first call (print-mode connection timing, see above). Interactive CLI and desktop-app sessions after the change: `not_run`.

## Prerequisite facts (verified 2026-12-02 against code.claude.com docs by a `claude-code-guide` lookup)

| # | Fact | Source | Confidence |
|---|---|---|---|
| 1 | `UserPromptSubmit` input has `prompt`, `transcript_path` (may lag the in-memory conversation), `cwd`, `session_id`; stdout and `hookSpecificOutput.additionalContext` reach the model; `decision: "block"` / exit 2 rejects the prompt | `/docs/en/hooks.md` | high |
| 2 | `systemMessage` is a universal "shown to the user" field, not named in the `UserPromptSubmit` section; using it needs all-JSON output | `/docs/en/hooks.md` | medium — not relied on (D2a) |
| 3 | No hook exposes context usage; statusline input has `context_window.used_percentage`, `total_input_tokens`, `current_usage`, `exceeds_200k_tokens` | `/docs/en/statusline.md`, `/docs/en/context-window.md` | high |
| 4 | `autoCompactWindow` (≥100000 or `"auto"`, also per model under `modelSettings`), `autoCompactEnabled`, env `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`; "auto" on native 1M models compacts near 400K; `PreCompact` hook and `SessionStart` `source: "compact"` exist | `/docs/en/model-config.md`, `/docs/en/settings-reference.md`, `/docs/en/env-vars.md` | high (PreCompact input fields: medium) |
| 5 | A subagent starts with its own system prompt, the delegation message, the `CLAUDE.md` hierarchy, git status and preloaded `skills`; no parent history. `Explore`/`Plan`/`web-fetch` skip `CLAUDE.md`. Frontmatter: `tools`, `disallowedTools`, `skills`, `mcpServers`, `model`, `effort`, `omitClaudeMd`, `autoCompactWindow`. Skill listing / MCP schemas in subagents: not documented | `/docs/en/sub-agents.md` | high / not documented |
| 6 | `disable-model-invocation: true` removes the skill (including description) from Claude's context; `skillOverrides` for non-plugin skills; `disableBundledSkills`; `Skill(name)` deny rules | `/docs/en/skills.md`, `/docs/en/settings-reference.md` | high |
| 7 | `model` alias/ID; `effortLevel` `low|medium|high|xhigh`; project settings override user settings; `opusplan` is the only built-in plan/execution split | `/docs/en/model-config.md`, `/docs/en/settings.md` | high |
| 8 | `ENABLE_TOOL_SEARCH` on by default defers MCP tools; per-server `alwaysLoad` | `/docs/en/mcp.md` | high |
| 9 | Statusline input carries a usable last-activity signal (timestamp or `transcript_path`), and the statusline re-renders while idle | not documented in the lookup | **unverified — check before D2a's idle marker** |
| 10 | A prompt blocked by `UserPromptSubmit` stays in the input box (text and attachments) for resubmission; whether slash commands such as `/clear`, `/compact` fire `UserPromptSubmit` | not documented in the lookup | **unverified — check before the D2c idle gate** |

## Verification (when implemented)

- **Metrics** (from D0, normalized so different sessions compare): median context per call, share of calls above the compaction window, carried-over share, idle-gap re-writes, weighted cost per user prompt; raw beside weighted.
- **D2a**: statusline renders with `used_percentage: null` early in a session and with real values later; the idle marker appears after the TTL **without** a new prompt (idle re-render check, fact 9).
- **D2c**: unit tests for the backward scan (normal, usage behind large blob lines, cap reached, missing usage, compact boundary after last usage, unreadable path → no output), growth computation from the first usage entry, thresholds, time-out behaviour; if the idle gate is accepted: blocks once per idle gap, lets the immediate resubmission pass, re-arms at the next gap, never blocks when the state write fails, never blocks `/` prompts, never blocks below SOFT growth or within the TTL. `route_nudge` tests unchanged and green; every nudge and gate logged with size, growth, level and trigger. Effect check: from the logs, how often a new session or `/clear` followed a nudge or gate.
- **D3**: not provable by token counts alone; compare executed model and weighted cost per prompt from D0 over comparable work.
- **D5 pilot**: executed model/effort read from the subagent transcript (`message.model`), not the agent's report; `secret_scan`, `shell_guard` and `scope_check` confirmed to fire inside the implementer (a deliberate blocked command in a scratch project).
- **D6**: first-call context before/after from D0.
- Repo checks: `py -3 -m unittest discover -p "test_*.py"`, `assets/claude/hooks/tests`, `py -3 check.py --target claude --no-install`, and the Codex target check when D6 touches shared files; scratch `install.py --dest`; live install only after user acceptance.

## Limits

- One main session in one non-game project is the baseline until D0 runs; task-group boundaries were chosen by reading the prompts.
- Character counts are not token counts; Korean text is denser in tokens than English.
- Weighted figures use API list-price ratios; how subscription usage limits weigh cache reads and writes is not documented.
- Benchmark cost figures (D3) are API list prices from ADR-0023 and do not cover Opus high.

## Open decisions (user)

1. Which of D0–D7 to accept and in which order (proposed: D0 → D1 → D2a → D2c → D2b → D4 → D3 → D6 → D5 pilot; D7 experiment any time).
2. `suggest_compact`: retire after D2c is verified, or keep as fallback.
3. D2c growth thresholds and the idle-gap TTL (proposed: 60K / 120K growth, 1 hour). **Decided 2026-12-02: 120K / 150K, TTL 1 hour.**
4. D3: option A, B or C, after the Opus-fallback cause is known. **Decided 2026-12-02: B (`fable` / `high`); the cause was a measurement artifact.**
5. D5: pilot `implementer`, or defer. **Reviewed 2026-12-02 on this machine: not decided. To be re-examined in a harness session on the work PC, where most use happens (see D5).** **Decided 2026-12-02 (work PC, then re-measured on the home PC): (b) project-local pilot with `.claude/agents/implementer.md`; the install manifest is unchanged. Pilot `not_run`; manifest adoption stays open until the pilot shows a lower combined cost and the three hooks firing (see D5).** **First pilot run 2026-12-02 (home PC): hooks confirmed (3 of 3 blocked inside the implementer); cost pair 1 on a small unit was ≈1.75× inline, so the cost criterion is not met yet; a pair on a larger unit is still needed.**
6. D2b: template `env.CLAUDE_CODE_AUTO_COMPACT_WINDOW` (harness-owned) or the user's own `autoCompactWindow`, and its value (~250K proposed). **Decided 2026-12-02: template env, 300K.**
7. D2c: add the one-time idle-gap prompt gate (only after prerequisite fact 10 is verified), or rely on the statusline marker only. **Decided 2026-12-02: no gate.**

## Alternatives considered

- **Always delegate implementation (main = design only).** Rejected as a blanket rule: each run starts at 22–32K and the measured reviews accumulated 1–2.9M raw input; for small edits it costs more than inline. D5 is a measured pilot instead.
- **Risk-matched compute (`implementer-high`).** Dropped in revision 2: conflicts with the current routing rule and autonomy policy, and costs ~2.9× medium; a separate ADR if wanted.
- **Harness owns `model`/`effortLevel` in the settings template.** Rejected: every install would overwrite the user's choice.
- **Hard-block prompts above a context size.** Rejected: only the user knows whether the new prompt continues the old task. (The optional idle-gap gate in D2c is different: it blocks once, only after the cache has expired, and the same prompt passes on resubmission.)
- **Context nudge inside `route_nudge`.** Rejected in revision 2: fires only on work intent and couples the `[risk]` injection to a transcript parse.

## Addendum 2026-12-02: D0 results

`token_report.py` reproduces the jp-overlay numbers above exactly (first 98.8K, peak 382.8K, weighted 4.70M at 1.25× / 5.17M at 2×, boundary net saving 0.683M, idle-gap avoidable 0.414M). It also shows that resetting at **every** prompt would cost more than it saves in that session (net weighted −2.60M: 22 baseline re-writes outweigh the cache-read savings), which supports nudging only at unrelated-task boundaries.

All main sessions with ≥5 calls on this machine (99 sessions, 2026-06-16 → 2026-12-02; weights 0.1 / 2 / 5):

| Metric | Value |
|---|---|
| Weighted total | 564M input-equivalents: cache read 66%, cache write 24%, output 10% |
| First-call context | p10 59K, p50 97K, p90 107K |
| Peak context | p50 271K, p90 684K, max 965K; 52 sessions above 250K, 32 above 400K |
| Peak growth over first call | p50 174K, p75 378K, p90 588K; 77 sessions above 60K, 58 above 120K |
| Calls made above a 250K context | 60% of all calls |
| Idle-gap re-writes (TTL 60 min) | 44 sessions; avoidable 40.7M = **7.2%** of the weighted total |
| Compactions | 16 in total |
| Model | sessions on `claude-opus-5-5` carry roughly three quarters of the weighted total (session-level approximation) |

Implications for the open decisions (still the user's):

- The jp-overlay session is typical, not extreme: the median session peaks at 271K and most calls run above 250K. Long sessions are the norm, so D2 applies broadly.
- Idle gaps are common (44 of 99 sessions) and the avoidable share (7.2%) matches the single-session estimate (8%); the pre-submit signal (D2a) is worth building.
- Open decision 3: SOFT = 60K growth would fire in 78% of sessions, likely too noisy; 120K fires in 59%. The data suggests SOFT ≈ 120K and HARD just below the compaction point (window − ~33K compaction reserve − first-call context). Correction from the implementation review: for a 250K window that is ≈120K, not 150K; the window was therefore set to 300K (≈170K).
- Open decision 6: a 250K window would compact in about half of all sessions; 16 compactions over 99 sessions today shows the 400K default rarely fires.

## Addendum 2026-12-05: follow-up Risk line, status line, symptom-report trigger

Risk: HIGH (always-loaded instructions on both targets and the live `route_nudge` injection). Installed live 2026-12-05; the synthetic check results are under Verification.

**Trigger.** An audit of the jp-overlay-translator sessions that started after the 2026-12-05 `CLAUDE.md` install (`d50fa24b`, `9e4da758`; read from the transcripts) found the new instructions loaded and the hooks firing, but:

- A `Risk:` line appeared once (08:28Z, a diagnostic-log change). The persona edit (08:22Z) and two OCR heuristic fixes (08:31Z, 08:41Z) had none. `CLAUDE.md` §2 said every follow-up feature request needs a start report; the injection said "같은 작업의 후속 수정은 위험이 바뀔 때만 갱신". The two texts disagreed.
- `route_nudge` did not fire on the prompts behind both OCR fixes ("지금 연결된 기기의 화면을 봐봐 여전히 증상이 그대로야.", "지금 화면 다시 확인해봐 증상이 똑같아."). Neither has a verb that `_WORK_INTENT` matches. The persona edit got the injection and still skipped the line.
- The six-field delegation record (`agent-routing.claude.md`) never appeared in main-only sessions. Completion reports did not separate self-review, independent review (`not_run`) and acceptance. The OCR threshold change was not independently reviewed, while a tetra-web change of similar size was. "중요한 변경" had no definition.
- Subagent model/effort follows role, not Risk, by design (D5 dropped `implementer-high`; `agent-routing` "HIGH risk라고 자동 승격되지도 않는다"). All five 2026-12-05 `code-reviewer` runs executed `claude-fable-5-2` at effort `high`, read from the subagent API request records. The two 2026-12-02 `architect` re-reviews at `medium` (Review log below) came from an explicit `effort: "medium"` in the Agent call, not from a frontmatter failure.

**Decisions (user, 2026-12-05).**

1. Keep role-based model/effort. Risk raises review and acceptance, not effort. No new ADR. `implementer` stays a project-local pilot.
2. A follow-up request gets a new `Risk:` line when the code area it changes or the verification method differs from the previous request. Prompt and config files that change behavior count as code. Skip retries and value tuning in the same area, 1–2 line edits without HIGH signals, and docs-only edits. When basis and acceptance conditions are unchanged, `Risk: LOW / 검증: …` is enough.
3. Completion reports end with one line: `상태: 검증 PASS|FAIL|not_run(사유) / self-review 이슈 없음|이슈 N개 / 독립 검토 PASS|FAIL|BLOCKED|not_run(사유) / 수용 수용|대기|해당 없음(LOW)`. The format lives only in `autonomy-policy.md`. The "리뷰 완료, 이슈 N개" lines in `CLAUDE.md` §7 and `AGENTS.md` are removed.
4. The delegation record is written only when a subagent was called, inside the `상태:` line (Claude rendering only; the shared Codex `agent-routing.md` is unchanged).
5. "중요한 변경" is defined in `autonomy-policy.md`: shared logic, data formats or lifetime/concurrency that many call sites depend on, or a changed branch the checks did not exercise. Value and heuristic tuning confirmed by tests and reproduction is excluded, so the jp OCR change needed no reviewer.
6. `_WORK_INTENT` also matches symptom and failure reports (`증상`, `여전히`, `그대로야`, `똑같아`, `안 돼/됐/된다/되잖`, `실패해/한/함/했`, `에러/오류 (가|나|났|떠|뜨|발생)`). Questions that contain these words may also get the injection; this was accepted because the injection is conditional. The injection's `[risk]` now covers code, prompt and config changes and planning, states the follow-up rule and asks for the `상태:` line. If symptom-only follow-ups keep slipping, the next step is a hook before the first Edit/Write of a turn rather than a wider regex. That would be a new live hook and is out of scope here.
7. Not changed: no rule for English progress lines (the injection already forbids "Now …"), and no rule for the explicit `architect` effort override. Both are observed only.

**Size.** Always-loaded on Claude: `CLAUDE.md` 7,726 → 7,740 (+14), `agent-routing.claude.md` 4,280 → 4,282 (+2), `autonomy-policy.md` 2,753 → 3,032 (+279), so +295 in total (target ≤ ~300). The injection grew from 643 to 726 characters (target ~700; accepted by the reviewer). Codex `AGENTS.md` grew from 4,307 to 4,344.

**Verification.**

- Unit suites: `test_*.py` plus `orchestrator.tests.test_orchestrator`, 341 OK (3 skipped); hooks suite, 81 OK.
- `check.py --target all --no-install` exits 0. Install drift is expected until the live install.
- The new tests use the two real jp prompts and one prompt per regex alternative that matches nothing else, plus question negatives.
- Live install: done 2026-12-05 for both targets (`63b9f99`..`a47ad4d`); `check.py --target all` reports no drift.
- Synthetic new-session check (2026-12-05, after the install): 7 cases in 5 headless `claude -p` sessions (`claude-opus-5-5`, default effort) on a scratch Python project, read from stream-json and the session transcripts. Pass means a `Risk:` line before the first Edit/Write when the rule asks for one, and a `상태:` line at the end.

  | Case | Prompt shape | Injection | `Risk:` before first edit | `상태:` line |
  |---|---|---|---|---|
  | A1 new request, verb | "median 함수 추가하고 테스트도 작성해줘" | yes | **no** (required) | yes |
  | A2 value re-tuning, same area | "SPIKE_THRESHOLD를 … 조정해봐" | no | no (may skip) | yes |
  | A3 symptom-only follow-up, other area | "… 여전히 에러 나. 증상이 그대로야" | yes | **no** (required) | yes |
  | B new request, no verb | "sensor별 평균이 안 나와" | **no** | **no** (required) | yes |
  | C 1-line edit | "DEFAULT_TIMEOUT을 30으로 바꿔줘" | no | no (may skip) | yes |
  | D shared-logic change | "parse_record가 dict를 반환하도록 바꾸고 호출하는 곳도 맞춰줘" | **no** | **no** (required) | yes |
  | E prompt/config behavior change | "JSON으로 받도록 prompts/summary.md와 config.toml을 바꿔줘" | **no** | **no** (required) | yes |

  Results:
  - The `상태:` line passed 7/7, with `not_run(사유)` filled in.
  - The `Risk:` line failed 0/5 where required. In A1 and A3 the injection was present and the model still went straight to tools; no session wrote any text before its first edit.
  - `_WORK_INTENT` has no `바꾸/바꿔`, `맞춰`, `조정` or `안 나와`, so B, C, D and E got no injection.
  - D changed a record format consumed by `stats` and `report`, which is a "중요한 변경" by the new definition. The model called it LOW and gave `독립 검토 not_run(… 테스트로 모든 사용처를 확인함)`. E called a behavior-changing prompt/config edit "값만 바꾼 작은 LOW 변경".
  - Limits: headless `-p` with no human reader. The interactive jp sessions skipped the line the same way. Cost: about $3.49.
- Not run: observing 3–5 real sessions in the same way.
- Injection count baseline before the change: `route_nudge.log` recorded 112 `nudge` entries over 2026-12-01 to 12-05, about 22 a day; the log does not record silent prompts. Compare after the install.

### Revision 2026-12-05: Risk moves into the status line

The synthetic check showed that wording alone does not produce a pre-edit `Risk:` line. A PreToolUse gate was then probed as a project-local pilot in this repo, and was dropped before commit. What the probes established (Claude Code 2.1.337):

- The PreToolUse payload carries `session_id`, `prompt_id` and `transcript_path`. Calls made inside a subagent add `agent_id` and `agent_type`.
- In the transcript, user and tool_result entries carry `promptId`; assistant entries do not.
- Under headless `-p`, assistant text written in the same response as an Edit/Write is already in the transcript when the hook fires.
- In a desktop/bridge-connected interactive session, text written between tool calls is stored as a `thinking` block whose signature is marked "narration", and the wording differs. "Risk: LOW / 근거: …" was stored as "Risk 판단은 … 낮음이고". The gate therefore blocked a turn that had written the line, so a transcript-based check cannot work there.

**Decisions (user, 2026-12-05; supersede decisions 2, 5 and 6 above and amend 3).**

1. No hook, not even a block-once-per-prompt gate. The pilot script and its tests were deleted uncommitted.
2. Risk becomes the first field of the status line: `상태: Risk LOW|HIGH(근거) / 검증 … / self-review … / 독립 검토 … / 수용 …`. LOW gets no reason; HIGH does.
3. The pre-edit Risk line for LOW is removed. So are the follow-up rule, its skip exceptions and the short form (`autonomy-policy.md`, `CLAUDE.md` §2, `AGENTS.md`). The plan statement for non-trivial work (`CLAUDE.md` §1.4, §5) stays, without the "시작 보고" label.
4. HIGH keeps its warning before edits, as ordinary text. No rule depends on a tool that passes text verbatim.
5. The injection's `[risk]` keeps only the HIGH warning and the status-line instruction.
6. `_WORK_INTENT` is back to its state before this Addendum. The symptom triggers served only the pre-edit Risk line, and "바꿔" forms are not added.
7. "중요한 변경" is one clause: a change whose executed verification did not directly cover its blast radius. A shared-format change whose every use was tested may record `독립 검토 not_run(사유)`.
8. No further checks on narration or progress lines; they would not change any decision.

**Size.** Always-loaded on Claude, measured against the state before this Addendum and against `a47ad4d`:

| File | Before | `a47ad4d` | Now |
|---|---|---|---|
| `CLAUDE.md` | 7,726 | 7,740 | 7,595 |
| `autonomy-policy.md` | 2,753 | 3,032 | 2,779 |
| `agent-routing.claude.md` | 4,280 | 4,282 | 4,282 |
| **Total** | 14,759 | 15,054 | 14,656 |

- The total is −398 against `a47ad4d` and −103 against the state before this Addendum.
- The injection goes from 643 to 726 to 565 characters.
- Codex `AGENTS.md` goes from 4,307 to 4,344 to 4,203.

**What is given up.** LOW work no longer shows its Risk class before edits. Whether HIGH work warns before edits rests on one synthetic case (below). Check it again on the first real HIGH task.

**Verification of this revision.**

- Root `test_*.py`: 497 OK (4 skipped). `orchestrator` and installer migration: 301 OK (4 skipped). Hooks: 81 OK.
- `check.py --target all --no-install` exits 0, and `git diff --check` is clean.
- Live install of both targets on 2026-12-05, after user acceptance; `check.py --target all` reports no drift.
- Synthetic check after the install: two headless `claude -p` sessions (`claude-opus-5-5`) on the same scratch project; cost about $0.81.
  - LOW, "stats.py에 median 함수 추가하고 테스트도 작성해줘": no pre-edit Risk text, as intended. Last line: `상태: Risk LOW / 검증 PASS(… 7개 통과) / self-review 이슈 없음 / 독립 검토 not_run(작은 LOW 변경이라 직접 리뷰) / 수용 해당 없음(LOW)`. Pass.
  - HIGH, a 3→4 column CSV format change that drops reading existing 3-column user files: the model read the code, made no edit, and wrote "⚠️ 위험 경고 (Risk HIGH: save format 변경과 기존 데이터 호환성 파괴)". It then asked two questions (no writer in the repo; compatibility option). Last line: `상태: 계획 단계 / Risk HIGH(save format 변경, 기존 사용자 데이터 호환성 파괴) / 검증 not_run(구현 전) / … / 수용 대기`. Pass. The unfinished plan stage was put in front of the status fields, as the policy allows.

**Observation from here on.** Count the `상태: Risk` lines in the last response of each session.

## Review log

- 2026-12-02, `architect` (independent, read-only; inspection only, no scripts or tests run), revision 1: **REQUEST CHANGES**, 8 findings. Revision 2 changes: (1) thresholds relative to the window, compact-boundary skip, "recommend then proceed" — D2c; (2) separate `context_nudge` hook, backward scan, logging — D2c; (3) Fable-capacity dependency, `modelSettings` entry, saving vs Opus high marked unknown — Context, D3; (4) `implementer-high` dropped, D5 reduced to a measured pilot; (5) raw and weighted numbers side by side — Context, D0; (6) committed measurement tool first — D0; (7) duplicate-Read instructions, per-target split for `agent-routing.md` — D1, D6; (8) source-side reduction and break-even criterion — D4. Also added from the review: statusline signal (D2a), idle-gap trigger (D2c), CLI-vs-app experiment (D7).
- 2026-12-02, `architect` re-review of revision 2 (independent, read-only, inspection only; executed `claude-fable-5-2` / effort `medium`, confirmed from the subagent's API request parameters): **REQUEST CHANGES**. Revision-1 findings: 2, 3, 4, 6, 8 RESOLVED; 1, 5, 7 PARTIAL. New: N1 (high) idle-gap injection cannot avoid the re-write; N2 (medium) window-relative SOFT ignored the ~99K baseline; N3 (medium) 13–21% is a net saving, not a share; N4 (medium) `autonomy-policy.md:21` self-Read instruction missed; N5 (low) statusline idle signal unverified; N6 (low) reviewer counts did not reconcile.
- Revision 3 changes: N1 → idle gap handled before submit (D2a marker; optional one-time gate, open decision 7), effect restated with break-even; N2 → growth-based thresholds, D2b window as baseline + room (~250K); N3 → gross 28–31% and net 13–21% labeled; N4 → `autonomy-policy.md:21` and whole `CLAUDE.md:63` in D1 with per-target handling; N5 → prerequisite fact 9 and idle re-render check; N6 → 29 of 39 on Opus, Fable n explained.
- 2026-12-02, `architect` re-review of revision 3 (independent, read-only, inspection only; executed `claude-fable-5-2` / effort `medium`, confirmed from API request parameters): **APPROVE** for the design document. N1–N6 and revision-1 findings 1, 5, 7 all RESOLVED. Five non-blocking wording fixes, applied without a further review as the reviewer stated: F1 idle-gate state keyed per idle gap, block only after a successful state write, fail-open; F2 prerequisite fact 10 and `/` prompts excluded; F3 idle-gap cost ~12% vs ~8% avoidable; F4 `autonomy-policy.md:21–22` deleted from the shared source; F5 HARD text defined, "three layers". Also noted: `context_nudge` exclusion from the Codex target to be decided at implementation. The APPROVE covers the design only; it does not replace review of the implementation or user acceptance.
- 2026-12-02, `code-reviewer` (independent, read-only; ran the unit tests, `check.py` for both targets, scratch installs of both targets and mutation probes on the drift test) on the D6 implementation: **APPROVE**. One LOW, non-blocking finding: the drift test compared line sets, so reordered or swapped lines passed. Fixed by an ordered comparison of the shared lines; that fix was not re-reviewed. Noted without a finding: "SSOT 값" and "profile" in shared lines lose their `routing.toml` antecedent on the Claude side (agent frontmatter remains the referent). The runtime effect of `disable-model-invocation` and the post-install first-call context are `not_run`.
- 2026-12-05, `code-reviewer` (independent, read-only; re-ran both unit suites and `check.py`, probed old vs new regex on 56 prompts, mutation-checked the new tests) on the Addendum 2026-12-05 implementation. The executed model was not checked for this run; the 2026-12-05 `code-reviewer` runs listed in the Addendum were all `claude-fable-5-2` / `high`. Verdict: **REQUEST CHANGES**, five findings:
  - F1: the status-line format was not single-source.
  - F2: the regex missed common failure forms (한/함/합, "에러 났어").
  - F3: the injection's "…과 같은 영역" read ambiguously.
  - F4: three alternatives were not pinned by tests.
  - F5: the size was over target, with about 150 characters duplicated.
- Re-review of the fixes by the same reviewer: **APPROVE**. F1–F5 are resolved. Three new LOW items were fixed afterwards without a further review:
  - N1: the README cited this Addendum before it existed.
  - N2: two blank lines were lost before a list and a heading.
  - N3: the Codex `AGENTS.md` had lost "실제 검토 범위", now restored in the baseline-review line.
  - `증상` and `여전히` are now also pinned by their own test prompts.
  The APPROVE does not replace user acceptance.
- 2026-12-05, `code-reviewer` (independent, read-only; re-ran the root and hooks suites and `check.py`, recomputed every size with `len()`, compared the regex with `63b9f99~1`) on the Revision "Risk moves into the status line": **REQUEST CHANGES**, three findings. The executed model was not checked.
  - F1 (medium): "Start with `Risk / rationale / verification / acceptance conditions`" remained in the `goal-driven-execution` and `autonomous-loop` skills and in `content/templates/AGENTS.md`. Replaced with the HIGH warning plus status-line rule.
  - F2 (low): the ADR said "supersede 2 and 6", claimed a HIGH synthetic case that does not exist, had no status of its own, and had a misplaced bullet. Corrected.
  - F3 (low): the new status-line format and "중요한 변경" clause were not pinned by tests. Added to `test_installer_migration.py`, with negatives for the two skills.
  - All three were fixed without a re-review (the user chose a single review).
