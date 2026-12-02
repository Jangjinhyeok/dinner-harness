# dinner-harness

**한국어** | [English](README.en.md)

## 한눈에 보기

- **무엇**: AI 코딩 에이전트(Claude Code, Codex)를 실제 개발에 쓰면서, 요청 범위를 벗어난 수정이나 검증 없는 완료 보고를 막고, 토큰·컨텍스트 낭비를 줄이기 위해 만든 개인 개발 하네스입니다. 안전 경계는 토큰 절약과 맞바꾸지 않습니다(ADR-0028).
- **핵심 기능**: 변경 위험도(LOW/HIGH)에 따른 검증·승인 차등, fresh-context 독립 리뷰 에이전트, hook 기반의 범위 이탈·시크릿 노출·위험 셸 명령 사전 차단
- **발전 과정**: Claude Code 단일 세션으로 시작 → 구독료 절감을 위해 2-CLI 구조 추가(Claude 설계·검토, Codex 구현, HANDOFF/RESULT 파일 인계, 작업 전후 git 변경분 검사) → 현재는 1-CLI(Claude)를 기본으로 쓰고 2-CLI는 선택 경로로 유지
- **근거 관리**: 구조적 결정은 ADR(`docs/architecture/`)로 기록하고, 각 ADR에 토큰·컨텍스트 영향(측정값 또는 추정)을 적습니다. 역할별 모델은 공개 벤치마크의 품질·비용·소요 시간을 비교해 정하고, 실제 사용량은 `py -3 token_report.py`로 측정합니다.
- **사용**: 개인 프로젝트와 실무 개발에 직접 사용하고 있습니다.

Claude Code 중심으로 설계·구현·검증을 이어가는 개인 harness의 source of truth다(ADR-0023).
기본은 Claude Fable 5.2 메인 세션이며, 독립 탐색·중요한 review 또는 경계가 명확한 위임에만
추가 agent를 쓴다. Codex target과 hybrid/codex_only preset은 선택 가능한 호환 경로로 유지한다.
설치된 `~/.claude`·`~/.codex`는 생성 결과다. canonical source를 수정하고 검증 후 설치한다.

## 기본 workflow

요청 → main의 탐색·설계와 직접 수행/위임 판단 → 직접 또는 지정 역할의 구현 → main의 통합·프로젝트 검증 →
필요한 독립 review → 결과 보고.

보통 작업은 HANDOFF/RESULT/CHALLENGE나 Builder 역할 전환 없이 진행한다.
main은 최종 책임을 유지하며, 분리할 실익이 있는 구현은 지정 역할에 위임한다.
작은 작업은 문맥 전달·검토 비용이 더 크면 직접 수행한다. 설계 불확실성·영향·검증 가능성·
의존성이 판단 기준이며 항상 위임하거나 비율을 맞추지 않는다.
선택·소유권·인계 계약은 agent routing에 있다. Claude 설치본은 Codex·headless 내용을 뺀
[Claude용 렌더링](content/rules/agent-routing.claude.md)을, Codex는 [공유 원본](content/rules/agent-routing.md)을 쓴다
(둘의 공통 줄은 `test_agent_routing_split.py`가 맞춘다, ADR-0028 D6).
일반 review는 `code-reviewer`를 명시한다. `default`의 작업명만으로 reviewer 모델이 선택되지 않는다.
파일 수 자체는 위임 기준이 아니다. 독립 작업에 실익이 있을 때 native subagent를 쓰며,
동일 tree에서 병렬 구현하지 않는다. 병렬 writer는 소유 범위·격리·통합을 먼저 정한다.
parent가 통합과 완료 책임을 유지한다.

HIGH(replication/save/live config/migration/security 등)는 독립 검토와 사람 수용을 유지한다.
사용자가 승인한 로컬 구현은 매 파일마다 재승인받지 않는다.
commit/push/deploy, branch 변경은 별도 권한이다. self-review·실제 test 실행·독립 review를
구별하며 수행하지 않은 리뷰는 not_run이다.

## Claude 설치와 확인

Python, Git, Claude Code CLI가 필요하다. Codex CLI나 Codex home은 필요하지 않다.
Windows 예시이며 다른 OS는 `py -3` 대신 설치된 Python executable을 쓴다.

