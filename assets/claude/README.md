# ~/.claude (dinner-harness 산출물)

개인 Claude Code 설정. **source-of-truth는 `dinner-harness` repo**이며, 이 `~/.claude/`는 `install --target claude`로 생성된 출력이다. 손-편집은 repo의 canonical 트리(`content/`·`assets/claude/`)에서 하고 install로 반영한다 — `~/.claude/`를 직접 편집하면 다음 install에서 덮어쓰인다.

## 구조

```
.
├── CLAUDE.md                  # User-level 행동 원칙 + inline 기본 실행 모델 (ADR-0023)
├── MCP-UNREAL-SETUP.md        # 엔진 MCP(UE 5.7) 구체 셋업 walkthrough + 트러블슈팅
├── settings.json.template     # hook 등록 템플릿 (실 settings.json은 machine-specific, git 제외)
├── agents/                    # User-level agents
│   ├── _core/                 # ECC 출신 (planner, code-reviewer, cpp-reviewer 등)
│   ├── _gamedev/              # Game Studios 출신 (gameplay, network, ui 등)
│   ├── _ue/                   # Unreal Engine 전용
│   └── _unity/                # Unity 전용
├── skills/                    # User-level skills (Claude Code는 skills/<name>/ 1-depth만 스캔)
│   ├── search-first/          # generic (think-before-coding, simplicity-first 등 다수)
│   ├── verification-loop/
│   ├── ue-umg-review/         # 본인 자작 (구 _personal/ — 2026-06-10 직하 이동, 나머지 둘은 중복 삭제)
│   └── harness-review/        # 본인 자작 (2026-06-16 — harness 구조 정합 리뷰, `/harness-review` 직접 호출 전용)
├── hooks/                     # PreToolUse(secret_scan, shell_guard, scope_check, suggest_compact) + PostToolUse·PostToolUseFailure(learning_log) + UserPromptSubmit(route_nudge, context_nudge) + statusline/(context_status, 선택)
│   ├── launchers/             # 인자 없는 절대경로 BAT wrapper
│   ├── handlers/              # Python 핸들러 (secret_scan·shell_guard·scope_check·suggest_compact·learning_log·route_nudge·context_nudge)
│   ├── lib/                   # fail-open / timeout 공통 wrapper(common.py), transcript usage 읽기(context_usage.py)
│   ├── statusline/            # context_status.py — 선택형 status line (statusLine에 직접 연결)
│   ├── rules/                 # 패턴·스코프 룰셋 JSON
│   └── logs/                  # JSON-lines 로그 (동기화·git 제외). repo의 hooks/tests/는 설치 제외
├── rules/                     # auto-load 영역 (paths 없으면 매 세션 로드)
│   ├── agent-routing.md       # 위임 판단 규칙 (always-on, Codex·headless 내용을 뺀 Claude용 렌더링 — ADR-0028 D6)
│   └── autonomy-policy.md     # Risk LOW/HIGH와 수용 경계 (always-on)
├── templates/                 # 프로젝트로 복사하는 템플릿 (agent·skill이 참조하는 컨벤션)
│   ├── AGENTS.md              # project-root용 self-contained 에이전트 지침 템플릿 (CLAUDE.md에 의존하지 않음)
│   ├── mcp.json               # project-root .mcp.json 템플릿 — UE/Unity 엔진 MCP 등록 (project scope)
│   ├── machine-env.example.md # 머신별 환경 사실 rule 예시
│   ├── README.md              # 템플릿 사용법·Engine MCP 등록 안내
│   ├── engine-reference/      # unreal/·unity/ VERSION.md — 엔진 버전 기록용
│   └── architecture/          # ADR 템플릿 (메인 세션 산출물)
├── docs/                      # 참조 문서 — auto-load 밖, agent·세션이 필요 시 Read
│   └── specialists/           # 구 엔진 leaf specialist 8종 (2026-07-02 agent→문서 강등, 허브가 소비)
└── ecc-reference/             # ECC 룰셋 카탈로그 — auto-load 영역 밖, 필요 시 Read만
    └── common/                # coding-style, security, testing 등 10개
```

**1-CLI 설치다(ADR-0023 addendum).** 평범한 `claude` 세션이 직접 설계·구현·검증하고, 위임은 native subagent(`agents/`)로 한다. Two-CLI/headless 인프라는 이 설치에 포함되지 않는다. `orchestrate.py`·`orchestrator/`·`routing.toml`·`roles/`·two-cli/routing reference는 harness repo의 Codex target용으로 유지되고, `rules/_mode/`·HANDOFF/RESULT 템플릿은 어느 target에도 설치되지 않는 source-only다. `delegate` skill은 2026-11-18 소스에서 삭제했다.

`templates/`는 `~/.claude/` 동작과 무관한 **프로젝트 복사용 템플릿**이다. 프로젝트에 엔진 버전 기록(`engine-reference/<engine>/VERSION.md`)이나 ADR 컨벤션(`architecture/`)이 필요할 때 프로젝트 `docs/`로 복사해 쓴다(agent는 특정 VERSION.md 경로를 요구하지 않는다). 상세는 `templates/README.md` 참조.

## 작동 방식 — 무엇이 어떻게 켜지는가

파일 목록보다 **각 부분이 어떤 방식으로 활성화되는가**가 핵심이다. 3가지뿐이다.

| 방식 | 누가 | 설명 |
|---|---|---|
| ① 항상 자동 로드 | `CLAUDE.md`, `rules/` 중 `paths` 없는 파일 | 매 세션 시작 시 context에 박힘 |
| ② 명시 호출 | `skills/`, `agents/` | `/명령` · Task 위임으로 직접 부름 (skill 9개는 `/이름`으로만 — 아래) |
| ③ 도구 호출·프롬프트 제출 시 자동 발화 | `hooks/` | hook별 matcher에 따라 자동 검사: secret_scan은 Edit/Write/NotebookEdit/Bash/PowerShell, shell_guard는 Bash/PowerShell, scope_check은 Edit/Write/NotebookEdit, suggest_compact은 Edit/Write, learning_log은 Bash/PowerShell(성공·실패), route_nudge·context_nudge는 프롬프트 제출 |

