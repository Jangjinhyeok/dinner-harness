"""Context-size nudge — UserPromptSubmit hook (advisory, never blocks). ADR-0028 D2c.

On each prompt, reads the session transcript's last assistant ``usage`` and
compares the context growth since the session's first call with two thresholds.
Above SOFT it injects one line asking the model to recommend ``/clear`` or a new
session when the new prompt is unrelated to the earlier work, and then to answer
the prompt anyway. Above HARD it also suggests ``/compact`` after a finished
stage. Growth, not absolute size, is used because the fixed start context
(~100K measured) would otherwise dominate any threshold.

Independent of ``route_nudge`` on purpose: it must fire on questions too, and a
slow transcript read must never take the ``[risk]`` injection down with it.

Config (env): CONTEXT_NUDGE_SOFT (default 120000), CONTEXT_NUDGE_HARD (default
150000); ``k``/``M`` suffixes accepted. Fail-open: any miss prints nothing.
Installed in ``hooks/handlers/``; launcher ``hooks/launchers/context_nudge.cmd``;
registered under ``UserPromptSubmit`` in ``settings.json.template``. Claude-only.
"""
from __future__ import annotations

import sys
from pathlib import Path

_HANDLER_DIR = Path(__file__).resolve().parent
_HOOKS_ROOT = _HANDLER_DIR.parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib.common import exit_allow, log_event, read_hook_input, run_handler  # noqa: E402
from lib.context_usage import env_int, first_usage, last_usage  # noqa: E402

_HOOK_NAME = "context_nudge"
DEFAULT_SOFT = 120_000
DEFAULT_HARD = 150_000


def thresholds() -> tuple[int, int]:
    soft = env_int("CONTEXT_NUDGE_SOFT", DEFAULT_SOFT)
    hard = env_int("CONTEXT_NUDGE_HARD", DEFAULT_HARD)
    return soft, max(hard, soft)


def nudge_message(context: int, growth: int, hard: bool) -> str:
    # Korean on purpose, like route_nudge: injected text in English pulls replies out of Korean.
    msg = (
        f"[context] 현재 컨텍스트 {context // 1000}K(세션 시작 대비 +{growth // 1000}K). "
        "이 요청이 앞 작업과 무관하면 답변 첫 줄에 `/clear` 또는 새 세션을 한 줄로 권한 뒤, "
        "요청은 그대로 처리한다. 이 세션에서 이미 권했다면 반복하지 않는다."
    )
    if hard:
        msg += " 이어지는 작업이어도 큰 단계가 끝났으면 `/compact`를 권한다."
    return msg


def evaluate(transcript_path: str | None) -> tuple[str, dict]:
    """Return (message or "", log fields). Pure apart from reading the transcript."""
    # "cause", not "reason": log_event drops a "reason" field by design.
    if not transcript_path:
        return "", {"decision": "miss", "cause": "no_transcript_path"}
    last = last_usage(transcript_path)
    if last.status != "ok":
        return "", {"decision": "miss" if last.status != "compacted" else "skip", "cause": last.status}
    first = first_usage(transcript_path)
    if first is None:
        return "", {"decision": "miss", "cause": "no_first_usage"}
    growth = last.context - first
    soft, hard = thresholds()
    if growth < soft:
        return "", {"decision": "below", "context": last.context, "growth": growth}
    level = "hard" if growth >= hard else "soft"
    return nudge_message(last.context, growth, level == "hard"), {
        "decision": "nudge", "level": level, "context": last.context, "growth": growth,
    }


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    payload = read_hook_input()
    message, fields = evaluate(payload.get("transcript_path"))
    if message:
        sys.stdout.write(message + "\n")
        sys.stdout.flush()
    if fields.get("decision") != "below":
        log_event(_HOOK_NAME, event="UserPromptSubmit", **fields)
    exit_allow()


if __name__ == "__main__":
    run_handler(main, hook_name=_HOOK_NAME)