```powershell
py -3 check.py --target claude --no-install
py -3 install.py --target claude --dest "C:/temp/dinner-harness-claude"
py -3 refresh.py --target claude
```

`refresh.py`는 `--apply` 없이는 preview만 한다. 임시 설치 결과(`settings.json`의 hook 7개 등록과 `builder_guard` 부재,
렌더링된 `CLAUDE.md`, `rules/agent-routing.md`가 Claude용 렌더링인지)를 확인한 후
**사용자가 live 설치를 요청한 경우에만**:

```powershell
py -3 install.py --target claude --allow-live
py -3 check.py --target claude
```

`check.py --target claude`는 catalog·README parity·숨은 유니코드·설치 drift·leftover를 검사하고, 마지막에 user-level
`settings.json`의 main model/effort를 정보로만 보여 준다(실패 조건이 아니다, ADR-0028 D3).

Claude 설치는 1-CLI 구성이다. orchestrator·`routing.toml`·roles·`rules/_mode`·HANDOFF/RESULT 템플릿·
two-cli/routing reference는 설치하지 않는다(orchestrator·routing·roles·reference는
Codex target용으로 유지, `_mode`·HANDOFF/RESULT 템플릿은 source-only, `delegate` skill은 2026-11-18 삭제).
Claude adapter에는 retire 로직이 없어 이전 설치의 해당 파일과 `claude-direct.cmd`, `dh*.cmd`,
`watch-builder.ps1`, `builder_guard` 파일, settings의 `orchestrate.py` allow 규칙이 `~/.claude`에 남을 수 있다.
`check.py --target claude`가 남은 파일을 leftover로 보고하지만 자동 삭제하지 않는다. 특히 `rules/`의 남은 파일은
매 세션 auto-load되므로 반드시 직접 삭제한다. template에서 빠진 permission rule(`orchestrate.py` allow 규칙,
폐기한 deny glob — `harness.toml`의 `retired_permission_rules`)은 settings 병합에서 살아남는다. check.py가 leftover로
보고하며 `settings.json`에서 직접 제거한다.
컴퓨터별 환경 사실(CLI 도구 유무, 콘솔 인코딩, computer use 대처 등)은 설치 대상이 아니다.
필요하면 설치된 `~/.claude/templates/machine-env.example.md`를 `~/.claude/rules/machine-env.md`로 복사해
그 컴퓨터에서 확인한 사실로 고친다. install은 이 로컬 파일을 건드리지 않고 check.py도 leftover로 보지 않는다.
Codex가 필요하면 `install.py --target codex`를 따로 실행한다. `--target all`은 `check.py`·`refresh.py`에서만 지원한다.
Codex 설치 절차와 기존 사용자 config 보존 규칙은 [전환 결과](docs/codex-migration-2026-09-10.md)에 있다.

새 프로젝트에서 평소처럼 `claude`를 열고 요청한다. 평범한 `claude` 세션이 직접 수정 세션이다.
초기 interactive 권장 실행 예시:

```text
claude --model claude-fable-5-2 --effort high
```

사용 중인 앱에서는 지원되는 모델 선택기를 쓴다. routing.toml 수정이나 harness 설치는
이미 열린 세션의 모델을 바꾸지 않는다.

## 모델 정책과 적용 범위

구체적인 profile SSOT는 [content/routing.toml](content/routing.toml)이다(기본 preset `claude_only`).
근거는 [ADR-0023](docs/architecture/ADR-0023-claude-only-default.md) addendum 2026-11-17의 VulcanBench Frontier v4
Fable 5.2 결과(2026-11-13, 23 tasks × 5 efforts)이며 구현 위주 벤치마크의 외삽이라 최적성을 입증한 값이 아니다.

| 역할 | 모델 / effort | 적용 |
|---|---|---|
| Main / architect | Claude Fable 5.2 / high | interactive 권장값, 실제 선택은 앱/CLI (native `architect`·`planner`도 동일) |
| 작은 명확한 위임 | Claude Fable 5.2 / medium | 선택된 headless LOW (low와 비용 동일, 점수 우위) |
| 일반 구현 위임 | Claude Fable 5.2 / medium | headless NORMAL/native 구현 profile (agent frontmatter `model: fable`, `effort: medium`) |
| 복잡한/HIGH 구현 | Claude Fable 5.2 / xhigh | HIGH compute (비용·시간 수용) |
| 중요한 독립 review | Claude Fable 5.2 / high | fresh-context reviewer (frontmatter `effort: high`) |
| HIGH design challenge | Claude Fable 5.2 / high | 구현과 별도 read-only 호출 |

