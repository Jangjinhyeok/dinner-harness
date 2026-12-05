# Claude Code hooks (~/.claude/hooks/)

## Workflow routing (ADR-0023)

A plain `claude` session is the direct-edit session. The former `builder_guard` hook, the
`DINNER_EXECUTION_MODE=direct` escape and the `claude-direct.cmd` / `dh*.cmd` launchers were retired
by ADR-0023 (ADR-0008 / ADR-0012 stay as history). `secret_scan`, `shell_guard` and `scope_check`
remain as safety nets; they are not workflow routing.

`route_nudge` remains a Claude-only `UserPromptSubmit` hook. It injects the inline-by-default
protocol and never dispatches. The Codex adapter copies portable safety handlers but deliberately
excludes this hook from its generated `hooks.json`; a Codex session receives its guidance through
`AGENTS.md` instead.

`context_nudge` (ADR-0028 D2c, 2026-12-02) is a second Claude-only, advisory `UserPromptSubmit`
hook, kept separate from `route_nudge` so it also fires on questions and a slow transcript read
cannot affect the `[risk]` injection. It reads the last and first assistant `usage` records through
`lib/context_usage.py` (bounded backward/forward scans, no message content) and, when context growth
since the session's first call reaches (`>=`) `CONTEXT_NUDGE_SOFT` (default 120000), injects one
Korean line: recommend `/clear` or a new session if the prompt is unrelated, then answer it anyway.
At `CONTEXT_NUDGE_HARD` (default 150000; clamped to at least SOFT) the line adds a `/compact`
recommendation once a large step is done. Both env values accept `k`/`M` suffixes; an invalid,
non-positive or overflowing value (`inf`, `1e999`) falls back to the default. It never blocks and logs
nudges and misses (not below-threshold prompts) to `logs/context_nudge.log`.

`statusline/context_status.py` (ADR-0028 D2a) is the optional status line built on the same
library: context size and, when the last response is older than `CONTEXT_CACHE_TTL_MINUTES`
(default 60), a cache-expiry marker. `statusLine` is a user-owned key, so the template does not set
it; to use it, add to `~/.claude/settings.json`:

    "statusLine": {"type": "command",
                   "command": "py -3 C:/Users/<you>/.claude/hooks/statusline/context_status.py",
                   "refreshInterval": 60}

Whether a `statusLine` command with arguments escapes correctly on Windows was not verified here
(compare the hook-command constraint below).

The template's `env.CLAUDE_CODE_AUTO_COMPACT_WINDOW = 300000` (ADR-0028 D2b) lowers auto-compaction
from the ~400K default; compaction fires about 33K below the window (~267K), which keeps both nudge
levels reachable on a ~97K start. The window is capped at the model's context window, so on a
200K-context model compaction stays near the model default and neither nudge level is likely to be
reached. The env var outranks `/autocompact`, `--autocompact` and `autoCompactWindow`, so it applies
to every session and model until removed.

이 디렉터리는 Claude Code의 **PreToolUse·PostToolUse·PostToolUseFailure·UserPromptSubmit hook** 인프라를 담는다. hook은 Claude가 도구를 실행하기 *직전(PreToolUse)·직후(PostToolUse/PostToolUseFailure)* 또는 프롬프트 제출 시점(UserPromptSubmit)에 자동으로 끼어들어 검사·주입하고, 종료 코드로 통과(exit 0)/차단(exit 2)을 결정한다(advisory hook은 차단 없이 제안·로깅만 한다). 사용자가 직접 호출하지 않는다.

ADR-0001~0005는 이 repo(dinner-harness) 이전 dinner-claude 시절 문서로, 여기엔
없다 — 배경은 docs/architecture/ADR-0006-option-a.md의 Context 절 참조.

## 한눈에

|  | `secret_scan` | `scope_check` | `shell_guard` | `suggest_compact` | `learning_log` | `route_nudge` | `context_nudge` |
|---|---|---|---|---|---|---|---|
| 이벤트 | PreToolUse | PreToolUse | PreToolUse | PreToolUse | PostToolUse · PostToolUseFailure | UserPromptSubmit | UserPromptSubmit |
| matcher | Edit · Write · NotebookEdit · Bash · PowerShell | Edit · Write · NotebookEdit | Bash · PowerShell | Edit · Write | Bash · PowerShell | 없음 (전체 프롬프트) | 없음 (전체 프롬프트) |
| 역할 | 입력에서 시크릿·민감 파일경로 검출 | 설치본 보호 경로 수정 차단 + (HANDOFF가 있을 때) 스코프 규율 | 파괴 셸 명령·git hook 우회 검출 | Edit·Write 누적 시 사용자에게 `/compact` 제안 | Bash 실패 신호(컴파일/링크/빌드 에러 등) 포착 → `learning_log.log` | 구현 의도 프롬프트에 inline 실행 protocol·`[risk]`·`[language]`를 한국어로 stdout 주입, cwd가 UE repo(`*.uproject` 또는 `Source/*/*.Build.cs`)이고 UE 도메인 신호가 있으면 `/umg` 등 reference 안내 추가 (dispatch 없음) | 세션 첫 호출 대비 컨텍스트 증가가 SOFT·HARD 이상이면 `/clear`·`/compact` 권고를 한국어로 주입 |
| 룰셋 | `rules/secret_patterns.json` | `rules/scope_protect.json` + `HANDOFF.md`의 scope 블록 | 없음 (핸들러 내장 lexer·규칙) | 없음 (`COMPACT_THRESHOLD` env, 기본 50) | 없음 (핸들러 내장 패턴) | 없음 (핸들러 내장 regex) | 없음 (`CONTEXT_NUDGE_SOFT`/`_HARD` env, 기본 120000/150000) |
| 모드 env var | `CLAUDE_SECRET_SCAN_MODE` | `CLAUDE_SCOPE_WHITELIST_MODE` | `CLAUDE_SHELL_GUARD_MODE` | 없음 (항상 advisory) | 없음 (항상 advisory) | 없음 (항상 advisory) | 없음 (항상 advisory) |
| 현재 모드 | enforce (2026-05-31 승격, ADR-0001 Gate 4) | dryrun (영구 — always-block layer만 실차단) | enforce (2026-10-15 dryrun 도입, 2026-11-10 승격 — ADR-0024 addendum) | advisory only — **차단 불가**(항상 exit 0) | advisory only — **차단 불가**(항상 exit 0) | advisory only — **차단 불가**(항상 exit 0) | advisory only — **차단 불가**(항상 exit 0, fail-open) |
| 출처 | ADR-0001 | ADR-0005 | ADR-0024; 규칙 분류·테스트 케이스는 affaan-m/ECC (MIT, commit b92f181) `scripts/lib/powershell-destructive-command.js`·`scripts/hooks/block-no-verify.js`에서 각색, 2026-10-15 | strategic-compact skill (ECC), 2026-06-01 | ADR-0004 / gap #4, 2026-06-01 | 2026-06-16, commit 09aa4f9 (dinner-claude repo 시절) | ADR-0028 D2c, 2026-12-02 |

