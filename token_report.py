"""Read-only token/context report over local Claude Code transcripts (ADR-0028 D0).

Usage:
  py -3 token_report.py                         # one line per main session + distribution
  py -3 token_report.py --session <file.jsonl>  # detail for one session
  py -3 token_report.py --session <f> --boundary 2026-12-01T06:41:51Z ...
  py -3 token_report.py --subagents             # one line per subagent run
  py -3 token_report.py --json                  # machine-readable output

Reads ``~/.claude/projects/*/*.jsonl`` (main sessions) and
``~/.claude/projects/*/*/subagents/agent-*.jsonl`` (subagent runs). It prints
numbers, timestamps, model ids, agent types and file names only — never message
content. Weighted figures use API list-price ratios relative to fresh input
(cache read 0.1x, cache write 2x for the 1-hour TTL, output 5x by default); how
subscription usage weighs them is not documented, so raw totals are printed too.
``edits`` counts Edit/Write/NotebookEdit/MultiEdit tool calls by name, blocked
attempts included; files changed through shell commands are not counted.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = Path.home() / ".claude" / "projects"
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
EDIT_TOOLS = frozenset({"Edit", "Write", "NotebookEdit", "MultiEdit"})
EDIT_BUCKETS = (20, 50, 100)


@dataclass(frozen=True)
class Weights:
    read: float = 0.1
    write: float = 2.0
    output: float = 5.0


@dataclass
class Call:
    ts: str
    model: str | None
    input: int = 0
    write: int = 0
    read: int = 0
    output: int = 0

    @property
    def context(self) -> int:
        return self.input + self.write + self.read

    def weighted(self, w: Weights) -> float:
        return self.input + self.write * w.write + self.read * w.read + self.output * w.output


@dataclass
class Transcript:
    calls: list[Call] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    compactions: int = 0
    edits: int = 0  # file-edit tool calls, deduplicated by tool_use id


def parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _prompt_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def load_transcript(path: Path) -> Transcript:
    """Collect per-call usage (deduplicated by message id), edit-tool calls and user prompt times."""
    by_id: dict[str, Call] = {}
    seen_tools: set[str] = set()
    order: list[str] = []
    out = Transcript()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            kind = rec.get("type")
            if kind == "system" and rec.get("subtype") == "compact_boundary":
                out.compactions += 1
            msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
            if kind == "assistant":
                content = msg.get("content")
                for block in content if isinstance(content, list) else ():
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    tool_id = block.get("id")
                    if block.get("name") not in EDIT_TOOLS or tool_id in seen_tools:
                        continue  # transcripts can repeat a line; count each call once
                    if tool_id:
                        seen_tools.add(tool_id)
                    out.edits += 1
                usage = msg.get("usage")
                mid = msg.get("id")
                if not isinstance(usage, dict) or not mid:
                    continue
                if mid not in by_id:
                    order.append(mid)
                    by_id[mid] = Call(ts=rec.get("timestamp", ""), model=msg.get("model"))
                call = by_id[mid]  # streamed entries repeat an id; keep the latest usage
                call.input, call.write, call.read, call.output = (int(usage.get(k) or 0) for k in USAGE_KEYS)
                call.model = msg.get("model") or call.model
            elif kind == "user" and not rec.get("isSidechain") and not rec.get("isMeta"):
                text = _prompt_text(msg.get("content")).lstrip()
                if text and not text.startswith("<") and not text.startswith("Base directory for this skill"):
                    out.prompts.append(rec.get("timestamp", ""))
    out.calls = [by_id[mid] for mid in order]
    return out


def carried_over(calls: list[Call], boundaries: list[str], w: Weights) -> dict:
    """Context that a reset at each boundary would have dropped.

    For every call, the reset context is ``first_call + (context - context at the
    start of its segment)``. Net weighted saving subtracts one baseline re-write
    per boundary that actually splits the calls.
    """
    if not calls:
        return {"raw_saved": 0, "share_raw": 0.0, "net_weighted_saved": 0.0, "resets": 0}
    first = calls[0].context
    marks = sorted(parse_ts(b) for b in boundaries if b)
    start, idx, resets, total, reset_total = first, 0, 0, 0, 0
    for call in calls:
        t = parse_ts(call.ts)
        moved = False
        while idx < len(marks) and t >= marks[idx]:
            idx += 1
            moved = True
        if moved and call is not calls[0]:
            start = call.context
            resets += 1
        total += call.context
        reset_total += first + (call.context - start)
    saved = total - reset_total
    return {
        "raw_saved": saved,
        "share_raw": saved / total if total else 0.0,
        "net_weighted_saved": saved * w.read - resets * first * w.write,
        "resets": resets,
    }


def idle_gaps(calls: list[Call], ttl_minutes: float, w: Weights) -> list[dict]:
    """Gaps between calls longer than the cache TTL and the cache write paid next."""
    gaps = []
    if not calls:
        return gaps
    first = calls[0].context
    for prev, cur in zip(calls, calls[1:]):
        hours = (parse_ts(cur.ts) - parse_ts(prev.ts)).total_seconds() / 3600
        if hours * 60 > ttl_minutes:
            gaps.append({
                "from": prev.ts, "to": cur.ts, "hours": round(hours, 2),
                "cache_write": cur.write,
                "avoidable_weighted": max(0, cur.write - first) * w.write,
            })
    return gaps


def session_stats(tr: Transcript, w: Weights, ttl_minutes: float, window: int | None,
                  boundaries: list[str] | None = None) -> dict:
    calls = tr.calls
    if not calls:
        return {}
    ctx = [c.context for c in calls]
    weighted = sum(c.weighted(w) for c in calls)
    parts = {
        "input": sum(c.input for c in calls),
        "cache_write": sum(c.write for c in calls),
        "cache_read": sum(c.read for c in calls),
        "output": sum(c.output for c in calls),
    }
    gaps = idle_gaps(calls, ttl_minutes, w)
    stats = {
        "start": calls[0].ts, "end": calls[-1].ts,
        "models": sorted({c.model for c in calls if c.model}),
        "calls": len(calls), "prompts": len(tr.prompts), "compactions": tr.compactions,
        "edits": tr.edits,
        "first_context": ctx[0], "median_context": int(statistics.median(ctx)),
        "peak_context": max(ctx), "peak_growth": max(ctx) - ctx[0],
        "raw": parts, "raw_input_side": sum(ctx),
        "weighted": round(weighted),
        "weighted_parts": {
            "cache_read": round(parts["cache_read"] * w.read),
            "cache_write": round(parts["cache_write"] * w.write),
            "output": round(parts["output"] * w.output),
        },
        "weighted_per_prompt": round(weighted / len(tr.prompts)) if tr.prompts else None,
        "carried_over_upper_bound": carried_over(calls, tr.prompts[1:], w),
        "idle_gaps": gaps,
        "idle_avoidable_weighted": round(sum(g["avoidable_weighted"] for g in gaps)),
    }
    if window:
        stats["share_calls_above_window"] = sum(1 for c in ctx if c > window) / len(ctx)
    if boundaries:
        stats["carried_over_at_boundaries"] = carried_over(calls, boundaries, w)
    return stats


def main_sessions(root: Path) -> list[Path]:
    return sorted(p for p in root.glob("*/*.jsonl") if p.is_file())


def subagent_runs(root: Path) -> list[Path]:
    return sorted(root.glob("*/*/subagents/agent-*.jsonl"))


def agent_type(run: Path) -> str:
    meta = run.with_name(run.stem + ".meta.json")
    try:
        return json.loads(meta.read_text(encoding="utf-8")).get("agentType") or "?"
    except (OSError, ValueError):
        return "?"


def _k(n: float | int | None) -> str:
    if n is None:
        return "-"
    return f"{n / 1e6:.2f}M" if abs(n) >= 1e6 else f"{n / 1e3:.1f}K"


def _pct(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1) + 0.5))]


def report_sessions(root: Path, w: Weights, ttl: float, window: int | None, since: str | None) -> list[dict]:
    rows = []
    for path in main_sessions(root):
        stats = session_stats(load_transcript(path), w, ttl, window)
        if not stats or (since and stats["start"][:10] < since):
            continue
        stats["project"] = path.parent.name
        stats["session"] = path.stem
        rows.append(stats)
    return sorted(rows, key=lambda r: r["start"])


def report_subagents(root: Path, w: Weights, since: str | None) -> list[dict]:
    rows = []
    for run in subagent_runs(root):
        tr = load_transcript(run)
        if not tr.calls or (since and tr.calls[0].ts[:10] < since):
            continue
        rows.append({
            "project": run.parents[2].name, "run": run.stem, "agent_type": agent_type(run),
            "start": tr.calls[0].ts, "models": sorted({c.model for c in tr.calls if c.model}),
            "calls": len(tr.calls), "edits": tr.edits, "first_context": tr.calls[0].context,
            "peak_context": max(c.context for c in tr.calls),
            "raw_input_side": sum(c.context for c in tr.calls),
            "weighted": round(sum(c.weighted(w) for c in tr.calls)),
        })
    return sorted(rows, key=lambda r: r["start"])


def print_sessions(rows: list[dict], window: int | None) -> None:
    print(f"{'start':16} {'project':32} {'calls':>5} {'prmt':>4} {'edits':>5} {'first':>7} {'median':>7} "
          f"{'peak':>7} {'growth':>7} {'raw_in':>8} {'weight':>8} {'carry%':>6} {'idle':>4} {'idle_av':>8} model")
    for r in rows:
        print(f"{r['start'][:16]:16} {r['project'][-32:]:32} {r['calls']:5d} {r['prompts']:4d} {r['edits']:5d} "
              f"{_k(r['first_context']):>7} {_k(r['median_context']):>7} {_k(r['peak_context']):>7} "
              f"{_k(r['peak_growth']):>7} {_k(r['raw_input_side']):>8} {_k(r['weighted']):>8} "
              f"{r['carried_over_upper_bound']['share_raw'] * 100:5.0f}% {len(r['idle_gaps']):4d} "
              f"{_k(r['idle_avoidable_weighted']):>8} {','.join(m.replace('claude-', '') for m in r['models'])}")
    if not rows:
        return
    peaks = [r["peak_context"] for r in rows]
    growth = [r["peak_growth"] for r in rows]
    firsts = [r["first_context"] for r in rows]
    print(f"\nsessions={len(rows)}  "
          f"first p50={_k(_pct(firsts, .5))}  peak p50={_k(_pct(peaks, .5))} p90={_k(_pct(peaks, .9))} "
          f"max={_k(max(peaks))}  growth p50={_k(_pct(growth, .5))} p90={_k(_pct(growth, .9))}")
    total_w = sum(r["weighted"] for r in rows)
    idle_w = sum(r["idle_avoidable_weighted"] for r in rows)
    print(f"weighted total={_k(total_w)}  idle-gap avoidable={_k(idle_w)} "
          f"({idle_w / total_w * 100 if total_w else 0:.1f}%)  "
          f"sessions with idle gaps={sum(1 for r in rows if r['idle_gaps'])}  "
          f"compactions={sum(r['compactions'] for r in rows)}")
    # Whole-session cost of sessions that edit a lot; not the cost caused by the edits.
    for floor in EDIT_BUCKETS:
        hit = [r for r in rows if r["edits"] >= floor]
        hit_w = sum(r["weighted"] for r in hit)
        print(f"edits>={floor}: sessions={len(hit)}  weighted={_k(hit_w)} "
              f"({hit_w / total_w * 100 if total_w else 0:.0f}%)  "
              f"peak p50={_k(_pct([r['peak_context'] for r in hit], .5)) if hit else '-'}")
    if window:
        above = [r for r in rows if r["peak_context"] > window]
        print(f"sessions peaking above window {_k(window)}: {len(above)}")


def print_detail(s: dict) -> None:
    print(f"calls={s['calls']} prompts={s['prompts']} edits={s['edits']} compactions={s['compactions']} "
          f"models={','.join(s['models'])}")
    print(f"context first={_k(s['first_context'])} median={_k(s['median_context'])} "
          f"peak={_k(s['peak_context'])} growth={_k(s['peak_growth'])}")
    raw = s["raw"]
    print(f"raw input={raw['input']} cache_write={raw['cache_write']} cache_read={raw['cache_read']} "
          f"output={raw['output']} (input side {_k(s['raw_input_side'])})")
    wp = s["weighted_parts"]
    print(f"weighted={_k(s['weighted'])} read={_k(wp['cache_read'])} write={_k(wp['cache_write'])} "
          f"output={_k(wp['output'])} per_prompt={_k(s['weighted_per_prompt'])}")
    for key in ("carried_over_upper_bound", "carried_over_at_boundaries"):
        if key in s:
            c = s[key]
            print(f"{key}: resets={c['resets']} raw_saved={_k(c['raw_saved'])} "
                  f"({c['share_raw'] * 100:.1f}% of input side) net_weighted_saved={_k(c['net_weighted_saved'])}")
    for g in s["idle_gaps"]:
        print(f"idle gap {g['from'][:19]} -> {g['to'][:19]} {g['hours']}h cache_write={_k(g['cache_write'])} "
              f"avoidable_weighted={_k(g['avoidable_weighted'])}")
    if "share_calls_above_window" in s:
        print(f"calls above window: {s['share_calls_above_window'] * 100:.1f}%")


def print_subagents(rows: list[dict]) -> None:
    print(f"{'start':16} {'agent_type':22} {'calls':>5} {'edits':>5} {'first':>7} {'peak':>7} "
          f"{'raw_in':>8} {'weight':>8} model")
    for r in rows:
        print(f"{r['start'][:16]:16} {r['agent_type'][:22]:22} {r['calls']:5d} {r['edits']:5d} "
              f"{_k(r['first_context']):>7} "
              f"{_k(r['peak_context']):>7} {_k(r['raw_input_side']):>8} {_k(r['weighted']):>8} "
              f"{','.join(m.replace('claude-', '') for m in r['models'])}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="projects directory (default: ~/.claude/projects)")
    p.add_argument("--session", type=Path, help="report one transcript in detail")
    p.add_argument("--boundary", action="append", default=[], help="ISO timestamp of a task boundary (repeatable)")
    p.add_argument("--subagents", action="store_true", help="report subagent runs instead of main sessions")
    p.add_argument("--since", help="only sessions/runs starting on or after YYYY-MM-DD")
    p.add_argument("--ttl-minutes", type=float, default=60.0, help="cache TTL for idle-gap detection (default 60)")
    p.add_argument("--window", type=int, help="compaction window to test, in tokens (e.g. 250000)")
    p.add_argument("--read-weight", type=float, default=Weights.read)
    p.add_argument("--write-weight", type=float, default=Weights.write)
    p.add_argument("--output-weight", type=float, default=Weights.output)
    p.add_argument("--json", action="store_true", help="print JSON instead of tables")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    w = Weights(args.read_weight, args.write_weight, args.output_weight)
    if args.session:
        stats = session_stats(load_transcript(args.session), w, args.ttl_minutes, args.window, args.boundary)
        if not stats:
            print("no assistant usage records found", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(stats, indent=2))
        else:
            print_detail(stats)
        return 0
    if args.subagents:
        rows = report_subagents(args.root, w, args.since)
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print_subagents(rows)
        return 0
    rows = report_sessions(args.root, w, args.ttl_minutes, args.window, args.since)
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print_sessions(rows, args.window)
    return 0


if __name__ == "__main__":
    sys.exit(main())