Fable은 구독 계정에서 별도 주간 사용 한도를 쓴다. 한도가 다 차면 메인 세션은 앱/CLI에서 Opus 5.5로
바꾸면 되지만, native agent는 frontmatter가 `model: fable`이라 메인 모델을 따라가지 않고 API error로 실패한다.
이때는 Agent 호출에 `model: "opus"`를 넘기거나, `CLAUDE_CODE_SUBAGENT_MODEL=opus`와
`CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`을 함께 설정해 frontmatter model을 무시하게 한다
(`CLAUDE_CODE_SUBAGENT_MODEL`만으로는 frontmatter보다 우선순위가 낮아 효과가 없다).

Claude native agent는 `routing.toml`을 읽지 않고 frontmatter 값을 쓴다: 구현 specialist는 `effort: medium`,
`architect`·`planner`·`code-reviewer`·`cpp-reviewer`·`tdd-guide`·`performance-analyst`는 `effort: high`.
`routing.toml`의 `[native_agents]`는 Codex native agent 생성용 매핑이며 같은 값(`builder_normal`/`reviewer`/`architect`)을 가리킨다.
native agent는 LOW/HIGH에 따라 profile을 자동 선택하지 않는다. headless는 선택 gate의 risk/compute를 해석한다. 이 지침은 자동 위임 scheduler가 아니다.
risk와 compute는 별개다. profile 형식 검증, 설치 CLI의 schema/capability,
계정의 실제 모델 접근성도 별개다. 확인하지 못한 접근은 unknown이다.
effort 이름을 추측 변환하거나 인증/모델 실패를 다른 vendor·API 과금으로 조용히 fallback하지 않는다.
구독이 API 비용을 포함한다고 가정하지 않는다. `codex_only`(GPT-6.1 Sol xhigh)와 `hybrid`는 선택 가능한 호환 preset이다.

### 앱과 CLI의 고정 context (ADR-0028 D7)

2026-12-02 이 repo에서 측정한 첫 호출 크기(모두 n이 작고 client 버전·모델·D6 설치가 섞여 있어 추정 수준):

| 표면 | 첫 호출 |
|---|---|
| desktop app Code 탭 | 99.0–102.0K |
| interactive terminal CLI(`claude`) | 77.6K (n=1) — 앱보다 매 호출 21–24K 작다 |
| print mode(`claude -p`) | 65.1–69.6K, MCP 없이 61.3K |
| print mode, connector 6개 끈 뒤(client 2.1.334) | 48.1K (MCP 없는 대조군 47.6K) |

앱은 내장 browser, 세션·task UI tool, 더 긴 system prompt를 더한다. 140회 호출 세션이면 CLI 전환으로
가중치 기준 약 0.30–0.34M 토큰을 덜 쓴다. claude.ai connector 6개를 끄면 print mode 기준 매 호출 약 4–7K가 줄었다.
interactive CLI와 앱에서 connector를 끈 뒤의 값은 아직 측정하지 않았다(not_run). 근거는
[ADR-0028](docs/architecture/ADR-0028-token-context-economy.md) D7이다.
harness는 앱·계정 설정을 바꾸지 않는다. 사용자 운영 방식:

- 코드만 오래 다루는 세션은 terminal CLI로 하고, browser pane·artifact·병렬 세션·원격 따라보기가 필요할 때 앱을 쓴다.
- claude.ai connector(Gmail, Calendar, Drive, Figma, Canva, Docs)는 코딩 중 기본으로 끄고 필요할 때만 켠다(UMG 작업의 Figma, 문서를 읽힐 때 Docs).
  CLI는 `/mcp`에서 프로젝트별로 켜고 끈다(`~/.claude.json`에 저장). 앱 local 세션은 이 설정을 무시하므로 claude.ai에서 연결을 끊거나 다시 연결한다(계정 전체).
- 변경 후 효과는 `py -3 token_report.py`의 first-call 값으로 확인한다.

## 선택적 headless dispatch (Codex target 전용)