> **2026-06-01: "추가 hook 없음" 결정 번복** — 사용자 승인 하에 advisory-only hook `suggest_compact`를 도입(2026-05-24 운영 확정 → 갱신). **핸들러·런처는 `hooks/`에 배치됐고 `settings.json.template`·로컬 `settings.json`(개인 PC) 양쪽에 등록 완료다(always-block이라 hand-edit 또는 off ceremony로 추가).** 이 hook은 secret_scan/scope_check와 달리 룰셋·모드·차단이 없고 `/compact`를 제안만 한다(당시에는 stderr, 2026-11-10부터 stdout `systemMessage` — 아래 참조). 핸들러는 `strategic-compact` skill의 stderr-only 로직을 `run_handler` fail-open 계약으로 포팅한 것. 상세는 맨 아래 "결정 이력" 참조.

> **2026-11-10: `suggest_compact` 출력 경로 변경.** PreToolUse hook이 exit 0으로 끝나면 stderr는 debug log로만 가서 사용자도 Claude도 보지 못한다(Claude Code hooks 문서). 그래서 제안을 stdout의 JSON `systemMessage`로 내보낸다(실제 UI 표시는 live 세션에서 확인하지 않았다). 같은 이유로 dryrun의 `[WARN]` stderr 줄도 화면에 보이지 않으며, dryrun 결과는 `logs/<name>.log`로 확인한다. 세는 대상은 Edit·Write 호출이고, 14일 넘은 `.compact_count_*.txt`는 새 세션의 첫 호출 때 지운다.

> **2026-06-01: `learning_log` (PostToolUse, advisory) 도입 — 예약돼 있던 ADR-0004 활성화.** Bash/PowerShell 도구 호출 후 출력에서 강한 실패 신호(컴파일 `error C\d{4}`·`LNK`·`CS`·`undefined reference`·build failed·traceback 등)만 골라 `log_event`로 `logs/learning_log.log`에 한 줄씩 포착한다. 차단 불가(항상 exit 0), 룰셋 없음(핸들러 내장 패턴, 노이즈 최소화). 포착물은 `learnings-review` skill이 클러스터링해 반복 항목을 CLAUDE.md 규칙/메모리로 **승격**한다(포착≠학습, 승격해야 학습). **off-ceremony 설치 완료(2026-06-01)** — 핸들러는 `hooks/handlers/learning_log.py`, 런처는 `hooks/launchers/learning_log.cmd`, 로컬 `settings.json`·`settings.json.template`의 `PostToolUse`에 등록됨(스모크 + 라이브 배선 검증 완료).
> **2026-10-11 노이즈 정리:** hook log·transcript를 읽는 명령(`hooks/logs`, `learning_log`, `*.jsonl`)과 JSON 로그 레코드 줄(`{"timestamp": …}`) 안의 실패 문자열은 포착하지 않는다(learnings-review 표본에서 재포착 7건/6세션 확인). 원인 군집화를 위해 메시지 대신 분류값 `diag`(Python 예외 클래스명 또는 `C####`/`CS####`/`TS####`/`LNK####` 코드)만 기록한다. exit≠0 명령은 `PostToolUse`가 아니라 `PostToolUseFailure`(출력은 `error` 필드)만 발화하므로 같은 런처를 두 event에 모두 등록하고, 레코드의 `event`로 구분한다.

---

# 공통 인프라

hook들은 발화 흐름·fail-open 계약·로그 구조를 공유하지만 tool 범위는 서로 다르다. `secret_scan`은 Edit/Write/NotebookEdit/Bash/PowerShell, `shell_guard`는 Bash/PowerShell, `scope_check`은 structured edit payload(Edit/Write/NotebookEdit; Codex에서는 apply_patch), `suggest_compact`은 Edit/Write, `learning_log`은 Bash/PowerShell, `route_nudge`·`context_nudge`는 프롬프트 제출을 대상으로 한다. 차단형 `secret_scan`·`shell_guard`·`scope_check`은 `*_MODE` 모드 모델도 갖고, advisory형 `suggest_compact`·`learning_log`·`route_nudge`·`context_nudge`는 모드·차단이 없다. 새 hook을 추가하면 같은 인프라를 그대로 재사용한다.

## 디렉터리 구조

```
hooks/
├── launchers/   # 인자 없는 절대경로 BAT wrapper (settings.json이 부르는 진입점)
├── handlers/    # Python 핸들러 본체 (<name>.py)
├── lib/         # common.py — run_handler fail-open wrapper, log/exit 헬퍼
│                # context_usage.py — transcript usage 기록 bounded scan, env_int (context_nudge·statusline 공용)
├── statusline/  # context_status.py — 선택형 status line (statusLine에 사용자가 직접 연결)
├── rules/       # 룰셋 JSON (secret_patterns / scope_protect)
├── tests/       # repo 전용(설치 제외) — run_handler 계약·safety corpus/held-out·migration·context_nudge 테스트
└── logs/        # JSON-lines 로그 (git·동기화 제외)
```

## 발화 흐름

`settings.json`의 `hooks.PreToolUse` 엔트리에 박힌 command를 Claude Code가 실행한다. 그 command는 **인자 없는 절대경로 BAT 한 줄**이다. 체인은 다음과 같다 (secret_scan 예시):

```
Claude가 Edit/Write/NotebookEdit/Bash/PowerShell 호출
  → settings.json: matcher 매칭 시 발화, 도구 호출 내용을 JSON으로 stdin에 전달
  → launchers/secret_scan.cmd          (인자 없는 절대경로 BAT)
  → py -3 handlers/secret_scan.py
  → run_handler(main, hook_name=...)   (fail-open wrapper)
  → main()  — stdin JSON 파싱 → tool_name 필터 → 룰셋 스캔 → 판정
```

`main()`은 `tool_name`이 대상 도구가 아니면 즉시 `exit_allow()`, 맞으면 룰셋을 읽어 스캔한다. 매치가 없으면 `exit_allow()`, 있으면 모드에 따라 `exit_warn()` 또는 `exit_block()`을 호출한다. BAT는 `exit /b %ERRORLEVEL%`로 Python 종료 코드를 그대로 Claude Code에 돌려준다.

**종료 코드가 전부다**: `exit 0` → 도구 호출 진행, `exit 2` → 차단. 중간 단계(BAT·Python·wrapper)는 이 코드를 위로 전달하는 파이프일 뿐이다.

