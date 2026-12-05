"""Drift contract for the per-target agent-routing split (ADR-0028 D6).

The shared source content/rules/agent-routing.md is the Codex copy. The Claude
1-CLI install gets content/rules/agent-routing.claude.md, which drops only
Codex/headless material. Every other line must stay identical in both files, so an
edit to a shared rule fails here until it is mirrored (or listed below on purpose).
"""
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SHARED = ROOT / "content/rules/agent-routing.md"
CLAUDE = ROOT / "content/rules/agent-routing.claude.md"

# Lines of the shared (Codex) file that the Claude rendering leaves out or rewrites.
CODEX_ONLY = {
    "| headless `challenge/build` (orchestrator가 설치된 target만; Claude 1-CLI 설치에는 없음) | self-contained 작업에 controller의 pinned scope·baseline/delta 검사가 필요하거나 명시적 compute profile 선택이 적합함 | 설치본 `rules/two-cli-reference.md`의 HANDOFF·risk/compute·검증 계약 유지 |",
    "native는 controller net과 동등하지 않다. 엄격한 scope 검사가 필요한 작업을 편의상",
    "native/main으로 바꾸지 않는다. 이미 승인된 구현의 위임에 매번 새 승인을 요구하지 않지만,",
    "구체적인 vendor/model/effort는 설치본에 `routing.toml`과 `rules/routing-reference.md`가 있으면",
    "거기서 읽는다(Claude 1-CLI 설치는 agent frontmatter의 model alias와 effort를 쓴다). main의 interactive 모델 선택은 별개이며 위임 때문에 변경하지 않는다.",
    "Codex native 설정은 `[native_agents]`의 역할을 `codex_only` profile로 생성한다. Claude native agent는",
    "frontmatter의 `model: fable`과 `effort`(구현 specialist `medium`, reviewer·architect·planner `high`)를 쓰며",
    "claude_only 기본 profile(Fable 5.2)과 맞춘 값이다.",
    "현재 native 구현 specialist는 모두 `builder_normal`이다. 작은 작업이라는 설명이나",
    "작업 이름만으로 `builder_low`가 되지 않으며, HIGH risk라고 자동 승격되지도 않는다.",
    "필요한 compute와 native profile이 맞지 않으면 적절한 main profile 또는 (설치된 경우) headless",
    "경로를 선택한다. 호출 도구가 명시 override를 지원할 때만 SSOT 값과 기존 risk 정책을",
    "Codex native reviewer는 `fork_turns:\"none\"`을 명시해 parent 대화 이력을 상속하지 않는다.",
    "관찰은 기존 native UI/tools 또는 headless receipt/실행 메타데이터를 사용한다.",
    "기존 계획/결과 보고에 `경로(main/native/headless) / Risk / 선언 Compute와 유효 profile",
    "(적용되는 경우) / 호출 역할 / 요청 model·effort / 선택 이유 / 확인된 실행 model`을 짧게 남긴다.",
    "main 직접 수행과 review에는 builder Compute를 붙이지 않는다. 로컬 turn_context 관찰과",
    "서버 과금 확인은 별개이며, 실제 실행 model을 확인할 수 없으면 요청 설정만 확인됐다고 쓴다.",
}

# Claude-only rewrites of mixed lines above (same rule, without the Codex/headless part),
# plus the delegation-record line, which the Claude target narrows to subagent calls only.
CLAUDE_ONLY = {
    "이미 승인된 구현의 위임에 매번 새 승인을 요구하지 않지만,",
    "main의 interactive 모델 선택은 별개이며 위임 때문에 변경하지 않는다.",
    "Claude native agent는 frontmatter의 `model: fable`과 `effort`(구현 specialist `medium`, reviewer·architect·planner `high`)를 쓴다.",
    "작은 작업이라는 설명이나 작업 이름만으로 구현 specialist의 effort가 낮아지지 않으며,",
    "HIGH risk라고 자동 승격되지도 않는다. 필요한 compute와 agent 설정이 맞지 않으면 main에서 직접 수행한다.",
    "호출 도구가 명시 override를 지원할 때만 SSOT 값과 기존 risk 정책을",
    "관찰은 기존 native UI/tools와 subagent 실행 메타데이터를 사용한다.",
    "subagent를 호출했으면 결과 보고 `상태:` 줄의 해당 칸 괄호에 `호출 역할 / 요청 model·effort / 선택 이유 / 확인된 실행 model`을 짧게 남긴다.",
    "로컬 transcript 관찰과 서버 과금 확인은 별개이며, 실제 실행 model을 확인할 수 없으면 요청 설정만 확인됐다고 쓴다.",
}

# Terms that only mean something on the Codex/headless target.
CODEX_TERMS = ("headless", "codex", "routing.toml", "routing-reference", "two-cli", "fork_turns",
               "turn_context", "builder_", "claude_only", "controller", "orchestrat", "handoff")


def _lines(path):
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class AgentRoutingSplitTest(unittest.TestCase):
    def test_only_listed_lines_differ(self):
        shared, claude = _lines(SHARED), _lines(CLAUDE)
        hint = " — mirror the edit in the other agent-routing file or update the lists in this test"
        self.assertEqual({line for line in shared if line not in claude}, CODEX_ONLY, "shared-only lines" + hint)
        self.assertEqual({line for line in claude if line not in shared}, CLAUDE_ONLY, "Claude-only lines" + hint)
        # Order matters too: moved or swapped shared lines can change a rule's meaning.
        self.assertEqual([line for line in shared if line not in CODEX_ONLY],
                         [line for line in claude if line not in CLAUDE_ONLY], "shared line order" + hint)

    def test_claude_rendering_has_no_codex_or_headless_terms(self):
        text = CLAUDE.read_text(encoding="utf-8").lower()
        for term in CODEX_TERMS:
            with self.subTest(term=term):
                self.assertNotIn(term, text)

    def test_manifest_installs_each_file_to_its_target(self):
        manifest = tomllib.loads((ROOT / "harness.toml").read_text(encoding="utf-8"))
        claude = dict((dest, src) for src, dest in manifest["targets"]["claude"]["copy"])
        codex = dict((dest, src) for src, dest in manifest["targets"]["codex"]["copy"])
        self.assertEqual(claude["rules/agent-routing.md"], "content/rules/agent-routing.claude.md")
        self.assertEqual(codex["rules/agent-routing.md"], "content/rules/agent-routing.md")
        self.assertIn("rules/agent-routing.md", manifest["targets"]["codex"]["required_references"])


if __name__ == "__main__":
    unittest.main()