이 경로는 Claude 1-CLI 설치에 포함되지 않으며 Codex target에서만 설치된다. 위 표의 headless/challenge
profile은 이 경로에만 적용되고, Claude 설치의 위임은 native subagent(frontmatter `model: fable` + `effort`)를 쓴다.
큰 작업을 다른 모델에 맡기거나 controller의 pinned scope/secret·baseline/delta 검사가 필요하면
[Two-CLI reference](content/rules/two-cli-reference.md)를 사용한다.
scope와 검증 기준이 있는 self-contained HANDOFF로 `orchestrate.py challenge/build`를 실행한다.
[Architect](content/roles/ROLE_ARCHITECT.md)와 [Builder](content/roles/ROLE_BUILDER.md) 역할 제한은
명시적으로 선택한 Two-CLI 모드에만 적용한다.
`run`은 legacy/experimental이며 기본 workflow가 아니다.

Codex JSONL events는 thread/error/usage 관찰용, 최종 schema JSON은 결과 계약용이다.
RESULT와 실제 delta를 함께 검토한다. BUILT와 Builder의 panel=PASS는 독립 review나 수용 증거가 아니다.
결과 복구는 read-only이며 format 오류나 no-op을 이유로 불필요하게 재구현하지 않는다.
실패/timeout partial edits도 검사하고 기존 사용자 변경을 blanket rollback하지 않는다.

Native hooks는 지원 도구에서 사전 검사를 수행할 수 있지만 모든 I/O의 보안 경계는 아니다.
Controller net은 사후 delta 검사로 역할이 다르다. 엄격한 scope 검사가 필요한 작업을
동등한 검사가 없는 inline 경로로 자동 이동시키지 않는다.
[현재/과거 검증 기록](CODEX-COVERAGE.md)을 확인한다.

## 구성과 변경 위치

| 경로 | 책임 |
|---|---|
| [content/instructions/CLAUDE.md](content/instructions/CLAUDE.md) · [assets/codex/AGENTS.md](assets/codex/AGENTS.md) | Claude(기본)·Codex 전역 지침 |
| [content/rules](content/rules) | risk/routing 계약. Claude 설치는 `agent-routing.md`(Claude용 렌더링)·`autonomy-policy.md`를 `~/.claude/rules/`에 두어 매 세션 auto-load한다. `routing-reference.md`·`two-cli-reference.md`는 Codex target 전용, `_mode`는 source-only |
| [content/roles](content/roles) | Codex target의 Architect/Builder 역할 계약(Claude 설치 제외) |
| [content/skills](content/skills) | skill 본문과 frontmatter. Claude 설치는 그대로 복사하고(`disable-model-invocation` 포함), Codex adapter는 `name`·`description`만 남겨 다시 쓴다 |
| [content/agents](content/agents) | 전문 agent 책임과 domain guidance (frontmatter `model: fable` + `effort`) |
| [content/docs/specialists](content/docs/specialists) | UE/Unity 전문 참조 문서 |
| [content/templates](content/templates) | self-contained 프로젝트 AGENTS와 engine/ADR 템플릿, `machine-env.example.md`, `mcp.json` |
| [assets/claude](assets/claude) | Claude 전용 hook(handler·launcher·lib)·`settings.json.template`·설치본 README |
| [adapters/claude.py](adapters/claude.py) · [adapters/codex.py](adapters/codex.py) · [harness.toml](harness.toml) | 선택 target 생성·배선 |
| [orchestrator](orchestrator) | 선택적 headless 실행과 증거·안전 검사 (Codex target) |
| `install.py` · `refresh.py` · `check.py` | 설치 · preview/적용 · drift와 catalog 검사 |
| `token_report.py` | 로컬 Claude Code transcript의 토큰·컨텍스트·edits read-only 집계 (ADR-0028 D0) |
| `.claude/agents/implementer.md` | 이 repo에서만 쓰는 범용 `implementer` 시범 agent(ADR-0028 D5). 설치 대상이 아니다 |