## 운영 모드 모델

각 hook은 자기 env var로 `off` / `dryrun` / `enforce` 셋 중 하나를 갖는다 (변수 미설정 또는 알 수 없는 값 → `dryrun`).

| 모드 | 매치 시 동작 |
|---|---|
| `dryrun` | `decision=warn` 로그 + stderr에 `[WARN] ...` 한 줄 + **exit 0** (통과). `[WARN]` prefix는 `exit_warn`이 자동 부착. exit 0의 stderr는 화면에 보이지 않으므로 dryrun 결과는 로그로 본다. |
| `enforce` | `decision=block` 로그 + stderr 한 줄 + **exit 2** (차단). |
| `off` | 전건 즉시 통과 (일시 비활성화용). |

**모드 env var는 새 세션부터 적용된다** — hook은 Claude Code 프로세스의 환경을 상속받으므로, 현재 세션 도중 변수를 바꿔도 무효다. (env var 외 변경의 반영 시점은 아래 "hot-reload 반영 시점" 참조.)

`CLAUDE_SECRET_SCAN_MODE`와 `CLAUDE_SHELL_GUARD_MODE`는 `settings.json`의 `env`(template이 소유)가 정한다. 이 두 모드를 바꿀 때는 repo의 `assets/claude/settings.json.template`을 고치고 재설치한다. 설치는 `env` 키를 통째로 template 값으로 바꾸므로 live `settings.json`만 고치면 다음 설치 때 되돌아간다. 셸에서 잡은 같은 이름의 변수가 settings `env`보다 우선하는지는 이 repo에서 검증하지 않았다. `CLAUDE_SCOPE_WHITELIST_MODE`는 template `env`에 없어서 셸 변수로 정해진다(아래 off ceremony).

## Fail-open 안전망

"핸들러 버그가 사용자 작업을 막아선 안 된다"는 계약을 `lib/common.py`의 `run_handler()` wrapper가 강제한다. wrapper는 `main()`을 200ms `threading.Timer` 안에서 돌리며 `Exception`, `KeyboardInterrupt`, `SystemExit(코드 ≠ 2)`, timeout을 전부 잡는다. 잡힌 예외는 `<name>.error.log`에 예외 class 이름만 기록된 뒤(메시지·traceback은 도구 내용이 남지 않도록 생략) exit 0으로 빠진다(timeout이면 stderr에 `[WARN] <hook>: handler exceeded its 200ms budget — not checked, allowing` 한 줄을 남긴다). 즉 핸들러 안에서 무슨 일이 나도 도구 호출은 통과한다. **exit 2가 Claude Code까지 전달되는 경로는 단 하나 — `main()`이 명시적으로 `exit_block()`(= `SystemExit(2)`)을 호출한 경우뿐이다.**

이 safety net은 Python 핸들러 영역에 한정된다. Python 도달 전 단계 — BAT 실행 실패, `py` launcher 부재, `settings.json` 파싱 오류, hook command argument escaping 결함 — 은 wrapper 사정거리 밖이다. 이쪽 문제는 hook이 아예 발화하지 않거나 Claude Code가 에러를 토하는 형태로 드러나며, 진단은 `claude --debug` 출력과 `settings.json`을 직접 확인하는 수밖에 없다.

## 로그

모든 로그는 `~/.claude/hooks/logs/`에 JSON-lines로 쌓인다 (git·동기화 제외).

| 파일 | 내용 |
|---|---|
| `<name>.log` | 정상 경로 — allow / warn / block 결정이 모두 여기. |
| `<name>.error.log` | fail-open이 잡은 예외만. 예외 class 이름과 시각만 남긴다(메시지·traceback 없음). |
| `common.log` | wrapper 레벨 진단 (현재는 stdin JSON 파싱 실패 등 극히 일부). |
| `claude-debug.log` | `claude --debug` 실행 시 Claude Code가 떨궈주는 출력. hook 발화 자체가 의심될 때 1차로 본다. |

**진단 순서**: 먼저 `<name>.log` 최신 라인 → `error.log`에 신선한 레코드가 있으면 핸들러 버그(원인은 같은 payload로 핸들러를 직접 실행해 재현한다) → `claude-debug.log`에 hook 자체가 안 보이면 Pre-Python 영역 문제.

---

# secret_scan (ADR-0001)

Edit/Write/NotebookEdit/Bash/PowerShell 입력을 regex로 훑어 AWS access key, GitHub PAT, Slack token, PEM block 같은 시크릿이나 `.env` / `.credentials` 류 파일 경로를 검출한다. Codex adapter에서는 apply_patch도 검사한다. 사용자가 무심코 시크릿이 박힌 파일을 만들거나 시크릿을 포함한 명령을 실행하기 전에 잡는 안전망이다.

## 잡는 패턴

검출 패턴의 단일 출처는 `rules/secret_patterns.json`이다. 최상위는 `version` 정수와 `content_patterns` / `path_patterns` / `command_patterns` 세 배열로 구성된다.

- `content_patterns` → Edit의 `new_string` / Write의 `content` / NotebookEdit의 `new_source` / Bash·PowerShell의 `command` 전체 문자열에 매치.
- `path_patterns` → Edit·Write의 `file_path`, NotebookEdit의 `notebook_path` 또는 Bash·PowerShell의 `command` 전체에 매치.
- `command_patterns` → Bash·PowerShell의 `command` 전체에만 매치(2026-10-11 추가). `env_redirect`는 `>`/`>>`/`2>`/`*>`/`&>`/`>|`로 `.env*` 파일에 쓰는 리다이렉트를 막는다(부분 인용 경로 `"$ROOT"/.env` 포함, 대소문자 무시 — NTFS는 `.ENV`도 같은 파일). 같은 이유로 `env_file`도 대소문자를 무시한다. 리다이렉트 차단은 두 shell 모두 이 hook이 맡고, settings 템플릿에는 리다이렉트 deny rule을 두지 않는다. 이전 템플릿의 `Bash(*>.env*)`/`PowerShell(*>.env*)`는 `>.env`가 붙어 있을 때만 매치했고(경로·공백이 끼면 통과), 2026-10-11 작업 중 live에만 잠시 설치됐던 `PowerShell(*>*.env*)`는 `>` 뒤 아무 `.env` 부분 문자열 — 예: `2>&1; [System.Environment]` — 까지 막는 과차단이 있었다. **기존 설치는 수동 정리 필요:** settings 병합은 permission 목록을 합집합으로 보존하므로 `~/.claude/settings.json`의 `deny`에서 `Bash(*>.env*)`, `PowerShell(*>.env*)`, `Bash(*>*.env*)`, `PowerShell(*>*.env*)`를 직접 지운다(scope_check 보호 경로라 agent는 수정하지 않는다). 알려진 한계(fail-safe 방향의 오탐): 한 줄 안에서 `>`가 따옴표 문자열 안에 있으면 따옴표 짝이 어긋나 `echo "a > b" "c/.env"` 같은 명령이 막힐 수 있다(줄바꿈은 넘지 않는다). 미탐: `> $(pwd)/.env`, `> a\ b/.env`, `tee`/`Out-File`/`Set-Content` 같은 비-리다이렉트 쓰기. Claude Code의 Bash permission matcher는 리다이렉트 대상을 떼고 비교하는 것으로 보이며, 검증한 shape(`>>` + 절대경로, `;`/`#` 뒤 suffix)에서 `Bash(*>*.env*)` deny rule이 매치되지 않음을 live로 확인했기 때문이다(PowerShell deny는 전체 문자열에 매치되어 유효).