> **핵심 — `rules/`는 auto-load 영역이다.** `paths` 필드가 없으면 매 세션 무조건 로드, `paths: [글로브]`면 매칭 시에만 로드된다 (`paths: []` 빈 배열은 미정의 동작이라 의존 금지). 따라서 "매 세션 로드하지 않는 lookup-only 참고자료"는 `rules/` **밖**에 둬야 한다 — ECC 카탈로그를 `ecc-reference/`로 옮긴 이유다 (필요할 때만 Read).

**② 명시 호출 심화:**
- **skills** — `/이름`으로 직접 부르거나, description의 트리거 문구를 모델이 인식하면 자동 발동. SKILL.md 본문은 호출 시점에만 context로 들어온다 (평소엔 이름·description만 인덱스). 단 `arch-review`·`changelog`·`cli-update`·`codebase-onboarding`·`eval-harness`·`harness-review`·`hotfix`·`tech-debt`·`walkthrough` 9개는 frontmatter `disable-model-invocation: true`라 description도 context에 없고 모델이 자동 발동하거나 agent가 preload할 수 없으며, 사용자가 `/이름`으로만 실행한다(ADR-0028 D6, repo의 `test_hidden_skills.py`가 agent preload·`route_nudge` 안내와 겹치지 않는지 검사). heavy-read 분석 skill `perf-profile`은 frontmatter `context: fork`로 별도 subagent context(`performance-analyst`, agent 모델 설정 그대로)에서 실행돼 대량 파일 읽기가 메인 context를 오염시키지 않는다. `scope-check`는 대화 속 원래 요청을 baseline으로 써야 해서 2026-11-18부터 fork 없이 inline으로 실행한다.
- **agents** — Task 도구로 별도 context 세션에 위임 → 결과만 회수해 메인 context를 아낀다. 독립 작업은 병렬 호출. 코드 작성 agent는 frontmatter `skills:`로 메타 원칙(`simplicity-first`·`surgical-changes`, `cpp-build-resolver`를 뺀 7개는 `search-first`도, `performance-analyst`는 `perf-profile`도)을 시작 시점에 preload해, trigger 인식 의존 없이 항상 적재되도록 보장한다.

**매일 관점**: 평소엔 ①(CLAUDE.md·rules)과 ③(hooks)만 백그라운드로 돈다. ②는 필요할 때만 등장한다. 가벼운 질문은 일반 모드(필요하면 Plan Mode read-only)로 충분하다.

## hooks (PreToolUse + PostToolUse·PostToolUseFailure + UserPromptSubmit 안전망)

`hooks/`는 Claude Code가 도구 실행 직전(PreToolUse)·직후(PostToolUse/PostToolUseFailure) 및 프롬프트 제출 시(UserPromptSubmit)에 끼어드는 자작 안전망이다. 현재 차단형 hook 셋(`secret_scan`, `shell_guard`, `scope_check`)과 advisory-only hook 넷(`suggest_compact`, `learning_log`, `route_nudge`, `context_nudge`)이 있다. Builder-first 전용 `builder_guard`는 ADR-0023으로 폐기되었다.

ADR-0001~0005는 이 repo(dinner-harness) 이전 dinner-claude 시절 문서로, 여기엔
없다 — 배경은 docs/architecture/ADR-0006-option-a.md의 Context 절 참조.

| hook | 이벤트·matcher | 역할 | 출처 |
|---|---|---|---|
| `secret_scan` | Pre · Edit·Write·NotebookEdit·Bash·PowerShell | 입력에서 AWS key·GitHub PAT·`.env`/`.credentials` 류 시크릿·민감 파일경로를 regex로 검출 | ADR-0001 |
| `shell_guard` | Pre · Bash·PowerShell | 파괴 셸 명령(재귀 삭제 등)·git hook 우회(`--no-verify`, `core.hooksPath` 등)를 내장 lexer·규칙으로 검출. enforce | ADR-0024 |
| `scope_check` | Pre · Edit·Write·NotebookEdit | cycle 스코프 밖 파일 수정 차단. always-block(보호 인프라 파일 블랙리스트) + scope codeblock(HANDOFF.md 화이트리스트) 2 layer. 이 1-CLI 설치에는 HANDOFF가 없어 scope layer는 항상 통과하고 always-block만 동작 | ADR-0005 |
| `suggest_compact` | Pre · Edit·Write | Edit·Write 누적(기본 50회, `COMPACT_THRESHOLD`) 시 `systemMessage`로 사용자에게 `/compact` 제안. 룰셋·차단 없음, 항상 exit 0 (advisory) | strategic-compact skill (ECC), 2026-06-01 |
| `learning_log` | Post·PostFailure · Bash·PowerShell | Bash/PowerShell 출력의 강한 실패 신호(컴파일/링크/빌드 에러 등)만 포착 → `learning_log.log`. `learnings-review` skill이 반복 항목을 검토해 CLAUDE.md 승격 후보를 보고(승격은 요청 시). 차단 없음, 항상 exit 0 (advisory) | ADR-0004 / gap #4, 2026-06-01 |
| `route_nudge` | UserPromptSubmit | 구현 의도마다 inline 기본 실행 route(ADR-0023)와 `[risk]`(HIGH 사전 경고, 완료 보고 `상태: Risk …` 줄)·`[language]`(한국어 고정) 지시를 한국어로 context에 주입하고, cwd가 UE repo(`*.uproject` 또는 `Source/*/*.Build.cs`)이면서 UE 도메인 신호가 있으면 focused reference consult 권고도 덧붙임. 차단·직접 dispatch 없음(항상 exit 0) | 2026-06-16, 2026-08-07 auto-route protocol, 2026-11-17 한국어화, 2026-12-05 상태 줄 Risk 칸 |
| `context_nudge` | UserPromptSubmit | 세션 첫 호출 대비 컨텍스트 증가량이 `CONTEXT_NUDGE_SOFT`(기본 120K) 이상이면 "앞 작업과 무관하면 `/clear`·새 세션을 권하고 요청은 그대로 처리" 한 줄을 주입, `CONTEXT_NUDGE_HARD`(기본 150K) 이상이면 `/compact` 권유를 덧붙임. transcript는 끝에서부터 제한된 크기만 읽음. 차단 없음(항상 exit 0) | ADR-0028 D2c, 2026-12-02 |