bp/gas/repl/umg/ue는 전문 문서를 읽는 작은 진입점이며 별도 agent를 강제하지 않는다.
autonomous-loop/adversarial-review는 고정 judge 수 대신 실제 evidence와 독립 검토를 사용한다.
skill 9개(`arch-review`, `changelog`, `cli-update`, `codebase-onboarding`, `eval-harness`, `harness-review`, `hotfix`,
`tech-debt`, `walkthrough`)는 `disable-model-invocation: true`라 모델 skill 목록에 나오지 않고 사용자가 `/이름`으로만
호출한다(ADR-0028 D6). 이 집합과 agent `skills:` preload·`route_nudge` 안내가 겹치지 않는지는 `test_hidden_skills.py`가 검사한다.
learnings-review는 redacted 로그(Claude 설치는 기본 수집, Codex는 opt-in)를 읽으며 logging이 없으면 no-data다.

Claude 설치가 등록하는 hook(7개)과 Codex 기본 설치의 차이:

| hook | event | 역할 | Codex |
|---|---|---|---|
| `secret_scan` | PreToolUse (Edit·Write·NotebookEdit·Bash·PowerShell) | 시크릿 노출 차단 | 등록 |
| `scope_check` | PreToolUse (Edit·Write·NotebookEdit) | `~/.claude` 보호 경로·HANDOFF scope 검사 | 등록 |
| `shell_guard` | PreToolUse (Bash·PowerShell) | 파괴 셸 명령·git hook 우회 검사 | 등록 |
| `suggest_compact` | PreToolUse (Edit·Write) | compaction 시점 advisory | 미등록 |
| `learning_log` | PostToolUse·PostToolUseFailure (Bash·PowerShell) | 실패 명령 redacted 기록 | 미등록(opt-in) |
| `route_nudge` | UserPromptSubmit | inline routing·risk·언어 안내, UE domain consult 안내 | 미등록 |
| `context_nudge` | UserPromptSubmit | 세션 첫 호출 대비 증가분이 SOFT 120K·HARD 150K를 넘으면 `/clear`·`/compact` 권고를 주입(fail-open, ADR-0028 D2c) | 미등록 |

native compaction을 우선한다. Claude 설치는 `CLAUDE_CODE_AUTO_COMPACT_WINDOW=300000`을 설정해 기본 400K보다 이른
약 267K에서 compaction이 일어나게 한다(ADR-0028 D2b). 이 env는 `/autocompact`·`autoCompactWindow`보다 우선하며,
200K context 모델에서는 모델 기본값 근처에서 compaction되어 SOFT·HARD 모두 거의 닿지 않는다. `hooks/statusline/context_status.py`(D2a)는
설치되지만 사용자 소유인 `statusLine`에 연결하지 않는다. experimental context management는 자동 활성화하지 않는다.

검증은 프로젝트 build/test와 baseline delta 중심이다. coverage 80%, 고정 시간/함수 수 검증,
사소한 수정의 ADR·다이어그램·파일 3개를 강제하지 않는다.
기존 CLAUDE.md hash curation은 legacy provenance 검사이며 Codex 행동/생성 결과 검증의 대체물이 아니다.
역사적 [recon](CODEX-RECON.md)과 [ADRs](docs/architecture)는 당시 관찰로 보존한다.


## 하네스 구성

Source catalog입니다. Codex 설치 대상과 설정은 `harness.toml`과 생성 검증으로 확인합니다.

### Skills (30)

- `adversarial-review`
- `arch-review` — `/arch-review` 직접 호출 전용
- `asset-authoring`
- `asset-gen-tools`
- `autonomous-loop`
- `bp`
- `changelog` — `/changelog` 직접 호출 전용
- `cli-update` — `/cli-update` 직접 호출 전용
- `codebase-onboarding` — `/codebase-onboarding` 직접 호출 전용
- `eval-harness` — `/eval-harness` 직접 호출 전용
- `gas`
- `goal-driven-execution`
- `harness-review` — `/harness-review` 직접 호출 전용
- `hotfix` — `/hotfix` 직접 호출 전용
- `iterative-retrieval`
- `learnings-review`
- `perf-profile`
- `repl`
- `scope-check`
- `search-first`
- `simplicity-first`
- `strategic-compact`
- `surgical-changes`
- `tech-debt` — `/tech-debt` 직접 호출 전용
- `think-before-coding`
- `ue`
- `ue-umg-review`
- `umg`
- `verification-loop`
- `walkthrough` — `/walkthrough` 직접 호출 전용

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