2026-10-15(ADR-0024) 키 자료 경로를 추가했다: `ssh_material`(`.ssh/` 경로, `id_rsa`·`id_dsa`·`id_ecdsa`·`id_ed25519`; `.pub` 제외), `private_key_file`(`.pem`·`.key`·`.p12`·`.pfx`·`.p8`·`.keystore`·`.jks`·`.mobileprovision`), `credential_dotfile`(`.netrc`·`_netrc`·`.pgpass`·`.aws/credentials`). 이 셋은 `"command": false`라 **파일 경로(Edit/Write/NotebookEdit/apply_patch)에만** 적용된다 — 명령 문자열 전체에 걸면 `*.pem` glob, `cfg.key` 같은 코드, `signtool /f cert.pfx`·`-mobileprovision=...` 같은 서명·패키징 명령까지 막혔다(독립 리뷰에서 확인). 명령 쪽은 `command_patterns`에서 읽기·복사 명령(`Get-Content`·`gc`·`cat`·`type`·`more`·`less`·`head`·`tail`·`bat`·`Copy-Item`·`copy`·`cp`, 키 자료는 `xxd`·`base64`·`od`·`strings`도)의 인자일 때만 잡는다: `key_material_read`(위 키 자료), `env_file_arg`(`.env*`; `grep .env.example` 같은 문자열 인자는 제외). 서명 도구가 키 경로를 넘겨받는 것은 의도적으로 허용한다. 알려진 미탐: `grep`·`rg`·`sed`·`awk`·`findstr`·`Select-String`은 첫 인자가 검색 패턴이라 넣으면 `grep -rn id_rsa docs` 같은 문자열 검색이 막히므로 제외했다 — 이 경로의 키 읽기는 이 hook이 보지 않는다(Bash의 `sed` 등은 Claude Code가 `Read` deny를 적용한다고 문서화돼 있으나 runtime 검증은 하지 않았다). 알려진 오탐 후보: UE 엔진의 `Engine/Content/Certificates/ThirdParty/cacert.pem`(공개 CA 번들). 이름만으로 판단하기 어려운 `Secrets.ini`·`service-account.json`은 넣지 않았다 — 실제 키 본문은 `content_patterns`(`pem_block` 등)가 Write 시점에 잡는다.

각 엔트리는 `name`·`regex`·`severity` 세 필드를 갖고(`path_patterns`는 command 검사에서 빼는 선택 필드 `command: false`를 가질 수 있다), 첫 매치가 곧바로 반환된다. Bash/PowerShell command는 shell tokenize 없이 명령 전체 문자열에 naive하게 regex를 거는 것이 v1 정책이다 (heredoc/pipe/redirection 분해 없음).

**패턴 추가**는 해당 JSON에 한 줄을 더하는 일이다. regex는 Python `re` 문법을 따르고 JSON 내부 이중 이스케이프에 주의한다. `severity`는 메타데이터로 로그에만 남으며 분기 로직은 쓰지 않는다.

## 현재 상태

**enforce로 운영 중** (2026-05-31 승격, ADR-0001 Gate 4). 1주 관찰에서 실사용 false-positive 0건을 확인한 뒤 `CLAUDE_SECRET_SCAN_MODE=enforce`로 전환했다 — 코드 변경 없는 env var 전환.

---

# shell_guard (ADR-0024)

Bash/PowerShell `command`를 작은 lexer로 statement·pipeline·token으로 나눠 파괴 명령과 git hook 우회를 검출한다. 따옴표 안 문자열(커밋 메시지 등)·주석·heredoc 본문은 명령으로 보지 않고, `pwsh -c`·`iex`·`cmd /c`·`bash -c`·`Start-Process`·`-EncodedCommand`·`{ }`·`$( )`·백틱 치환 안의 명령은 재귀로 검사한다(깊이 12 초과 시 `scan-depth-exceeded`).

| rule id | 대상 |
|---|---|
| `remove.recurse` · `remove.wildcard` · `remove.splat` · `remove.pipeline-recurse` | `Remove-Item`/`ri`/`rm`/`rmdir`/`rd`/`del`/`erase`/`rp`의 `-Recurse`(접두 축약 포함)·`-rf`류·`--recursive`, `*`/`?` 대상(`-LiteralPath` 제외), `@splat`, 상류에 `-Recurse`가 있는 pipeline 삭제 |
| `cmd.recursive-delete` | `rd`/`rmdir`/`del`/`erase`의 `/s` |
| `clear-content` · `clear-disk` · `format-volume` | 해당 cmdlet (`clc` 포함) |
| `dotnet.directory-delete` · `dotnet.file-delete` | `[IO.Directory]::Delete(`·`[IO.File]::Delete(` |
| `robocopy.mirror` · `find.delete` | `robocopy /MIR`·`/PURGE`, `find -delete`·`-exec rm` (ECC에 없어 추가) |
| `git.no-verify` · `git.hooks-path` · `git.husky-disabled` | commit/push/merge/cherry-pick/rebase/am의 `--no-verify`(접두 `--no-v`부터)와 commit `-n` cluster; `-c`/`--config-env`/`GIT_CONFIG_KEY_n`/`GIT_CONFIG_PARAMETERS`의 `core.hooksPath`·`include.path`·`includeIf.*.path`; `git config <그 키> <값>`; `HUSKY=0` |
| `dynamic-execution` | `iex $x`, `pwsh -Command $x`처럼 내용을 볼 수 없는 실행 |

