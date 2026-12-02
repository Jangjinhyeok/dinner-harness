"""Offline contracts for token_report.py (ADR-0028 D0)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import token_report as tr

SECRET = "PROMPT-CONTENT-MUST-NOT-LEAK"


def _assistant(mid, ts, inp=0, write=0, read=0, out=0, model="claude-fable-5-2"):
    return {"type": "assistant", "timestamp": ts, "message": {
        "id": mid, "model": model, "content": [{"type": "text", "text": SECRET}],
        "usage": {"input_tokens": inp, "cache_creation_input_tokens": write,
                  "cache_read_input_tokens": read, "output_tokens": out}}}


def _tools(mid, ts, *calls, **usage):
    """Assistant record whose content is tool_use blocks given as (id, name) pairs."""
    rec = _assistant(mid, ts, **usage)
    rec["message"]["content"] = [
        {"type": "tool_use", "id": tid, "name": name, "input": {"content": SECRET}} for tid, name in calls]
    return rec


def _user(ts, text, **extra):
    rec = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}
    rec.update(extra)
    return rec


def _write(path, records, garbage=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r) for r in records]
    if garbage:
        lines.insert(1, "{not json")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


SESSION = [
    _user("2026-12-01T00:00:00Z", f"first task {SECRET}"),
    _assistant("m1", "2026-12-01T00:00:01Z", inp=2, write=100, read=0, out=10),
    # streamed duplicate of m1: latest usage wins
    _assistant("m1", "2026-12-01T00:00:02Z", inp=2, write=100, read=0, out=20),
    _user("2026-12-01T00:00:03Z", [{"type": "tool_result", "content": SECRET}]),
    _assistant("m2", "2026-12-01T00:00:04Z", inp=0, write=50, read=100, out=5),
    _user("2026-12-01T00:00:05Z", "<system-reminder>injected</system-reminder>"),
    _user("2026-12-01T00:00:06Z", "Base directory for this skill: x"),
    _user("2026-12-01T00:00:07Z", "sidechain prompt", isSidechain=True),
    {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-01T00:00:08Z"},
    _user("2026-12-01T00:10:00Z", [{"type": "text", "text": "second task"}]),
    _assistant("m3", "2026-12-01T00:10:01Z", inp=0, write=20, read=150, out=5),
    # 2-hour idle gap, cache re-written
    _assistant("m4", "2026-12-01T02:10:01Z", inp=0, write=180, read=0, out=5),
]


class TokenReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.session = self.root / "proj-a" / "s1.jsonl"
        _write(self.session, SESSION, garbage=True)
        self.w = tr.Weights()

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_dedupes_calls_and_filters_prompts(self):
        t = tr.load_transcript(self.session)
        self.assertEqual([c.context for c in t.calls], [102, 150, 170, 180])
        self.assertEqual(t.calls[0].output, 20)
        self.assertEqual(t.prompts, ["2026-12-01T00:00:00Z", "2026-12-01T00:10:00Z"])
        self.assertEqual(t.compactions, 1)

    def test_session_stats_raw_and_weighted(self):
        s = tr.session_stats(tr.load_transcript(self.session), self.w, 60, window=160)
        self.assertEqual(s["first_context"], 102)
        self.assertEqual(s["peak_context"], 180)
        self.assertEqual(s["peak_growth"], 78)
        self.assertEqual(s["raw_input_side"], 602)
        self.assertEqual(s["raw"], {"input": 2, "cache_write": 350, "cache_read": 250, "output": 35})
        # 2 + 350*2 + 250*0.1 + 35*5
        self.assertEqual(s["weighted"], 902)
        self.assertEqual(s["share_calls_above_window"], 0.5)

    def test_carried_over_math(self):
        calls = tr.load_transcript(self.session).calls
        c = tr.carried_over(calls, ["2026-12-01T00:10:00Z"], self.w)
        # reset at m3: m3 -> 102 + 0, m4 -> 102 + 10; saved = (170+180) - (102+112)
        self.assertEqual(c["resets"], 1)
        self.assertEqual(c["raw_saved"], 136)
        self.assertAlmostEqual(c["net_weighted_saved"], 136 * 0.1 - 102 * 2.0)
        # a boundary before the first call is not a reset
        self.assertEqual(tr.carried_over(calls, ["2026-11-30T00:00:00Z"], self.w)["resets"], 0)
        self.assertEqual(tr.carried_over([], ["2026-12-01T00:10:00Z"], self.w)["raw_saved"], 0)

    def test_idle_gap_detection(self):
        gaps = tr.idle_gaps(tr.load_transcript(self.session).calls, 60, self.w)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["cache_write"], 180)
        self.assertEqual(gaps[0]["avoidable_weighted"], (180 - 102) * 2.0)
        self.assertEqual(tr.idle_gaps(tr.load_transcript(self.session).calls, 180, self.w), [])

    def test_subagent_runs_use_meta_agent_type(self):
        run = self.root / "proj-a" / "s1" / "subagents" / "agent-x.jsonl"
        _write(run, [_assistant("a1", "2026-12-01T01:00:00Z", write=30, out=3, model="claude-opus-5-5")])
        run.with_name("agent-x.meta.json").write_text(json.dumps({"agentType": "code-reviewer"}), encoding="utf-8")
        rows = tr.report_subagents(self.root, self.w, None)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["agent_type"], "code-reviewer")
        self.assertEqual(rows[0]["models"], ["claude-opus-5-5"])
        # subagent files are not main sessions
        self.assertEqual(tr.main_sessions(self.root), [self.session])

    def test_cli_outputs_never_contain_message_content(self):
        run = self.root / "proj-a" / "s1" / "subagents" / "agent-x.jsonl"
        _write(run, [_assistant("a1", "2026-12-01T01:00:00Z", write=30)])
        for argv in ([], ["--json"], ["--subagents"], ["--session", str(self.session), "--window", "160"],
                     ["--session", str(self.session), "--json", "--boundary", "2026-12-01T00:10:00Z"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = tr.main(["--root", str(self.root), *argv])
            self.assertEqual(code, 0, argv)
            self.assertNotIn(SECRET, buf.getvalue(), argv)
            self.assertTrue(buf.getvalue().strip(), argv)

    def test_edits_count_edit_tools_once_per_tool_use_id(self):
        self.assertEqual(tr.load_transcript(self.session).edits, 0)
        path = self.root / "proj-e" / "e1.jsonl"
        _write(path, [
            _user("2026-12-01T00:00:00Z", "edit things"),
            _tools("m1", "2026-12-01T00:00:01Z", ("t1", "Edit"), ("t2", "Bash"), write=10),
            # the same line written twice: t1 must not count again
            _tools("m1", "2026-12-01T00:00:01Z", ("t1", "Edit"), ("t2", "Bash"), write=10),
            _tools("m2", "2026-12-01T00:00:02Z", ("t3", "Write"), ("t4", "NotebookEdit"), ("t5", "Read"), read=10),
        ])
        t = tr.load_transcript(path)
        self.assertEqual(t.edits, 3)
        self.assertEqual(len(t.calls), 2)
        self.assertEqual(tr.session_stats(t, self.w, 60, None)["edits"], 3)

    def test_edits_in_subagent_rows_and_session_summary(self):
        run = self.root / "proj-a" / "s1" / "subagents" / "agent-x.jsonl"
        _write(run, [_tools("a1", "2026-12-01T01:00:00Z", ("t1", "Edit"), ("t2", "Edit"), write=30)])
        self.assertEqual(tr.report_subagents(self.root, self.w, None)[0]["edits"], 2)
        busy = self.root / "proj-e" / "e2.jsonl"
        _write(busy, [_tools("m1", "2026-12-01T00:00:01Z", *[(f"t{i}", "Edit") for i in range(20)], write=100)])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(tr.main(["--root", str(self.root)]), 0)
        out = buf.getvalue()
        self.assertIn("edits>=20: sessions=1 ", out)
        self.assertIn("edits>=50: sessions=0 ", out)
        self.assertNotIn(SECRET, out)

    def test_since_filter_and_empty_session(self):
        _write(self.root / "proj-b" / "empty.jsonl", [_user("2026-12-01T00:00:00Z", "no reply")])
        rows = tr.report_sessions(self.root, self.w, 60, None, since="2026-12-02")
        self.assertEqual(rows, [])
        rows = tr.report_sessions(self.root, self.w, 60, None, since=None)
        self.assertEqual([r["session"] for r in rows], ["s1"])


if __name__ == "__main__":
    unittest.main()
