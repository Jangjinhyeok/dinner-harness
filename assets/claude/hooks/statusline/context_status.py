"""Context status line for Claude Code (ADR-0028 D2a). Not a hook.

Prints one line: current context, growth since the session's first call, the
auto-compact window when ``CLAUDE_CODE_AUTO_COMPACT_WINDOW`` is set, and a marker
once the last response is older than the prompt-cache TTL — the moment when the
next prompt re-writes the whole context at cache-write price, so an unrelated
task is cheaper in a new session. The user sees it before submitting, which an
injected hook message cannot achieve.

Not wired by the harness template (``statusLine`` is a user-owned key). To use it,
add to ``~/.claude/settings.json``::

    "statusLine": {"type": "command",
                   "command": "py -3 C:/Users/<you>/.claude/hooks/statusline/context_status.py",
                   "refreshInterval": 60}

Reads only numbers and timestamps from the stdin JSON and the transcript. Always
exits 0 and prints something, because an error or empty output blanks the line.
Config (env): CONTEXT_CACHE_TTL_MINUTES (default 60).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_HOOKS_ROOT = Path(__file__).resolve().parent.parent
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))

from lib.context_usage import age_minutes, env_int, first_usage, last_usage, usage_context  # noqa: E402

DEFAULT_TTL_MINUTES = 60


def _k(tokens: int) -> str:
    return f"{tokens / 1000:.0f}K"


def render(data: dict, now=None) -> str:
    transcript = data.get("transcript_path") if isinstance(data, dict) else None
    window = data.get("context_window") if isinstance(data, dict) else None
    context = usage_context(window.get("current_usage")) if isinstance(window, dict) else None
    last = last_usage(transcript) if transcript else None
    if not context and last and last.status == "ok":
        context = last.context
    if not context:
        return "ctx -"
    parts = [f"ctx {_k(context)}"]
    first = first_usage(transcript) if transcript else None
    if first is not None and context >= first:
        parts[0] += f" (+{_k(context - first)})"
    compact_window = env_int("CLAUDE_CODE_AUTO_COMPACT_WINDOW", 0)
    if compact_window:
        parts.append(f"window {_k(compact_window)}")  # compaction fires ~33K below this
    if last and last.status == "ok":
        age = age_minutes(last.timestamp, now)
        ttl = env_int("CONTEXT_CACHE_TTL_MINUTES", DEFAULT_TTL_MINUTES)
        if age is not None and age > ttl:
            hours = age / 60
            idle = f"{hours:.0f}h" if hours >= 1 else f"{age:.0f}m"
            parts.append(f"cache 만료({idle}): 무관한 작업이면 새 세션")
    return " · ".join(parts)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw.strip() else {}
        line = render(data)
    except Exception:
        line = "ctx ?"
    sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