ECC와 다른 점: 단독 `-Force`는 잡지 않는다(단일 파일 강제 삭제는 일상적). 백틱은 Bash tool에서만 명령 치환으로 보고(작은따옴표 안 제외), PowerShell tool에서는 escape로만 본다. `@' … '@` here-string은 literal이며 `@" … "@` 안의 `$( )`만 검사한다. `$x = <명령>` 대입, `timeout N`·`wsl`·`sudo`·`env`·`xargs` 같은 wrapper 뒤의 명령도 검사한다. 2026-11-10 보강: `then`·`do`·`else`·`elif`·`if`·`while`·`until`·`!` 뒤의 명령(`if x; then rm -rf y; fi`), `eval`의 인자, Windows PowerShell의 positional 명령(`powershell "<명령>"`; `pwsh`는 positional을 `-File`로 읽으므로 제외), Git Bash에서 쓰는 `cmd //c`를 검사한다. heredoc 판정은 따옴표 안·`(( ))` 산술·`<<<` here-string의 `<<`를 heredoc으로 보지 않는다(이전에는 그 뒤 줄이 전부 본문으로 처리돼 검사에서 빠졌다). **엔진 정리 허용 목록**: cwd에 `*.uproject`가 있으면 `Intermediate`·`Binaries`·`DerivedDataCache`·`Saved/Logs`, `ProjectSettings/ProjectVersion.txt`가 있으면 `Library`·`Temp`·`obj`·`bin`을 그 루트 기준 정확한 경로로 지울 때만 recurse 판정을 면제한다(wildcard·변수·여러 대상 중 하나라도 밖이면, 또는 같은 명령 안에 `cd`·`Set-Location`·`sl`·`pushd`가 있으면 면제 없음). `-ErrorAction`/`-ea` 같은 공통 매개변수 값과 `2>$null` 같은 redirection은 대상으로 보지 않는다. **scratchpad 면제**(2026-11-20): 모든 대상이 현재 세션 scratchpad(`<temp>/claude/<hash>/<payload session_id>/scratchpad`) **안쪽**의 literal 절대경로이면 recurse 판정을 면제한다. scratchpad 루트 자체, 변수·`~`·glob·`%`·괄호가 든 경로, Bash의 backslash 경로, realpath가 scratchpad 밖으로 나가는 junction/symlink는 면제하지 않는다. 같은 명령 안의 `S="…"; rm -rf "$S"`도 변수라서 막힌다(대입이 실행되지 않으면 `"$S/copy"`가 `/copy`가 되기 때문). 재귀 삭제로 막히면 Claude에게 이 literal 형식이 허용된다는 안내가 함께 간다.

**한계 (containment 아님).** 실행 시점에 계산되는 값(변수 조합, `python -c "shutil.rmtree(...)"`, 디스크의 스크립트)은 보지 못한다. `case … in pat) rm -rf x;; esac` 안의 명령은 보지 못한다. git 자체의 파괴 명령(`reset --hard`, `clean -f`, `push --force`)은 이 hook이 아니라 settings의 deny glob 8개(Bash·PowerShell 각 4개)가 맡으며, 그 glob은 접두 일치라 `git -C . reset --hard`, `git push origin main --force`, `git clean -xdf` 같은 형태는 걸리지 않는다. 인터랙티브 세션에서는 timeout·crash 시 fail-open이다. native Windows에는 Claude Code sandbox가 없으므로(macOS/Linux/WSL2 전용) 셸 쓰기의 실제 containment는 없다.

**운영.** **enforce로 운영 중**(2026-11-10 승격, Claude target의 template `env`). 2026-10-15부터 dryrun으로 돌렸고, 승격 기준은 1주 dryrun·실사용 오탐 0건·warn 기록 전수 검토였다(ADR-0024). 2026-11-10에 lexer를 보강한 직후 사용자 결정으로 승격했으므로 보강된 규칙(`; then`·`; do`·`eval` 등)은 실사용 dryrun 관찰 없이 enforce에 들어갔다 — 근거와 되돌리는 방법은 ADR-0024 addendum. 로그에는 `rules` 분류만 남긴다(명령 본문은 기록하지 않음). enforce에서는 위 표의 모든 규칙이 exit 2로 차단된다: 엔진 정리 allowlist·scratchpad 면제 밖의 재귀 삭제(변수로 쓴 scratchpad 경로, 일반 temp 정리 포함)뿐 아니라 wildcard 삭제(`rm -f *.log`, `Remove-Item *.tmp`), `find -delete`, `git commit -n` 등도 해당한다. Claude에게는 `[shell_guard:block] <rule id>`와 함께 "명령을 바꿔 우회하지 말고 사용자에게 실행을 요청하라"는 안내가 전달된다. 오탐이면 사용자가 직접 실행하거나, template `env`를 `dryrun`으로 되돌리고 재설치한다. `Bash(rm -rf *)`·`PowerShell(Remove-Item *-Recurse*)` deny는 2026-10-15 템플릿에서 뺐다(ADR-0024 결정 2 갱신). 기존 설치는 `~/.claude/settings.json`에서 이 두 줄을 사용자가 직접 지운다(permission 목록은 합집합 병합이라 설치로 자동 제거되지 않음; 남아 있으면 엔진 정리 명령이 allowlist와 무관하게 거부되고 `check.py`가 leftover로 보고한다). Codex target의 `hooks.json`은 모드 변수를 설정하지 않으므로 그쪽은 handler 기본값인 dryrun이다.

---

# scope_check (ADR-0005)

secret_scan과 동일한 인프라를 재사용하는 두 번째 hook. matcher는 structured edit payload인 `Edit|Write|NotebookEdit`이며 Codex adapter에서는 `apply_patch`도 포함한다. Bash/PowerShell write는 이 layer의 범위 밖이다. 이는 누락이 아니라 workflow guard와 sandbox의 책임을 분리한 의도된 설계다. 목적은 Builder가 한 cycle에서 의도된 스코프 밖 파일을 수정하거나, cycle과 무관하게 보호돼야 할 인프라 파일을 건드리는 것을 막는 것이다.

## 2-layer 판정

- **always-block** (`rules/scope_protect.json`): cycle과 무관하게 늘 보호하는 설치본 파일 블랙리스트. 목록의 단일 출처는 그 JSON이며 현재 8 entries다: `settings.json` / `settings.local.json`(hook 배선), `hooks/` 전체(hook 본체와 그 루트), `rules/`, `agents/`, 그리고 Codex용 `config.toml`·`hooks.json`·`requirements.toml`. 각 항목은 세 root 아래에 적용된다: `~/.claude`, `CODEX_HOME`(기본 `~/.codex`), 현재 프로젝트의 `<cwd>/.codex`. 프로젝트의 `.claude/`는 root가 아니다. Edit/Write/NotebookEdit/apply_patch payload에 대해서만 성립하며, dryrun이어도 면제 없이 즉시 block(exit 2)이다. Shell write의 containment는 sandbox 책임이다(단 native Windows에는 sandbox가 없다 — ADR-0024).
  - `hooks/`를 하위 디렉터리 넷이 아니라 통째로 막는 이유(2026-11-10): 핸들러는 `hooks/`를 `sys.path` 맨 앞에 넣으므로 루트에 `traceback.py` 같은 파일 하나가 생기면 모든 guard가 exit 1(차단 아님)로 죽는다.
  - `rules/`가 always-block이므로 `rules/machine-env.md` 같은 로컬 rule 파일도 Edit/Write로는 고칠 수 없다. 사용자가 직접 고치거나 off ceremony를 쓴다.
  - *(36ab046(dinner-claude repo 시절 commit) 이전엔 `CLAUDE.md`·`HANDOFF.md`·`roles/ROLE_*.md`도 always-block이었으나 제외했다. `CLAUDE.md`는 지금도 ceremony 없이 편집된다.)*