공통 인프라: `settings.json` → 인자 없는 절대경로 BAT(`launchers/`) → `py -3` 핸들러(`handlers/`) → `lib/common.py`의 `run_handler` fail-open wrapper(200ms timeout, 예외 전건 catch, exit 0 기본). 정책 차단만 exit 2. 인자 없는 BAT 절대경로 패턴은 Claude Code Windows 빌드의 hook command argument escaping 결함 회피책이다.

모드는 각 환경변수(`CLAUDE_SECRET_SCAN_MODE` / `CLAUDE_SCOPE_WHITELIST_MODE` / `CLAUDE_SHELL_GUARD_MODE`)로 `off`/`dryrun`/`enforce`를 정하며 새 세션부터 적용된다. **현재 `secret_scan`·`shell_guard`는 enforce, `scope_check`는 dryrun.** `shell_guard`(ADR-0024)는 Bash/PowerShell의 파괴 명령·git hook 우회를 검사하며 2026-11-10 enforce로 승격했다(ADR-0024 addendum). `secret_scan`은 1주 관찰(실사용 false-positive 0건) 후 2026-05-31 enforce로 승격했다(ADR-0001 Gate 4). `scope_check`의 always-block은 Edit/Write/NotebookEdit/apply_patch payload에 대해서만 dryrun에서도 즉시 차단되며, Bash/PowerShell write는 의도적으로 이 workflow guard 밖이고 containment는 sandbox가 맡는다(native Windows에는 sandbox가 없다 — ADR-0024). scope codeblock enforce는 ad-hoc 편집 마찰이 커서 **dryrun을 영구 유지**한다. 로그는 `hooks/logs/*.log`(JSON-lines, git·동기화 제외).

`suggest_compact`는 위 세 차단형과 달리 룰셋·모드·차단이 없는 advisory-only hook이다 — Edit·Write 호출이 누적되면 stdout의 JSON `systemMessage`로 `/compact`를 제안만 하고 항상 exit 0이다. 핸들러·런처(`hooks/handlers/suggest_compact.py`·`hooks/launchers/suggest_compact.cmd`)가 배치됐고 `settings.json.template`·로컬 `settings.json`(`PreToolUse`) 양쪽에 등록 완료다(새 머신은 template로 자동 적용). `settings.json`은 scope_check always-block 대상이라, 활성화는 본인이 직접 hand-edit하거나(에디터로 직접 수정 시 hook이 발화하지 않음) off ceremony(`CLAUDE_SCOPE_WHITELIST_MODE=off` 새 세션)로 추가했다 — 추가 즉시 hot-reload된다. (출처: `strategic-compact` skill의 stderr-only 로직을 `run_handler` fail-open 계약으로 포팅. 결정 이력은 `hooks/README.md` 참조.)

