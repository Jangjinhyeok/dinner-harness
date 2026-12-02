"""context_nudge hook, context_usage library and context status line (ADR-0028 D2)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HOOKS))
from lib import context_usage  # noqa: E402
from handlers import context_nudge  # noqa: E402
sys.path.insert(0, str(_HOOKS / "statusline"))
import context_status  # noqa: E402

_TEMPLATE = _HOOKS.parent / "settings.json.template"
SECRET = "TRANSCRIPT-CONTENT-MUST-NOT-LEAK"


def _assistant(ctx_write, ctx_read=0, ts="2026-12-02T00:00:00Z", mid="m"):
    return {"type": "assistant", "timestamp": ts, "message": {
        "id": mid, "role": "assistant", "content": [{"type": "text", "text": SECRET}],
        "usage": {"input_tokens": 0, "cache_creation_input_tokens": ctx_write,
                  "cache_read_input_tokens": ctx_read, "output_tokens": 7}}}


def _user(text=SECRET):
    return {"type": "user", "message": {"role": "user", "content": text}}


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, records, name="t.jsonl", raw_lines=()):
        path = self.dir / name
        lines = [json.dumps(r, ensure_ascii=False) for r in records] + list(raw_lines)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    # --- library -------------------------------------------------------------
    def test_last_and_first_usage(self):
        path = self.write([_user(), _assistant(100_000, ts="2026-12-02T01:00:00Z"),
                           _user(), _assistant(5_000, 200_000, ts="2026-12-02T02:00:00Z")])
        last = context_usage.last_usage(path)
        self.assertEqual((last.status, last.context, last.timestamp), ("ok", 205_000, "2026-12-02T02:00:00Z"))
        self.assertEqual(context_usage.first_usage(path), 100_000)

    def test_usage_found_behind_blob_larger_than_a_chunk(self):
        blob = json.dumps({"type": "user", "message": {"content": "x" * (600 * 1024)}})
        path = self.write([_assistant(90_000)], raw_lines=[blob])
        self.assertEqual(context_usage.last_usage(path).context, 90_000)

    def test_cap_no_usage_unreadable_and_compaction(self):
        blob = json.dumps({"type": "user", "message": {"content": "x" * (600 * 1024)}})
        path = self.write([_assistant(90_000)], raw_lines=[blob])
        self.assertEqual(context_usage.last_usage(path, cap_bytes=300 * 1024).status, "cap")
        self.assertEqual(context_usage.last_usage(self.write([_user()], "u.jsonl")).status, "no_usage")
        self.assertEqual(context_usage.last_usage(str(self.dir / "missing.jsonl")).status, "unreadable")
        compacted = self.write([_assistant(300_000), {"type": "system", "subtype": "compact_boundary"}], "c.jsonl")
        self.assertEqual(context_usage.last_usage(compacted).status, "compacted")

    def test_zero_usage_entries_are_skipped_at_both_ends(self):
        zero = _assistant(0, mid="z0")
        path = self.write([zero, _assistant(120_000, mid="m1"), _assistant(130_000, mid="m2"),
                           _assistant(0, mid="z1")])
        self.assertEqual(context_usage.first_usage(path), 120_000)
        self.assertEqual(context_usage.last_usage(path).context, 130_000)
        message, fields = context_nudge.evaluate(path)
        self.assertEqual((message, fields["growth"]), ("", 10_000))

    def test_crlf_partial_last_line_and_usage_after_boundary(self):
        lines = [json.dumps(r) for r in (_assistant(100_000), {"type": "system", "subtype": "compact_boundary"},
                                         _assistant(40_000, mid="m2"))]
        path = self.dir / "crlf.jsonl"
        # CRLF endings and a truncated final line (a write in progress)
        path.write_bytes(("\r\n".join(lines) + '\r\n{"type": "assistant", "message": {"usa').encode("utf-8"))
        last = context_usage.last_usage(path)
        self.assertEqual((last.status, last.context), ("ok", 40_000))
        self.assertEqual(context_usage.first_usage(path), 100_000)

    def test_env_int_accepts_suffixes_and_rejects_garbage(self):
        with mock.patch.dict(os.environ, {"X": "250k", "Y": "1M", "Z": "abc", "W": "-5",
                                          "I": "inf", "E": "1e999"}):
            self.assertEqual(context_usage.env_int("X", 1), 250_000)
            self.assertEqual(context_usage.env_int("Y", 1), 1_000_000)
            self.assertEqual(context_usage.env_int("Z", 7), 7)
            self.assertEqual(context_usage.env_int("W", 7), 7)
            self.assertEqual(context_usage.env_int("I", 7), 7)
            self.assertEqual(context_usage.env_int("E", 7), 7)
            self.assertEqual(context_usage.env_int("UNSET_FOR_TEST", 9), 9)

    # --- hook ----------------------------------------------------------------
    def test_evaluate_thresholds_on_growth(self):
        cases = [(219_000, "below", None), (220_000, "nudge", "soft"), (250_000, "nudge", "hard")]
        for last_ctx, decision, level in cases:
            with self.subTest(last_ctx=last_ctx):
                path = self.write([_assistant(100_000), _assistant(last_ctx, mid="m2")], f"g{last_ctx}.jsonl")
                message, fields = context_nudge.evaluate(path)
                self.assertEqual(fields["decision"], decision)
                self.assertEqual(fields.get("level"), level)
                self.assertEqual(bool(message), decision == "nudge")
                self.assertNotIn(SECRET, message)
                if level == "hard":
                    self.assertIn("/compact", message)
                if level == "soft":
                    self.assertNotIn("/compact", message)

    def test_evaluate_misses_are_silent(self):
        self.assertEqual(context_nudge.evaluate(None), ("", {"decision": "miss", "cause": "no_transcript_path"}))
        compacted = self.write([_assistant(100_000), _assistant(400_000, mid="m2"),
                                {"type": "system", "subtype": "compact_boundary"}], "c.jsonl")
        message, fields = context_nudge.evaluate(compacted)
        self.assertEqual((message, fields["decision"], fields["cause"]), ("", "skip", "compacted"))

    def test_thresholds_from_env(self):
        with mock.patch.dict(os.environ, {"CONTEXT_NUDGE_SOFT": "50k", "CONTEXT_NUDGE_HARD": "10k"}):
            self.assertEqual(context_nudge.thresholds(), (50_000, 50_000))

    def test_hook_process_prints_nudge_and_never_blocks(self):
        path = self.write([_assistant(100_000), _assistant(260_000, mid="m2")])
        handler = _HOOKS / "handlers" / "context_nudge.py"
        env = dict(os.environ, USERPROFILE=str(self.dir), HOME=str(self.dir))
        run = subprocess.run([sys.executable, str(handler)], input=json.dumps(
            {"prompt": "x", "transcript_path": path, "session_id": "s"}).encode("utf-8"),
            capture_output=True, env=env, timeout=30)
        self.assertEqual(run.returncode, 0)
        out = run.stdout.decode("utf-8")
        self.assertIn("[context]", out)
        self.assertNotIn(SECRET, out)
        bad = subprocess.run([sys.executable, str(handler)], input=b"{not json", capture_output=True,
                             env=env, timeout=30)
        self.assertEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, b"")

    def test_template_registers_hook_and_compact_window(self):
        template = json.loads(_TEMPLATE.read_text(encoding="utf-8"))
        commands = [h["command"] for group in template["hooks"]["UserPromptSubmit"] for h in group["hooks"]]
        self.assertIn("<CLAUDE_HOME>/hooks/launchers/route_nudge.cmd", commands)
        self.assertIn("<CLAUDE_HOME>/hooks/launchers/context_nudge.cmd", commands)
        self.assertEqual(template["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "300000")
        # Compaction fires ~33K below the window; HARD growth on a ~97K start must stay reachable.
        self.assertLess(97_000 + context_nudge.DEFAULT_HARD, 300_000 - 33_000)
        self.assertNotIn("statusLine", template)

    # --- status line ---------------------------------------------------------
    def test_status_line_uses_live_usage_growth_window_and_idle_marker(self):
        path = self.write([_assistant(100_000, ts="2026-12-02T00:00:00Z"),
                           _assistant(180_000, ts="2026-12-02T01:00:00Z", mid="m2")])
        data = {"transcript_path": path, "context_window": {"current_usage": {
            "input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 190_000}}}
        recent = datetime(2026, 12, 2, 1, 30, tzinfo=timezone.utc)
        later = datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000"}):
            line = context_status.render(data, now=recent)
            self.assertEqual(line, "ctx 190K (+90K) · window 300K")
            self.assertIn("cache 만료(3h)", context_status.render(data, now=later))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
            fallback = context_status.render({"transcript_path": path}, now=recent)
            self.assertEqual(fallback, "ctx 180K (+80K)")
        self.assertEqual(context_status.render({}), "ctx -")

    def test_status_line_process_always_prints(self):
        script = _HOOKS / "statusline" / "context_status.py"
        for stdin in (b"{not json", b"", json.dumps({"transcript_path": str(self.dir / "none")}).encode()):
            with self.subTest(stdin=stdin[:10]):
                run = subprocess.run([sys.executable, str(script)], input=stdin, capture_output=True, timeout=30)
                self.assertEqual(run.returncode, 0)
                self.assertTrue(run.stdout.strip())


if __name__ == "__main__":
    unittest.main()
