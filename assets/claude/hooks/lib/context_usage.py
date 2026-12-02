"""Read context size from a Claude Code transcript without loading it (ADR-0028 D2).

Shared by ``handlers/context_nudge.py`` and ``statusline/context_status.py``.
Context = ``input_tokens + cache_creation_input_tokens + cache_read_input_tokens``
of an assistant entry's ``message.usage``. The transcript can be many MB (image
and tool-result blobs), so the last entry is found by a bounded backward scan and
the first by a bounded forward scan; only lines that can matter are JSON-parsed.
Nothing here reads or returns message content.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator

DEFAULT_CAP_BYTES = 8 * 1024 * 1024
_CHUNK = 256 * 1024
_USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


@dataclass(frozen=True)
class LastUsage:
    status: str  # "ok" | "compacted" | "no_usage" | "cap" | "unreadable"
    context: int = 0
    timestamp: str = ""


def usage_context(usage) -> int | None:
    """Sum the input-side token fields of a usage dict; ``None`` if not a usage dict."""
    if not isinstance(usage, dict):
        return None
    try:
        return sum(int(usage.get(key) or 0) for key in _USAGE_KEYS)
    except (TypeError, ValueError):
        return None


def _assistant_usage(line: bytes) -> tuple[int, str] | None:
    if b'"usage"' not in line or b'"assistant"' not in line:
        return None
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rec, dict) or rec.get("type") != "assistant":
        return None
    msg = rec.get("message")
    ctx = usage_context(msg.get("usage")) if isinstance(msg, dict) else None
    # Zero-usage entries (synthetic/error replies, observed in real transcripts) say
    # nothing about the context size; skipping them keeps first/last on real calls.
    if not ctx or ctx <= 0:
        return None
    return ctx, str(rec.get("timestamp") or "")


def _is_compact_boundary(line: bytes) -> bool:
    if b"compact_boundary" not in line:
        return False
    try:
        rec = json.loads(line)
    except ValueError:
        return False
    return isinstance(rec, dict) and rec.get("type") == "system" and rec.get("subtype") == "compact_boundary"


def _lines_reverse(fh, size: int, cap: int) -> Iterator[bytes | None]:
    """Yield complete lines from the end; yield ``None`` once if the cap cut the scan."""
    pos, buf, read = size, b"", 0
    while pos > 0:
        if read >= cap:
            yield None
            return
        step = min(_CHUNK, pos, cap - read)
        pos -= step
        read += step
        fh.seek(pos)
        data = fh.read(step) + buf
        parts = data.split(b"\n")
        buf = parts[0]
        for part in reversed(parts[1:]):
            if part.strip():
                yield part
    if buf.strip():
        yield buf


def last_usage(path: str | os.PathLike, cap_bytes: int = DEFAULT_CAP_BYTES) -> LastUsage:
    """Context of the last assistant entry with usage.

    ``compacted`` when a compact boundary comes after that entry: the stored usage
    is the pre-compaction size and no longer describes the live context.
    """
    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            for line in _lines_reverse(fh, size, cap_bytes):
                if line is None:
                    return LastUsage("cap")
                if _is_compact_boundary(line):
                    return LastUsage("compacted")
                found = _assistant_usage(line)
                if found:
                    return LastUsage("ok", found[0], found[1])
    except OSError:
        return LastUsage("unreadable")
    return LastUsage("no_usage")


def first_usage(path: str | os.PathLike, cap_bytes: int = DEFAULT_CAP_BYTES) -> int | None:
    """Context of the first assistant entry with usage (the session's fixed start)."""
    try:
        with open(path, "rb") as fh:
            read = 0
            for line in fh:
                read += len(line)
                found = _assistant_usage(line)
                if found:
                    return found[0]
                if read >= cap_bytes:
                    return None
    except OSError:
        return None
    return None


def age_minutes(timestamp: str, now: datetime | None = None) -> float | None:
    """Minutes since an ISO-8601 transcript timestamp; ``None`` if unparsable."""
    try:
        then = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - then).total_seconds() / 60


def env_int(name: str, default: int) -> int:
    """Positive int from the environment (``250000``, ``250k``, ``1M``); else ``default``."""
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    scale = 1
    if raw.endswith("k"):
        raw, scale = raw[:-1], 1_000
    elif raw.endswith("m"):
        raw, scale = raw[:-1], 1_000_000
    try:
        value = int(float(raw) * scale)
    except (ValueError, OverflowError):
        return default
    return value if value > 0 else default