`learning_log`은 첫 **PostToolUse** hook이다(예약돼 있던 ADR-0004 활성화 — gap #4). Bash/PowerShell 호출 직후 출력에서 강한 실패 신호만 골라 `learning_log.log`에 포착하고, `learnings-review` skill이 반복 항목을 CLAUDE.md 규칙/메모리로 **승격**한다(포착≠학습). advisory(항상 exit 0). off-ceremony로 `hooks/handlers/`·`hooks/launchers/`에 설치 + 로컬 `settings.json`의 `PostToolUse`에 등록 완료(2026-06-01). 새 머신은 `settings.json.template`의 `PostToolUse`로 자동 적용된다. 2026-10-11부터 exit≠0 명령이 발화시키는 `PostToolUseFailure`(출력은 `error` 필드)에도 같은 런처를 등록한다 — 그 전에는 실제 실패 대부분이 포착되지 않았다.

**컨텍스트 크기 관리 (ADR-0028 D2).** `settings.json`의 `env.CLAUDE_CODE_AUTO_COMPACT_WINDOW = 300000`(template 소유)으로 auto-compaction이 기본 400K 대신 약 267K에서 일어난다. 이 env는 `/autocompact`·`autoCompactWindow`보다 우선해 모든 세션·모델에 적용되며, 200K context 모델에서는 모델 기본값 근처에서 compaction된다. `context_nudge`(D2c)는 그 전에 `/clear`·`/compact`를 권하고, `hooks/statusline/context_status.py`(D2a)는 컨텍스트 크기와 cache 만료 표시를 보여 주는 선택형 status line이다. `statusLine`은 사용자 소유 키라 template이 쓰지 않으며, 연결 방법은 `hooks/README.md` 참조.

상세 발화 흐름·운영 모드·ceremony·패턴 추가법은 `hooks/README.md` 참조.

## MCP (외부 도구 연결)

MCP는 위 "작동 방식"의 3가지(①자동 로드 ②명시 호출 ③hook) 어디에도 안 들어가는 **별도 축 = tool layer**다. 외부 도구·데이터(문서 서버, 엔진 에디터 등)를 표준 프로토콜로 연결한다. 설정은 콘텐츠 레이어(L0–L5)와 무관하게 `~/.claude.json`(user scope) 또는 프로젝트 루트 `.mcp.json`(project scope)에 저장되며, **둘 다 토큰·절대경로를 포함해 git 제외**(project scope는 해당 프로젝트 repo에서 관리)다.

| scope | 적용 범위 | 저장 위치 | 예 | 등록 / 상세 |
|---|---|---|---|---|
| **user** | 모든 세션 (항상-on) | `~/.claude.json` | `context7` (버전별 최신 API 문서 → research-first §1.5 백킹) | 아래 설치 5단계, `claude mcp add --scope user …` |
| **project** | 특정 프로젝트 (에디터 실행 전제) | `<프로젝트 루트>/.mcp.json` | UE/Unity 엔진 MCP (에디터 액터·BP·빌드·테스트 조작) | `templates/mcp.json` 복사 + `templates/README.md`의 Engine MCP 문단 / UE 구체 walkthrough는 `MCP-UNREAL-SETUP.md` |

**원칙**: 항상-on 원격 서버는 user scope, 특정 프로젝트·에디터에 묶이는 서버는 project scope. user scope에 엔진 MCP를 넣으면 다른 모든 세션에서 죽은 tool이 뜬다.

**사용**: 등록되면 해당 서버의 tool이 세션에 자동 노출되고, 자연어 요청 시 Claude가 호출한다. stdio 서버는 Claude Code가 세션 시작 시 직접 spawn하므로 별도 실행이 필요 없다(원격 HTTP 서버는 독립 실행 + URL 연결). `.mcp.json`은 **세션 시작 시점에 한 번** 읽히므로, 추가·수정 후엔 세션 재시작이 필요하다.

> ⚠️ **MCP는 hooks 안전망 밖이다.** `secret_scan`은 Edit/Write/NotebookEdit/Bash/PowerShell, `scope_check`은 structured edit payload(Edit/Write/NotebookEdit; Codex에서는 apply_patch)만 가로채므로 MCP가 에디터를 조작하거나 외부에 쓰는 동작은 검사되지 않는다. `scope_check`이 shell write를 다루지 않는 것은 의도된 workflow-guard 경계이며 containment는 sandbox가 맡는다. write 계열 MCP tool은 테스트 브랜치/사본에서 먼저 검증한다 (`rules/agent-routing.md`의 Engine MCP 문단). 엔진 MCP만의 이야기가 아니다: 파일 쓰기·프로세스 실행 tool을 제공하는 범용 MCP 서버를 연결하면 그 tool은 `secret_scan`·`scope_check` always-block·`shell_guard`를 모두 거치지 않고 `Read(...)` deny도 받지 않는다. 막으려면 `settings.json`의 `permissions.deny`/`ask`에 `mcp__<server>__<tool>` 규칙을 직접 넣는다(template은 넣지 않는다).

**runtime 인지**: 위 셋업/템플릿은 auto-load 밖이라, 엔진 MCP의 존재를 세션 중 에이전트가 인지하려면 always-on 진입점이 필요하다. `rules/agent-routing.md` 끝의 "Engine MCP" 문단이 그 역할이다 — 허용된 scope 안에서만 쓰고, live asset 변경은 사본 등 검증 가능한 환경에서 다루며, MCP availability를 추측하지 않는다.

## 설치 (새 PC)

이 harness는 `dinner-harness` repo가 source-of-truth다. 새 PC 셋업:

1. `dinner-harness` repo를 clone.
2. **Python 설치 확인** — installer·hooks는 `py -3`로 동작(stdlib only, 외부 dep 0). `py -3 --version`이 안 되면 [python.org](https://www.python.org/downloads/) 또는 `winget install Python.Python.3` (공식 설치본에 `py` launcher 포함). Python이 없어도 hooks는 fail-open이라 작업을 막진 않지만 시크릿·스코프 검사 자체가 돌지 않는다.
3. repo에서 install:
   ```
   py -3 install.py --target claude --allow-live
   ```
   `~/.claude/`를 생성·갱신한다. `settings.json`은 template의 `<CLAUDE_HOME>`을 설치 경로로 치환한 뒤 기존 파일과 **merge**된다(`hooks`·`env` 등 template 소유 키는 template 값, permission rule 목록은 합집합, `skipWorkflowUsageWarning` 같은 runtime 키는 보존). HANDOFF/RESULT는 설치하지 않으며, 이전 설치가 남긴 파일은 `check.py`가 leftover로 보고한다. 기존 `~/.claude/`가 있으면 install 전에 백업 권장.
4. Claude Code 재시작.
5. **(선택) Context7 MCP** — `research-first`(CLAUDE.md §1.5)를 버전별 최신 API 문서로 강화한다. machine-specific이라 repo엔 없으니 새 머신마다 등록한다:
   ```
   claude mcp add --transport http --scope user context7 https://mcp.context7.com/mcp
   ```
   키 없이 동작하며(표준 rate limit), 더 높은 한도를 원하면 [context7.com/dashboard](https://context7.com/dashboard)에서 키를 발급받아 헤더로 추가한다(키는 본인 셸에서 직접 — 채팅/커밋에 노출 금지): `… https://mcp.context7.com/mcp --header "CONTEXT7_API_KEY: <key>"`. 등록은 `~/.claude.json`(user config, git 제외)에 저장된다.

## 동기화 방식 (repo = source-of-truth)

`~/.claude/`는 **생성된 출력**이고, 편집은 `dinner-harness` repo의 canonical 트리에서 한다:

1. repo의 `content/`(tool-neutral) 또는 `assets/claude/`(claude-native raw)를 손-편집.
2. `py -3 install.py --target claude --allow-live`로 `~/.claude/` 갱신 (Codex도 쓰면 `--target codex`로 `~/.codex/` 갱신 — codex는 portable 부분만 transform, `CODEX-COVERAGE.md` 참조).
3. repo를 commit/push.

직접 `~/.claude/`를 편집하면 다음 install에서 덮어쓰여 사라진다 — 항상 repo에서 편집한다. (옛 모델: 로컬 직접 수정 + GitHub 웹 UI 수동 백업 — 폐기됨.)

## Layer 구조

| Layer | 위치 | 출처 |
|---|---|---|
| L0 | `CLAUDE.md` | Karpathy 4원칙 + ECC research-first(§1.5) + 본인 워크플로우 |
| L1 | `agents/_core/`, `skills/` (generic) | ECC cherry-pick |
| L2 | `agents/_gamedev/` | Game Studios cherry-pick |
| L3 | `agents/_ue/`, `agents/_unity/` | Game Studios cherry-pick |
| L5 | `skills/ue-umg-review/`, `skills/harness-review/` 등 자작 skill (skills/ 직하) | 본인 자작 |

L4 (프로젝트 특화)는 이 repo에 포함되지 않는다. 각 프로젝트의 `.claude/`에 위치한다.

`hooks/`는 위 콘텐츠 레이어(L0–L5) 축과 별개인 런타임 enforcement 인프라다 — 본인 자작(ADR-0001 / ADR-0005). 상세는 위 "hooks" 절 및 `hooks/README.md` 참조.

Two-CLI workflow 인프라(`roles/`, `rules/_mode/`, HANDOFF/RESULT)는 이 1-CLI 설치에 포함되지 않는다 (위 "구조" 절 참조).

**디렉터/리드 계층 비설치 — 조합 정합 모델.** Game Studios 원본의 Tier-1(creative/technical-director, producer)·Tier-2(lead-programmer, game-designer, art-director) 계층은 의도적으로 가져오지 않았다. **사람 + 메인 세션이 그 역할**(설계·아키텍처 결정·검토)을 한다. 이에 맞춰 ① specialist agent들의 보고·에스컬레이션 문구, ② skill의 `agent:` 바인딩(`perf-profile`→`performance-analyst`), ③ skill·agent 본문의 명령/agent 참조가 모두 **실존 대상(사용자·메인 세션·설치된 agent)만** 가리키도록 정합돼 있다. 라우팅 진입 규칙은 `rules/agent-routing.md`. ECC 쪽도 같은 원칙으로 정리됐다 — research-first는 `CLAUDE.md §1.5`로 always-on 복원, 미설치 ECC skill·command·MCP를 가리키던 dangling 참조는 제거했다.

## 진화

- 같은 질문을 3번 이상 함 → skill로 박제
- 패턴이 반복됨 → review checklist에 추가
- 새 도메인 진입 → `skills/` 직하에 새 skill 시작 (하위 폴더는 스캔되지 않음 — `_personal/` 시절 3개 skill이 전부 휴면이었던 원인)

### 일몰 기준 (Sunset Criteria)

위 셋은 **추가** 기준이다. 짝이 되는 **제거** 기준이 없으면 구조는 단조 증가하고, skill/agent가 늘수록 인덱스·라우팅·유지보수 부담이 커진다. Harness engineering의 제1원칙 — *"모든 harness 부품은 모델이 혼자 못 하는 걸 메우려 존재하며, 모델이 좋아지면 불필요해진다"* — 을 이 구조 자체에 적용한 표다. 각 부품군이 **왜 존재하는지**와 **어떤 신호가 보이면 제거·축소를 검토하는지**를 명시한다. (출처: `awesome-harness-engineering`의 `HARNESS_CHECKLIST.md` "Removal Criteria Table". 본인의 `tech-debt`·`scope-check` 철학을 harness 자신에게 적용.)

이 표는 자동 삭제 트리거가 아니라 **주기적 점검용 lookup**이다. 제거 신호가 관찰되면 해당 부품을 dryrun으로 내리거나 description만 남기고 본문을 축소하는 식으로 단계적으로 sunset한다.

| 부품군 | 구성 | 왜 존재 (모델 한계) | 제거·축소 검토 신호 |
|---|---|---|---|
| 메타 원칙 skills | `simplicity-first`, `surgical-changes`, `think-before-coding`, `goal-driven-execution`, `search-first` | 모델이 과설계·범위이탈·추측·research 생략을 기본값으로 함 | base 모델이 prompting 없이도 최소·외과적·research-first를 기본으로 행동 → preload(`skills:` frontmatter) 먼저 해제, 그 다음 skill 본문 축소 |
| 컨텍스트·검증 skills | `verification-loop`, `eval-harness`, `strategic-compact`, `iterative-retrieval`, `scope-check`, `perf-profile`, `tech-debt` | 유한 context window + 내장 검증/압축 부재 | context가 사실상 무한 + 하네스가 검증·압축을 자동 수행 → 해당 skill 우선 일몰 |
| Engine specialist agents | `agents/_ue/*`, `agents/_unity/*` (허브 2개) + `docs/specialists/*` (leaf 참조 문서 8개) | 모델이 현행 버전 UE5/Unity API를 hallucination 없이 신뢰성 있게 모름 | base 모델이 타깃 엔진 버전 API를 안정적으로 정확히 다룸 → 허브만 남기고 하위 specialist 축소. **2026-07-02 1단계 실행됨** — 양 머신 conformance 감사(leaf 실사용 6주 1세션)로 leaf 8개를 agent→참조 문서로 강등, 허브가 Read로 소비. 다음 신호: consult가 선택 사항인 현재도 허브 자체가 계속 미사용이면 허브 축소 검토 |
| Domain agents | `agents/_gamedev/*`, `agents/_core/*` | 멀티도메인 대형 작업이 단일 context를 오염시킴 (token economy·역할 분리) | 단일 context가 대형 다영역 작업을 오염 없이 처리 → Task 위임 라우팅 축소; 도메인 매칭 작업에서 agent 위임이 계속 0이면 라우팅 규칙 축소 검토 |
| Orchestration rules | `rules/agent-routing.md` | 모델이 적합한 specialist topology를 자동 선택 못 함 | 모델이 최적 sub-agent 조합을 self-route → 라우팅 규칙 축소 |
| hooks (enforcement) | `secret_scan`, `shell_guard`, `scope_check`, `suggest_compact`, `learning_log`, `route_nudge`, `context_nudge` | 결정론적 안전망을 모델이 self-guarantee 못 함 | 부품별 개별 판정: 모델이 시크릿을 절대 방출 안 함→`secret_scan`, 파괴 명령·hook 우회를 절대 시도 안 함→`shell_guard`, 범위를 절대 안 벗어남→`scope_check`, auto-compaction 신뢰→`suggest_compact`, 학습을 self-persist→`learning_log`, 적합 specialist를 self-route→`route_nudge`, 무관한 작업 전환 시 스스로 `/clear`·`/compact`를 권하거나 컨텍스트 비용이 문제가 안 됨→`context_nudge`. (단 `scope_check`는 always-block layer 가치가 모델 개선과 무관하므로 dryrun 영구 유지 — 위 "hooks" 절 참조) |

### 주요 변경 이력

세부 변경은 git log에 있다. 아래는 milestone 수준 요약이다.

**2026-12-02 — 토큰·컨텍스트 절약 (ADR-0028).** `token_report.py`로 실제 사용량을 측정하고(D0), 컨텍스트 증가 알림 hook `context_nudge`·auto-compact window 300000·선택형 status line을 추가했다(D1·D2). `check.py`가 main model/effort를 정보로 보여 주고(D3), `rules/agent-routing.md`에 큰 일회성 입력 처리 기준을 넣었다(D4). always-loaded 텍스트를 줄이려고 `rules/agent-routing.md`를 Claude용 렌더링으로 바꾸고 명시 호출 skill 9개에 `disable-model-invocation`을 붙였다(D6). 앱·CLI 고정 context와 connector 운영은 repo README에 기록했다(D7). 범용 `implementer` agent는 harness repo에서만 시범 중이며 설치되지 않는다(D5).

**2026-10-11 — Claude-only 1-CLI 전환 (ADR-0023).** 기본 실행을 Claude inline으로 바꾸고 `builder_guard`·direct-edit launcher를 폐기했다. 이어서 Two-CLI 요소(orchestrator·routing.toml·roles·`_mode`·HANDOFF/RESULT 템플릿·`delegate`)를 Claude 설치에서 제외했다 — 일몰 표에 있던 Two-CLI 행의 제거 신호("한 세션이 설계+구현 전체를 보유 → 모드 분리 해제")를 적용한 것이다.

> 아래 2026-10-11 이전 항목은 당시 Two-CLI(HANDOFF·`ROLE_*`·필수 consult) 기준의 기록이며, 현재 정책은 ADR-0022/0023의 inline 기본과 선택적 consult다(`rules/autonomy-policy.md`).

**2026-08-11 — 엔진 허브 consult를 HANDOFF 전 필수 단계로 승격.** parent 32세션 + subagent 8세션(2026-06-16~08-11)의 전체 transcript 스크립트 감사에서 엔진 신호 13세션 중 허브 호출 0회, 라우터 skill 호출 0회가 측정됐다. 그러나 GAS 설계 질문을 문서 위치 힌트 없이 던진 live probe에서는 첫 번째이자 유일한 tool call이 install root의 `ue-gas.md` Read여서 배선은 정상이었다. 원인은 도달 불가가 아니라 Builder-first 경로 앞에 놓인 "선택 단계" 포지셔닝으로 판정했다. 따라서 엔진 신호 구현은 HANDOFF 작성 전에 vendor-aware 허브 consult를 1회 수행하고 그 산출을 HANDOFF에 반영하게 했다. 다음 감사 지표는 엔진 신호 세션당 허브 호출률이며, 필수 규칙 하에서도 0이면 일몰한다. (출처: `docs/architecture/ADR-0010-engine-hub-required-before-handoff.md`.)

**2026-08-11 — `_core`/`_gamedev` consult를 구조적 HANDOFF 전 조건부 필수 단계로 승격.** 전체 transcript 감사에서 관련 agent 호출 19건 중 11건은 이번 세션 자체 테스트, 8건은 `adversarial-review`의 기계적 jury 소환이었고, 평범한 채팅 요청에서 자연 발생한 organic 호출은 0건이었다. 원인은 `agent-routing.md`의 위임 규칙이 규모 판정과 연결되지 않은 prose였으므로, architect 경로(다파일·구조 결정·HIGH)로 판정된 작업이 기존 라우팅 표의 도메인과 매칭되면 HANDOFF 작성 전에 해당 agent를 1회 consult하고 그 판단을 반영하도록 했다. LOW/`/delegate` 레인은 이 architect 경로에 도달하지 않으므로 제외한다. 다음 감사 지표는 raw count가 아니라 **architect-route 세션 중 도메인 매칭 세션당 consult율**이어야 한다. (출처: `docs/architecture/ADR-0011-core-gamedev-consult-required-for-large-scope-work.md`.)

**2026-07-02 (후속) — comprehension debt 대응 3종.** "코드를 AI에 맡기니 구조가 내 머리에 안 남는다"는 사용자 문제 제기에 대한 장치: ① **구조 브리핑 의무화**(푸시) — RESULT.md·구현 완료 보고에 새/변경 모듈+책임 한 줄·호출/데이터 흐름·왜 이 구조(버린 대안)·직접 열어볼 파일 3개를 필수 포함(`ROLE_BUILDER`·`RESULT.template`·`CLAUDE.md §5`·codex `AGENTS.md §4/§7`). ② **휴면 ADR 인프라 활성화**(누적) — 구조적 결정이 걸린 HANDOFF엔 프로젝트 `docs/architecture/` ADR 1장을 의무화(`ROLE_ARCHITECT`, Write 예외에 ADR 추가). ③ **`walkthrough` skill 신설**(풀, 27번째) — 최근 diff/지정 범위를 진입점→데이터 흐름 순 코드 투어로 안내하고 능동 인출 질문으로 마무리. vendor-neutral(git+Read)이라 codex clean native(9번째). (출처: 사용자 문제 제기 — AI 위임 확대에 따른 구조 이해 상실.)

**2026-07-02 — 양 머신 conformance 감사 → leaf specialist 축소.** 홈(88세션)+사무실(50세션, 실사용 머신) transcript를 결정적 스크립트로 교차 감사한 결과: ① 엔진 leaf specialist 위임이 6주간 **양 머신 합산 1세션**(사무실 0/37 엔진 세션 — LLM 마이닝의 "14세션" 집계는 오류로 판명, 스크립트 재검증 필수 교훈), ② Two-CLI manual dual-session은 사무실 엔진 세션의 57%가 역할 선언하는 **주 인터랙션 패턴**으로 actuated, ③ 괴리의 실체는 "specialist 미사용"이 아니라 "무거운 구현의 architect-lane 인라인 누수"(31파일 세션 무리뷰 사례). 조치: leaf 8개(`ue-*` 4 + `unity-*` 4)를 agent → `docs/specialists/` 참조 문서로 강등(허브 2개 유지, 허브가 Read로 소비; 도메인 지식 보존·위임 제거), 라우터 skill(`/umg` 등 4개)은 허브+포커스 문서로 재바인딩, `CLAUDE.md §6`에 Two-CLI 이행 인정 조항(Builder 산출물=Architect RESULT 검토, 단 비-Two-CLI 4파일+ 인라인 세션은 리뷰 필수) 추가. agents 21→13. advisory hook 순응(포착→승격 0, nudge→위임 0)은 별도 트랙 — learnings-review 첫 가동으로 승격 루프 복구, route_nudge 재조준(nudge 목표를 leaf 위임 → architect 모드+dispatch 방향으로) 및 secret_scan `CLAUDE_SECRET_SCAN_MODE=enforce` template 반영(hooks/README의 "enforce 운영 중" 서술과 실제의 불일치 해소)도 같은 날 수동 완료. (출처: `/harness-review` conformance ×2 — cross-machine 원칙 첫 실전 적용.)

**2026-06-17 (후속) — harness-review 정합 수정.** cross-vendor 커밋(c5bb5b0) 직후 남은 문서/배선 drift를 `harness-review`(wiring 렌즈)로 점검·교정했다. ① 루트 README(KO/EN)의 "Two-CLI roles 드롭" stale claim 정정 — roles는 `AGENTS.md §7`로 cross-vendor curate되고 `_mode`만 drop(드롭 7 skill = routing 5 + harness 2로 정밀화). ② `harness.toml` `exclude_dir_names`에 `tests` 추가 — `hooks/tests/`가 `~/.claude` 런타임에 설치되던 것 차단(`lib/`는 런타임 import라 유지). ③ `codebase-onboarding`의 `~/.claude/templates/` 하드코딩을 tool-neutral화(Codex 경로 정합). ④ `perf-profile`을 `performance-analyst`의 `skills:` preload에 추가 — 직접 Task 호출 시에도 구조화 프로파일링 워크플로가 적재되도록(skill↔agent drift 표면 제거; 메타원칙 preload 정책은 아래 2026-06-01 (후속) 항목 그대로 — read-only agent 제외 유지). ⑤ `curation.toml` re-bless(CLAUDE.md 변경이 §2 cross-vendor 서브섹션뿐임을 git 확인 후). adapter/install.py 무변경. (출처: `/harness-review` — Explore 3-fan-out 진단 + 직접 교차검증.)

**2026-06-17 — Two-CLI cross-vendor 양방향化.** 기존 Two-CLI(Architect/Builder)가 Claude 단일 vendor 전제였고 Codex 타깃엔 drop돼 있던 걸, vendor-mixed 양방향으로 정식화했다 — Codex/Claude 어느 쪽이든 어느 역할이든(예: Codex=Architect, Claude=Builder, 또는 역방향). 통신 버스는 그대로 파일(HANDOFF/RESULT/INPUT, 프로젝트 루트)이라 런타임 IPC/MCP 불필요. 변경: `CLAUDE.md §2`에 'Cross-vendor 역할 분담' 서브섹션, `ROLE_ARCHITECT.md`의 `Task` 도구 제약을 vendor-neutral화(+ self-contained HANDOFF 주의), `ROLE_BUILDER.md` canonical-source 노트, Codex `AGENTS.md §7`에 양 역할 프로토콜 curate(Codex엔 paths-매칭 auto-inject가 없어 모드 명시 선언으로 진입 — `rules/_mode/`만 여전히 dropped). adapter/install.py/harness.toml 무변경. 회계는 `CODEX-COVERAGE.md` D1·D6 갱신. 멀티에이전트 협업 '축 B' 중 human-orchestrated·file-mediated 차원으로, 현업 다수 패턴이며 hooks 안전망 안. (출처: 사용자 요청 — AI agent 간 협업을 harness에 적용.)

**2026-06-16 — `harness-review` skill 추가 (2번째 L5 자작).** harness 구조(agents·skills·hooks·rules·CLAUDE.md) 자체의 배선 정합을 점검하는 전용 skill을 추가했다. 반복적으로 수행하던 구조 리뷰를 9개 카탈로그(Skill 배선·`skills:` preload 정합·`agent:` 바인딩·skill↔agent 중복/미연결·dangling 참조·휴면 skill·sync 부채·hook 무결성·일몰 대조)로 고정하고, DIAGNOSE(heavy-read는 Task→Explore 위임)→PROPOSE→APPROVE(게이트)→APPLY→REPORT 흐름으로 박제했다. user-invocable(`/harness-review`)이며, "승인 후 적용"이 메인 세션에서 일어나야 하므로 `context: fork`는 쓰지 않고 heavy-read만 격리한다. `arch-review`(소스 코드 SOLID/품질)와 구분되는 harness 전용 리뷰. always-block 인프라 파일은 자동 수정 대상에서 제외(수동 안내). (출처: 이 README '진화' 절의 "같은 질문 3번 이상 → skill로 박제" 규칙 — 반복된 구조 리뷰 요청을 crystallize.)

**2026-06-09 — 언리얼 MCP runtime-통합.** 엔진 MCP가 문서·템플릿(MCP-UNREAL-SETUP.md, README MCP 절, templates/mcp.json)으로만 존재해 auto-load 밖이라 세션 중 에이전트가 인지 못 하던 gap을, always-on `rules/agent-routing.md`에 "MCP-aware 라우팅" conditional 절로 통합했다. 엔진 MCP tool이 세션에 노출됐을 때만 발동하며, MCP-UNREAL-SETUP.md §7의 text(specialist)/live(MCP) 분리 원칙을 라우팅 규칙으로 승격한다(specialist `tools:` 무변경 — §7 보존). 보조로 `unreal-specialist`에 "MCP 직접 호출 금지" 포인터 1불릿, `search-first`에 UE5 doc-lookup(`lookup_docs`/`lookup_class`) 한 줄을 더했다. footprint=최소, CLAUDE.md/ROLE/settings 무변경. (출처: 사용자 요청 — 최근 mcp-unreal 셋업의 runtime 통합.)

**2026-06-07 (후속4) — `MCP-UNREAL-SETUP.md` 추가.** 루트 README의 MCP 절은 thin pointer라 엔진 MCP 상세가 생략돼 있던 걸, UE 5.7 + remiphilippe/mcp-unreal 실셋업 walkthrough(아키텍처 2-연결, 플러그인 빌드, RC API web server, 포트 검증, project-scope `.mcp.json`, 트러블슈팅 4종, 보안)로 별도 문서화했다. 루트 README MCP 절·구조 트리·`templates/README.md`에서 가리킨다(중복 없이 detail만 분리).

**2026-06-07 (후속3) — 루트 README에 MCP 통합 절 추가.** MCP 설정법이 설치 §6(context7)과 `templates/README.md`(엔진 MCP)에 흩어져 있던 걸, 루트 README에 "MCP (외부 도구 연결)" 통합 절로 묶었다 — tool layer가 활성화 4가지 밖의 별도 축임을 명시하고, user/project scope 구분·저장 위치·git 제외·세션 재시작 조건·hooks 안전망 밖 경고를 한 표로 정리하되 상세는 기존 두 위치를 가리킨다(중복 없음).

**2026-06-07 (후속2) — 엔진 MCP 등록 템플릿 추가.** UE(현 작업, 5.7)/Unity 엔진 MCP를 프로젝트마다 copy-paste로 등록하도록 `templates/mcp.json`(project-root `.mcp.json` 템플릿)과 등록 레시피(`templates/README.md`)를 추가했다. 엔진 MCP는 에디터 플러그인 ↔ 서버 2-파트 브릿지라 에디터 실행이 전제이고, 특정 프로젝트에 묶이므로 user scope(context7)와 달리 **project scope**로 둔다. 권장 기본: UE 5.7 → remiphilippe/mcp-unreal, Unity → CoplayDev/unity-mcp(템플릿은 server-agnostic). **주의**: MCP의 에디터 조작은 `scope_check`·`secret_scan` hook 밖이라 안전망이 없다 — 레시피에 명시. (출처: 사용자 요청 — `.claude` repo의 MCP 등록 용이화.)

**2026-06-07 (후속) — cross-tool `AGENTS.md` 템플릿 추가.** Codex/Gemini CLI 등 Claude 외 도구 병행 환경을 위해 project-root용 `templates/AGENTS.md`를 추가했다. AGENTS.md 표준은 작업 디렉터리 루트에서 읽히고 다른 도구는 `CLAUDE.md`를 자동 로드하지 않으므로, 이 템플릿이 `CLAUDE.md §1` 메타 원칙만 tool-neutral하게 inline으로 전달하고 나머지는 `./CLAUDE.md`를 읽도록 지시한다(중복 없는 cross-tool 베이스라인). 다른 템플릿과 달리 `docs/`가 아닌 **프로젝트 루트**로 복사한다. (출처: `awesome-harness-engineering`의 `templates/AGENTS.md` 구조를 본인 Two-CLI·engine-version-safety·self-review 워크플로우에 맞춰 적응.)

**2026-06-07 — 일몰 기준(Sunset Criteria) 도입.** 구조가 추가 기준만 갖고 제거 기준이 없어 단조 증가하던 문제를 보강했다. `awesome-harness-engineering`의 `HARNESS_CHECKLIST.md` "Removal Criteria Table"을 분석해, 7개 부품군별로 "왜 존재(모델 한계) + 제거·축소 검토 신호"를 README "진화" 절에 중앙 테이블로 추가했다. 40여 개 파일에 개별 sunset note를 산포하는 대안 대신, 제거 조건이 부품군별로 공유된다는 점·`simplicity-first` 원칙에 따라 중앙 1곳(lookup-only, auto-load 밖)에 집약했다. (출처: harness engineering 제1원칙을 본인 `tech-debt`·`scope-check` 철학으로 자기 구조에 적용.)

**2026-06-01 (후속) — skill 활성화 메커니즘 강화 (preload + fork 격리).** Claude Code의 두 메커니즘(`skills:` frontmatter preload, skill `context: fork`)을 검증한 뒤 채택해, 원칙 적재와 컨텍스트 격리를 강화했다. (출처: "A mental model for Claude Code skills, subagents, and plugins" — Dean Blank 검토 → 실재·syntax 검증된 둘만 선별 채택. 커밋 `0025716`·`ef5cbec`, dinner-claude repo 시절 commit.)

- **메타 원칙 preload** — 코드 작성 agent 17개(`_core` 2·`_gamedev` 5·`_ue` 5·`_unity` 5)에 `skills: [simplicity-first, surgical-changes]` 추가. §1.2·§1.3 원칙을 auto-trigger 인식 의존이 아닌 **시작 시점 보장**으로 전환. reviewer/architect/planner는 코드 작성 권한이 없어 제외, `search-first`는 자체적으로 research subagent를 spawn(1-level nesting 충돌)하므로 제외(당시 기준 — 현재는 `cpp-build-resolver`를 뺀 코드 작성 agent 7개가 `search-first`도 preload한다).
- **분석 skill fork 격리** — `scope-check`→`context: fork`+`agent: Explore`(CLAUDE.md 불필요한 read-only), `perf-profile`→`context: fork`(기존 `agent: performance-analyst` 유지 — CLAUDE.md §4 frame-budget 컨텍스트 보존). heavy-read가 메인 세션 context를 오염시키지 않게 분리.

**2026-06-01 — 3-소스 조합 정합 + gap 보강.** Karpathy·ECC·Game Studios 조합이 의도대로 동작하는지 점검하고, 구조 전체를 비설치 모델로 맞춘 뒤 소스 대비 gap을 보강했다:

- **비설치 모델 정합** — Game Studios의 director/lead tier 미설치 전제를 모든 specialist agent·gamedev skill에 반영. 유령 상급자/미설치 명령 참조 제거, gamedev skill `agent:` 바인딩을 실존 agent로 수정(`code-review`→`code-reviewer`). 라우팅 진입 규칙 `rules/agent-routing.md` 추가.
- **ECC research-first 복원** — `CLAUDE.md §1.5` always-on 복원 + 미설치 ECC skill·MCP·command를 가리키던 dangling pointer 정리.
- **프로젝트 컨벤션 템플릿** — `templates/`에 엔진 `VERSION.md`·ADR 추가(agent가 참조하던 `docs/engine-reference`·`docs/architecture` 구현). research-first 백킹용 Context7 MCP 등록.
- **워크플로우 skill cherry-pick** — `scope-check`·`hotfix`·`changelog`(Game Studios), 엔진 인식 `codebase-onboarding`(ECC). 전부 비설치 모델로 적응.
- **학습 persistence** — 첫 PostToolUse hook `learning_log`(Bash 실패 포착) + `learnings-review` skill(검토·CLAUDE.md 승격 후보 보고, 승격은 요청 시). 예약돼 있던 ADR-0004 활성화.
- **Karpathy 효과 확인 신호** — `CLAUDE.md §1`에 관찰 가능한 self-audit 추가.