- **scope codeblock** (`HANDOFF.md`의 첫 ` ```scope ` 블록): 그 cycle에서 Builder가 수정해도 되는 파일 화이트리스트. 블록이 없거나 비어 있으면 fail-open(allow)이라 ADR-0005 이전 cycle의 HANDOFF와도 호환된다.

Edit/Write/NotebookEdit/apply_patch payload에서 두 layer가 충돌하면 **always-block이 우선**한다 — 화이트리스트에 있어도 always-block에 걸리면 막힌다. 유일한 escape는 `off` 모드(아래 ceremony).

## 모드별 동작과 off ceremony

공통 모드 모델(위)에 더해, scope_check만의 핵심은 **structured edit payload(Edit/Write/NotebookEdit/apply_patch)의 always-block은 dryrun에서도 차단**된다는 점이다. Bash/PowerShell write는 이 layer가 아니라 sandbox가 통제한다.

- `dryrun` (현재, 영구): scope codeblock 위반 → warn + exit 0. **always-block 매치 → block + exit 2** (dryrun 면제). 그 외 allow.
- `enforce`: scope codeblock 위반도 block + exit 2 (always-block은 동일).
- `off`: always-block 포함 전건 allow — 보호 인프라를 의도적으로 수정할 때 쓰는 **escape hatch**.

scope_check은 ad-hoc 편집 마찰이 커서 **dryrun을 영구 유지**한다 (enforce 승격 안 함). always-block layer만으로 hook-integrity 핵심 보호가 dryrun에서도 작동하기 때문이다.

**off ceremony** — `scope_protect.json`(prefix `hooks/`), `settings.json`, `hooks/` 본체 같은 always-block 파일을 직접 손봐야 하는 cycle:

1. 새 세션 띄우기 전 `$env:CLAUDE_SCOPE_WHITELIST_MODE = "off"` 설정
2. `claude`를 새로 실행 → 인프라 수정 작업
3. 마치면 `Remove-Item Env:CLAUDE_SCOPE_WHITELIST_MODE`로 dryrun 복귀

`off`는 `scope_check`만 끈다. `secret_scan`은 별도 변수를 쓰므로 ceremony 중에도 시크릿 안전망은 살아 있다. (`CLAUDE.md`는 always-block이 아니므로 ceremony 없이 편집된다. `rules/`와 `agents/` 아래는 always-block이다.)

## HANDOFF.md scope codeblock convention

> 이 절은 Two-CLI/headless 경로(Codex target·controller net) 전용이다. Claude 1-CLI 설치에는 HANDOFF cycle이 없어 이 layer는 항상 통과하고, always-block layer만 동작한다.

ADR-0005 이후 headless cycle의 HANDOFF.md는 첫 ` ```scope ` 펜스에 그 cycle에서 Builder가 수정할 파일 화이트리스트를 둔다. `RESULT.md`는 Builder가 쓰지 않고 controller가 렌더링하며, controller net에서 scope 검사 면제 대상이다(secret scan은 적용). 그래서 fence에 `RESULT.md`를 넣을 필요가 없다. (예전 interactive Two-CLI 시절에는 Builder가 RESULT.md를 직접 써서 fence에 반드시 포함해야 했다 — ADR-0005-followup.)

형식은 **한 줄에 패턴 하나**. `#` 주석 줄과 빈 줄은 skip. 패턴은 자동 분류된다 — **`*`나 `?`가 있으면 glob**(trailing `/`보다 우선), 없이 `/`로 끝나면 prefix, 그 외 exact. `[`는 분류에 영향을 주지 않는다: 단독이면 literal(`[2026]resume.md`는 exact, `docs/[archive]/`는 prefix)이고, 같은 줄에 `*`/`?`가 있을 때만 glob 안에서 문자클래스로 해석된다. 절대경로면 그대로, 상대경로면 hook payload의 `cwd`(세션 작업 디렉터리) 기준 해석. HANDOFF 파일 자체는 harness home(`DINNER_HARNESS_HOME` 또는 설치 root)에서 읽는다. (`[`만으로 glob이 되지 않게 한 이유: `docs/[archive]/` 같은 대괄호 디렉터리명은 NTFS에서 합법이라 흔하지만 `*`/`?`는 애초에 파일명에 못 쓴다. `[`를 glob으로 승격시키면 `docs/[draft]/`가 문자클래스가 되어 `docs/d/**`를 허용하면서 정작 자기 경로를 막는다.)

> **주의 — 대괄호와 wildcard를 한 줄에 섞지 마라.** 위 보호는 그 항목에 `*`/`?`가 **없을 때만** 적용된다. `docs/[archive]/*.md`처럼 wildcard가 하나라도 붙으면 `[archive]`는 다시 문자클래스가 되어 `docs/a/**`를 허용하고 정작 `docs/[archive]/note.md`는 막는다(양방향으로 틀림). 대괄호가 든 디렉터리는 wildcard 없이 `docs/[archive]/`로만 적고, 그 아래를 더 좁히고 싶으면 파일을 개별 나열한다.

매칭 규칙 (ADR-0007에서 좁혀짐):

- **prefix**는 경로 **경계**에서 매치한다. `src/`는 `src/a.py`를 허용하지만 `src-evil.py`·`srcret.env`·`src.py`는 허용하지 않는다 (예전엔 문자열 prefix라 전부 통과했다).
- **glob의 `*`는 `/`를 넘지 않는다.** `src/*.py`는 `src/a.py`만이고 `src/deep/nested/b.py`는 아니다. 재귀가 필요하면 `**`를 쓴다 — `src/**/*.py`. `**/`는 디렉터리 0개도 매치하므로 `a/**/b`가 `a/b`를 포함한다.
- glob은 **끝까지 앵커**된다. `src/*.py`는 `src/secrets.py.bak`을 허용하지 않는다.
- glob이 `/`로 끝나면 "그 아래 전부"로 확장된다 — `**/__pycache__/`는 `**/__pycache__/**`와 같다. 빌드 산출물 화이트리스트에 쓰는 형태다.

**controller-side net(orchestrate.py)에서 달라지는 점**: 헤드리스 Codex Builder에서도 hook은 발화하지만 PreToolUse exit 2가 edit을 직접 막지 못하므로 controller가 이 핸들러를 직접 subprocess로 돌린다. 그때 fence는 파일이 아니라 **환경변수 `CLAUDE_SCOPE_FENCE`로 고정**되어 전달된다(TOCTOU 차단 — Builder가 스캔 도중 handoff를 고쳐도 판정 기준은 안 바뀐다). 관련 변수는 `CLAUDE_SCOPE_HANDOFF_NAME`(fence를 담은 handoff 파일명, 미설정 시 `HANDOFF.md`), `CLAUDE_HOOK_TIMEOUT_MS`·`CLAUDE_HOOK_FAILS_CLOSED`(핸들러가 판정에 이르지 못한 경우 — 타임아웃·크래시 — 를 allow가 아니라 block으로 뒤집는다). **인터랙티브 세션은 이 넷 중 어느 것도 설정하지 않으므로 동작이 종전과 동일**하다.

> **저자(Architect) 주의**: 핸들러는 HANDOFF.md의 **첫 번째** ` ```scope ` 펜스를 operative 블록으로 잡는다. 본문에서 scope 형식을 *설명*하려고 ` ```scope ` 펜스를 다시 쓰면 그 설명용 예시가 operative로 오인된다. 설명용 예시는 4-space indent code block으로 쓰고, 진짜 operative 블록은 문서 끝(관례상 Section A)에 펜스 하나만 둔다.

---

# hot-reload 반영 시점

"새 세션 필요"는 **모드 env var에 한해서만** 맞다. 변경 종류에 따라 반영 시점이 갈린다.

| 변경 | 반영 시점 |
|---|---|
| (a) `settings.json`의 hook 엔트리 추가/제거 | **즉시 hot-reload** (ADR-0005 Gate 3에서 등록 직후 같은 세션 발화 실측) |
| (b) rule 파일(`rules/*.json`) · HANDOFF.md scope codeblock | 핸들러가 **호출마다 재독** → 다음 도구 호출부터 반영. 단 controller-side net에선 fence가 `CLAUDE_SCOPE_FENCE`로 고정되므로 **그 cycle 동안 재독하지 않는다** |
| (c) 모드 env var (`CLAUDE_*_MODE`) | 프로세스 환경 상속이라 **새 세션 필요** |

ADR-0001 시기의 "새 세션 필요" 가정은 (c)에만 유효하고, (a)·(b)는 즉시 반영이다.

---

# Windows 제약 — settings.json command는 BAT 절대경로만

`settings.json`의 hook command 필드에는 **인자 없는 절대경로 BAT 한 줄**만 들어가야 한다. 다음은 전부 금지:

- `cmd /c <something>`
- `powershell -Command ...` / `pwsh -c ...`
- `%USERPROFILE%`, `$env:USERPROFILE` 같은 변수 확장
- `&`, `|`, `<`, `>`, `^` 같은 shell metachar
- 인자가 붙은 호출 (예: `secret_scan.cmd arg1`)

복잡한 로직은 전부 BAT 내부에 격리한다. `launchers/secret_scan.cmd`가 표준 형태다.

이 제약의 이유는 **Claude Code 2.1.148 Windows 빌드의 hook command argument escaping 결함**이다 (Anthropic GitHub Issue #11544와 동일 패턴). 위 금지 형태들은 인자 escaping 단계에서 깨져 hook이 정상 발화하지 않거나 엉뚱한 명령으로 실행된다. ADR-0001의 8-cycle 디버깅 끝에 가설 15에서 확정됐다(당시 증거 파일은 현재 설치본에 포함되지 않는다).

launcher는 자기 위치 기준으로 핸들러를 찾는다(`%~dp0..\handlers\<name>.py`, 2026-11-10). 이전에는 `%USERPROFILE%\.claude\...`를 고정 참조해서 `--dest`로 다른 곳에 설치해도 live 핸들러가 실행됐고, live 핸들러가 없는 환경에서는 `py -3 <없는 파일>`이 exit 2를 돌려줘 매칭되는 모든 도구 호출이 차단됐다.

---

# 운영 작업

**활성화 / 비활성화.** `settings.json`의 `hooks.PreToolUse`/`hooks.PostToolUse`/`hooks.PostToolUseFailure`/`hooks.UserPromptSubmit` 엔트리를 추가/제거한다. 일시적으로 끄려면 엔트리를 통째로 빼는 게 깔끔하다 (JSON은 주석 미지원 → 백업 후 삭제). 단 template이 소유한 hook 엔트리는 다음 설치 때 되돌아온다. `scope_check`만 일시 비활성화하려면 셸 env var `CLAUDE_SCOPE_WHITELIST_MODE=off`가 더 가볍다(나머지 두 모드는 위 "운영 모드 모델" 절처럼 settings `env`가 소유).

**모드 전환.** `secret_scan`·`shell_guard`의 모드는 `settings.json.template`의 `env`가 소유하므로 template을 고치고 재설치한 뒤 새 `claude` 세션을 띄운다. 셸 env var로 바꾸는 방식이 검증·문서화된 것은 template `env`에 없는 `CLAUDE_SCOPE_WHITELIST_MODE`뿐이다(나머지 두 변수의 셸 우선순위는 "운영 모드 모델" 절처럼 미검증). 어느 쪽이든 현재 세션엔 적용되지 않는다.

**새 hook 추가.** 패턴은 기존 hook과 동일하다 — `launchers/<name>.cmd`에 세 줄 BAT (`@echo off` / `py -3 "%~dp0..\handlers\<name>.py"` / `exit /b %ERRORLEVEL%`), `handlers/<name>.py`의 `main()` 정의 후 `__main__`에서 반드시 `run_handler(main, hook_name="<name>")` 경유, 필요 시 `rules/<name>_patterns.json`, 마지막으로 `settings.json`에 BAT 절대경로 등록. (`shell_guard`가 이 패턴으로 추가됐다 — "결정 이력" 참조.)

**다른 머신 설치.** 이 디렉터리는 dinner-harness repo의 생성 결과다. 다른 머신에서는 repo를 받아 `py -3 install.py --target claude --allow-live`로 설치한다. `settings.json`은 template에서 그 머신의 설치 경로로 렌더링되고, 기존 파일이 있으면 template이 소유하지 않는 키와 permission rule을 보존하며 병합한다. `hooks/logs/`는 머신별 runtime 상태라 옮기지 않는다. **회사 PC에서는 `git`을 쓰지 않는다** — commit author email로 개인 정보가 노출될 위험이 있어 zip 추출/수동 복사로만 옮긴다.

---

# 결정 이력

위 구조의 근거는 **ADR-0001**이다. 핵심 가설(가설 15)은 Windows 빌드의 hook command argument escaping 결함이 모든 비정상 발화의 공통 원인이라는 것. "인자 없는 절대경로 BAT wrapper" 패턴이 그 회피책이고, fail-open `run_handler` wrapper와 분리된 `.error.log` 구조도 같은 cycle의 산물이다. 8-cycle 가설 진행과 증거 파일은 당시 `~/.claude`에 있었고 현재 설치본에는 포함되지 않는다.

**운영 확정 (2026-05-24) → 부분 번복 (2026-06-01).** 2026-05-24에는 현 2개 PreToolUse hook(`secret_scan`, `scope_check`)으로 운영하며 추가 hook 계획이 없다고 확정했다(YAGNI — 두 안전망이 시크릿 누출·스코프 규율을 이미 덮음). 2026-06-01 사용자 승인 하에 이를 부분 번복하고 advisory-only hook `suggest_compact`를 도입하기로 했다. 이는 차단 hook이 아니라 제안 hook(당시 stderr, 2026-11-10부터 stdout `systemMessage`)이라 안전망의 본래 취지(시크릿/스코프 enforce)와 충돌하지 않는다. **핸들러·런처는 `hooks/handlers/`·`hooks/launchers/`로 이동 완료, `settings.json.template`·로컬 `settings.json`(개인 PC)에 등록 완료(2026-06-01). `settings.json`은 always-block이라 활성화는 직접 hand-edit하거나 off ceremony(`CLAUDE_SCOPE_WHITELIST_MODE=off` 새 세션)로 했다 — 추가 즉시 hot-reload.** 차단형 hook(secret_scan/scope_check 계열)을 더 추가할 계획은 여전히 없다. `ADR-0004`(예약돼 있던 transcript/learning 기반 hook)는 2026-06-01 **활성화**됐다 — gap 분석 #4(반복 교정이 세션 사이 증발)에서 실제 마찰이 확인돼, 그 정책("마찰이 생기면 정의")에 따라 advisory PostToolUse 포착 hook `learning_log` + `learnings-review` 승격 skill로 정의했다(Tier B — homunculus 없이 실패 신호만 로깅, 사람이 승격). `ADR-0002`("차기 hook")는 여전히 미정의 placeholder로 보류. (`ADR-0003`은 번호 미사용.) 당시 남은 단일 액션은 secret_scan enforce 승격 *결정*(~2026-05-31)이었고 이는 새 hook이 아니라 env var 전환이었다 — 2026-05-31 승격 완료. "차단형 hook 추가 계획 없음"은 2026-10-15 `shell_guard` 도입으로 번복됐다(아래).

**context_nudge 도입 (2026-12-02, ADR-0028 D2c).** 두 번째 UserPromptSubmit advisory hook이다. `route_nudge`와 분리해 질문 프롬프트에도 발화하고, transcript 읽기가 느려도 `[risk]` 주입에 영향을 주지 않게 했다. 같은 cycle에 auto-compact window 300000(D2b)과 선택형 status line(D2a)이 들어왔다. `suggest_compact`는 D2c 검증 전까지 그대로 두며, 퇴역 또는 fallback 유지는 ADR-0028 미결정 사항이다.

**route_nudge 도입 (2026-06-16, commit 09aa4f9; 2026-10-11 ADR-0023 inline protocol).** 첫 **UserPromptSubmit** hook이자 세 번째 advisory hook이다. 구현 의도 prompt마다 stdout으로 default execution route를 주입한다. ADR-0023 이후 내용은 inline 기본(탐색 → 구현 → 검증 → 보고)이며, Claude 1-CLI 설치에는 HANDOFF/Builder dispatch가 없다는 안내다(이전의 Codex Builder-first 라우팅은 폐기). 2026-11-17부터 주입문은 한국어이고 `[risk]`(계획·구현 시작 시, 늦어도 첫 파일 수정 전에 `Risk / 근거 / 검증 / 수용 조건` 한 줄, HIGH 신호는 독립 검토와 사용자 수용 전 완료 선언 금지)와 `[language]`(도구 호출 사이 진행 문장과 wrap_up recap까지 한국어) 지시를 포함한다. 2026-12-05부터 동사 없는 증상·실패 보고("증상이 똑같아", "안 돼")에도 발화하고, `[risk]`는 바꾸는 영역이나 검증 방법이 달라진 후속 요청에 Risk 줄을 다시 쓰게 하며 완료 보고 끝의 `상태:` 줄을 지시한다(ADR-0028 Addendum 2026-12-05). UE 도메인 신호(UMG/GAS/Replication/Blueprint 또는 generic UE)는 focused reference consult 권고를 추가한다. 차단·직접 dispatch는 하지 않으며 항상 exit 0이다. 핸들러 `hooks/handlers/route_nudge.py`, 런처 `hooks/launchers/route_nudge.cmd`, `settings.json.template`의 `UserPromptSubmit` 등록을 사용한다.

**scope_check 영구 dryrun 재확인 (2026-06-16, conformance 감사).** 회사·개인 PC 양쪽 실사용 감사가 scope_check를 "거의 전부 dryrun/자가테스트 → enforce 승격 or 일몰" 후보로 봤으나, 이는 always-block layer의 실차단 가치를 누락한 판단이다. always-block(`settings.json`·`hooks/` 본체)은 dryrun에서도 즉시 block(exit 2)이라 hook-integrity 보호는 이미 작동 중이고, scope codeblock enforce는 ad-hoc 편집 마찰만 키운다. 따라서 **영구 dryrun 유지**를 재확인한다(§"모드별 동작" 근거 불변).

**shell_guard 도입 (2026-10-15, ADR-0024).** "차단형 hook 추가 계획 없음"을 번복한다. permission deny glob이 파괴 셸 명령을 쉽게 놓치고(`rm -r -fo`, `rd /s /q`, 백틱, `pwsh -c` 등) 반대로 엔진 정리 명령을 막으며, git hook 우회를 아무도 보지 않았고, native Windows에는 sandbox가 없다는 점이 확인됐다. 새 PreToolUse hook `shell_guard`를 자체 모드(`CLAUDE_SHELL_GUARD_MODE`)로 dryrun부터 도입하고, 민감 경로 확장은 enforce 중인 `secret_scan` 룰셋에 넣었다. 규칙 분류와 테스트 케이스는 affaan-m/ECC(MIT, commit b92f181)에서 각색했다. 승격 기준은 ADR-0024. 파괴 명령 deny glob 2줄은 처음에는 승격 때 빼기로 했으나 같은 날 사용자 결정으로 바로 뺐다.
