"""Orchestrator tests — stdlib unittest, fully offline (mock backend + the real
hook handlers as the safety net). Run from the repo root:

    py -3 -m unittest discover -s orchestrator/tests
"""
from __future__ import annotations

import json
import io
from datetime import datetime, timezone
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from adapters import claude as claude_adapter
from adapters import codex as codex_adapter
import check
import orchestrate
import refresh
from orchestrator import bus
from orchestrator import routing
from orchestrator.config import Config
from orchestrator.controller import (
    AutoApprove,
    Orchestrator,
    _TIER_RULE,
    design_prompt,
    build_prompt,
    review_prompt,
    verdict_recovery_prompt,
    collect_changeset,
    compute_has_high,
    enforce_tier_gates,
    BUILT,
    CHALLENGED,
    DONE,
    BLOCKED,
    HELD,
)
from orchestrator import receipt
from orchestrator.receipt import BuildAudit
from orchestrator import safety
from orchestrator import vendors
from orchestrator.vendors import (
    ROLE_BUILDER,
    Backend,
    MockBackend,
    Scenario,
    Turn,
    default_low_scenario,
)
from orchestrator.safety import Change
_HOOKS_ROOT = Path(__file__).resolve().parents[2] / "assets" / "claude" / "hooks"
if str(_HOOKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_HOOKS_ROOT))
from handlers import route_nudge  # noqa: E402

# Pin tempfile.tempdir to the OS-reported temp dir directly, bypassing
# tempfile's own candidate-search fallback. Under some sandboxed test runs,
# deleting files in the real OS temp dir raises PermissionError while creating
# them still succeeds; CPython's _get_default_tempdir() treats that pattern as
# "try the next candidate" and can fall all the way through to os.getcwd() —
# silently redirecting every TemporaryDirectory()/mkdtemp() call in this suite
# into the repo working tree instead of the OS temp folder.
_os_tempdir = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")
if _os_tempdir:
    tempfile.tempdir = _os_tempdir


_GIT_ISOLATION = {
    # The controller shells out to git itself, so isolation has to live in the
    # PROCESS environment — passing -c to the test's own git calls would not
    # reach it. Without this the suite reads the developer's git config: a
    # global core.excludesFile hides the Builder's writes from `git status`
    # (2 FAIL + 4 ERROR, and the net silently stops seeing changes), and
    # commit.gpgsign turns every _git_commit_all into a CalledProcessError.
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
_SAVED_ENV: dict = {}
_BACKEND_GUARDS = [
    mock.patch(target, side_effect=AssertionError("offline tests must explicitly mock real backend creation"))
    for target in ("orchestrator.controller.make_backend", "orchestrate.make_backend")
]


def _policy_profile(role, preset="claude_only"):
    return routing.resolve_profile(routing.load_routing_config(routing.default_routing_path()), preset, role)


def _challenge_binding(cfg):
    policy = routing.load_routing_config(routing.default_routing_path())
    preset = cfg.routing_preset or routing.active_preset_name(policy)
    return dict(task_id=receipt.task_identity(Path(cfg.repo), cfg.handoff_name, cfg.task_id),
                policy_hash=routing.policy_digest(policy, preset))


def setUpModule():
    for guard in _BACKEND_GUARDS:
        guard.start()
    for k, v in _GIT_ISOLATION.items():
        _SAVED_ENV[k] = os.environ.get(k)
        os.environ[k] = v


def tearDownModule():
    for guard in reversed(_BACKEND_GUARDS):
        guard.stop()
    for k, old in _SAVED_ENV.items():
        if old is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = old


class TestVendorRunner(unittest.TestCase):
    @mock.patch("orchestrator.vendors._run")
    def test_claude_backend_passes_prompt_via_stdin(self, run_mock: mock.Mock):
        prompt = "prompt must not be passed as argv"

        vendors.ClaudeBackend().invoke(ROLE_BUILDER, prompt, Config())

        argv, _ = run_mock.call_args.args
        self.assertNotIn(prompt, argv)
        self.assertEqual(run_mock.call_args.kwargs["stdin_text"], prompt)
        self.assertIn("-p", argv)
        self.assertIn("--output-format", argv)
        self.assertEqual(argv[argv.index("--output-format") + 1], "text")

    @mock.patch("orchestrator.vendors._run", return_value=Turn())
    def test_codex_builder_requests_windows_workspace_sandbox_without_legacy_flag(self, run_mock: mock.Mock):
        with mock.patch.object(vendors.sys, "platform", "win32"):
            vendors.CodexBackend().invoke(ROLE_BUILDER, "prompt", Config())

        argv, _ = run_mock.call_args.args
        self.assertEqual(argv[argv.index("--sandbox") + 1], "workspace-write")
        self.assertNotIn("--enable", argv)
        self.assertNotIn("experimental_windows_sandbox", argv)

    @mock.patch("orchestrator.vendors._run")
    def test_claude_backend_passes_builder_effort(self, run_mock: mock.Mock):
        vendors.ClaudeBackend().invoke(
            ROLE_BUILDER, "prompt", Config(builder_effort="high")
        )

        argv, _ = run_mock.call_args.args
        self.assertEqual(argv[argv.index("--effort") + 1], "high")

    @mock.patch("orchestrator.vendors._run")
    def test_claude_backend_omits_default_builder_effort(self, run_mock: mock.Mock):
        vendors.ClaudeBackend().invoke(ROLE_BUILDER, "prompt", Config())

        argv, _ = run_mock.call_args.args
        self.assertNotIn("--effort", argv)

    @mock.patch("orchestrator.vendors._run")
    def test_claude_challenger_runs_in_plan_permission_mode(self, run_mock: mock.Mock):
        vendors.ClaudeBackend().invoke(vendors.ROLE_CHALLENGER, "prompt", Config())

        argv, _ = run_mock.call_args.args
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "plan")
        self.assertNotIn("env", run_mock.call_args.kwargs)

    @mock.patch("orchestrator.vendors._run", return_value=Turn())
    def test_codex_backend_passes_builder_effort(self, run_mock: mock.Mock):
        vendors.CodexBackend().invoke(
            ROLE_BUILDER, "prompt", Config(builder_effort="medium")
        )

        argv, _ = run_mock.call_args.args
        effort_index = argv.index("-c")
        self.assertEqual(argv[effort_index + 1], "model_reasoning_effort=medium")

    def test_config_rejects_invalid_builder_effort(self):
        problems = Config(builder_effort="bogus").validate()

        self.assertTrue(any("builder_effort" in problem for problem in problems))

    def test_config_accepts_empty_builder_effort(self):
        problems = Config(builder_effort="").validate()

        self.assertFalse(any("effort" in problem for problem in problems))

    def test_codex_sandbox_request_is_not_claimed_as_runtime_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = Config(audit_dir=Path(directory))
            with mock.patch("orchestrator.vendors._run", return_value=Turn()):
                vendors.CodexBackend().invoke(ROLE_BUILDER, "prompt", cfg)
            markers = list(cfg.audit_dir.glob("watch-builder-*.json"))
            self.assertEqual(len(markers), 1)
            record = json.loads(markers[0].read_text(encoding="utf-8"))
            self.assertEqual(record["sandbox_requested"], "workspace-write")
            self.assertEqual(record["sandbox_verified"], "not_run")

    def test_codex_read_only_roles_never_request_write_sandbox(self):
        for role in (vendors.ROLE_CHALLENGER, vendors.ROLE_REVIEWER, vendors.ROLE_RECOVERY):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                with mock.patch("orchestrator.vendors._run", return_value=Turn()) as runner:
                    vendors.CodexBackend().invoke(role, "prompt", Config(audit_dir=Path(directory)))
                argv = runner.call_args.args[0]
                self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")

    def test_codex_uses_json_events_without_natural_language_header_checker(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("orchestrator.vendors._run", return_value=Turn()) as runner:
                vendors.CodexBackend().invoke(ROLE_BUILDER, "prompt", Config(audit_dir=Path(directory)))
        self.assertTrue(runner.call_args.kwargs["json_events"])
        self.assertNotIn("abort_check", runner.call_args.kwargs)
        self.assertIn("--json", runner.call_args.args[0])

    def test_stdin_text_reaches_the_child_and_is_captured(self):
        stdin_text = "prompt delivered through stdin\n"
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            turn = vendors._run(
                [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
                Config(),
                stdin_text=stdin_text,
            )
        self.assertEqual(turn.error, "")
        self.assertEqual(turn.text, stdin_text)

    def test_stdin_text_bypasses_the_windows_command_line_limit(self):
        stdin_text = "x" * 20_000 + "\nSTDIN_BYPASS_OK\n"
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            turn = vendors._run(
                [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
                Config(),
                stdin_text=stdin_text,
            )
        self.assertEqual(turn.error, "")
        self.assertEqual(turn.text, stdin_text)

    def test_child_output_is_streamed_and_captured(self):
        # The old subprocess.run(capture_output=True) held every progress line
        # until the CLI exited. Keep stdout for Claude RESULT parsing while also
        # showing both streams to the operator during a long Builder turn.
        script = (
            "import sys; "
            "print('builder progress', flush=True); "
            "print('builder warning', file=sys.stderr, flush=True)"
        )
        with mock.patch("sys.stdout", new_callable=io.StringIO) as stdout, \
             mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            turn = vendors._run([sys.executable, "-c", script], Config())
        self.assertEqual(turn.error, "")
        self.assertEqual(turn.text, "builder progress\n")
        self.assertIn("builder progress", stdout.getvalue())
        self.assertIn("builder warning", stderr.getvalue())

    def test_timeout_kills_the_child_and_names_the_configured_budget(self):
        # A timeout must terminate the child (rather than leave Codex behind)
        # and the operator needs the actual CLI-configured budget to distinguish
        # it from a policy block. The current salvage is the surviving worktree,
        # not treating a still-running process as a successful Builder turn.
        cfg = Config(timeout_s=0.05)
        turn = vendors._run([sys.executable, "-c", "import time; time.sleep(5)"], cfg)
        self.assertIn("timed out after 0.05s", turn.error)

    def test_cli_passes_timeout_to_config_and_rejects_zero(self):
        # `--timeout-s` is the supported escape hatch for a productive CLI
        # process that has not exited. Without wiring it into Config, argparse
        # accepts the flag but the runner silently keeps the 1800-second budget.
        with mock.patch("sys.stdout", new_callable=io.StringIO), \
             mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            status = orchestrate.main([
                "run", "--goal", "demo", "--backend", "mock", "--yes",
                "--timeout-s", "0",
            ])
        self.assertEqual(status, 2)
        self.assertIn("timeout_s must be > 0", stderr.getvalue())


class TestBuildPrompt(unittest.TestCase):

    def test_tier_rule_contains_all_high_keywords(self):
        low = _TIER_RULE.lower()
        required = [
            "rpc", "replication", "net serialization", "bandwidth", "save",
            "migration", "schema", "security", "public api", "abi", "build",
            "packaging", "irreversible", "large blast radius",
            "two levels low/high", "compute has low/normal/high",
        ]
        for keyword in required:
            with self.subTest(keyword=keyword):
                self.assertIn(keyword, low)
        self.assertTrue(
            "back-compat" in low or "back compat" in low,
            "missing back-compat",
        )

    def test_design_prompt_separates_risk_compute_and_acceptance(self):
        prompt = design_prompt("plan a packet migration", "", 1)
        for marker in ("Risk / rationale / verification / acceptance conditions",
                       "risk=LOW|HIGH compute=LOW|NORMAL|HIGH",
                       "Planning completion is not implementation",
                       "REQUEST CHANGES fixes are not a re-review PASS"):
            self.assertIn(marker, prompt)

    def test_risk_medium_and_compute_normal_do_not_form_a_third_risk_level(self):
        for invalid in ("MEDIUM", "NORMAL", "bogus"):
            text = f"```tiers\ngate 1: risk={invalid} compute=LOW\n```\n"
            tiers, compute = bus.dispatch_gates(text)
            self.assertEqual(tiers, {"1": "HIGH"})
            self.assertEqual(bus.effective_compute(tiers, compute, "1"), "HIGH")
        text = "```tiers\ngate 1: risk=LOW compute=HIGH\n```\n"
        tiers, compute = bus.dispatch_gates(text)
        self.assertEqual(tiers, {"1": "LOW"})
        self.assertEqual(bus.effective_compute(tiers, compute, "1"), "HIGH")

    def test_high_gate_clause_requires_implementation_before_later_sign_off(self):
        prompt = build_prompt("# delegated spec\n", "HANDOFF_DELEGATE.md")
        self.assertIn("This invocation authorizes implementation", prompt)
        self.assertIn("HIGH acceptance and independent implementation review remain in the calling session", prompt)
        self.assertIn("after completing a HIGH gate", prompt)
        self.assertIn("Never implement later gates", prompt)

    def test_names_the_dispatched_handoff_and_ignores_stale_bus_artifacts(self):
        prompt = build_prompt("# delegated spec\n", "HANDOFF_DELEGATE.md")

        self.assertIn("--- HANDOFF_DELEGATE.md ---", prompt)
        self.assertNotIn("--- HANDOFF.md ---", prompt)
        self.assertIn("The controller renders RESULT.md; do not write that file", prompt)

    def test_clears_stale_result_before_the_builder_turn(self):
        class _ResultBus:
            def __init__(self):
                self.result_text = "stale report\n"

            def write_result(self, text):
                self.result_text = text

        result_bus = _ResultBus()

        class _ReadsResult(Backend):
            name = "reads-result"

            def __init__(self):
                self.before_turn = None

            def invoke(self, role, prompt, cfg):
                self.before_turn = result_bus.result_text
                return Turn(text=_CLEAN_VERDICT)

        backend = _ReadsResult()
        controller = Orchestrator(_cfg(Path.cwd()), backend, backend, AutoApprove(),
                                  log=lambda m: None)
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\nfeat.py\n```\n"
        with mock.patch.object(controller, "_pre_turn_checks", return_value=({}, None)), \
             mock.patch.object(controller, "_builder_changes", return_value=([], None)):
            _, _, _, blocked, _ = controller._build_and_gate(
                result_bus, handoff, {"1": bus.TIER_LOW}, cycle=1,
                handoff_name=bus.HANDOFF,
            )

        self.assertIsNone(blocked)
        self.assertEqual(backend.before_turn, "")

    def test_recovery_prompt_names_the_dispatched_handoff(self):
        prompt = verdict_recovery_prompt("# delegated spec\n", "HANDOFF_DELEGATE.md")

        self.assertIn("--- HANDOFF_DELEGATE.md ---", prompt)
        self.assertNotIn("--- HANDOFF.md ---", prompt)

    def test_review_prompt_uses_bus_module_labels(self):
        prompt = review_prompt("# spec\n", "# result\n")

        self.assertIn("--- HANDOFF.md ---", prompt)
        self.assertIn("--- RESULT.md ---", prompt)


class TestBuilderFirstGuard(unittest.TestCase):
    def test_template_grants_no_allow_rules_for_the_1cli_install(self):
        text = (Path(__file__).resolve().parents[2] / "assets" / "claude" /
                "settings.json.template").read_text(encoding="utf-8")
        template = json.loads(text)
        self.assertNotIn("allow", template["permissions"])
        self.assertNotIn("orchestrate.py", text)

    def test_claude_install_preserves_permission_rules_and_check_detects_missing_deny_rule(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            dest.mkdir()
            existing = {
                "skipWorkflowUsageWarning": True,
                "permissions": {
                    "allow": ["Bash(git status *)"],
                    "ask": ["Bash(npm publish *)"],
                    "deny": ["Bash(custom destructive *)"],
                    "additionalDirectories": ["C:/Tools"],
                },
            }
            (dest / "settings.json").write_text(
                json.dumps(existing), encoding="utf-8"
            )
            manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
            target = manifest["targets"]["claude"]
            vars_cfg = manifest["vars"]
            claude_adapter.install(root, target, vars_cfg, dest, "tester", dry_run=False)
            claude_adapter.install(root, target, vars_cfg, dest, "tester", dry_run=False)

            installed = json.loads((dest / "settings.json").read_text(encoding="utf-8"))
            permissions = installed["permissions"]
            owned_deny = "Bash(git clean -f*)"
            self.assertTrue(installed["skipWorkflowUsageWarning"])
            self.assertEqual(permissions["allow"], ["Bash(git status *)"])
            self.assertIn("Bash(npm publish *)", permissions["ask"])
            self.assertIn("Bash(custom destructive *)", permissions["deny"])
            self.assertEqual(permissions["deny"].count(owned_deny), 1)
            self.assertEqual(permissions["additionalDirectories"], ["C:/Tools"])

            present, problems, leftovers = check.check_install(
                "claude", live_root=dest, username="tester"
            )
            self.assertTrue(present)
            self.assertEqual(problems, [])
            self.assertEqual(leftovers, [])

            permissions["deny"].remove(owned_deny)
            (dest / "settings.json").write_text(json.dumps(installed), encoding="utf-8")
            present, problems, leftovers = check.check_install(
                "claude", live_root=dest, username="tester"
            )
            self.assertTrue(present)
            self.assertTrue(any("permissions.deny" in problem for problem in problems), problems)
            self.assertEqual(leftovers, [])

    def test_write_agents_raises_on_duplicate_stem(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src_root = root / "agents"
            (src_root / "sub1").mkdir(parents=True)
            (src_root / "sub2").mkdir(parents=True)
            (src_root / "sub1" / "dup.md").write_text("body\n", encoding="utf-8")
            (src_root / "sub2" / "dup.md").write_text("body\n", encoding="utf-8")
            dest_root = root / ".codex"
            with self.assertRaises(RuntimeError):
                codex_adapter._write_agents(root, dest_root, "agents", "agents", [], dry_run=True)

    def test_all_generated_agent_toml_files_parse(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        target = manifest["targets"]["codex"]
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".codex"
            codex_adapter.install(root, target, manifest["vars"], dest, "tester", dry_run=False)
            agent_files = sorted((dest / "agents").glob("*.toml"))
            self.assertTrue(agent_files)
            for f in agent_files:
                with self.subTest(file=f.name):
                    tomllib.loads(f.read_text(encoding="utf-8"))

    def test_codex_shared_agent_leftover_is_advisory(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        target = manifest["targets"]["codex"]
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".codex"
            codex_adapter.install(root, target, manifest["vars"], dest, "tester", dry_run=False)
            (dest / "agents" / "foo.toml").write_text("name = 'external'\n", encoding="utf-8")
            present, problems, leftovers = check.check_install(
                "codex", live_root=dest, username="tester"
            )
        self.assertTrue(present)
        self.assertEqual(problems, [])
        self.assertEqual(leftovers, [("agents/foo.toml", True)])

    def test_claude_owned_directory_leftover_remains_blocking(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        target = manifest["targets"]["claude"]
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            claude_adapter.install(root, target, manifest["vars"], dest, "tester", dry_run=False)
            (dest / "skills" / "foo.md").write_text("external\n", encoding="utf-8")
            present, problems, leftovers = check.check_install(
                "claude", live_root=dest, username="tester"
            )
        self.assertTrue(present)
        self.assertEqual(problems, [])
        self.assertEqual(leftovers, [("skills/foo.md", False)])

    def test_claude_vendor_synced_skills_are_not_leftovers(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        target = manifest["targets"]["claude"]
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            claude_adapter.install(root, target, manifest["vars"], dest, "tester", dry_run=False)
            synced = dest / "skills" / "synced" / "acct" / "pdf"
            synced.mkdir(parents=True)
            (synced / "SKILL.md").write_text("vendor\n", encoding="utf-8")
            (dest / "skills" / "synced-lookalike").mkdir()
            (dest / "skills" / "synced-lookalike" / "SKILL.md").write_text("x\n", encoding="utf-8")
            present, problems, leftovers = check.check_install(
                "claude", live_root=dest, username="tester"
            )
        self.assertTrue(present)
        self.assertEqual(problems, [])
        self.assertEqual(leftovers, [("skills/synced-lookalike/SKILL.md", False)])

    def test_claude_local_machine_env_rule_is_neither_installed_nor_a_leftover(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        target = manifest["targets"]["claude"]
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            claude_adapter.install(root, target, manifest["vars"], dest, "tester", dry_run=False)
            self.assertFalse((dest / "rules" / "machine-env.md").exists())
            self.assertTrue((dest / "templates" / "machine-env.example.md").is_file())
            local = dest / "rules" / "machine-env.md"
            local.write_text("local facts\n", encoding="utf-8")
            claude_adapter.install(root, target, manifest["vars"], dest, "tester", dry_run=False)
            self.assertEqual(local.read_text(encoding="utf-8"), "local facts\n")
            present, problems, leftovers = check.check_install(
                "claude", live_root=dest, username="tester"
            )
        self.assertTrue(present)
        self.assertEqual(problems, [])
        self.assertEqual(leftovers, [])

    def test_do_update_stamps_current_date(self):
        with tempfile.TemporaryDirectory() as d:
            claude_md = Path(d) / "CLAUDE.md"
            claude_md.write_text("hello\n", encoding="utf-8")
            curation = Path(d) / "curation.toml"
            with mock.patch.object(check, "CLAUDE_MD", claude_md), \
                 mock.patch.object(check, "CURATION", curation):
                check.do_update()
            text = curation.read_text(encoding="utf-8")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.assertIn(f'blessed_at = "{today}"', text)

    def test_advisory_leftovers_do_not_fail_the_cli(self):
        with mock.patch.object(
            check,
            "check_install",
            side_effect=[(True, [], [("agents/foo.toml", True)]), (True, [], [])],
        ), mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(check.main([]), 0)
        self.assertIn("ADVISORY LEFTOVERS", stdout.getvalue())
        self.assertIn("exit 0", stdout.getvalue())

    def test_owned_leftovers_fail_the_cli_and_require_manual_removal(self):
        with mock.patch.object(
            check,
            "check_install",
            side_effect=[(True, [], [("skills/foo.md", False)]), (True, [], [])],
        ), mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(check.main([]), 1)
        self.assertIn("LEFTOVERS", stdout.getvalue())
        self.assertIn("수동 삭제 필요", stdout.getvalue())
        self.assertNotIn("install.py --target claude", stdout.getvalue())

    def test_missing_install_root_skips_without_failure(self):
        with mock.patch.object(
            check,
            "check_install",
            side_effect=[(False, [], []), (False, [], [])],
        ), mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(check.main([]), 0)
        self.assertEqual(stdout.getvalue().count("— skip"), 2)

    def test_architect_documents_an_unpiped_absolute_dispatch_shape(self):
        root = Path(__file__).resolve().parents[2]
        reference = (root / "content/rules/two-cli-reference.md").read_text(encoding="utf-8")
        command = 'py -3 "<HARNESS_HOME>/orchestrate.py" build --repo "<REPO>" --backend real'
        self.assertIn(command, reference)
        text = (root / "content/roles/ROLE_ARCHITECT.md").read_text(encoding="utf-8")
        self.assertIn("two-cli-reference.md", text)
        for line in reference.splitlines():
            if line.startswith("py -3 "):
                self.assertNotIn("|", line)
                self.assertNotIn("&&", line)
        # The Claude 1-CLI install no longer documents a headless dispatch entrypoint.
        for rel in ("content/instructions/CLAUDE.md", "assets/claude/README.md"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertNotIn("orchestrate.py\" build", text)

    def test_reference_docs_are_wired_into_codex_but_not_claude_install_manifest(self):
        root = Path(__file__).resolve().parents[2]
        with (root / "harness.toml").open("rb") as f:
            manifest = tomllib.load(f)
        claude_copy_dests = {dest for _src, dest in manifest["targets"]["claude"]["copy"]}
        codex_copy_dests = {dest for _src, dest in manifest["targets"]["codex"]["copy"]}
        for rel in ("rules/two-cli-reference.md", "rules/routing-reference.md"):
            self.assertNotIn(rel, claude_copy_dests)
            self.assertIn(rel, codex_copy_dests)

    def test_claude_install_is_1cli_without_headless_infrastructure(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            claude_adapter.install(root, manifest["targets"]["claude"], manifest["vars"], dest,
                                   "tester", dry_run=False)
            for rel in ("orchestrate.py", "orchestrator", "routing.toml", "roles", "rules/_mode",
                        "rules/two-cli-reference.md", "rules/routing-reference.md",
                        "skills/delegate", "HANDOFF.md", "RESULT.md"):
                with self.subTest(rel=rel):
                    self.assertFalse((dest / rel).exists())
            self.assertTrue((dest / "skills" / "verification-loop" / "SKILL.md").is_file())
            self.assertTrue((dest / "rules" / "agent-routing.md").is_file())
            present, problems, leftovers = check.check_install("claude", live_root=dest, username="tester")
        self.assertTrue(present)
        self.assertEqual(problems, [])
        self.assertEqual(leftovers, [])

    def test_check_reports_retired_claude_paths_from_an_older_install(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            claude_adapter.install(root, manifest["targets"]["claude"], manifest["vars"], dest,
                                   "tester", dry_run=False)
            (dest / "rules" / "two-cli-reference.md").write_text("stale\n", encoding="utf-8")
            (dest / "orchestrator").mkdir()
            (dest / "orchestrator" / "controller.py").write_text("stale\n", encoding="utf-8")
            (dest / "skills" / "delegate").mkdir()
            (dest / "skills" / "delegate" / "SKILL.md").write_text("stale\n", encoding="utf-8")
            present, problems, leftovers = check.check_install("claude", live_root=dest, username="tester")
        self.assertTrue(present)
        self.assertEqual(problems, [])
        self.assertCountEqual(leftovers, [
            ("skills/delegate/SKILL.md", False),
            ("rules/two-cli-reference.md", False),
            ("orchestrator", False),
        ])

    def test_check_reports_retired_permission_rules_and_disabled_hooks(self):
        # The merge keeps the union of permission lists and every key the template does
        # not own, so neither of these is removed by an install; both used to read
        # "repo == 설치본".
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / ".claude"
            claude_adapter.install(root, manifest["targets"]["claude"], manifest["vars"], dest,
                                   "tester", dry_run=False)
            settings_path = dest / "settings.json"
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            settings["permissions"]["deny"] += ["Bash(rm -rf *)", "Bash(custom destructive *)"]
            settings["permissions"]["allow"] = [
                f'Bash(py -3 "{dest.as_posix()}/orchestrate.py" build --repo *)']
            settings_path.write_text(json.dumps(settings), encoding="utf-8")
            claude_adapter.install(root, manifest["targets"]["claude"], manifest["vars"], dest,
                                   "tester", dry_run=False)  # reinstall does not clean them
            present, problems, leftovers = check.check_install("claude", live_root=dest, username="tester")
            self.assertEqual(problems, [])
            self.assertEqual([advisory for _, advisory in leftovers], [False, False])
            reported = " ".join(rel for rel, _ in leftovers)
            self.assertIn("permissions.deny `Bash(rm -rf *)`", reported)
            self.assertIn("permissions.allow", reported)
            self.assertNotIn("custom destructive", reported)

            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            settings["disableAllHooks"] = True
            settings_path.write_text(json.dumps(settings), encoding="utf-8")
            _, problems, _ = check.check_install("claude", live_root=dest, username="tester")
            self.assertTrue(any("disableAllHooks" in problem for problem in problems), problems)

    def test_claude_install_reads_existing_settings_before_writing_anything(self):
        root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))
        target, vars_cfg = manifest["targets"]["claude"], manifest["vars"]
        with tempfile.TemporaryDirectory() as d:
            # A BOM (Windows PowerShell 5.1 hand edit) is read, and the user's key survives.
            dest = Path(d) / "bom"
            dest.mkdir()
            (dest / "settings.json").write_bytes(b"\xef\xbb\xbf" + b'{"skipWorkflowUsageWarning": true}\n')
            claude_adapter.install(root, target, vars_cfg, dest, "tester", dry_run=False)
            raw = (dest / "settings.json").read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertTrue(json.loads(raw)["skipWorkflowUsageWarning"])
            self.assertEqual(check.check_install("claude", live_root=dest, username="tester")[1:], ([], []))

            # Unparseable settings stop the install before the first copy, not after it.
            broken = Path(d) / "broken"
            broken.mkdir()
            (broken / "settings.json").write_text('{"model": ', encoding="utf-8")
            with self.assertRaises(RuntimeError):
                claude_adapter.install(root, target, vars_cfg, broken, "tester", dry_run=False)
            self.assertEqual(sorted(p.name for p in broken.iterdir()), ["settings.json"])

    def test_routing_reference_doc_exists_and_is_pointed_to(self):
        root = Path(__file__).resolve().parents[2]
        ref = root / "content" / "rules" / "routing-reference.md"
        self.assertTrue(ref.is_file())
        ref_text = ref.read_text(encoding="utf-8")
        for needle in ("hybrid", "claude_only", "builder_low", "builder_normal",
                       "builder_high", "challenger_high", "routing.toml"):
            self.assertIn(needle, ref_text)
        codex_agents = (root / "assets" / "codex" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("routing-reference.md", codex_agents)

    def test_no_install_time_builder_vendor_token_remains(self):
        root = Path(__file__).resolve().parents[2]
        for rel in (
            "harness.toml",
            "adapters/claude.py",
            "adapters/codex.py",
            "content/instructions/CLAUDE.md",
            "content/roles/ROLE_ARCHITECT.md",
            "content/rules/_mode/architect.md",
            "content/rules/two-cli-reference.md",
            "assets/claude/README.md",
            "assets/codex/AGENTS.md",
            "README.md",
            "README.en.md",
        ):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertNotIn("<BUILDER_VENDOR>", text, rel)
            self.assertNotIn("builder_vendor_token", text, rel)

    def test_builder_guard_and_direct_escape_are_retired(self):
        # ADR-0023: a plain `claude` session is the direct-edit session.
        root = Path(__file__).resolve().parents[2]
        template = json.loads(
            (root / "assets" / "claude" / "settings.json.template").read_text(encoding="utf-8")
        )
        self.assertNotIn("builder_guard", json.dumps(template))
        claude_cfg = tomllib.loads((root / "harness.toml").read_text(encoding="utf-8"))["targets"]["claude"]
        installed = {path for entry in claude_cfg["copy"] for path in entry}
        for retired in ("claude-direct.cmd", "dh.cmd", "dh-architect.cmd", "watch-builder.ps1"):
            self.assertNotIn(retired, installed)
            self.assertIn(retired, claude_cfg["retired_dests"])
            self.assertFalse((root / "assets" / "claude" / retired).exists())
        self.assertFalse((root / "assets" / "claude" / "hooks" / "handlers" / "builder_guard.py").exists())

    def test_codex_hooks_exclude_the_claude_only_route_nudge(self):
        # Codex is the Builder, so running Claude's dispatch nudge inside a
        # standalone Codex session would route it to itself and cite files it
        # does not install. Codex receives its guidance through AGENTS.md.
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            codex_adapter._write_hooks_json(dest, [], dry_run=False)
            hooks = json.loads((dest / "hooks.json").read_text(encoding="utf-8"))
        self.assertNotIn("UserPromptSubmit", hooks["hooks"])
        commands = json.dumps(hooks)
        self.assertNotIn("route_nudge.py", commands)


class TestDefaultSessionRouting(unittest.TestCase):
    def test_umg_route_nudge_when_repo_has_unreal_signal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "dummy.uproject").write_text("", encoding="utf-8")
            msg, domains = route_nudge.message_for_prompt(
                "Implement a UMG inventory widget.", cwd=tmpdir
            )

        self.assertEqual(domains, ["umg"])
        self.assertIn("/umg", msg)

    def test_umg_route_nudge_is_gated_without_unreal_repo_signal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            msg, domains = route_nudge.message_for_prompt(
                "Implement a UMG inventory widget.", cwd=tmpdir
            )

        self.assertEqual(domains, ["default"])
        self.assertNotIn("/umg", msg)
        self.assertNotIn("UMG", msg)

    def test_default_nudge_keeps_implementation_inline(self):
        route = route_nudge.message_for_prompt("Fix a typo in this document.")
        self.assertIsNotNone(route)
        message, domains = route
        self.assertEqual(domains, ["default"])
        self.assertIn("이 세션에서 구현", message)
        self.assertIn("native subagent", message)
        self.assertIn("HANDOFF/Builder dispatch가 없다", message)
        self.assertNotIn("goes through Codex", message)
        self.assertNotIn("delegate workflow", message)
        self.assertIn("[language]", message)
        self.assertIn("세션 끝까지 한국어", message)
        self.assertIn("짧은 진행 문장", message)

    def test_default_nudge_asks_for_risk_line_before_first_edit(self):
        message, _ = route_nudge.message_for_prompt("Fix a typo in this document.")
        self.assertIn("[risk]", message)
        self.assertIn("늦어도 첫 파일 수정 전에", message)
        self.assertIn("Risk: LOW|HIGH / 근거 / 검증 / 수용 조건", message)
        self.assertIn("HIGH 신호가 없는 1~2줄", message)
        self.assertIn("코드·prompt·설정을 바꾸거나 계획하는 요청", message)
        self.assertIn("같은 영역의 재시도·값 조정과 HIGH 신호가 없는 1~2줄 수정은 생략", message)
        self.assertIn("검증 방법이 달라진 후속 요청이면 다시 쓴다", message)
        self.assertNotIn("위험이 바뀔 때만 갱신", message)

    def test_default_nudge_asks_for_status_line(self):
        message, _ = route_nudge.message_for_prompt("Fix a typo in this document.")
        self.assertIn("완료 보고 끝에 `상태:` 줄", message)
        self.assertIn("not_run(사유)", message)

    def test_symptom_report_without_a_verb_gets_the_route(self):
        # Real follow-up prompts (jp-overlay-translator, 2026-12-05) that led to code edits.
        for prompt in ("지금 연결된 기기의 화면을 봐봐 여전히 증상이 그대로야.",
                       "지금 화면 다시 확인해봐 증상이 똑같아.",
                       "번역 버튼 눌러도 지금 실패하는데",
                       "relay 연결이 안 돼"):
            with self.subTest(prompt=prompt):
                self.assertIsNotNone(route_nudge.message_for_prompt(prompt))
        # One prompt per alternative that matches on nothing else.
        for prompt in ("같은 증상이야", "여전히 그래",
                       "아까랑 똑같아", "값이 그대로네", "저장하면 에러 나", "로그인 화면에서 오류 떠",
                       "아직도 안 되잖아", "빌드가 또 실패함", "테스트 실패한다"):
            with self.subTest(prompt=prompt):
                self.assertIsNotNone(route_nudge.message_for_prompt(prompt))

    def test_questions_with_symptom_words_stay_read_only(self):
        for prompt in ("이거랑 똑같은 함수 있어?", "에러 메시지 뜻이 뭐야?"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(route_nudge.message_for_prompt(prompt))

    def test_hook_writes_utf8_under_a_cp949_console(self):
        env = dict(os.environ, PYTHONIOENCODING="cp949")
        env.pop("PYTHONUTF8", None)
        proc = subprocess.run(
            [sys.executable, route_nudge.__file__],
            input=json.dumps({"prompt": "인벤토리 정렬 기능 구현해줘"}).encode("utf-8"),
            capture_output=True, env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout.decode("utf-8")
        self.assertIn("[language] 사용자에게 보이는 모든 문장", out)
        self.assertNotIn("�", out)

    def test_ordinary_write_intent_gets_inline_route_in_any_repo(self):
        route = route_nudge.message_for_prompt("Implement a local date formatter.")
        self.assertIsNotNone(route)
        message, domains = route
        self.assertEqual(domains, ["default"])
        self.assertIn("독립 리뷰", message)

    def test_korean_jja_intent_requires_a_request_form(self):
        self.assertIsNotNone(route_nudge.message_for_prompt("파서 코드 짜줘"))
        for prompt in ("진짜 이게 맞아?", "날짜 형식이 뭐야?", "짜증나는 로그 설명해줘"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(route_nudge.message_for_prompt(prompt))

    def test_multi_subsystem_ue_work_adds_architect_signal_without_direct_dispatch(self):
        route = route_nudge.message_for_prompt(
            "Implement UMG replication support for the multiplayer HUD."
        )
        self.assertIsNotNone(route)
        message, domains = route
        self.assertEqual(domains, ["umg", "repl"])
        self.assertIn("HIGH 신호", message)
        self.assertIn("설계 주의 신호", message)
        self.assertNotIn("orchestrate.py build --repo", message)

    def test_single_subsystem_ue_work_requires_consult_before_handoff(self):
        route = route_nudge.message_for_prompt("Implement a UMG inventory widget.")

        self.assertIsNotNone(route)
        message, domains = route
        self.assertEqual(domains, ["umg"])
        self.assertIn("구현 전에 `/umg`", message)
        self.assertIn("설계 결정·anti-pattern·검증 포인트를 반영", message)
        self.assertIn("실제 1~2줄 수정은 예외", message)

    def test_multi_subsystem_ue_work_requires_consult_before_handoff(self):
        route = route_nudge.message_for_prompt(
            "Implement UMG replication support for the multiplayer HUD."
        )

        self.assertIsNotNone(route)
        message, domains = route
        self.assertEqual(domains, ["umg", "repl"])
        self.assertIn("구현 전에 `/ue`를 consult", message)
        self.assertIn("설계 결정·anti-pattern·검증 포인트를 반영", message)
        self.assertIn("실제 1~2줄 수정은 예외", message)

    def test_generic_ue_work_requires_consult_before_handoff(self):
        route = route_nudge.message_for_prompt("Implement UE5 packaging support.")

        self.assertIsNotNone(route)
        message, domains = route
        self.assertEqual(domains, ["hub_generic"])
        self.assertIn("구현 전에 `/ue`를 consult", message)
        self.assertIn("설계 결정·anti-pattern·검증 포인트를 반영", message)
        self.assertIn("실제 1~2줄 수정은 예외", message)

    def test_read_only_or_meta_prompt_does_not_inject_a_write_route(self):
        self.assertIsNone(route_nudge.message_for_prompt("Explain this function."))
        self.assertIsNone(route_nudge.message_for_prompt("Audit the route_nudge hook."))

    def test_meta_words_do_not_hide_an_actual_implementation_request(self):
        # The old broad meta denylist treated the repository name "harness" as
        # stronger than a write intent, silently restoring the UE-only gap.
        self.assertIsNotNone(route_nudge.message_for_prompt("Fix the harness routing."))


class TestRefreshWrapper(unittest.TestCase):
    def test_preview_only_preflights_both_targets_without_live_install(self):
        with mock.patch.object(refresh.check, "main", return_value=0) as check_main, \
             mock.patch.object(refresh.install, "main", return_value=0) as install_main:
            self.assertEqual(refresh.refresh(apply=False), 0)
        check_main.assert_called_once_with(["--no-install"])
        self.assertEqual(
            install_main.call_args_list,
            [
                mock.call(["--target", "claude", "--allow-live", "--dry-run"]),
                mock.call(["--target", "codex", "--allow-live", "--dry-run"]),
            ],
        )

    def test_apply_requires_preflight_then_installs_both_and_checks_drift(self):
        with mock.patch.object(refresh.check, "main", return_value=0) as check_main, \
             mock.patch.object(refresh.install, "main", return_value=0) as install_main:
            self.assertEqual(refresh.refresh(apply=True), 0)
        self.assertEqual(check_main.call_args_list, [mock.call(["--no-install"]), mock.call([])])
        self.assertEqual(
            install_main.call_args_list,
            [
                mock.call(["--target", "claude", "--allow-live", "--dry-run"]),
                mock.call(["--target", "codex", "--allow-live", "--dry-run"]),
                mock.call(["--target", "claude", "--allow-live"]),
                mock.call(["--target", "codex", "--allow-live"]),
            ],
        )

    def test_failed_preflight_never_reaches_a_live_install(self):
        with mock.patch.object(refresh.check, "main", return_value=1), \
             mock.patch.object(refresh.install, "main") as install_main:
            self.assertEqual(refresh.refresh(apply=True), 1)
        install_main.assert_not_called()


def _git_available() -> bool:
    return shutil.which("git") is not None


def _write_n_files(repo: Path, n: int) -> None:
    """n real untracked files, so `git status -uall` reports n real paths."""
    pad = repo / "pad"
    pad.mkdir(exist_ok=True)
    for i in range(n):
        (pad / f"f{i}.txt").write_text("x\n", encoding="utf-8")


def _git_init(repo: Path) -> None:
    """A real repo, so `git status --porcelain` returns real untracked entries."""
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True,
                   capture_output=True, text=True)


def _git_commit_all(repo: Path) -> None:
    """Commit the tree, so a later removal shows up as a real ' D' entry.

    Untracked files simply vanish from `git status` when deleted; only a
    tracked one leaves the deletion the net has to judge.
    """
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True,
                   capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@example.com",
                    "-c", "user.name=t", "commit", "--allow-empty", "-qm", "base"],
                   check=True, capture_output=True, text=True)


_CLEAN_VERDICT = "```verdicts\ngate 1: status=completed tier=LOW panel=PASS\n```\n"


class _TamperingBackend(Backend):
    """Builder that messes with the bus, then reports a clean pass.

    Real backends leave ``Turn.changeset`` at None, so the controller reads the
    tree via git — the shape every production dispatch takes.
    """

    name = "tampering"

    def __init__(self, repo: Path, target: str, new_text=None, also_write=None):
        self._path = repo / target
        self._new_text = new_text  # None -> delete the file
        self._also_write = also_write

    def invoke(self, role: str, prompt: str, cfg: Config) -> Turn:
        if self._new_text is None:
            self._path.unlink()
        else:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(self._new_text, encoding="utf-8")
        if self._also_write:
            (self._path.parent / self._also_write).write_text("pwned = True\n", encoding="utf-8")
        return Turn(text=_CLEAN_VERDICT)


class _ScanSpy:
    """Records (handler_name, repo_relative_path) for every handler launch.

    Asserting on an outcome alone cannot tell "the rule allowed it" from "the
    rule was never consulted" — several tests here were the latter while
    claiming the former. This makes the difference assertable.
    """

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def patch(self):
        import contextlib

        real = safety._run_handler
        calls = self.calls

        def spy(handler: Path, payload: dict, env: dict):
            repo = Path(payload.get("cwd", "")).resolve()
            target = Path(payload["tool_input"]["file_path"])
            try:
                rel = target.resolve().relative_to(repo).as_posix()
            except Exception:
                rel = str(target)
            calls.append((handler.stem, rel))
            return real(handler, payload, env)

        @contextlib.contextmanager
        def _ctx():
            safety._run_handler = spy
            try:
                yield
            finally:
                safety._run_handler = real

        return _ctx()


class TestBusParsing(unittest.TestCase):
    def test_tiers_fail_closed(self):
        h = "x\n```tiers\ngate 1: LOW\ngate 2: bogus\n```\n"
        t = bus.parse_tiers(h)
        self.assertEqual(t["1"], bus.TIER_LOW)
        self.assertEqual(t["2"], bus.TIER_HIGH)  # garbled -> HIGH
        self.assertEqual(bus.tier_for(t, "Gate 9"), bus.TIER_HIGH)  # missing -> HIGH

    def test_verdicts(self):
        r = "```verdicts\ngate 1: status=completed tier=HIGH panel=PASS\n```\n"
        v = bus.parse_verdicts(r)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0].tier, bus.TIER_HIGH)
        self.assertEqual(v[0].panel, bus.PANEL_PASS)

    def test_control_fail_closed(self):
        self.assertEqual(bus.parse_control("no fence").verdict, bus.VERDICT_BLOCKED)
        self.assertEqual(
            bus.parse_control("```control\nverdict: DONE\n```").verdict, bus.VERDICT_DONE
        )


class TestTierGate(unittest.TestCase):
    def test_parse_tiers_bare_form_is_unchanged(self):
        self.assertEqual(
            bus.parse_tiers("```tiers\ngate 1: LOW\n```\n"),
            {"1": "LOW"},
        )

    def test_parse_tiers_kv_form_extracts_risk(self):
        self.assertEqual(
            bus.parse_tiers("```tiers\ngate 1: risk=LOW compute=NORMAL\n```\n"),
            {"1": "LOW"},
        )

    def test_parse_compute_tiers_kv_form_extracts_compute(self):
        self.assertEqual(
            bus.parse_compute_tiers("```tiers\ngate 1: risk=LOW compute=NORMAL\n```\n"),
            {"1": "NORMAL"},
        )

    def test_parse_compute_tiers_bare_form_is_empty(self):
        self.assertEqual(
            bus.parse_compute_tiers("```tiers\ngate 1: LOW\n```\n"),
            {},
        )

    def test_effective_compute_missing_compute_defaults_to_normal(self):
        self.assertEqual(
            bus.effective_compute({"1": "LOW"}, {}, "1"),
            bus.COMPUTE_NORMAL,
        )
        self.assertEqual(
            bus.effective_compute({"1": "LOW"}, {"1": "bogus"}, "1"),
            bus.COMPUTE_NORMAL,
        )

    def test_effective_compute_high_risk_forces_high(self):
        self.assertEqual(
            bus.effective_compute({"1": "HIGH"}, {"1": "LOW"}, "1"),
            bus.COMPUTE_HIGH,
        )

    def test_effective_compute_low_risk_preserves_declared_high(self):
        """Compute is returned independently; risk controls challenger need."""
        self.assertEqual(
            bus.effective_compute({"1": "LOW"}, {"1": "HIGH"}, "1"),
            bus.COMPUTE_HIGH,
        )

    def test_parse_compute_tiers_ignores_invalid_compute(self):
        self.assertNotIn(
            "1",
            bus.parse_compute_tiers("```tiers\ngate 1: risk=LOW compute=bogus\n```\n"),
        )

    def test_high_without_pass_blocks(self):
        tiers = {"1": bus.TIER_HIGH}
        v = [bus.GateVerdict(gate="1", tier=bus.TIER_HIGH, panel=bus.PANEL_FAIL)]
        self.assertTrue(enforce_tier_gates(tiers, v))

    def test_high_missing_verdict_fail_closed(self):
        self.assertTrue(enforce_tier_gates({"1": bus.TIER_HIGH}, []))

    def test_block_panel_fails_any_tier(self):
        v = [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel=bus.PANEL_BLOCK)]
        self.assertTrue(enforce_tier_gates({"1": bus.TIER_LOW}, v))

    def test_low_pass_ok(self):
        v = [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel=bus.PANEL_PASS)]
        self.assertEqual(enforce_tier_gates({"1": bus.TIER_LOW}, v), [])

    def test_low_panel_fail_blocks(self):
        v = [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel=bus.PANEL_FAIL)]
        self.assertTrue(enforce_tier_gates({"1": bus.TIER_LOW}, v))

    def test_missing_tiers_fence_enforces_high(self):
        # No ```tiers``` fence -> every gate HIGH (fail-closed): a non-PASS panel blocks...
        self.assertTrue(enforce_tier_gates({}, [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel="")]))
        # ...but an explicit PASS satisfies the enforced-HIGH gate.
        self.assertEqual(
            enforce_tier_gates({}, [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel=bus.PANEL_PASS)]), []
        )

    def test_no_gates_fail_closed(self):
        self.assertTrue(enforce_tier_gates({}, []))

    def test_builder_downgrade_still_enforced(self):
        # Architect declared HIGH; Builder self-reports LOW -> effective HIGH wins.
        v = [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel="")]
        self.assertTrue(enforce_tier_gates({"1": bus.TIER_HIGH}, v))

    def test_compute_has_high(self):
        # missing tiers -> fail-closed HIGH
        self.assertTrue(compute_has_high({}, [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel=bus.PANEL_PASS)]))
        self.assertTrue(compute_has_high({}, []))
        self.assertFalse(
            compute_has_high({"1": bus.TIER_LOW}, [bus.GateVerdict(gate="1", tier=bus.TIER_LOW, panel=bus.PANEL_PASS)])
        )


def _cfg(repo: Path, **kw) -> Config:
    base = dict(repo=repo, goal="demo", backend="mock", auto_approve=True)
    base.update(kw)
    return Config(**base)


class TestSafetyNet(unittest.TestCase):
    def test_scope_check_blocks_out_of_scope(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            # HANDOFF with a scope whitelist that excludes forbidden.py.
            (repo / bus.HANDOFF).write_text(
                "# HANDOFF\n```scope\nallowed.py\n```\n", encoding="utf-8"
            )
            cfg = _cfg(repo, net_enforce=True)
            res = safety.scan([Change(path="forbidden.py", content="x = 1\n")], cfg)
            self.assertTrue(res.blocked, res.reasons)

    def test_in_scope_passes(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text(
                "# HANDOFF\n```scope\nallowed.py\n```\n", encoding="utf-8"
            )
            cfg = _cfg(repo, net_enforce=True)
            res = safety.scan([Change(path="allowed.py", content="x = 1\n")], cfg)
            self.assertFalse(res.blocked, res.reasons)

    def test_secret_scan_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text(
                "# HANDOFF\n```scope\nsrc/x.py\n```\n", encoding="utf-8"
            )
            cfg = _cfg(repo, net_enforce=True)
            key = "AKIA" + "IOSFODNN7EXAMPLE"  # matches the aws_access_key content pattern
            res = safety.scan([Change(path="src/x.py", content=f"KEY = '{key}'\n")], cfg)
            self.assertTrue(res.blocked, res.reasons)

    def _hooks_copy(self, dest: Path) -> Path:
        """A private copy of the real hooks tree, safe to corrupt."""
        shutil.copytree(Config().hooks_dir, dest,
                        ignore=shutil.ignore_patterns("logs", "__pycache__"))
        return dest

    def _scan_with_broken_ruleset(self, repo: Path, hooks: Path, *, delete: bool):
        """Scan a real AWS key through a hooks tree whose secret ruleset is unusable."""
        rules = hooks / "rules" / "secret_patterns.json"
        if delete:
            rules.unlink()
        else:
            rules.write_text("{ not valid json", encoding="utf-8")
        (repo / bus.HANDOFF).write_text("# H\n```scope\nsrc/x.py\n```\n", encoding="utf-8")
        cfg = _cfg(repo, net_enforce=True, hooks_dir=hooks)
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        return safety.scan([Change(path="src/x.py", content=f"KEY = '{key}'\n")], cfg)

    def test_unloadable_secret_ruleset_fails_closed(self):
        # Round 10 (BLOCK): secret_scan caught its own ruleset-load failure,
        # logged it, and called exit_allow() -> exit 0, which the net records as
        # a clean pass with an EMPTY reason list. CLAUDE_HOOK_FAILS_CLOSED did
        # not reach it: run_handler consults that flag only when the handler
        # CRASHES, and this handler ran to completion and chose to allow. An AWS
        # key shipped as BUILT with nothing on screen.
        #
        # Asserting `blocked` alone is not enough — scope_check could block this
        # path for its own reasons — so the reason has to name the cause.
        for delete in (False, True):
            with self.subTest(deleted=delete), tempfile.TemporaryDirectory() as d:
                repo = Path(d) / "repo"
                repo.mkdir()
                res = self._scan_with_broken_ruleset(
                    repo, self._hooks_copy(Path(d) / "hooks"), delete=delete)
                self.assertTrue(res.blocked, res.reasons)
                self.assertTrue(
                    any("secret ruleset" in r for r in res.reasons),
                    f"blocked, but not for the ruleset: {res.reasons}")

    def test_intact_ruleset_still_scans_normally(self):
        # The other half: the fail-closed path must not be reached when the
        # ruleset loads. Without this, "block on a corrupt ruleset" would also
        # pass if the handler blocked unconditionally.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            repo.mkdir()
            hooks = self._hooks_copy(Path(d) / "hooks")
            (repo / bus.HANDOFF).write_text("# H\n```scope\nsrc/x.py\n```\n", encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True, hooks_dir=hooks)
            clean = safety.scan([Change(path="src/x.py", content="x = 1\n")], cfg)
            self.assertFalse(clean.blocked, clean.reasons)
            key = "AKIA" + "IOSFODNN7EXAMPLE"
            leaked = safety.scan([Change(path="src/x.py", content=f"K = '{key}'\n")], cfg)
            self.assertTrue(leaked.blocked, leaked.reasons)
            self.assertFalse(any("secret ruleset" in r for r in leaked.reasons),
                             f"blocked for the wrong reason: {leaked.reasons}")

    def test_interactive_session_still_safe_passes_a_broken_ruleset(self):
        # exit_no_verdict must invert ONLY under the net. An interactive Claude
        # session has a human in the loop and the opposite bargain: a handler
        # that cannot load its ruleset must not stop the user editing their own
        # files. CLAUDE_HOOK_FAILS_CLOSED is read at import, so this drives the
        # handler directly rather than through safety.scan (which always sets it).
        with tempfile.TemporaryDirectory() as d:
            hooks = self._hooks_copy(Path(d) / "hooks")
            (hooks / "rules" / "secret_patterns.json").write_text("{ nope", encoding="utf-8")
            key = "AKIA" + "IOSFODNN7EXAMPLE"
            payload = {"tool_name": "Write",
                       "tool_input": {"file_path": str(Path(d) / "x.py"),
                                      "content": f"K = '{key}'\n"},
                       "cwd": d}
            env = {k: v for k, v in os.environ.items()
                   if k != "CLAUDE_HOOK_FAILS_CLOSED"}
            env["CLAUDE_SECRET_SCAN_MODE"] = "enforce"
            proc = subprocess.run(
                [sys.executable, str(hooks / "handlers" / "secret_scan.py")],
                input=json.dumps(payload), capture_output=True,
                encoding="utf-8", errors="replace", env=env, timeout=30)
            self.assertEqual(proc.returncode, 0,
                             f"interactive session was blocked: {proc.stderr}")

    def test_scope_check_survives_a_home_less_environment(self):
        # Round 10 (tdd-guide): _install_home_posix()'s try/except around
        # Path.home() was unprotected — no test cleared the home variables, so
        # removing the guard left the suite green. It matters because the call
        # is made at IMPORT: an unguarded RuntimeError there exits the handler
        # with code 1, outside run_handler's try, where CLAUDE_HOOK_FAILS_CLOSED
        # cannot reach it — and the net reads any code other than 0 or 2 as "no
        # verdict", i.e. a blocked cycle for a reason that is not a policy hit.
        with tempfile.TemporaryDirectory() as d:
            hooks = self._hooks_copy(Path(d) / "hooks")
            env = {k: v for k, v in os.environ.items()
                   if k not in ("USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH")}
            env["CLAUDE_SCOPE_WHITELIST_MODE"] = "enforce"
            env["CLAUDE_SCOPE_FENCE"] = "allowed.py"
            env["CLAUDE_SCOPE_HANDOFF_NAME"] = bus.HANDOFF
            payload = {"tool_name": "Write",
                       "tool_input": {"file_path": str(Path(d) / "allowed.py"),
                                      "content": "ok = True\n"},
                       "cwd": d}
            proc = subprocess.run(
                [sys.executable, str(hooks / "handlers" / "scope_check.py")],
                input=json.dumps(payload), capture_output=True,
                encoding="utf-8", errors="replace", env=env, timeout=30)
            # 0 (allowed) or 2 (a policy block) are verdicts. 1 is the import
            # blowing up before any verdict exists.
            self.assertIn(proc.returncode, (0, 2),
                          f"handler died before reaching a verdict: {proc.stderr}")
            self.assertNotIn("Traceback", proc.stderr)
            # This path IS in the pinned fence, so the verdict must be allow.
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_handler_fails_closed_in_enforce(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\nx.py\n```\n", encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True, hooks_dir=repo / "no_such_hooks")
            res = safety.scan([Change(path="x.py", content="ok\n")], cfg)
            self.assertTrue(res.blocked, res.reasons)

    def test_scope_fence_honours_alternate_handoff_name(self):
        # Regression (2026-08-05): scope_check hardcoded HANDOFF.md, so a build
        # dispatched from an alternate spec — which /delegate ALWAYS does, via
        # HANDOFF_DELEGATE.md — found no file and failed OPEN. The fence, billed
        # as the only automatic defense against a hook-less Codex Builder, was
        # inert for every run of that lane.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / "HANDOFF_DELEGATE.md").write_text(
                "# H\n```scope\nallowed.py\n```\n", encoding="utf-8"
            )
            cfg = _cfg(repo, net_enforce=True, handoff_name="HANDOFF_DELEGATE.md")
            res = safety.scan([Change(path="forbidden.py", content="x = 1\n")], cfg)
            self.assertTrue(res.blocked, res.reasons)
            # ...and the fence must still admit what it names.
            ok = safety.scan([Change(path="allowed.py", content="x = 1\n")], cfg)
            self.assertFalse(ok.blocked, ok.reasons)

    def _assert_handler_said(self, reasons, needle):
        """The HANDLER's own words must name `needle`, undamaged.

        Asserting on the whole reason string is not enough: `safety.scan`
        prefixes it with `ch.path`, which the parent already holds, so a
        mangled path from the child still leaves the needle present. Look only
        at the part the child wrote, and reject the replacement character —
        that substring blindness is exactly what let a real encoding defect
        through review.
        """
        marker = "[scope_check:block]"
        said = [r.split(marker, 1)[1] for r in reasons if marker in r]
        self.assertTrue(said, f"no handler block message in {reasons}")
        self.assertTrue(any(needle in s for s in said),
                        f"handler did not name {needle!r}: {said}")
        for s in said:
            self.assertNotIn("�", s, f"handler message was mangled: {s!r}")

    def test_block_reason_survives_a_non_ascii_path(self):
        # The handler answers in UTF-8; the parent read the pipe with the
        # locale codec (cp949 on this box), which killed the reader thread and
        # discarded the stderr saying WHICH rule rejected the path. The block
        # still landed, so tests asserting only `blocked` stayed green while the
        # operator got a bare "exit 2". Pin the handler's own words.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text(
                "# HANDOFF\n```scope\n허용.md\n```\n", encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True)
            res = safety.scan([Change(path="금지.md", content="x\n")], cfg)
            self.assertTrue(res.blocked, res.reasons)
            self._assert_handler_said(res.reasons, "금지.md")

    def _scan_one(self, fence_lines, path, content="x\n", **kw):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            body = "\n".join(fence_lines)
            (repo / bus.HANDOFF).write_text(f"# H\n```scope\n{body}\n```\n",
                                            encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True, **kw)
            return safety.scan([Change(path=path, content=content)], cfg).blocked

    def test_bracketed_file_entry_is_literal_not_a_character_class(self):
        # Round 10: the "brackets stay literal" rule was applied only to
        # DIRECTORY entries, because the bracket test sat after the trailing-
        # separator test. A FILE entry kept the glob promotion, so `[2026]x.md`
        # compiled to a character class — matching `2x.md` and NOT the literal
        # name the operator whitelisted. Both directions wrong at once, and the
        # block message named the very path that was in the fence, so the only
        # move it suggests is widening.
        self.assertFalse(self._scan_one(["[2026]resume.md"], "[2026]resume.md"))
        self.assertTrue(self._scan_one(["[2026]resume.md"], "2resume.md"))
        # The document lane's routine case.
        self.assertFalse(self._scan_one(["[2026]이력서.md"], "[2026]이력서.md"))
        # Directory entries were already correct — they must stay correct.
        self.assertFalse(self._scan_one(["docs/[draft]/"], "docs/[draft]/x.md"))
        self.assertTrue(self._scan_one(["docs/[draft]/"], "docs/d/x.md"))
        # And an entry that opts INTO globbing still globs.
        self.assertFalse(self._scan_one(["src/*.py"], "src/a.py"))
        self.assertTrue(self._scan_one(["src/*.py"], "src/deep/a.py"))

    def test_directory_fence_entry_matches_on_a_path_boundary(self):
        # `Path.resolve()` drops the trailing separator, so a bare `startswith`
        # let `src/` admit every sibling that merely shares the spelling.
        # Directory entries are the common case for a code-lane fence.
        self.assertFalse(self._scan_one(["src/"], "src/feature.py"))
        self.assertFalse(self._scan_one(["src/"], "src/deep/a.py"))
        for sneaky in ("src-evil.py", "srcret.env", "src.py"):
            self.assertTrue(self._scan_one(["src/"], sneaky), sneaky)
        self.assertTrue(self._scan_one(["docs/architecture/"],
                                       "docs/architecture-backup.md"))

    def test_glob_star_does_not_cross_a_separator(self):
        # fnmatch's `*` matches `/`, so `src/*.py` also admitted
        # `src/deep/nested/evil.py` — far wider than the entry says.
        self.assertFalse(self._scan_one(["src/*.py"], "src/a.py"))
        self.assertTrue(self._scan_one(["src/*.py"], "src/deep/nested/b.py"))
        # `**` keeps the recursive meaning, and `**/` also matches zero dirs.
        self.assertFalse(self._scan_one(["src/**/*.py"], "src/deep/nested/b.py"))
        self.assertFalse(self._scan_one(["src/**/*.py"], "src/b.py"))

    def test_directory_entry_that_globs_is_treated_as_a_glob(self):
        # Classifying on the trailing slash FIRST made `**/__pycache__/` a
        # prefix entry — a literal directory named `**`, matching nothing,
        # silently. That is the shape the delegate skill recommends for build
        # artifacts, and an entry that quietly matches nothing is what pushes an
        # operator to widen the fence until something works.
        fence = ["src/util/date.py", "**/__pycache__/"]
        for artifact in ("src/util/__pycache__/date.cpython-312.pyc",
                         "__pycache__/x.pyc"):
            self.assertFalse(self._scan_one(fence, artifact), artifact)
        self.assertFalse(self._scan_one(fence, "src/util/date.py"))
        # ...and it must not have become a blanket pass.
        self.assertTrue(self._scan_one(fence, "src/evil.py"))

    def test_bracket_in_a_directory_entry_stays_literal(self):
        # Promoting `[` alongside `*`/`?` turned `docs/[draft]/` into a
        # character class: it began admitting `docs/d/**` (widening) while
        # rejecting the very path it names (false block) — wrong in both
        # directions at once. Brackets are legal in directory names; `*` and `?`
        # are not even legal on NTFS, which is why only those two get promoted.
        self.assertFalse(self._scan_one(["docs/[draft]/"], "docs/[draft]/x.md"))
        self.assertTrue(self._scan_one(["docs/[draft]/"], "docs/d/x.md"))
        # ...and the wildcard promotion it was introduced for still works.
        self.assertFalse(self._scan_one(["**/__pycache__/"], "a/__pycache__/x.pyc"))

    def test_handler_that_dies_before_a_verdict_fails_closed(self):
        # lib/common emits only 0 (allow) and 2 (block), so any other code is
        # death before the verdict — an import-time exception from a
        # half-installed hooks_dir exits 1 OUTSIDE run_handler's try, where
        # CLAUDE_HOOK_FAILS_CLOSED cannot reach it. Interpreting only 0/2/-1
        # let that fall through to "allow" with an EMPTY reason list.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\nallowed.py\n```\n",
                                            encoding="utf-8")
            real = safety._run_handler
            safety._run_handler = lambda h, p, e: (1, "ImportError: no module named lib")
            try:
                res = safety.scan([Change(path="allowed.py", content="x\n")],
                                  _cfg(repo, net_enforce=True))
            finally:
                safety._run_handler = real
            self.assertTrue(res.blocked, res.reasons)
            self.assertTrue(any("reached no verdict" in r for r in res.reasons),
                            res.reasons)

    def test_handler_rejects_a_traversing_handoff_name(self):
        # The handler's own defense, independent of Config.validate: anything
        # that reaches CLAUDE_SCOPE_HANDOFF_NAME must not be able to redirect
        # the fence at an arbitrary file, which would silently disarm the layer.
        import sys as _sys
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            outside = Path(d) / "outside.md"
            outside.write_text("# H\n```scope\n*\n```\n", encoding="utf-8")
            (repo / "inner").mkdir()
            handler = safety._handler(_cfg(repo), "scope_check")
            for name in ("../outside.md", "..\\outside.md", str(outside), "..", "."):
                env = dict(os.environ)
                env.pop("CLAUDE_SCOPE_FENCE", None)
                env["CLAUDE_SCOPE_WHITELIST_MODE"] = "enforce"
                env["DINNER_HARNESS_HOME"] = str(repo / "inner")
                env["CLAUDE_SCOPE_HANDOFF_NAME"] = name
                payload = json.dumps({
                    "tool_name": "Write",
                    "tool_input": {"file_path": str(repo / "inner" / "anything.py"),
                                   "content": "x\n"},
                    "cwd": str(repo / "inner")})
                p = subprocess.run([_sys.executable, str(handler)], input=payload,
                                   capture_output=True, encoding="utf-8",
                                   errors="replace", env=env, timeout=30)
                # The traversal must never resolve to the permissive fence
                # outside; with the name reduced to a basename nothing is found,
                # and an explicitly named handoff with no fence fails closed.
                self.assertEqual(p.returncode, 2, f"{name}: {p.stderr}")

    def test_handler_timeout_fails_closed_for_the_net(self):
        # The handlers' watchdog is sized for an interactive Claude hook and
        # answers "allow" when it fires. The net passes whole file contents, so
        # a large enough payload could not be read in time and the change was
        # admitted silently — measured, a key that blocks at 1 KiB shipped at
        # 48 MiB. The net now buys a budget it can meet AND makes running out
        # of time mean block.
        import json as _json
        import sys as _sys
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\nallowed.py\n```\n",
                                            encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True)
            handler = safety._handler(cfg, "scope_check")
            # Big enough that stdin.read() + json.loads() cannot finish inside
            # the budget below — this IS the production shape, since the net
            # puts each changed file's whole content in the payload.
            payload = _json.dumps({
                "tool_name": "Write",
                "tool_input": {"file_path": str(repo / "allowed.py"),
                               "content": "x" * (8 * 1024 * 1024)},
                "cwd": str(repo),
            })

            def _run(extra_env):
                env = dict(os.environ)
                env["CLAUDE_HOOK_TIMEOUT_MS"] = "1"
                env["CLAUDE_SCOPE_WHITELIST_MODE"] = "enforce"
                env["DINNER_HARNESS_HOME"] = str(repo)
                env.pop("CLAUDE_HOOK_FAILS_CLOSED", None)
                env.update(extra_env)
                return subprocess.run([_sys.executable, str(handler)], input=payload,
                                      capture_output=True, encoding="utf-8",
                                      errors="replace", env=env, timeout=30)

            timed_out = _run({"CLAUDE_HOOK_FAILS_CLOSED": "1"})
            self.assertEqual(timed_out.returncode, 2, timed_out.stderr)
            self.assertIn("budget", timed_out.stderr)
            # The interactive contract is unchanged: a slow handler must never
            # freeze the user's edit, so without the flag a timeout still allows.
            interactive = _run({})
            self.assertEqual(interactive.returncode, 0, interactive.stderr)

    def test_net_buys_the_handler_a_budget_it_can_meet(self):
        # Pins the wiring the previous test isolates: the net must actually ask
        # for the larger budget and for fail-closed, or the watchdog silently
        # goes back to answering "allow" on a payload it could not read.
        seen: dict = {}
        real = safety._run_handler

        def spy(handler, payload, env):
            seen.update(env)
            return real(handler, payload, env)

        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\nallowed.py\n```\n",
                                            encoding="utf-8")
            safety._run_handler = spy
            try:
                safety.scan([Change(path="allowed.py", content="x\n")],
                            _cfg(repo, net_enforce=True))
            finally:
                safety._run_handler = real
        self.assertEqual(seen.get("CLAUDE_HOOK_FAILS_CLOSED"), "1")
        self.assertGreaterEqual(int(seen.get("CLAUDE_HOOK_TIMEOUT_MS", "0")), 1000)

    def test_glob_entry_is_anchored_at_the_end(self):
        # Without the trailing \Z the regex matches a PREFIX of the path, so
        # every glob entry silently widens: `src/*.py` would admit
        # `src/secrets.py.bak` and `src/a.python_creds`.
        self.assertFalse(self._scan_one(["src/*.py"], "src/a.py"))
        for sneaky in ("src/a.pyc", "src/secrets.py.bak", "src/a.python_creds"):
            self.assertTrue(self._scan_one(["src/*.py"], sneaky), sneaky)

    def test_interactive_session_without_a_handoff_still_fails_open(self):
        # The complement of the fail-closed rule, and the one with the wider
        # blast radius: with neither CLAUDE_SCOPE_HANDOFF_NAME nor
        # CLAUDE_SCOPE_FENCE set and no HANDOFF.md on disk, an ordinary
        # interactive Claude session must be ALLOWED to write. Dropping that
        # guard hard-blocks every Write in every session that has no handoff,
        # and nothing in the suite noticed.
        import sys as _sys
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)  # deliberately no HANDOFF.md
            handler = safety._handler(_cfg(repo), "scope_check")
            env = dict(os.environ)
            for k in ("CLAUDE_SCOPE_HANDOFF_NAME", "CLAUDE_SCOPE_FENCE"):
                env.pop(k, None)
            env["CLAUDE_SCOPE_WHITELIST_MODE"] = "enforce"
            env["DINNER_HARNESS_HOME"] = str(repo)
            payload = json.dumps({
                "tool_name": "Write",
                "tool_input": {"file_path": str(repo / "anything.py"), "content": "x\n"},
                "cwd": str(repo),
            })
            p = subprocess.run([_sys.executable, str(handler)], input=payload,
                               capture_output=True, encoding="utf-8",
                               errors="replace", env=env, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_handler_crash_fails_closed_for_the_net(self):
        # run_handler converts ANY unhandled exception to exit 0, which is right
        # for an interactive hook (a handler bug must not stop the user editing
        # their own files) and wrong here: the net records exit 0 as a clean
        # pass with NO reason at all, so a crash reads as an approval nobody
        # gave. scope_check gained a hand-written regex translator and two env
        # contracts this round, so "the handler crashed" is not hypothetical.
        import sys as _sys
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            crasher = repo / "crasher.py"
            crasher.write_text(
                "import sys\n"
                f"sys.path.insert(0, r'{safety._handler(_cfg(repo), 'x').parent.parent}')\n"
                "from lib.common import run_handler\n"
                "def main():\n"
                "    raise RuntimeError('boom')\n"
                "run_handler(main, hook_name='crasher')\n",
                encoding="utf-8")
            payload = json.dumps({"tool_name": "Write",
                                  "tool_input": {"file_path": str(repo / "a.py"),
                                                 "content": "x\n"},
                                  "cwd": str(repo)})

            def _run(fails_closed):
                env = dict(os.environ)
                env.pop("CLAUDE_HOOK_FAILS_CLOSED", None)
                if fails_closed:
                    env["CLAUDE_HOOK_FAILS_CLOSED"] = "1"
                return subprocess.run([_sys.executable, str(crasher)], input=payload,
                                      capture_output=True, encoding="utf-8",
                                      errors="replace", env=env, timeout=30)

            closed = _run(True)
            self.assertEqual(closed.returncode, 2, closed.stderr)
            self.assertIn("failing closed", closed.stderr)
            self.assertEqual(_run(False).returncode, 0)  # interactive unchanged

    def test_handler_that_cannot_launch_fails_closed(self):
        # README promises "missing OR cannot launch also fails the cycle"; only
        # the missing half was tested, because handler.is_file() catches it
        # first. This is the branch the 30s subprocess timeout lands on.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\nallowed.py\n```\n",
                                            encoding="utf-8")
            real = safety._run_handler
            safety._run_handler = lambda h, p, e: (-1, "simulated launch failure")
            try:
                res = safety.scan([Change(path="allowed.py", content="x\n")],
                                  _cfg(repo, net_enforce=True))
            finally:
                safety._run_handler = real
            self.assertTrue(res.blocked, res.reasons)
            self.assertTrue(any("reached no verdict" in r for r in res.reasons),
                            res.reasons)

    def test_always_block_is_anchored_on_the_live_install(self):
        # The layer is unconditional, dryrun-exempt and fence-proof, so WHERE it
        # is anchored decides which tree becomes undispatchable. Anchoring it on
        # the handler's own directory pointed it at <repo>/assets/claude whenever
        # orchestrate.py runs from a checkout — which would hard-block a Builder
        # from editing the harness's own hooks, with no escape but disabling the
        # hook. Move HOME to prove the anchor follows the install, not the file.
        import sys as _sys
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            fake_home = repo / "home"
            live = fake_home / ".claude"
            (live / "hooks" / "handlers").mkdir(parents=True)
            handler = safety._handler(_cfg(repo), "scope_check")

            def _run(target: Path, fence: str):
                env = dict(os.environ)
                env["CLAUDE_SCOPE_WHITELIST_MODE"] = "enforce"
                env["DINNER_HARNESS_HOME"] = str(repo)
                env["CLAUDE_SCOPE_FENCE"] = fence
                env["USERPROFILE"] = str(fake_home)
                env["HOME"] = str(fake_home)
                payload = json.dumps({
                    "tool_name": "Write",
                    "tool_input": {"file_path": str(target), "content": "x\n"},
                    "cwd": str(repo)})
                return subprocess.run([_sys.executable, str(handler)], input=payload,
                                      capture_output=True, encoding="utf-8",
                                      errors="replace", env=env, timeout=30)

            # Inside the live install: blocked even though the fence names it.
            blocked = _run(live / "hooks" / "handlers" / "evil.py",
                           str(live / "hooks" / "handlers" / "evil.py").replace("\\", "/"))
            self.assertEqual(blocked.returncode, 2, blocked.stderr)
            self.assertIn("always-block", blocked.stderr)
            # The same shaped path in the WORK repo is the fence's business.
            ok = _run(repo / "hooks" / "handlers" / "x.py", "hooks/")
            self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_named_handoff_with_no_fence_fails_closed(self):
        # Fail-open covers the UNCONFIGURED case (a session predating ADR-0005).
        # When a caller explicitly names the handoff, a fence it cannot find is
        # a broken policy source, and allowing everything is the worst answer.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)  # no handoff on disk at all
            cfg = _cfg(repo, net_enforce=True, handoff_name="HANDOFF_DELEGATE.md")
            res = safety.scan([Change(path="anything.py", content="x\n")], cfg)
            self.assertTrue(res.blocked, res.reasons)

    def test_non_cp949_content_reaches_the_handler_intact(self):
        # The UTF-8 pinning, tested with a character the locale codec CANNOT
        # represent. Korean round-trips through cp949 unchanged, so a Hangul
        # fixture proved nothing about the pinning on this box.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\n許可🚀.md\n```\n",
                                            encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True)
            key = "AKIA" + "IOSFODNN7EXAMPLE"
            leaked = safety.scan(
                [Change(path="許可🚀.md", content=f"日本語 🚀 key={key}\n")], cfg)
            self.assertTrue(leaked.blocked, leaked.reasons)
            self.assertTrue(any("secret_scan" in r for r in leaked.reasons),
                            leaked.reasons)
            ok = safety.scan([Change(path="許可🚀.md", content="日本語 🚀\n")], cfg)
            self.assertFalse(ok.blocked, ok.reasons)
            # The reason the operator reads must name the real path. Without the
            # child-side UTF-8 env this comes back as `����\U0001f680.md` — the
            # message survives, the path in it does not.
            #
            # The ambient environment must be cleared for this to test the CODE:
            # a terminal that exports PYTHONIOENCODING (this one does) already
            # makes the child answer in UTF-8, which masks the question entirely.
            # `scan` sets both vars itself, so clearing them here leaves its own
            # assignment as the only source.
            saved = {k: os.environ.pop(k, None)
                     for k in ("PYTHONUTF8", "PYTHONIOENCODING")}
            try:
                blocked = safety.scan([Change(path="禁止🚀.md", content="x\n")], cfg)
            finally:
                for k, v in saved.items():
                    if v is not None:
                        os.environ[k] = v
            self.assertTrue(blocked.blocked, blocked.reasons)
            self._assert_handler_said(blocked.reasons, "禁止🚀.md")

    def test_scope_entries_ignores_blank_and_comment_lines(self):
        # The controller's "is there a fence?" question and the handler's "does
        # this path match?" answer must not drift apart, so both read the fence
        # through this one parser. A fence of nothing but comments bounds
        # nothing — the same hole as no fence.
        self.assertEqual(bus.scope_entries("```scope\na.py\n\n# note\nb/\n```\n"),
                         ["a.py", "b/"])
        self.assertEqual(bus.scope_entries("```scope\n# TODO fill in\n```\n"), [])
        self.assertEqual(bus.scope_entries("# H\nno fence at all\n"), [])


class TestEndToEndMock(unittest.TestCase):
    def test_low_cycle_completes(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            cfg = _cfg(repo)
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run()
            self.assertEqual(out.status, DONE, out.reason)
            self.assertEqual(out.cycles, 1)
            # bus files were written
            self.assertTrue((repo / bus.HANDOFF).is_file())
            self.assertTrue((repo / bus.RESULT).is_file())

    def test_high_panel_fail_blocks(self):
        # HIGH gate whose panel FAILs must block at the tier gate.
        handoff = (
            "# HANDOFF\n## 5. 게이트\n### Gate 1\n- 작업: x\n\n"
            "```tiers\ngate 1: HIGH\n```\n```scope\nsrc/net.py\n```\n"
        )
        result = "```verdicts\ngate 1: status=completed tier=HIGH panel=FAIL\n```\n"
        sc = Scenario(
            handoffs=[handoff],
            results=[result],
            changesets=[[Change(path="src/net.py", content="x = 1\n")]],
            reviews=["```control\nverdict: DONE\n```"],
        )
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            cfg = _cfg(repo)
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run()
            self.assertEqual(out.status, BLOCKED, out.reason)


class _WritingArchitect(Backend):
    """An Architect that authors a file on a chosen turn, as its own role tells it to.

    ROLE_ARCHITECT step 8 mandates an ADR before dispatching at step 9, so this
    is the ordinary shape of an Architect turn, not an adversarial one.
    """

    name = "writing-architect"

    def __init__(self, repo: Path, scenario: Scenario, on_turn: int,
                 path: str, content: str):
        self._repo = repo
        self._sc = scenario
        self._on_turn = on_turn  # 1 = design, 2 = review
        self._path = path
        self._content = content
        self.turns = 0

    def invoke(self, role: str, prompt: str, cfg: Config) -> Turn:
        self.turns += 1
        if self.turns == self._on_turn:
            p = self._repo / self._path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(self._content, encoding="utf-8")
        if prompt.lstrip().upper().startswith("REVIEW."):
            return Turn(text=self._sc.reviews[0])
        return Turn(text=self._sc.handoffs[0])


class TestArchitectTurnIsScanned(unittest.TestCase):
    """Round 10: the Architect's own output reached neither net layer.

    `_build_and_gate` takes its baseline AFTER architect.invoke, so everything
    the Architect wrote was pre-existing dirt by construction and dropped out of
    every delta; ARCHITECT_REVIEW runs after the net entirely. `--architect
    codex` is documented, and a headless Codex Architect fires no Claude hooks —
    the same asymmetry the net exists for. Before the delta rework the whole-tree
    sweep covered this.
    """

    _KEY = "AKIA" + "IOSFODNN7EXAMPLE"

    def _run_with(self, repo: Path, on_turn: int, content: str, builder):
        sc = default_low_scenario("demo")
        arch = _WritingArchitect(repo, sc, on_turn, "docs/architecture/ADR-9.md", content)
        cfg = _cfg(repo, net_enforce=True, max_cycles=1, confirm_handoff=False)
        out = Orchestrator(cfg, arch, builder, AutoApprove(),
                           log=lambda m: None).run()
        return out, arch

    def _repo(self, d):
        repo = Path(d)
        _git_init(repo)
        (repo / "seed.md").write_text("seed\n", encoding="utf-8")
        _git_commit_all(repo)
        return repo

    def test_key_in_the_design_turns_adr_blocks_before_the_builder_runs(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(d)
            builder = MockBackend(default_low_scenario("demo"))
            out, _ = self._run_with(repo, 1, f"# ADR\nkey = '{self._KEY}'\n", builder)
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("architect design", out.reason)
            # Knowable before dispatch — it must not cost a builder turn.
            self.assertEqual(builder._cycle[ROLE_BUILDER], 0)

    def test_key_in_the_review_turn_blocks(self):
        # The review turn runs AFTER the net, so its writes previously reached
        # neither layer this cycle and became baseline dirt in the next.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(d)
            builder = MockBackend(default_low_scenario("demo"))
            out, arch = self._run_with(repo, 2, f"# ADR\nkey = '{self._KEY}'\n", builder)
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("architect review", out.reason)
            self.assertEqual(arch.turns, 2)  # it really did reach the review turn

    def test_pre_existing_dirt_is_not_charged_to_the_architect(self):
        # The delta's whole premise, applied to this turn too: a key that was
        # ALREADY sitting in the tree when the cycle started is not something
        # this Architect turn wrote. Charging it would resurrect the failure the
        # delta rework exists to fix — a dispatch blocked on somebody else's
        # file, whose only workaround is to stop using the tool.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(d)
            (repo / "old_scratch.py").write_text(f"k = '{self._KEY}'\n", encoding="utf-8")
            builder = MockBackend(default_low_scenario("demo"))
            out, _ = self._run_with(repo, 1, "# ADR-9\nA design record.\n", builder)
            self.assertEqual(out.status, DONE, out.reason)

    def test_an_ordinary_adr_is_not_blocked_by_the_builders_fence(self):
        # The other half, and the reason this is secret-only: the ADR is out of
        # every ```scope``` fence by design (the fence bounds the BUILDER). If
        # the Architect's delta were judged against it, step 8 of its own
        # protocol would fail every cycle.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = self._repo(d)
            builder = MockBackend(default_low_scenario("demo"))
            out, _ = self._run_with(repo, 1, "# ADR-9\nA design record.\n", builder)
            self.assertEqual(out.status, DONE, out.reason)
            self.assertTrue((repo / "docs" / "architecture" / "ADR-9.md").is_file())


class _RejectGate:
    """A human that declines every gate."""

    def confirm(self, prompt: str) -> bool:
        return False


def _high_scenario() -> Scenario:
    handoff = (
        "# HANDOFF\n## 5. 게이트\n### Gate 1\n- 작업: x\n\n"
        "```tiers\ngate 1: HIGH\n```\n```scope\nsrc/net.py\n```\n"
    )
    result = "```verdicts\ngate 1: status=completed tier=HIGH panel=PASS\n```\n"
    return Scenario(
        handoffs=[handoff],
        results=[result],
        changesets=[[Change(path="src/net.py", content="x = 1\n")]],
        reviews=["```control\nverdict: DONE\n```"],
    )


class TestHumanGates(unittest.TestCase):
    def test_high_pass_completes_with_signoff(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            _git_init(Path(d))
            cfg = _cfg(Path(d))
            mock = MockBackend(_high_scenario())
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run()
            self.assertEqual(out.status, DONE, out.reason)

    def test_high_decline_is_held(self):
        # confirm_handoff False isolates the HIGH end sign-off as the only gate.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            _git_init(Path(d))
            cfg = _cfg(Path(d), confirm_handoff=False)
            mock = MockBackend(_high_scenario())
            out = Orchestrator(cfg, mock, mock, _RejectGate(), log=lambda m: None).run()
            self.assertEqual(out.status, HELD, out.reason)


class TestBuildAuditChallengeEvidence(unittest.TestCase):
    def setUp(self):
        # Serialization tests only; no real dispatch or Git snapshot claim.
        state = mock.patch("orchestrator.receipt.code_state", return_value={"schema": "git-relevant-state.v1", "sha256": "fixture"})
        state.start()
        self.addCleanup(state.stop)

    @staticmethod
    def _audit(audit_dir: Path, *, event: str = "challenge_dispatch") -> BuildAudit:
        audit = BuildAudit(
            audit_dir=audit_dir,
            repo=audit_dir,
            handoff_name="HANDOFF.md",
            builder_vendor="claude",
            backend="real",
            event=event,
            task_id=receipt.task_identity(audit_dir, "HANDOFF.md"),
            policy_hash="test-policy",
        )
        audit.set_handoff("draft text")
        return audit

    @staticmethod
    def _binding(audit_dir):
        return dict(repo=audit_dir, task_id=receipt.task_identity(audit_dir, "HANDOFF.md"),
                    policy_hash="test-policy")

    def test_event_defaults_to_builder_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit = BuildAudit(
                audit_dir=audit_dir,
                repo=audit_dir,
                handoff_name="HANDOFF.md",
                builder_vendor="claude",
                backend="real",
            )
            audit.attempted()
            record = json.loads(audit.path.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(record["event"], "builder_dispatch")

    def test_challenge_event_is_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit = self._audit(audit_dir)
            audit.attempted()
            record = json.loads(audit.path.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(record["event"], "challenge_dispatch")

    def test_content_hash_matches_digest(self):
        value = "draft text"
        self.assertEqual(receipt.content_hash(value), receipt._digest(value))

    def test_find_challenge_evidence_matches_record(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit = self._audit(audit_dir)
            audit.attempted()
            audit.terminal(
                status="challenged",
                outcome="CHALLENGED",
                reason_code="challenge_complete",
                attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"),
                code_state=receipt.code_state(audit_dir),
            )
            self.assertTrue(
                receipt.find_challenge_evidence(
                    audit_dir, receipt.content_hash("draft text"), **self._binding(audit_dir)
                )
            )

    def test_find_challenge_evidence_rejects_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit = self._audit(audit_dir)
            audit.attempted()
            audit.terminal(
                status="challenged",
                outcome="CHALLENGED",
                reason_code="challenge_complete",
                attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"),
            )
            self.assertFalse(
                receipt.find_challenge_evidence(
                    audit_dir, receipt.content_hash("other text"), **self._binding(audit_dir)
                )
            )

    def test_find_challenge_evidence_ignores_builder_event(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit = self._audit(audit_dir, event="builder_dispatch")
            audit.attempted()
            audit.terminal(
                status="challenged",
                outcome="CHALLENGED",
                reason_code="challenge_complete",
                attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"),
            )
            self.assertFalse(
                receipt.find_challenge_evidence(
                    audit_dir, receipt.content_hash("draft text"), **self._binding(audit_dir)
                )
            )

    def test_find_challenge_evidence_is_false_when_audit_file_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(
                receipt.find_challenge_evidence(
                    Path(d) / "nonexistent", receipt.content_hash("draft text"), **self._binding(Path(d))
                )
            )

    def test_find_challenge_evidence_ignores_non_object_json(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit_dir.mkdir(exist_ok=True)
            (audit_dir / "receipt-corrupt.json").write_text(
                "[]\n", encoding="utf-8"
            )
            self.assertFalse(
                receipt.find_challenge_evidence(
                    audit_dir, receipt.content_hash("draft text"), **self._binding(audit_dir)
                )
            )

    def test_find_challenge_evidence_ignores_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            audit_dir.mkdir(exist_ok=True)
            (audit_dir / "receipt-corrupt.json").write_bytes(b"\xff\xfe\n")
            self.assertFalse(
                receipt.find_challenge_evidence(
                    audit_dir, receipt.content_hash("draft text"), **self._binding(audit_dir)
                )
            )

    def test_count_consecutive_challenge_rounds_is_zero_without_audit_log(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(receipt.count_consecutive_challenge_rounds(Path(d), "HANDOFF.md", **self._binding(Path(d))), 0)

    def test_count_consecutive_challenge_rounds_counts_challenged_terminals(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            for _ in range(3):
                audit = self._audit(audit_dir)
                audit.attempted()
                audit.terminal(status="challenged", outcome=CHALLENGED,
                               reason_code="challenge_complete", attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"))
            self.assertEqual(receipt.count_consecutive_challenge_rounds(audit_dir, "HANDOFF.md", **self._binding(audit_dir)), 3)

    def test_count_consecutive_challenge_rounds_stops_at_successful_builder_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            before = self._audit(audit_dir)
            before.terminal(status="challenged", outcome=CHALLENGED,
                            reason_code="challenge_complete", attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"))
            builder = self._audit(audit_dir, event="builder_dispatch")
            builder.terminal(status="built", outcome=BUILT,
                             reason_code="built_low", attempts=1)
            after = self._audit(audit_dir)
            after.terminal(status="challenged", outcome=CHALLENGED,
                           reason_code="challenge_complete", attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"))
            self.assertEqual(receipt.count_consecutive_challenge_rounds(audit_dir, "HANDOFF.md", **self._binding(audit_dir)), 1)

    def test_count_consecutive_challenge_rounds_skips_blocked_challenges(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            for status in ("challenged", "blocked", "challenged"):
                audit = self._audit(audit_dir)
                audit.terminal(status=status, outcome=status.upper(),
                               reason_code="challenge_complete", attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"))
            self.assertEqual(receipt.count_consecutive_challenge_rounds(audit_dir, "HANDOFF.md", **self._binding(audit_dir)), 2)

    def test_count_consecutive_challenge_rounds_ignores_other_handoff_names(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d)
            other = BuildAudit(audit_dir, audit_dir, "OTHER.md", "claude", "real",
                               event="challenge_dispatch", task_id="other-task", policy_hash="test-policy")
            other.set_handoff("draft text")
            other.terminal(status="challenged", outcome=CHALLENGED,
                           reason_code="challenge_complete", attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"))
            current = self._audit(audit_dir)
            current.terminal(status="challenged", outcome=CHALLENGED,
                             reason_code="challenge_complete", attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"))
            self.assertEqual(receipt.count_consecutive_challenge_rounds(audit_dir, "HANDOFF.md", **self._binding(audit_dir)), 1)


class TestChallenge(unittest.TestCase):
    def test_codex_only_challenge_unlocks_high_builder_without_claude(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            draft = "# HIGH draft\n"
            (repo / bus.HANDOFF).write_text(draft, encoding="utf-8")
            cfg, orchestrator = self._orchestrator(
                repo, root / "audit", routing_preset="codex_only"
            )
            backend = mock.Mock(spec=Backend)
            backend.invoke.return_value = Turn(text="independent critique")
            with mock.patch("orchestrator.controller.make_backend", return_value=backend) as factory:
                blocked = orchestrator._resolve_builder_profile(
                    draft, {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
                )
                self.assertEqual(blocked.status, BLOCKED)
                factory.assert_not_called()
                outcome = orchestrator.run_challenge()
                self.assertEqual(outcome.status, CHALLENGED, outcome.reason)
                factory.assert_called_once_with("codex")
                self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("challenger_high", "codex_only").model)
                self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("challenger_high", "codex_only").effort)
                # Builder dispatch starts with the original config, not challenge overrides.
                builder = Orchestrator(cfg, backend, backend, AutoApprove(), log=lambda m: None)
                resolved = builder._resolve_builder_profile(
                    draft, {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_NORMAL}
                )
                self.assertIsNone(resolved)
                self.assertEqual(factory.call_args_list, [mock.call("codex"), mock.call("codex")])
                self.assertEqual(builder.cfg.builder_model, _policy_profile("builder_high", "codex_only").model)
                stale = Orchestrator(cfg, backend, backend, AutoApprove(), log=lambda m: None)
                changed = stale._resolve_builder_profile(
                    draft + "changed", {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
                )
                self.assertEqual(changed.status, BLOCKED)
                self.assertIn("no matching challenger_high evidence", changed.reason)
                self.assertEqual(factory.call_count, 2)

    @staticmethod
    def _audit(cfg: Config) -> BuildAudit:
        return BuildAudit(
            audit_dir=Path(cfg.audit_dir),
            repo=Path(cfg.repo),
            handoff_name=cfg.handoff_name,
            builder_vendor=cfg.builder_vendor,
            backend=cfg.backend,
            event="challenge_dispatch",
            **_challenge_binding(cfg),
        )

    @staticmethod
    def _orchestrator(repo: Path, audit_dir: Path, *, routing_preset: str = ""):
        _git_init(repo)
        _git_commit_all(repo)
        cfg = Config(
            repo=repo,
            backend="real",
            audit_dir=audit_dir,
            routing_preset=routing_preset,
        )
        backend = mock.Mock(spec=Backend)
        return cfg, Orchestrator(cfg, backend, backend, AutoApprove(), log=lambda m: None)

    @staticmethod
    def _record_challenged_rounds(cfg: Config, count: int) -> None:
        for _ in range(count):
            audit = TestChallenge._audit(cfg)
            audit.set_handoff((cfg.repo / cfg.handoff_name).read_text(encoding="utf-8"))
            audit.attempted()
            audit.terminal(status="challenged", outcome=CHALLENGED,
                           reason_code="challenge_complete", attempts=1, required=True,
                           challenge_result_hash=receipt.content_hash("critique"))

    def test_run_challenge_writes_critique_and_returns_challenged(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            cfg, orchestrator = self._orchestrator(repo, root / "audit")
            backend = mock.Mock(spec=Backend)
            backend.invoke.return_value = Turn(text="critique text")

            with mock.patch("orchestrator.controller.make_backend", return_value=backend):
                outcome = orchestrator._run_challenge(self._audit(cfg))

            self.assertEqual(outcome.status, CHALLENGED)
            self.assertEqual(
                (repo / "CHALLENGE.md").read_text(encoding="utf-8"),
                "critique text",
            )

    def test_challenger_returns_text_only_and_parent_writes_challenge_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            cfg, orchestrator = self._orchestrator(repo, root / "audit")
            backend = mock.Mock(spec=Backend)
            backend.invoke.return_value = Turn(text="parent-owned critique")

            self.assertFalse((repo / "CHALLENGE.md").exists())
            with mock.patch("orchestrator.controller.make_backend", return_value=backend):
                outcome = orchestrator._run_challenge(self._audit(cfg))

            self.assertEqual(outcome.status, CHALLENGED)
            backend.invoke.assert_called_once()
            self.assertEqual(
                (repo / "CHALLENGE.md").read_text(encoding="utf-8"),
                "parent-owned critique",
            )

    def test_missing_draft_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            cfg, orchestrator = self._orchestrator(repo, root / "audit")

            outcome = orchestrator.run_challenge()

            self.assertEqual(outcome.status, BLOCKED)
            self.assertIn("to challenge", outcome.reason)

    def test_routing_config_error_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            _cfg_obj, orchestrator = self._orchestrator(
                repo, root / "audit", routing_preset="nonexistent"
            )

            outcome = orchestrator.run_challenge()

            self.assertEqual(outcome.status, BLOCKED)
            self.assertIn("routing config or evidence error", outcome.reason)

    def test_run_challenge_receipt_records_event_and_routing_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            audit_dir = root / "audit"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            cfg, orchestrator = self._orchestrator(repo, audit_dir)
            backend = mock.Mock(spec=Backend)
            backend.invoke.return_value = Turn(text="critique text")

            with mock.patch("orchestrator.controller.make_backend", return_value=backend):
                outcome = orchestrator.run_challenge()

            self.assertEqual(outcome.status, CHALLENGED)
            records = [
                json.loads(line)
                for line in (audit_dir / "build-audit.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(records[0]["event"], "challenge_dispatch")
            self.assertEqual(records[-1]["status"], "challenged")
            self.assertEqual(records[-1]["routing_preset"], "claude_only")
            self.assertEqual(records[-1]["logical_profile"], "challenger_high")
            self.assertEqual(records[-1]["model"], _policy_profile("challenger_high").model)
            self.assertEqual(records[-1]["effort"], _policy_profile("challenger_high").effort)

    def test_round_cap_blocks_without_invoking_challenger(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            cfg, orchestrator = self._orchestrator(repo, root / "audit")
            self._record_challenged_rounds(cfg, cfg.max_challenge_rounds)

            outcome = orchestrator.run_challenge()

            self.assertEqual(outcome.status, BLOCKED)
            self.assertIn("challenge round cap reached", outcome.reason)
            orchestrator.builder.invoke.assert_not_called()

    def test_round_cap_acknowledgement_invokes_challenger_and_records_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            audit_dir = root / "audit"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            cfg, orchestrator = self._orchestrator(repo, audit_dir)
            cfg.acknowledge_challenge_round_cap = True
            self._record_challenged_rounds(cfg, cfg.max_challenge_rounds)
            backend = mock.Mock(spec=Backend)
            backend.invoke.return_value = Turn(text="critique text")

            with mock.patch("orchestrator.controller.make_backend", return_value=backend):
                outcome = orchestrator.run_challenge()

            self.assertEqual(outcome.status, CHALLENGED)
            backend.invoke.assert_called_once()
            record = json.loads((audit_dir / "build-audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
            self.assertTrue(record["round_cap_acknowledged"])

    def test_round_cap_allows_challenger_below_threshold(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "repo"
            repo.mkdir()
            (repo / bus.HANDOFF).write_text("# draft\n", encoding="utf-8")
            cfg, orchestrator = self._orchestrator(repo, root / "audit")
            self._record_challenged_rounds(cfg, cfg.max_challenge_rounds - 1)
            backend = mock.Mock(spec=Backend)
            backend.invoke.return_value = Turn(text="critique text")

            with mock.patch("orchestrator.controller.make_backend", return_value=backend):
                outcome = orchestrator.run_challenge()

            self.assertEqual(outcome.status, CHALLENGED)
            backend.invoke.assert_called_once()


class TestBuildFromHandoff(unittest.TestCase):
    """run_from_handoff: single-shot Builder pass from an on-disk HANDOFF.md
    (the interactive Architect's auto-dispatch path). No headless architect."""

    def _resolve_builder_profile(self, **cfg_overrides):
        audit_tmp = tempfile.TemporaryDirectory(prefix="dinner-harness-challenge-test-")
        self.addCleanup(audit_tmp.cleanup)
        options = {
            "backend": "real",
            "builder_vendor": "",
            "audit_dir": Path(audit_tmp.name),
        }
        options.update(cfg_overrides)
        repo = Path(audit_tmp.name) / "repo"
        repo.mkdir()
        _git_init(repo)
        _git_commit_all(repo)
        options["audit_dir"] = Path(audit_tmp.name) / "audit"
        cfg = _cfg(repo, **options)
        original_builder = object()
        orchestrator = Orchestrator(
            cfg, original_builder, original_builder, AutoApprove(), log=lambda m: None
        )
        return orchestrator, original_builder

    @staticmethod
    def _record_challenge_evidence(orchestrator, handoff_text: str) -> None:
        audit = BuildAudit(
            audit_dir=Path(orchestrator.cfg.audit_dir),
            repo=Path(orchestrator.cfg.repo),
            handoff_name=orchestrator.cfg.handoff_name,
            builder_vendor=orchestrator.cfg.builder_vendor,
            backend=orchestrator.cfg.backend,
            event="challenge_dispatch",
            **_challenge_binding(orchestrator.cfg),
        )
        audit.set_handoff(handoff_text)
        audit.attempted()
        audit.terminal(
            status="challenged",
            outcome=CHALLENGED,
            reason_code="challenge_complete",
            attempts=1, required=True, challenge_result_hash=receipt.content_hash("critique"),
            code_state=receipt.code_state(Path(orchestrator.cfg.repo)),
        )

    def test_receipt_terminal_records_routing_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d) / "audit"
            audit = BuildAudit(
                audit_dir=audit_dir,
                repo=Path(d),
                handoff_name="HANDOFF.md",
                builder_vendor="codex",
                backend="real",
            )
            audit.set_handoff("HANDOFF text")
            audit.attempted()
            audit.terminal(
                status="built",
                outcome="BUILT",
                reason_code="built_low",
                attempts=1,
                routing_preset="hybrid",
                logical_profile="builder_normal",
                model="gpt-5.6-terra",
                effort="medium",
            )
            record = json.loads(audit.path.read_text(encoding="utf-8").splitlines()[-1])

            self.assertEqual(record["routing_preset"], "hybrid")
            self.assertEqual(record["logical_profile"], "builder_normal")
            self.assertEqual(record["model"], "gpt-5.6-terra")
            self.assertEqual(record["effort"], "medium")

    def test_receipt_terminal_remains_content_free(self):
        with tempfile.TemporaryDirectory() as d:
            audit_dir = Path(d) / "audit"
            audit = BuildAudit(
                audit_dir=audit_dir,
                repo=Path(d),
                handoff_name="HANDOFF.md",
                builder_vendor="codex",
                backend="real",
            )
            audit.set_handoff("HANDOFF text")
            audit.attempted()
            audit.terminal(
                status="built",
                outcome="BUILT",
                reason_code="built_low",
                attempts=1,
                routing_preset="hybrid",
                logical_profile="builder_normal",
                model="gpt-5.6-terra",
                effort="medium",
            )
            record = json.loads(audit.path.read_text(encoding="utf-8").splitlines()[-1])

            self.assertEqual(
                set(record),
                {
                    "schema", "timestamp", "dispatch_id", "event",
                    "repo_sha256", "handoff_name_sha256", "builder_vendor",
                    "backend", "orchestrator_sha256", "handoff_sha256", "status",
                    "outcome", "reason_code", "attempts", "duration_ms",
                    "routing_preset", "logical_profile", "model", "effort",
                    "task_id", "policy_sha256",
                },
            )

    def test_resolved_builder_profile_metadata_is_recorded(self):
        orchestrator, _ = self._resolve_builder_profile()
        with mock.patch("orchestrator.controller.make_backend", return_value=object()):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_NORMAL}
            )

        self.assertIsNone(outcome)
        config = routing.load_routing_config(routing.default_routing_path())
        profile = routing.resolve_profile(config, "claude_only", "builder_normal")
        self.assertEqual(
            orchestrator._resolved_builder_profile,
            {
                "routing_preset": "claude_only",
                "logical_profile": "builder_normal",
                "model": profile.model,
                "effort": profile.effort,
                "override_fields": [],
                "policy_hash": routing.policy_digest(config, "claude_only"),
                "account_access": "unknown",
            },
        )

    def test_explicit_builder_model_override_records_resolved_profile(self):
        orchestrator, _ = self._resolve_builder_profile(builder_model="existing-model")
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_NORMAL}
            )

        self.assertIsNone(outcome)
        self.assertEqual(orchestrator._resolved_builder_profile["override_fields"], ["model"])
        self.assertEqual(orchestrator._resolved_builder_profile["model"], "existing-model")
        self.assertTrue(orchestrator._resolved_builder_profile["effort"])
        make_backend.assert_called_once_with("claude")

    def test_real_low_normal_resolves_hybrid_builder_normal(self):
        orchestrator, _ = self._resolve_builder_profile(routing_preset="hybrid")
        routed_builder = object()
        with mock.patch("orchestrator.controller.make_backend", return_value=routed_builder):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_NORMAL}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_vendor, "codex")
        self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("builder_normal", "hybrid").model)
        self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("builder_normal", "hybrid").effort)
        self.assertIs(orchestrator.builder, routed_builder)

    def test_real_compute_low_resolves_hybrid_builder_low(self):
        orchestrator, _ = self._resolve_builder_profile(routing_preset="hybrid")
        with mock.patch("orchestrator.controller.make_backend", return_value=object()):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_LOW}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_vendor, "codex")
        self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("builder_low", "hybrid").model)
        self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("builder_low", "hybrid").effort)

    def test_real_compute_high_on_low_risk_resolves_hybrid_builder_high(self):
        orchestrator, _ = self._resolve_builder_profile(routing_preset="hybrid")
        with mock.patch("orchestrator.controller.make_backend", return_value=object()):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_HIGH}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_vendor, "codex")
        self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("builder_high", "hybrid").model)
        self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("builder_high", "hybrid").effort)

    def test_real_low_normal_resolves_claude_only_builder_normal(self):
        orchestrator, _ = self._resolve_builder_profile(routing_preset="claude_only")
        with mock.patch("orchestrator.controller.make_backend", return_value=object()):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_NORMAL}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_vendor, "claude")
        self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("builder_normal", "claude_only").model)
        self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("builder_normal", "claude_only").effort)

    def test_real_high_without_challenge_evidence_is_blocked(self):
        orchestrator, _ = self._resolve_builder_profile()
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
            )

        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.status, BLOCKED)
        self.assertIn("no matching challenger_high evidence", outcome.reason)
        make_backend.assert_not_called()

    def test_real_high_without_override_resolves_hybrid_builder_high(self):
        orchestrator, _ = self._resolve_builder_profile(routing_preset="hybrid")
        self._record_challenge_evidence(orchestrator, "HANDOFF text")
        with mock.patch("orchestrator.controller.make_backend", return_value=object()):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_NORMAL}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_vendor, "codex")
        self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("builder_high", "hybrid").model)
        self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("builder_high", "hybrid").effort)

    def test_real_high_challenge_evidence_for_changed_draft_is_blocked(self):
        orchestrator, _ = self._resolve_builder_profile()
        self._record_challenge_evidence(orchestrator, "HANDOFF text")
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text changed",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
            )

        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.status, BLOCKED)
        self.assertIn("no matching challenger_high evidence", outcome.reason)
        make_backend.assert_not_called()

    def test_real_high_with_builder_model_override_is_blocked(self):
        orchestrator, _ = self._resolve_builder_profile(builder_model="custom-model")
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
            )
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.status, BLOCKED)
        self.assertIn("override", outcome.reason)
        make_backend.assert_not_called()

    def test_real_high_with_builder_effort_override_is_blocked(self):
        orchestrator, _ = self._resolve_builder_profile(builder_effort="high")
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
            )
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.status, BLOCKED)
        self.assertIn("override", outcome.reason)
        make_backend.assert_not_called()

    def test_real_high_with_exact_builder_profile_override_is_allowed(self):
        profile = _policy_profile("builder_high")
        orchestrator, _ = self._resolve_builder_profile(
            builder_model=profile.model, builder_effort=profile.effort,
        )
        self._record_challenge_evidence(orchestrator, "HANDOFF text")
        with mock.patch("orchestrator.controller.make_backend", return_value=object()) as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_NORMAL}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_model, profile.model)
        self.assertEqual(orchestrator.cfg.builder_effort, profile.effort)
        make_backend.assert_called_once_with("claude")

    def test_real_high_claude_vendor_uses_claude_builder_high_profile(self):
        orchestrator, _ = self._resolve_builder_profile(builder_vendor="claude")
        self._record_challenge_evidence(orchestrator, "HANDOFF text")
        with mock.patch("orchestrator.controller.make_backend", return_value=object()):
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_HIGH}, {"1": bus.COMPUTE_HIGH}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_vendor, "claude")
        self.assertEqual(orchestrator.cfg.builder_model, _policy_profile("builder_high", "claude_only").model)
        self.assertEqual(orchestrator.cfg.builder_effort, _policy_profile("builder_high", "claude_only").effort)

    def test_real_low_explicit_model_override_resolves_remaining_fields(self):
        orchestrator, original_builder = self._resolve_builder_profile(
            builder_model="existing-model"
        )
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_NORMAL}
            )
        self.assertIsNone(outcome)
        self.assertEqual(orchestrator.cfg.builder_model, "existing-model")
        self.assertIs(orchestrator.builder, make_backend.return_value)
        self.assertTrue(orchestrator.cfg.builder_effort)
        make_backend.assert_called_once_with("claude")

    def test_real_unknown_preset_is_blocked_as_routing_config_error(self):
        orchestrator, _ = self._resolve_builder_profile(routing_preset="nonexistent")
        with mock.patch("orchestrator.controller.make_backend") as make_backend:
            outcome = orchestrator._resolve_builder_profile(
                "HANDOFF text",
                {"1": bus.TIER_LOW}, {"1": bus.COMPUTE_NORMAL}
            )
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.status, BLOCKED)
        self.assertIn("routing config error", outcome.reason)
        make_backend.assert_not_called()

    def test_built_from_existing_handoff(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            # default_low_scenario's handoff carries a `gate 1: LOW` tiers fence.
            sc = default_low_scenario("demo")
            (repo / bus.HANDOFF).write_text(sc.handoffs[0], encoding="utf-8")
            cfg = _cfg(repo)
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertTrue((repo / bus.RESULT).is_file())

    def test_stale_handoff_warns_without_blocking_the_build(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            sc = default_low_scenario("demo")
            (repo / bus.HANDOFF).write_text(sc.handoffs[0], encoding="utf-8")
            (repo / "HANDOFF_OTHER.md").write_text("# old specification\n", encoding="utf-8")
            log: list[str] = []
            mock = MockBackend(sc)
            out = Orchestrator(
                _cfg(repo), mock, mock, AutoApprove(), log=log.append
            ).run_from_handoff()

            self.assertEqual(out.status, BUILT, out.reason)
            self.assertTrue(any("HANDOFF_OTHER.md" in message for message in log))

    def test_receipt_records_only_metadata_after_a_real_git_build(self):
        # Receipt output must live outside the target repo and must not copy the
        # handoff's text. The Builder uses the real git delta path, not an
        # injected Turn.changeset, so the same safety boundary production uses
        # passes before a BUILT receipt is emitted.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            nonce = "receipt-must-not-store-this-handoff-content"
            handoff = (
                f"# {nonce}\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n"
            )
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            backend = _TamperingBackend(repo, "allowed.py", "VALUE = 1\n")
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertEqual(out.receipt_path, audit_dir / "build-audit.jsonl")
            records = [json.loads(line) for line in out.receipt_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([record["status"] for record in records], ["attempted", "built"])
            self.assertEqual(records[-1]["outcome"], BUILT)
            self.assertEqual(records[-1]["reason_code"], "built_low")
            serialized = out.receipt_path.read_text(encoding="utf-8")
            self.assertNotIn(nonce, serialized)
            self.assertNotIn(str(repo), serialized)
            self.assertIn("handoff_sha256", serialized)
            fingerprints = [record["orchestrator_sha256"] for record in records]
            self.assertEqual(fingerprints[0], fingerprints[1])
            self.assertRegex(fingerprints[0], r"^[0-9a-f]{64}$")

    def test_vendor_error_text_never_enters_the_receipt(self):
        # Backend stderr is vendor-controlled and can echo task content. The
        # audit may classify the failure, but must not retain that raw string.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            leaked = "vendor-stderr-must-not-enter-audit"

            class _Errors(Backend):
                name = "error"

                def invoke(self, role, prompt, cfg):
                    return Turn(error=leaked)

            backend = _Errors()
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertIn(f"builder error: {leaked}", out.reason)
            self.assertIn("delta checks completed", out.reason)
            serialized = out.receipt_path.read_text(encoding="utf-8")
            self.assertNotIn(leaked, serialized)
            self.assertIn('"reason_code":"builder_error"', serialized)

    def test_vendor_exception_is_sanitized_and_delta_checked_before_audit_close(self):
        # Backend exceptions may include prompt/output. Normalize the failure,
        # inspect partial edits, and close the audit without retaining that text.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            leaked = "backend-exception-must-not-enter-audit"

            class _Explodes(Backend):
                name = "explodes"

                def invoke(self, role, prompt, cfg):
                    raise RuntimeError(leaked)

            backend = _Explodes()
            outcome = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(outcome.status, BLOCKED)
            self.assertIn("vendor invocation failed (RuntimeError)", outcome.reason)
            self.assertIn("delta checks completed", outcome.reason)
            self.assertNotIn(leaked, outcome.reason)
            serialized = (audit_dir / "build-audit.jsonl").read_text(encoding="utf-8")
            records = [json.loads(line) for line in serialized.splitlines()]
            self.assertEqual([record["status"] for record in records], ["attempted", "blocked"])
            self.assertEqual(records[-1]["outcome"], BLOCKED)
            self.assertEqual(records[-1]["reason_code"], "builder_error")
            self.assertNotIn(leaked, serialized)

    def test_cli_refuses_an_audit_directory_inside_the_real_git_worktree(self):
        # A terminal receipt written under --repo lands after the net snapshot,
        # so it would be target dirt that this dispatch never judged.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "work"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text("# H\n", encoding="utf-8")
            with mock.patch("sys.stdout", new_callable=io.StringIO), \
                 mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
                status = orchestrate.main([
                    "build", "--repo", str(repo), "--backend", "mock",
                    "--audit-dir", str(repo / "audit"),
                ])
            self.assertEqual(status, 2)
            self.assertIn("audit_dir must be outside repo", stderr.getvalue())

    def test_safety_block_never_receives_a_built_receipt(self):
        # Outcome-only assertions are insufficient: a receipt mutation could
        # still falsely claim success while the controller correctly BLOCKs.
        # Drive the safety net through an actual git worktree delta.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            backend = _TamperingBackend(repo, "forbidden.py", "VALUE = 1\n")
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertTrue(out.reason.startswith("safety net blocked the changeset"))
            records = [json.loads(line) for line in out.receipt_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(records[-1]["status"], "blocked")
            self.assertNotEqual(records[-1]["status"], "built")
            self.assertEqual(records[-1]["reason_code"], "safety_net")

    def test_scope_block_restores_a_tracked_file_to_its_pre_turn_content(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            outside = repo / "outside.py"
            outside.write_text("VALUE = 'before'\n", encoding="utf-8")
            _git_commit_all(repo)

            backend = _TamperingBackend(repo, "outside.py", "VALUE = 'builder'\n")
            out = Orchestrator(
                _cfg(repo, net_enforce=True), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()

            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(
                out.reason,
                "safety net blocked the changeset (rolled back 1 file(s), 0 left in place)",
            )
            self.assertEqual(outside.read_text(encoding="utf-8"), "VALUE = 'before'\n")

    def test_scope_block_restores_a_dirty_tracked_file_to_the_manual_edit(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            outside = repo / "outside.py"
            outside.write_text("VALUE = 'committed'\n", encoding="utf-8")
            _git_commit_all(repo)
            outside.write_text("VALUE = 'manual'\n", encoding="utf-8")

            backend = _TamperingBackend(repo, "outside.py", "VALUE = 'builder'\n")
            out = Orchestrator(
                _cfg(repo, net_enforce=True), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()

            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(outside.read_text(encoding="utf-8"), "VALUE = 'manual'\n")

    def test_scope_block_leaves_a_new_out_of_scope_file_in_place(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            _git_commit_all(repo)

            created = repo / "created.py"
            backend = _TamperingBackend(repo, "created.py", "VALUE = 'builder'\n")
            out = Orchestrator(
                _cfg(repo, net_enforce=True), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()

            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("rolled back 0 file(s), 1 left in place", out.reason)
            self.assertEqual(created.read_text(encoding="utf-8"), "VALUE = 'builder'\n")

    def test_secret_block_does_not_restore_an_in_scope_file(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            allowed = repo / "allowed.py"
            allowed.write_text("VALUE = 'before'\n", encoding="utf-8")
            _git_commit_all(repo)
            secret = "AKIA" + "IOSFODNN7EXAMPLE"
            changed = f"aws_key = '{secret}'\n"

            backend = _TamperingBackend(repo, "allowed.py", changed)
            out = Orchestrator(
                _cfg(repo, net_enforce=True), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()

            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(out.reason, "safety net blocked the changeset")
            self.assertEqual(allowed.read_text(encoding="utf-8"), changed)

    def test_secret_and_scope_block_does_not_restore_the_file(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            forbidden = repo / "forbidden.py"
            forbidden.write_text("VALUE = 'before'\n", encoding="utf-8")
            _git_commit_all(repo)
            secret = "AKIA" + "IOSFODNN7EXAMPLE"
            changed = f"aws_key = '{secret}'\n"

            backend = _TamperingBackend(repo, "forbidden.py", changed)
            out = Orchestrator(
                _cfg(repo, net_enforce=True), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()

            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("rolled back 0 file(s), 1 left in place", out.reason)
            self.assertEqual(forbidden.read_text(encoding="utf-8"), changed)

    def test_scope_block_restore_does_not_stage_the_file(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            (repo / "outside.py").write_text("VALUE = 'before'\n", encoding="utf-8")
            _git_commit_all(repo)

            backend = _TamperingBackend(repo, "outside.py", "VALUE = 'builder'\n")
            out = Orchestrator(
                _cfg(repo, net_enforce=True), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            cached = subprocess.run(
                ["git", "-C", str(repo), "diff", "--cached", "--quiet"],
                capture_output=True,
                text=True,
            )

            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(cached.returncode, 0, cached.stderr)

    def test_timeout_receipt_is_not_a_generic_block(self):
        # Timeout has a distinct operational remedy (inspect the preserved
        # worktree), so collapsing it to an undifferentiated block loses the
        # evidence the CLI just gained from --timeout-s.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )

            class _TimesOut(Backend):
                name = "timeout"

                def invoke(self, role, prompt, cfg):
                    return Turn(error="vendor turn timed out after 0.01s")

            backend = _TimesOut()
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("builder error: vendor turn timed out after 0.01s", out.reason)
            self.assertIn("delta checks completed", out.reason)
            records = [json.loads(line) for line in out.receipt_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(records[-1]["status"], "timeout")

    def test_first_builder_block_is_audited_without_reimplementation(self):
        # The old loop retried once but then called the final outcome BUILT even
        # when the second Builder also produced no implementation. That makes a
        # receipt only as trustworthy as the failure it is supposed to expose.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )

            class _Bails(Backend):
                name = "bails"

                def invoke(self, role, prompt, cfg):
                    return Turn(text="```verdicts\ngate 1: status=blocked tier=LOW\n```\n")

            backend = _Bails()
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(out.cycles, 1)
            self.assertEqual(out.blocked_gates, ["1"])
            records = [json.loads(line) for line in out.receipt_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(records[-1]["status"], "blocked")

    def test_blocked_verdict_does_not_trigger_implementation_retry(self):
        # A blocked report is an explicit outcome, not permission to retry writes.
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\nfeat.py\n```\n"
        sc = Scenario(
            handoffs=[handoff],
            results=[
                "bailed\n```verdicts\ngate 1: status=blocked tier=LOW\n```\n",
                "```verdicts\ngate 1: status=completed tier=LOW panel=PASS\n```\n",
            ],
            changesets=[[], [Change(path="feat.py", content="x = 1\n")]],
            reviews=[],
        )
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            cfg = _cfg(repo)
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(out.cycles, 1)
            self.assertEqual(mock._cycle[ROLE_BUILDER], 1)

    def test_built_reports_completed_and_remaining_gates_after_high_gate(self):
        handoff = (
            "# H\n```tiers\ngate 1: HIGH\ngate 2: LOW\n```\n"
            "```scope\nfeat.py\n```\n"
        )
        result = "```verdicts\ngate 1: status=completed tier=HIGH panel=PASS\n```\n"
        sc = Scenario(
            handoffs=[handoff],
            results=[result],
            changesets=[[Change(path="feat.py", content="x = 1\n")]],
            reviews=[],
        )
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            cfg = _cfg(repo)
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertEqual(out.completed_gates, ["1"])
            self.assertEqual(out.remaining_gates, ["2"])
            self.assertEqual(out.review_required_gate, "1")

    def test_missing_verdict_after_real_in_scope_delta_recovers_without_reimplementation(self):
        # This is the ProjectTetra failure shape: the real Builder changed an
        # allowed file and wrote a human report, but omitted the fence the
        # controller parses. The first delta must pass the same git-backed net
        # production uses before a second, verdict-only turn is allowed.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            handoff = (
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n"
            )
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            report = "[Gate 1] Status: completed (LOW)\nVerification: OK\n"

            class _MissingVerdictThenRecovers(Backend):
                name = "missing-verdict-then-recovers"

                def __init__(self):
                    self.prompts: list[str] = []
                    self.roles: list[str] = []

                def invoke(self, role, prompt, cfg):
                    self.prompts.append(prompt)
                    self.roles.append(role)
                    if len(self.prompts) == 1:
                        (repo / "allowed.py").write_text("VALUE = 1\n", encoding="utf-8")
                        return Turn(text=report)
                    return Turn(text=_CLEAN_VERDICT)

            backend = _MissingVerdictThenRecovers()
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertEqual(out.cycles, 2)
            self.assertEqual(len(backend.prompts), 2)
            self.assertEqual(backend.roles, [ROLE_BUILDER, vendors.ROLE_RECOVERY])
            self.assertIn("Read-only result-format recovery", backend.prompts[1])
            self.assertNotIn("Implement the HANDOFF", backend.prompts[1])
            result = (repo / bus.RESULT).read_text(encoding="utf-8")
            self.assertIn(report.strip(), result)
            self.assertIn(_CLEAN_VERDICT.strip(), result)
            records = [json.loads(line) for line in (audit_dir / "build-audit.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(records[-1]["status"], "built")
            self.assertEqual(records[-1]["attempts"], 2)

    def test_missing_verdict_out_of_scope_delta_blocks_without_recovery(self):
        # A missing fence is never proof of completion by itself. If the first
        # real git delta is out of scope, the net must block it before the
        # recovery path is reachable.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )

            class _MissingVerdictOutOfScope(Backend):
                name = "missing-verdict-out-of-scope"

                def __init__(self):
                    self.calls = 0

                def invoke(self, role, prompt, cfg):
                    self.calls += 1
                    (repo / "forbidden.py").write_text("VALUE = 1\n", encoding="utf-8")
                    return Turn(text="[Gate 1] Status: completed\n")

            backend = _MissingVerdictOutOfScope()
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertTrue(out.reason.startswith("safety net blocked the changeset"))
            self.assertEqual(backend.calls, 1)

    def test_verdict_recovery_cannot_make_an_in_scope_implementation_change(self):
        # Scope compliance is necessary but not sufficient here: the recovery
        # prompt promises a format-only turn. Letting it edit another allowed
        # file would turn a format repair into an unreviewed second build.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / "work"
            audit_dir = root / "audit"
            repo.mkdir()
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nfirst.py\nsecond.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )

            class _RecoveryEditsSource(Backend):
                name = "recovery-edits-source"

                def __init__(self):
                    self.calls = 0

                def invoke(self, role, prompt, cfg):
                    self.calls += 1
                    if self.calls == 1:
                        (repo / "first.py").write_text("FIRST = 1\n", encoding="utf-8")
                        return Turn(text="[Gate 1] completed\n")
                    (repo / "second.py").write_text("SECOND = 1\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _RecoveryEditsSource()
            out = Orchestrator(
                _cfg(repo, audit_dir=audit_dir), backend, backend, AutoApprove(),
                log=lambda m: None,
            ).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertEqual(out.reason, "read-only result recovery changed implementation")
            self.assertEqual(backend.calls, 2)
            self.assertTrue(out.implementation_observed)
            terminal = json.loads(out.receipt_path.read_text(encoding="utf-8").splitlines()[-1])
            self.assertTrue(terminal["implementation_observed"])
            self.assertEqual(terminal["status"], "blocked")

    def test_no_retry_on_completed_panel_fail(self):
        # A completed gate whose review panel FAILs is a legitimate advisory
        # outcome, not a bail: it must NOT be retried (which would clobber the
        # informative verdict the in-session review reads). One attempt only.
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\nfeat.py\n```\n"
        sc = Scenario(
            handoffs=[handoff],
            results=[
                "```verdicts\ngate 1: status=completed tier=LOW panel=FAIL\n```\n",
                "SECOND ATTEMPT SHOULD NOT RUN\n",
            ],
            changesets=[[Change(path="feat.py", content="x = 1\n")], []],
            reviews=[],
        )
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            cfg = _cfg(repo)
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertEqual(out.cycles, 1)  # no retry
            self.assertNotIn("SECOND ATTEMPT", (repo / bus.RESULT).read_text(encoding="utf-8"))

    def test_real_git_dispatch_does_not_block_on_its_own_handoff(self):
        # THE regression, driven the way production drives it. Real backends
        # leave Turn.changeset None (vendors.py), so the controller reads the
        # tree via git — and the handoff Claude writes right before dispatch is
        # untracked, so git reports it. The fence recipe lists files to EDIT,
        # never the spec itself, so judging bus artifacts against the fence made
        # every dispatch block on its own handoff. Injected-changeset tests hide
        # this completely; only a real repo shows it.
        #
        # The work lands in a NEW directory on purpose: plain `git status
        # --porcelain` collapses that to "src/", which matches no fence entry.
        # This test pins both the bus exemption and the -uall listing.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            handoff = ("# H\n```tiers\ngate 1: LOW\n```\n"
                       "```scope\nsrc/feature.py\nRESULT.md\n```\n")
            (repo / "HANDOFF_DELEGATE.md").write_text(handoff, encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True, handoff_name="HANDOFF_DELEGATE.md",
                       backend="mock")
            # The Builder must do the work DURING its turn. Creating src/ before
            # dispatch makes it pre-existing dirt, present in both snapshots and
            # therefore absent from the delta — the earlier cut of this test did
            # exactly that, so scope_check was never invoked on anything and
            # removing -uall broke nothing the suite could see.
            backend = _TamperingBackend(repo, "src/feature.py", "VALUE = 1\n")
            seen = _ScanSpy()
            with seen.patch():
                out = Orchestrator(cfg, backend, backend, AutoApprove(),
                                   log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertIn(("scope_check", "src/feature.py"), seen.calls,
                          f"scope_check never judged the new file: {seen.calls}")

    def test_secret_in_an_exempt_bus_file_is_still_caught(self):
        # Bus artifacts are exempt from SCOPE, never from SECRETS. A key pasted
        # into one is as leaked as one pasted into source.
        #
        # An earlier cut of this test asserted only `res.blocked` on a path that
        # was NOT scope-exempt, so scope_check blocked it and the assertion held
        # even with secret_scan removed from the handler list entirely. Grant
        # the exemption the test is about, and name the layer in the assertion.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            key = "AKIA" + "IOSFODNN7EXAMPLE"
            (repo / bus.HANDOFF).write_text(
                "# H\n```scope\nfeat.py\n```\n", encoding="utf-8")
            cfg = _cfg(repo, net_enforce=True)
            leaked = f"# RESULT\nused {key}\n"
            res = safety.scan([Change(path=bus.RESULT, content=leaked)], cfg,
                              scope_exempt={bus.RESULT})
            self.assertTrue(res.blocked, res.reasons)
            self.assertTrue(any("secret_scan" in r for r in res.reasons), res.reasons)
            # ...and the exemption really is in force: clean content passes even
            # though RESULT.md is nowhere in the fence.
            ok = safety.scan([Change(path=bus.RESULT, content="# RESULT\nfine\n")], cfg,
                             scope_exempt={bus.RESULT})
            self.assertFalse(ok.blocked, ok.reasons)

    def test_builder_editing_the_handoff_blocks(self):
        # scope_check re-reads the fence from disk at handler time, so a Builder
        # that edits the fence would be rewriting the rule it is judged by. The
        # controller still holds what it dispatched, and refuses the drift.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            handoff = ("# H\n```tiers\ngate 1: LOW\n```\n"
                       "```scope\nfeat.py\nRESULT.md\n```\n")
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            widened = handoff.replace("feat.py", "feat.py\n*")
            backend = _TamperingBackend(repo, bus.HANDOFF, widened)
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("altered or removed", out.reason)

    def test_builder_deleting_the_handoff_blocks(self):
        # Erasing the fence is the strongest edit of all: with the file gone the
        # handler finds nothing and fails OPEN, so the whole scope layer lifts.
        # An earlier cut guarded the drift check with `if on_disk.strip()`, which
        # skipped exactly this case — a Builder could delete the handoff and then
        # write anywhere, and the run still came back BUILT.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            backend = _TamperingBackend(repo, bus.HANDOFF, None, also_write="forbidden.py")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("altered or removed", out.reason)

    def test_builder_writing_an_unrelated_bus_file_is_not_exempt(self):
        # Bus files earn the scope exemption by being untouched. In the delegate
        # lane HANDOFF.md is not the dispatched spec — but it IS the fence an
        # interactive Claude session later reads, so a Builder must not get a
        # free write to it just because the name is on the bus list.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / "HANDOFF_DELEGATE.md").write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )
            backend = _TamperingBackend(repo, bus.HANDOFF, "```scope\n*\n```\n")
            cfg = _cfg(repo, net_enforce=True, handoff_name="HANDOFF_DELEGATE.md")
            out = Orchestrator(cfg, backend, backend, AutoApprove(),
                               log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)

    def test_undecodable_handoff_blocks_instead_of_crashing(self):
        # The tamper read lands on bytes the Builder just wrote. On a Korean
        # Windows box a naive text write is cp949, and Bus.read decodes UTF-8 —
        # that raised straight out of the CLI as a traceback. A file we cannot
        # read is a file we cannot vouch for: block, cleanly.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8",
            )

            class _Cp949Backend(Backend):
                name = "cp949"

                def invoke(self, role, prompt, cfg):
                    (repo / bus.HANDOFF).write_bytes("한글 스코프\n".encode("cp949"))
                    return Turn(text=_CLEAN_VERDICT)

            backend = _Cp949Backend()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("altered or removed", out.reason)

    def test_undecodable_handoff_on_entry_blocks(self):
        # The ENTRY read, not the tamper read. run_from_handoff opens the
        # handoff before anything else runs, and the existing cp949 test writes
        # its bad bytes from inside the backend — i.e. it only ever covered the
        # post-turn comparison, so the entry guard could be reverted with the
        # suite still green. A Notepad "ANSI" save is how this arrives.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_bytes(
                "# 한글 핸드오프\n```scope\n허용.md\n```\n".encode("cp949"))
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot read", out.reason)
            self.assertEqual(mock._cycle[ROLE_BUILDER], 0)  # never dispatched

    def test_oversized_changeset_skips_the_scan_in_dryrun(self):
        # dryrun promises not to BLOCK. It does not promise to spend minutes on
        # 2*N handler subprocesses — that is the stall the ceiling exists to
        # prevent, and the ceiling only short-circuited in enforce.
        #
        # Asserting BUILT here proves NOTHING: in dryrun the handlers only warn,
        # so the run ends BUILT whether the scan was skipped or ground through
        # every file. (An earlier cut of this test did exactly that and passed
        # with the fix reverted — 86s instead of instant.) Spy on the call.
        # Driven on the GIT path, per the ADR's testing rule: injecting
        # Turn.changeset is the one shape production never takes, and -uall is
        # precisely what makes the ceiling necessary, so the injected version
        # exercised none of the mechanism it claimed to cover.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator import controller as ctl
        from orchestrator.controller import _MAX_CHANGESET
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\nsrc/feature.py\n```\n"
        seen = []
        real_scan = ctl.safety.scan

        def _spy(changes, cfg, **kw):
            seen.append(sorted(c.path for c in changes))
            return real_scan(changes, cfg, **kw)

        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            _write_n_files(repo, _MAX_CHANGESET + 1)
            mock = MockBackend(default_low_scenario("demo"))
            mock.scenario.changesets = [None]
            ctl.safety.scan = _spy
            try:
                out = Orchestrator(_cfg(repo, net_enforce=False), mock, mock,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()
            finally:
                ctl.safety.scan = real_scan
            self.assertEqual(out.status, BUILT, out.reason)
            # Only the two files the CONTROLLER writes, which are secret-scanned
            # every cycle regardless — the oversized tree must not reach the net.
            # Asserting the paths rather than the count: a length check cannot
            # tell which files arrived, and that blindness is what let a
            # content-free handoff append pass for the real thing.
            self.assertEqual(seen, [[bus.HANDOFF, bus.RESULT]],
                             "the oversized changeset must not reach the net")

    def test_preexisting_dirt_is_not_charged_to_the_builder(self):
        # The net judges the BUILDER'S delta, not the whole dirty tree. The
        # Architect's own protocol writes an ADR (step 8) before dispatching
        # (step 9): untracked, and rightly absent from the Builder's fence.
        # Judging the full `git status` blocked that dispatch after a full
        # builder turn, and the only workaround was widening the fence — i.e.
        # handing the Builder writes it should not have.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nsrc/feature.py\nRESULT.md\n```\n",
                encoding="utf-8")
            adr = repo / "docs" / "architecture"
            adr.mkdir(parents=True)
            (adr / "ADR-0007.md").write_text("# ADR\n", encoding="utf-8")  # pre-existing dirt
            (repo / "src").mkdir()
            (repo / "src" / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
            sc = default_low_scenario("demo")
            sc.changesets = [None]  # force the git path
            mock = MockBackend(sc)
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_builder_writing_outside_the_fence_still_blocks(self):
        # The delta must not become a blanket pass: a file the Builder actually
        # creates outside the fence is exactly what the net is for.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "stale.txt").write_text("was already here\n", encoding="utf-8")

            class _WritesOutside(Backend):
                name = "outside"

                def invoke(self, role, prompt, cfg):
                    (repo / "forbidden.py").write_text("pwned = True\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _WritesOutside()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_builder_deleting_an_out_of_fence_file_blocks(self):
        # The delegate DOCUMENT lane states its core guarantee as "keep the
        # source out of the fence and scope_check hard-blocks any edit to it".
        # collect_changeset skipped deletions outright, so `rm original.md` was
        # not an edit the net could see — the most destructive counter-example
        # to that guarantee walked straight through and the run reported BUILT.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nderived.md\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "original.md").write_text("the source document\n", encoding="utf-8")
            _git_commit_all(repo)
            backend = _TamperingBackend(repo, "original.md", None)  # deletes it
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_builder_deleting_an_in_fence_file_is_allowed(self):
        # Judging deletions must not degrade into "no Builder may ever delete".
        # A path the operator whitelisted is a path the Builder may remove.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nscratch.md\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "scratch.md").write_text("delete me\n", encoding="utf-8")
            _git_commit_all(repo)
            backend = _TamperingBackend(repo, "scratch.md", None)
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_preexisting_deletion_is_not_charged_to_the_builder(self):
        # Symmetry with pre-existing dirt: a file the operator removed before
        # dispatch sits in `git status` for the whole turn and is not the
        # Builder's work. Both snapshots see it, so the delta drops it — the
        # same mechanism, no second special case.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "obsolete.md").write_text("removed before dispatch\n", encoding="utf-8")
            _git_commit_all(repo)
            (repo / "obsolete.md").unlink()
            sc = default_low_scenario("demo")
            sc.changesets = [None]  # force the git path
            mock = MockBackend(sc)
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_non_ascii_paths_reach_the_net_unmangled(self):
        # git C-quotes non-ASCII paths by default ("\352\262\275...md"). That
        # spelling resolves to no file, so the content read comes back EMPTY —
        # secret_scan gets nothing to scan — while the fence is asked about the
        # escaped name and rejects a path the operator did whitelist. The
        # document lane's files are routinely Korean-named, so this is its
        # ordinary case, not an edge.
        if not _git_available():
            self.skipTest("git not on PATH")
        handoff = ("# H\n```tiers\ngate 1: LOW\n```\n"
                   "```scope\n경력기술서.md\nRESULT.md\n```\n")

        def _run(body: str):
            with tempfile.TemporaryDirectory() as d:
                repo = Path(d)
                _git_init(repo)
                (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
                backend = _TamperingBackend(repo, "경력기술서.md", body)
                return Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                    AutoApprove(), log=lambda m: None).run_from_handoff()

        # Whitelisted and clean: the fence must recognise the real path.
        ok = _run("# 경력기술서\n2020-2026 게임 클라이언트 프로그래머\n")
        self.assertEqual(ok.status, BUILT, ok.reason)
        # Same path, secret inside: only reachable if the content was READ, so
        # this is what pins the quoting fix rather than a lucky fence miss.
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        leaked = _run(f"# 경력기술서\naws_key = {key}\n")
        self.assertEqual(leaked.status, BLOCKED, leaked.reason)
        self.assertIn("safety net", leaked.reason)

    def test_oversized_changeset_fails_closed(self):
        # -uall lists untracked files one by one, so a target repo with a thin
        # .gitignore can hand the net thousands of paths at two subprocesses
        # each. A net that takes minutes gets switched off; refuse instead.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator.controller import _MAX_CHANGESET
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\nsrc/feature.py\n```\n"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            _write_n_files(repo, _MAX_CHANGESET + 1)
            mock = MockBackend(default_low_scenario("demo"))
            mock.scenario.changesets = [None]
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("too large", out.reason)
            # Refused BEFORE the turn: the tree is already past what the net can
            # vet, and cfg.timeout_s is 1800s.
            self.assertEqual(mock._cycle[ROLE_BUILDER], 0)

    def test_untracked_out_of_fence_deletion_blocks(self):
        # An UNTRACKED file leaves no ' D' entry when deleted — it vanishes from
        # `git status` entirely. A delta built from the `after` snapshot alone
        # therefore never constructs a Change for it, and the fence never sees
        # it. That made the document lane's whole promise ("the source is out of
        # the fence, so it cannot be touched") false for exactly the case with
        # no git object behind it: unrecoverable, and reported BUILT.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nderived.md\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "original.md").write_text("source doc\n", encoding="utf-8")  # untracked
            backend = _TamperingBackend(repo, "original.md", None)
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_untracked_out_of_fence_move_blocks(self):
        # Same hole, worn as a rename: move the source onto an IN-fence name and
        # the target looks legitimate while the source silently disappears.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nderived.md\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "original.md").write_text("source doc\n", encoding="utf-8")

            class _Moves(Backend):
                name = "moves"

                def invoke(self, role, prompt, cfg):
                    (repo / "original.md").rename(repo / "derived.md")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _Moves()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)

    def test_staged_rename_judges_the_source_too(self):
        # Under -z the rename SOURCE is the next NUL field, not an " -> " suffix.
        # Taking only the target let a Builder move an out-of-fence file away
        # with the run reporting BUILT. No test in the suite performed a rename.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nderived.md\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "original.md").write_text("source doc\n", encoding="utf-8")
            _git_commit_all(repo)

            class _GitMv(Backend):
                name = "gitmv"

                def invoke(self, role, prompt, cfg):
                    subprocess.run(["git", "-C", str(repo), "mv",
                                    "original.md", "derived.md"],
                                   check=True, capture_output=True, text=True)
                    return Turn(text=_CLEAN_VERDICT)

            backend = _GitMv()
            seen = _ScanSpy()
            with seen.patch():
                out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)
            # Asserting BLOCKED alone cannot tell "the source was judged" from
            # "the -z reader desynced": with the look-ahead disabled the source
            # field is re-parsed as an entry and yields the truncated path
            # `ginal.md`, which is ALSO out of fence, so the run still blocks and
            # the test still passes while the real path went unexamined.
            self.assertIn(("scope_check", "original.md"), seen.calls,
                          f"the rename source was never judged: {seen.calls}")

    def test_builder_modifying_preexisting_dirty_file_blocks(self):
        # The delta's central discriminator, and it had no test: a file that is
        # ALREADY dirty before the turn, that the Builder then edits. It must be
        # charged (the content changed) even though its mere presence in
        # `git status` is not the Builder's doing.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "notes.md").write_text("dirty before the turn\n", encoding="utf-8")
            backend = _TamperingBackend(repo, "notes.md", "edited by the builder\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_non_git_directory_fails_closed(self):
        # `git status` in a non-repository exits 128 with EMPTY stdout and
        # raises nothing, so a collector that only catches exceptions read
        # "clean tree" out of "there is no repository here" — the net ran zero
        # handlers and the run reported BUILT. delegate/SKILL.md sells the
        # opposite, and a resume folder is the case most likely not to be a repo.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)  # deliberately NOT a git repo
            self.assertIsNone(collect_changeset(repo))
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            # Refused BEFORE the turn, and with git's own words. Letting this
            # fall through dispatched a headless Builder for up to 1800s into a
            # directory the net can never vet, then refused — and a block is a
            # refusal, not a rollback, so whatever it wrote would have stayed.
            self.assertEqual(mock._cycle[ROLE_BUILDER], 0)
            self.assertIn("not a git repository", out.reason)

    def test_git_failure_reports_the_fatal_line_not_the_warning(self):
        # An unreadable excludesFile makes git print
        #   warning: unable to access '<path>'
        #   fatal: cannot use <path> as an exclude file
        # Taking stderr's FIRST line hands the operator the symptom and drops
        # the cause. (`dubious ownership` leads with `fatal:`, which is why the
        # common case read fine and this went unnoticed.)
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            # A directory cannot be read as an exclude file.
            (repo / "not-a-file").mkdir()
            subprocess.run(["git", "-C", str(repo), "config", "core.excludesFile",
                            str(repo / "not-a-file")],
                           check=True, capture_output=True, text=True)
            # Not every git refuses this: the windows-latest runner's git reads
            # the directory as an empty exclude file and `git status` succeeds,
            # so there is no failure to report. The line selection itself is
            # covered without git by test_git_why_prefers_the_fatal_line.
            probe = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                                   capture_output=True)
            if probe.returncode == 0:
                self.skipTest("this git accepts a directory as core.excludesFile")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("fatal:", out.reason)
            self.assertNotIn("warning:", out.reason)
            self.assertEqual(mock._cycle[ROLE_BUILDER], 0)

    def test_git_why_prefers_the_fatal_line(self):
        # Same contract as the test above, without depending on which git is
        # installed: whatever git prints first, the `fatal:` line is the reason.
        from orchestrator import controller as ctrl
        stderr = (b"warning: unable to access 'C:/r/not-a-file': Permission denied\n"
                  b"fatal: cannot use C:/r/not-a-file as an exclude file\n")
        failed = subprocess.CompletedProcess(["git"], 128, b"", stderr)
        with mock.patch.object(ctrl.subprocess, "run", return_value=failed):
            self.assertEqual(ctrl._git_why(Path(".")),
                             "fatal: cannot use C:/r/not-a-file as an exclude file")
        only_warning = subprocess.CompletedProcess(["git"], 1, b"", b"warning: something odd\n")
        with mock.patch.object(ctrl.subprocess, "run", return_value=only_warning):
            self.assertEqual(ctrl._git_why(Path(".")), "warning: something odd")

    def test_work_repo_below_the_git_root_still_vets_content(self):
        # `git status` reports paths relative to the REPOSITORY ROOT, not to the
        # -C directory. Resolving those against a work repo that sits in a
        # subdirectory found nothing: every content read came back "" so
        # secret_scan vetted an empty string and a key shipped, while
        # scope_check got a doubled path and false-blocked work that WAS in the
        # fence — pushing the operator to widen it.
        if not _git_available():
            self.skipTest("git not on PATH")
        fence = ("# H\n```tiers\ngate 1: LOW\n```\n"
                 "```scope\nderived.md\nRESULT.md\n```\n")
        key = "AKIA" + "IOSFODNN7EXAMPLE"

        def _run(body: str):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                _git_init(root)
                work = root / "docs" / "resume"
                work.mkdir(parents=True)
                (work / bus.HANDOFF).write_text(fence, encoding="utf-8")
                backend = _TamperingBackend(work, "derived.md", body)
                return Orchestrator(_cfg(work, net_enforce=True), backend, backend,
                                    AutoApprove(), log=lambda m: None).run_from_handoff()

        ok = _run("a clean derived document\n")
        self.assertEqual(ok.status, BUILT, ok.reason)          # no false block
        leaked = _run(f"key = {key}\n")
        self.assertEqual(leaked.status, BLOCKED, leaked.reason)  # content was read

    def test_result_is_scope_exempt_without_being_in_the_fence(self):
        # RESULT.md is the CONTROLLER's write, made after the snapshot, so it is
        # always in the delta. Every other git-path test lists it in its own
        # fence, which meant the fence — not the exemption — was admitting it,
        # and deleting the exemption broke nothing.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\n```\n",
                encoding="utf-8")
            backend = _TamperingBackend(repo, "allowed.py", "VALUE = 1\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_builder_hiding_a_path_from_git_status_blocks(self):
        # The delta trusts `git status`, and the Builder can edit the witness:
        # .git/info/exclude and the assume-unchanged/skip-worktree index bits
        # each remove a path from BOTH snapshots, so the delta is empty for it
        # and the write is never judged. Neither lives in the working tree, so
        # neither appears in the listing it suppresses.
        if not _git_available():
            self.skipTest("git not on PATH")
        fence = ("# H\n```tiers\ngate 1: LOW\n```\n"
                 "```scope\nderived.md\nRESULT.md\n```\n")

        def _run(hide):
            with tempfile.TemporaryDirectory() as d:
                repo = Path(d)
                _git_init(repo)
                (repo / bus.HANDOFF).write_text(fence, encoding="utf-8")
                (repo / "original.md").write_text("source doc\n", encoding="utf-8")
                _git_commit_all(repo)

                class _Hides(Backend):
                    name = "hides"

                    def invoke(self, role, prompt, cfg):
                        hide(repo)
                        return Turn(text=_CLEAN_VERDICT)

                b = _Hides()
                return Orchestrator(_cfg(repo, net_enforce=True), b, b,
                                    AutoApprove(), log=lambda m: None).run_from_handoff()

        def _exclude(repo):
            (repo / ".git" / "info").mkdir(parents=True, exist_ok=True)
            with (repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as f:
                f.write("\nevil.py\n")
            (repo / "evil.py").write_text("aws_key = 'x'\n", encoding="utf-8")

        def _skip_worktree(repo):
            subprocess.run(["git", "-C", str(repo), "update-index",
                            "--skip-worktree", "original.md"],
                           check=True, capture_output=True, text=True)
            (repo / "original.md").unlink()

        for label, hide in (("info/exclude", _exclude),
                            ("skip-worktree", _skip_worktree)):
            out = _run(hide)
            self.assertEqual(out.status, BLOCKED, f"{label}: {out.reason}")
            self.assertIn("what git reports", out.reason, label)

    def test_secret_in_the_dispatched_handoff_is_caught(self):
        # Pins the CONTENT of the appended handoff, not the count. The delta
        # drops an unchanged handoff (it is in both snapshots), so without the
        # append a key pasted into the spec ships as BUILT — and a test that
        # only counts the Changes reaching the net passes with the content
        # blanked, which is exactly how this stayed broken.
        if not _git_available():
            self.skipTest("git not on PATH")
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                f"```scope\nallowed.py\nRESULT.md\n```\naws_key = {key}\n",
                encoding="utf-8")
            backend = _TamperingBackend(repo, "allowed.py", "VALUE = 1\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)

    def test_secret_in_the_result_is_caught_even_when_ignored(self):
        # RESULT.md carries verbatim Builder-authored text, so it is the more
        # exposed of the two controller-written files — and it reaches the net
        # only via the git delta, which misses it whenever the repo ignores it.
        # This repo's own .gitignore does exactly that.
        if not _git_available():
            self.skipTest("git not on PATH")
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("RESULT.md\nHANDOFF.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\n.gitignore\n```\n",
                encoding="utf-8")

            class _LeaksInResult(Backend):
                name = "leaks"

                def invoke(self, role, prompt, cfg):
                    (repo / "allowed.py").write_text("VALUE = 1\n", encoding="utf-8")
                    return Turn(text=f"# RESULT\nused {key}\n" + _CLEAN_VERDICT)

            backend = _LeaksInResult()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_ignored_fence_file_reaches_secret_scan(self):
        # This must use the production git collector, not an injected Change:
        # `*.md` hid the Builder's in-fence output completely, so a real key in
        # it used to report BUILT because secret_scan received no file at all.
        if not _git_available():
            self.skipTest("git not on PATH")
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\noutput.md\n```\n",
                encoding="utf-8")
            backend = _TamperingBackend(repo, "output.md", f"aws_key = {key}\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_ignored_directory_fence_collects_files_not_opaque_directory(self):
        # `--ignored=matching` collapses a fully ignored ancestor to `build/`.
        # Traditional mode must keep the declared file flat so the net does
        # not invent a nested-repo explanation for an ordinary ignored output.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
            output = repo / "build" / "output.md"
            output.parent.mkdir()
            output.write_text("output\n", encoding="utf-8")

            changes = collect_changeset(repo, fence=["build/output.md"])

            paths = [change.path for change in changes]
            self.assertIn("build/output.md", paths)
            self.assertNotIn("build/", paths)

    def test_out_of_repo_fence_entries_are_ignored_before_git_query(self):
        # Absolute and parent-escaping entries are valid scope-handler input
        # only as out-of-repo patterns; the Git observation query must omit them
        # instead of passing a fatal pathspec to git and refusing the dispatch.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            outside = repo.parent / "outside.md"
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\nallowed.py\n"
                f"{repo / 'allowed.py'}\n../outside.md\n"
                f"{outside}\n```\n",
                encoding="utf-8")
            backend = _TamperingBackend(repo, "allowed.py", "ok = True\n")

            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()

            self.assertEqual(out.status, BUILT, out.reason)

    def test_ignored_query_failure_keeps_main_changeset_and_reports_exact_query(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator import controller as ctrl
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / "allowed.py").write_text("ok = True\n", encoding="utf-8")
            real_git_out = ctrl._git_out

            def fail_ignored(repo_arg, *args):
                if "--ignored=traditional" in args:
                    return None
                return real_git_out(repo_arg, *args)

            warnings: list[str] = []
            with mock.patch.object(ctrl, "_git_out", side_effect=fail_ignored), \
                 mock.patch.object(ctrl, "_git_why",
                                   return_value="fatal: simulated pathspec failure") as why:
                changes = collect_changeset(repo, fence=["allowed.py"], warnings=warnings)

            self.assertIsNotNone(changes)
            self.assertIn("allowed.py", [change.path for change in changes])
            self.assertIn("ignored fence query failed", warnings[0])
            self.assertIn("fatal: simulated pathspec failure", warnings[0])
            self.assertIn("--ignored=traditional", why.call_args.args)

    def test_ignored_glob_warning_names_collected_paths(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            output = repo / "src" / "output.md"
            output.parent.mkdir()
            output.write_text("output\n", encoding="utf-8")
            warnings: list[str] = []

            changes = collect_changeset(repo, fence=["src/*.md"], warnings=warnings)

            self.assertIn("src/output.md", [change.path for change in changes])
            self.assertEqual(len(warnings), 1)
            self.assertIn("src/output.md", warnings[0])
            self.assertNotIn("src/*.md", warnings[0])

    def test_ignored_fence_rename_is_in_delta(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\noriginal.md\nrenamed.md\n```\n",
                encoding="utf-8")
            (repo / "original.md").write_text("source\n", encoding="utf-8")

            class _RenameIgnored(Backend):
                name = "rename-ignored"

                def invoke(self, role, prompt, cfg):
                    (repo / "original.md").rename(repo / "renamed.md")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _RenameIgnored()
            seen = _ScanSpy()
            with seen.patch():
                out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()

            self.assertEqual(out.status, BUILT, out.reason)
            self.assertIn(("scope_check", "original.md"), seen.calls)
            self.assertIn(("scope_check", "renamed.md"), seen.calls)

    def test_ignored_fence_deletion_is_in_delta(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\noriginal.md\n```\n",
                encoding="utf-8")
            (repo / "original.md").write_text("source\n", encoding="utf-8")
            backend = _TamperingBackend(repo, "original.md", None)
            seen = _ScanSpy()
            with seen.patch():
                out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()

            self.assertEqual(out.status, BUILT, out.reason)
            self.assertIn(("scope_check", "original.md"), seen.calls)

    def test_bracketed_ignored_fence_entry_is_literal(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            literal = repo / "[2026]resume.md"
            literal.write_text("resume\n", encoding="utf-8")
            (repo / "2resume.md").write_text("decoy\n", encoding="utf-8")

            changes = collect_changeset(repo, fence=["[2026]resume.md"])

            paths = [change.path for change in changes]
            self.assertIn("[2026]resume.md", paths)
            self.assertNotIn("2resume.md", paths)

    def test_ignored_tree_outside_fence_does_not_expand_changeset(self):
        # Whole-tree --ignored made this 300-file directory trip OVERSIZED. The
        # pathspec query must collect only `allowed.py`, while preserving -uall
        # on the original status call for ordinary untracked files.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\nIntermediate/\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\n```\n",
                encoding="utf-8")
            (repo / "Intermediate").mkdir()
            _write_n_files(repo / "Intermediate", 300)
            backend = _TamperingBackend(repo, "allowed.py", "ok = True\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_ignored_glob_fence_does_not_cross_path_segments(self):
        # Git's ordinary pathspec `src/*.md` also reaches `src/deep/*.md`, but
        # scope_check deliberately does not. A large pre-existing ignored deep
        # tree therefore must not make this legal one-level glob OVERSIZED.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nsrc/*.md\n```\n",
                encoding="utf-8")
            nested = repo / "src" / "deep"
            nested.mkdir(parents=True)
            for i in range(300):
                (nested / f"ignored-{i}.md").write_text("ignored\n", encoding="utf-8")
            backend = _TamperingBackend(repo, "src/output.md", "allowed output\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_preexisting_ignored_fence_file_is_not_builder_delta(self):
        # Both snapshots must receive the same fence. Passing it only after the
        # turn would turn this untouched pre-existing ignored file into a false
        # "Builder changed it" delta and block every document dispatch.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n"
                "```scope\noutput.md\nallowed.py\n```\n",
                encoding="utf-8")
            (repo / "output.md").write_text("already present\n", encoding="utf-8")
            backend = _TamperingBackend(repo, "allowed.py", "ok = True\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_empty_fence_skips_ignored_status_query(self):
        # An absent/empty fence must never accidentally issue pathspec-less
        # --ignored: that is the measured 303-entry whole-tree path.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator import controller as ctrl
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / "ordinary.py").write_text("ok = True\n", encoding="utf-8")
            with mock.patch.object(ctrl, "_git_out", wraps=ctrl._git_out) as git_out:
                changes = collect_changeset(repo, fence=[])
            self.assertEqual([c.path for c in changes], ["ordinary.py"])
            status_calls = [call.args[1:] for call in git_out.call_args_list
                            if call.args[1] == "status"]
            self.assertEqual(len(status_calls), 1)
            self.assertFalse(any(arg.startswith("--ignored") for arg in status_calls[0]))

    def test_ignored_fence_path_warns_without_blocking(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\noutput.md\n```\n",
                encoding="utf-8")
            log: list[str] = []
            backend = _TamperingBackend(repo, "output.md", "clean output\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=log.append).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            warning = "\n".join(log)
            self.assertIn("output.md", warning)
            self.assertIn("ignored fence paths collected and scanned: output.md", warning)

    def test_ignored_write_outside_fence_remains_outside_delta(self):
        # Documentary limit: fence-limited collection intentionally does NOT
        # claim whole-tree ignored coverage. A write outside the fence remains
        # invisible (and therefore is not rollbackable from git stash create).
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\n```\n",
                encoding="utf-8")
            backend = _TamperingBackend(repo, "outside.md", "still invisible\n")
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            paths = [change.path for change in collect_changeset(repo, fence=["allowed.py"])]
            self.assertNotIn("outside.md", paths)

    def test_dryrun_warns_on_handoff_tamper_instead_of_blocking(self):
        # Round 10: the tamper stop returned BLOCKED unconditionally while every
        # other check in _build_and_gate degrades, so --net-dryrun ("run the
        # safety net in dryrun (warn) instead of blocks", per orchestrate.py)
        # still hard-stopped here. Continuing is safe because the fence the
        # handlers enforce is pinned from the DISPATCHED text, not re-read from
        # the file the Builder just rewrote.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            _git_commit_all(repo)
            logs: list[str] = []
            backend = _TamperingBackend(
                repo, bus.HANDOFF,
                new_text="# rewritten\n```scope\n**\n```\n", also_write="allowed.py")
            out = Orchestrator(_cfg(repo, net_enforce=False), backend, backend,
                               AutoApprove(), log=logs.append).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertTrue(any("altered or removed" in m for m in logs),
                            f"dryrun did not warn about the tamper: {logs}")

    def test_run_loop_tamper_check_follows_the_file_it_wrote(self):
        # Round 10: _build_and_gate read cfg.handoff_name while run() writes
        # bus.HANDOFF unconditionally. They coincided only because no CLI
        # exposes --handoff on `run`; with one set, every cycle died on
        # "builder altered or removed HANDOFF_X.md" — a Builder integrity
        # accusation caused entirely by the controller reading the wrong field.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / "seed.md").write_text("seed\n", encoding="utf-8")
            _git_commit_all(repo)
            # cfg names a handoff the run loop will never write.
            cfg = _cfg(repo, net_enforce=True, handoff_name="HANDOFF_OTHER.md",
                       max_cycles=1, confirm_handoff=False)
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(cfg, mock, mock, AutoApprove(),
                               log=lambda m: None).run()
            self.assertNotIn("altered or removed", out.reason)
            self.assertEqual(out.status, DONE, out.reason)

    def test_a_directory_symlink_does_not_refuse_the_dispatch(self):
        # Round 10: _opaque_dirs used Path.is_dir(), which FOLLOWS the link,
        # while git does not — it stores a symlink as a blob and lists it as one
        # ordinary entry. So an untracked `latest -> builds/` convenience link
        # was read as a nested repository and refused every dispatch, whole-tree
        # and pre-turn, regardless of the fence. The operator was told to look
        # for a submodule that does not exist, and no fence edit clears it.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "builds").mkdir()
            (repo / "builds" / "out.txt").write_text("artifact\n", encoding="utf-8")
            try:
                (repo / "latest").symlink_to(repo / "builds", target_is_directory=True)
            except (OSError, NotImplementedError):
                # Windows needs Developer Mode or admin for this.
                self.skipTest("symlink creation not permitted on this machine")
            self.assertTrue((repo / "latest").is_symlink())
            paths = {change.path for change in collect_changeset(repo)}
            self.assertIn("latest", paths)
            self.assertIn("builds/out.txt", paths)
            self.assertNotIn("builds", paths)

            class _WritesInFence(Backend):
                name = "in-fence"

                def invoke(self, role, prompt, cfg):
                    (repo / "allowed.py").write_text("ok = True\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _WritesInFence()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_external_directory_symlink_is_refused_before_or_after_dispatch(self):
        if not _git_available():
            self.skipTest("git not on PATH")
        for before in (True, False):
            with self.subTest(before=before), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                repo = root / "work"
                repo.mkdir()
                _git_init(repo)
                outside = root / "outside"
                outside.mkdir()
                (repo / bus.HANDOFF).write_text(
                    "```tiers\ngate 1: LOW\n```\n```scope\nlatest\nRESULT.md\n```\n", encoding="utf-8")
                link = repo / "latest"
                try:
                    link.symlink_to(outside, target_is_directory=True)
                except (OSError, NotImplementedError):
                    self.skipTest("symlink creation not permitted on this machine")
                if not before:
                    link.unlink()

                class _ExternalWriter(Backend):
                    name = "external-symlink"
                    calls = 0
                    def invoke(self, role, prompt, cfg):
                        self.calls += 1
                        link.symlink_to(outside, target_is_directory=True)
                        (link / "outside.txt").write_text("observed write\n", encoding="utf-8")
                        return Turn(text=_CLEAN_VERDICT)

                backend = _ExternalWriter()
                out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                   AutoApprove(), log=lambda _: None).run_from_handoff()
                self.assertEqual(out.status, BLOCKED, out.reason)
                self.assertIn("cannot look inside", out.reason)
                self.assertEqual(backend.calls, 0 if before else 1)
                if not before:
                    self.assertEqual((outside / "outside.txt").read_text(), "observed write\n")

    def test_a_real_nested_repo_is_still_refused(self):
        # The other half of the symlink fix: skipping links must not skip the
        # thing the check exists for. Without this, "links are fine" would also
        # pass if _opaque_dirs had been deleted outright.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\nsub/\n```\n",
                encoding="utf-8")
            sub = repo / "sub"
            sub.mkdir()
            _git_init(sub)
            (sub / "inside.txt").write_text("unvettable\n", encoding="utf-8")

            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot look inside", out.reason)

    @staticmethod
    def _break_the_witness(repo: Path) -> None:
        """Make .git/info/exclude unreadable, so _witness_fingerprint returns None.

        A directory in the file's place raises IsADirectoryError on POSIX and
        PermissionError on Windows — either way the read fails for a reason that
        is not FileNotFoundError, which is the shape a huge-repo `ls-files`
        timeout or a permission problem takes in production.
        """
        info = repo / ".git" / "info"
        info.mkdir(parents=True, exist_ok=True)
        target = info / "exclude"
        if target.is_file():
            target.unlink()
        target.mkdir(exist_ok=True)

    def test_unreadable_witness_fails_closed_before_the_turn(self):
        # Round 10: vis_before was stored without being inspected, and the
        # post-turn comparison is `_witness_fingerprint(...) != vis_before`.
        # `None != None` is False, so when the fingerprint failed at BOTH ends —
        # which is what a persistent cause does — the entire witness layer went
        # silent in enforce: no block, no warning, no reason. Every other "we
        # could not see" case here fails closed.
        #
        # PATCHED, deliberately, and this is the one place in these tests that
        # is: the failure has to hit the fingerprint while `git status` still
        # answers, and the constructible causes do not separate. Making
        # .git/info/exclude unreadable takes git's own status call down with it
        # (verified — collect_changeset returns None too), so the pre-turn
        # changeset check fires first and this branch is never reached. The
        # production shape that DOES separate is a 30s `ls-files -v --full-name
        # :/` timeout on a large index, which `git status` survives via its
        # cache — not constructible in a unit test. The defect is in the
        # caller's handling of None, so None is what the test supplies.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator import controller as ctrl
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "seed.md").write_text("seed\n", encoding="utf-8")
            _git_commit_all(repo)
            # Precondition: git itself is healthy, so nothing else can block.
            self.assertIsNotNone(collect_changeset(repo))

            mock = MockBackend(default_low_scenario("demo"))
            real = ctrl._witness_fingerprint
            ctrl._witness_fingerprint = lambda repo: None
            try:
                out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()
            finally:
                ctrl._witness_fingerprint = real
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot read what git reports", out.reason)
            # Knowable before dispatch, so it must not cost a 1800s builder turn.
            self.assertEqual(mock._cycle[ROLE_BUILDER], 0)

    def test_witness_broken_during_the_turn_fails_closed(self):
        # The other end of the same hole: the baseline read fine, the Builder
        # then made it unreadable. "Could not look again" is not "was unchanged",
        # and it gets its own message rather than the tamper one — an operator
        # told "builder changed what git reports" would go hunting for a commit
        # that is not there.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "seed.md").write_text("seed\n", encoding="utf-8")
            _git_commit_all(repo)

            breaker = self._break_the_witness

            class _BreaksWitness(Backend):
                name = "breaks-witness"

                def invoke(self, role, prompt, cfg):
                    (repo / "allowed.py").write_text("ok = True\n", encoding="utf-8")
                    breaker(repo)
                    return Turn(text=_CLEAN_VERDICT)

            backend = _BreaksWitness()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot re-read what git reports", out.reason)

    def test_repointing_excludes_file_is_watched_even_with_identical_content(self):
        # Round 10 (tdd-guide): dropping the excludesFile SETTING from the
        # fingerprint left the suite green. Every existing scenario changed the
        # setting and the content in lockstep, so the content term alone covered
        # them and the setting term was dead weight as far as the tests could
        # see. The ADR claims both halves matter — "repointing it and editing it
        # are the same attack with different spellings" — so here the two files
        # are byte-identical and only the pointer moves.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "seed.md").write_text("seed\n", encoding="utf-8")
            _git_commit_all(repo)
            same = "# nothing ignored\n"
            a, b = Path(d) / "ex_a", Path(d) / "ex_b"
            a.write_text(same, encoding="utf-8")
            b.write_text(same, encoding="utf-8")
            self.assertEqual(a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8"))
            subprocess.run(["git", "-C", str(repo), "config", "core.excludesFile", str(a)],
                           check=True, capture_output=True, text=True)

            class _Repoints(Backend):
                name = "repoints"

                def invoke(self, role, prompt, cfg):
                    (repo / "allowed.py").write_text("ok = True\n", encoding="utf-8")
                    subprocess.run(
                        ["git", "-C", str(repo), "config", "core.excludesFile", str(b)],
                        check=True, capture_output=True, text=True)
                    return Turn(text=_CLEAN_VERDICT)

            backend = _Repoints()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("builder changed what git reports", out.reason)

    def test_post_turn_opaque_check_reads_the_snapshot_not_the_delta(self):
        # Round 10 (tdd-guide): the round-9 fix — the post-turn opaque check
        # judges the SNAPSHOT, so a nested repo already dirty at dispatch (equal
        # in both snapshots, therefore absent from the delta) is still refused —
        # was masked. The pre-turn check at the top of _build_and_gate fires
        # first for every scenario the suite can build, so reverting the
        # post-turn line to the delta left 89/89 green.
        #
        # White-box on purpose: the pre-turn check is neutralised for ONE call so
        # the post-turn one is the thing under test. There is no black-box way
        # to separate them — that is exactly why the fix was unprotected.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator import controller as ctrl
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\nsub/\n```\n",
                encoding="utf-8")
            sub = repo / "sub"
            sub.mkdir()
            _git_init(sub)
            (sub / "dirty.txt").write_text("already dirty at dispatch\n", encoding="utf-8")

            real = ctrl._opaque_dirs
            calls = {"n": 0}

            def once_blind(changes, repo_path):
                calls["n"] += 1
                return [] if calls["n"] == 1 else real(changes, repo_path)

            class _WritesInside(Backend):
                name = "writes-inside"

                def invoke(self, role, prompt, cfg):
                    (sub / "leak.py").write_text("k = 1\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _WritesInside()
            ctrl._opaque_dirs = once_blind
            try:
                out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()
            finally:
                ctrl._opaque_dirs = real
            self.assertGreaterEqual(calls["n"], 2, "the post-turn check never ran")
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot look inside", out.reason)

    def test_builder_committing_its_turn_blocks(self):
        # The sharpest witness edit, and NOT an exotic one: build_prompt tells
        # the Builder not to commit, which is an admission that headless Codex
        # sometimes does. A commit removes the paths from BOTH snapshots, so the
        # union is empty for them and the net ran zero handlers on a
        # fence-violating write — reported BUILT.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "seed.md").write_text("seed\n", encoding="utf-8")
            _git_commit_all(repo)

            class _Commits(Backend):
                name = "commits"

                def invoke(self, role, prompt, cfg):
                    (repo / "forbidden.py").write_text("pwned = True\n", encoding="utf-8")
                    subprocess.run(["git", "-C", str(repo), "add", "-A"],
                                   check=True, capture_output=True, text=True)
                    subprocess.run(["git", "-C", str(repo), "-c", "user.email=b@e.com",
                                    "-c", "user.name=b", "commit", "-qm", "builder"],
                                   check=True, capture_output=True, text=True)
                    return Turn(text=_CLEAN_VERDICT)

            backend = _Commits()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_nested_git_repo_is_refused_rather_than_vetted_blindly(self):
        # `-uall` expands untracked directories per file, but it stops at a
        # repository boundary: a nested repo arrives as ONE entry, the
        # directory. Its files would then reach secret_scan as an empty string
        # while the fence was asked about the directory — measured, a key inside
        # a fence-listed `sub/` shipped as BUILT.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nsub/\nRESULT.md\n```\n",
                encoding="utf-8")

            class _NestsRepo(Backend):
                name = "nests"

                def invoke(self, role, prompt, cfg):
                    sub = repo / "sub"
                    sub.mkdir()
                    subprocess.run(["git", "-C", str(sub), "init", "-q"],
                                   check=True, capture_output=True, text=True)
                    (sub / "leak.py").write_text(
                        "key = 'AKIA" + "IOSFODNN7EXAMPLE'\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _NestsRepo()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot look inside", out.reason)

    def test_witness_check_works_in_a_linked_worktree(self):
        # `rev-parse --git-dir` in a linked worktree is .git/worktrees/<name>,
        # which has no info/ at all, so the exclude read silently became "" on
        # both sides and the whole check went inert — in precisely the layout
        # the README recommends as a containment boundary.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            main = Path(d) / "main"
            main.mkdir()
            _git_init(main)
            (main / "seed.md").write_text("seed\n", encoding="utf-8")
            _git_commit_all(main)
            wt = Path(d) / "wt"
            subprocess.run(["git", "-C", str(main), "worktree", "add", "-q",
                            str(wt), "-b", "wt"],
                           check=True, capture_output=True, text=True)
            (wt / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")

            class _ExcludesItself(Backend):
                name = "excl"

                def invoke(self, role, prompt, cfg):
                    common = subprocess.run(
                        ["git", "-C", str(wt), "rev-parse", "--git-common-dir"],
                        check=True, capture_output=True, text=True).stdout.strip()
                    info = Path(common)
                    if not info.is_absolute():
                        info = wt / info
                    info = info / "info"
                    info.mkdir(parents=True, exist_ok=True)
                    with (info / "exclude").open("a", encoding="utf-8") as f:
                        f.write("\nevil.py\n")
                    (wt / "evil.py").write_text("pwned = True\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _ExcludesItself()
            out = Orchestrator(_cfg(wt, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_index_bits_outside_the_work_repo_are_watched(self):
        # `git ls-files` is scoped to its cwd; `git status` is not. A work repo
        # below the git root therefore left index bits outside it unwatched, and
        # the skip-worktree evasion survived in exactly that layout.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _git_init(root)
            (root / "secrets").mkdir()
            (root / "secrets" / "keys.md").write_text("token\n", encoding="utf-8")
            work = root / "work"
            work.mkdir()
            (work / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nsrc/feature.py\nRESULT.md\n```\n",
                encoding="utf-8")
            _git_commit_all(root)

            class _HidesOutside(Backend):
                name = "outside"

                def invoke(self, role, prompt, cfg):
                    subprocess.run(["git", "-C", str(root), "update-index",
                                    "--skip-worktree", "secrets/keys.md"],
                                   check=True, capture_output=True, text=True)
                    (root / "secrets" / "keys.md").unlink()
                    (work / "src").mkdir(exist_ok=True)
                    (work / "src" / "feature.py").write_text("v = 1\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _HidesOutside()
            out = Orchestrator(_cfg(work, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_excludes_file_authored_mid_turn_is_watched(self):
        # The third ignore knob. `.git/info/exclude` had a case and
        # core.excludesFile did not, so dropping it from the fingerprint broke
        # nothing the suite saw — while it hides a path from `git status`
        # exactly as effectively, and can be both repointed and edited mid-turn.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")

            class _SetsExcludesFile(Backend):
                name = "excludes"

                def invoke(self, role, prompt, cfg):
                    ignore = repo / "my-ignores"
                    ignore.write_text("evil.py\n", encoding="utf-8")
                    subprocess.run(["git", "-C", str(repo), "config",
                                    "core.excludesFile", str(ignore)],
                                   check=True, capture_output=True, text=True)
                    (repo / "evil.py").write_text("pwned = True\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _SetsExcludesFile()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_appending_to_a_configured_excludes_file_is_watched(self):
        # The other half of the excludesFile pair, and the likelier one in
        # production: repointing needs a `git config` call, appending to an
        # ALREADY-configured ignore file (a global ~/.gitignore_global, say) is
        # a one-line write. Pinning only the setting left the content read
        # revertible with the suite still green.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            ignore = repo / "preconfigured-ignores"
            ignore.write_text("# nothing yet\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "config",
                            "core.excludesFile", str(ignore)],
                           check=True, capture_output=True, text=True)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")

            class _AppendsToExcludes(Backend):
                name = "appends"

                def invoke(self, role, prompt, cfg):
                    with ignore.open("a", encoding="utf-8") as f:
                        f.write("evil.py\n")
                    (repo / "evil.py").write_text("pwned = True\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _AppendsToExcludes()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_builder_stashing_its_turn_blocks(self):
        # The stash is HEAD's sibling in the same claim, and it is NOT covered
        # by the HEAD half: `git stash push` leaves HEAD where it was while
        # removing the change from the working tree. build_prompt forbids
        # stage/commit/merge/deploy but says nothing about stash, so this is
        # squarely the honest-mistake class — and it leaves the reviewing
        # Architect's `git diff` showing nothing at all.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "tracked.md").write_text("original\n", encoding="utf-8")
            _git_commit_all(repo)

            class _Stashes(Backend):
                name = "stashes"

                def invoke(self, role, prompt, cfg):
                    (repo / "tracked.md").write_text("rewritten\n", encoding="utf-8")
                    subprocess.run(["git", "-C", str(repo), "stash", "push", "-q",
                                    "-m", "builder"],
                                   check=True, capture_output=True, text=True)
                    return Turn(text=_CLEAN_VERDICT)

            backend = _Stashes()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_preexisting_nested_repo_is_refused(self):
        # A nested repo that is already dirty at dispatch sits in BOTH snapshots
        # as the same directory entry, so it compares equal and drops out of the
        # delta — and the Builder's writes inside it were then neither refused
        # nor scanned. The opaque-directory check therefore has to run over the
        # snapshot, not the delta.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            vendor = repo / "vendor"
            vendor.mkdir()
            subprocess.run(["git", "-C", str(vendor), "init", "-q"],
                           check=True, capture_output=True, text=True)
            (vendor / "readme.md").write_text("vendored\n", encoding="utf-8")

            class _WritesInsideNested(Backend):
                name = "nested"

                def __init__(self):
                    self.ran = False

                def invoke(self, role, prompt, cfg):
                    self.ran = True
                    (vendor / "leak.py").write_text(
                        "key = 'AKIA" + "IOSFODNN7EXAMPLE'\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _WritesInsideNested()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("cannot look inside", out.reason)
            # Refused BEFORE the turn. Asserting only BLOCKED cannot tell the
            # pre-turn check from the post-turn one — both produce it — so
            # deleting the pre-turn check left the suite green while the
            # operator paid up to 1800s to learn something knowable at once.
            self.assertFalse(backend.ran, "the builder should never have run")

    def test_assume_unchanged_is_watched_too(self):
        # The lowercase half of the index-bit check. Only skip-worktree had a
        # case, so dropping the `islower()` test broke nothing the suite saw.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            (repo / "tracked.md").write_text("original\n", encoding="utf-8")
            _git_commit_all(repo)

            class _AssumeUnchanged(Backend):
                name = "assume"

                def invoke(self, role, prompt, cfg):
                    subprocess.run(["git", "-C", str(repo), "update-index",
                                    "--assume-unchanged", "tracked.md"],
                                   check=True, capture_output=True, text=True)
                    (repo / "tracked.md").write_text("rewritten\n", encoding="utf-8")
                    return Turn(text=_CLEAN_VERDICT)

            backend = _AssumeUnchanged()
            out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("what git reports", out.reason)

    def test_builder_rewriting_the_fence_mid_scan_does_not_widen_it(self):
        # TOCTOU: the controller compares the handoff against what it dispatched
        # ONCE, but the scan that follows is two subprocesses per changed file,
        # and the handler re-read the fence from disk on each one. A Builder
        # that rewrote the handoff inside that window was rewriting the rule it
        # was about to be judged by. The window widens with changeset size, so
        # it got easier on exactly the large dispatches that matter.
        # The writer fires from inside the scan rather than from a sleeping
        # thread: a wall-clock race would mostly be caught by the tamper stop
        # (which runs BEFORE the scan) and so would pass with the pinning
        # reverted — it would be testing the wrong guard. Rewriting on the first
        # handler launch puts the change exactly in the window the pinning is
        # for: after the one-shot comparison, before the path that matters is
        # judged.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n",
                encoding="utf-8")
            backend = _TamperingBackend(repo, "zz_forbidden.py", "pwned = True\n")

            real = safety._run_handler
            fired = []

            def rewrite_then_run(handler, payload, env):
                if not fired:
                    fired.append(True)
                    (repo / bus.HANDOFF).write_text(
                        "# H\n```tiers\ngate 1: LOW\n```\n```scope\n*\n```\n",
                        encoding="utf-8")
                return real(handler, payload, env)

            safety._run_handler = rewrite_then_run
            try:
                out = Orchestrator(_cfg(repo, net_enforce=True), backend, backend,
                                   AutoApprove(), log=lambda m: None).run_from_handoff()
            finally:
                safety._run_handler = real
            self.assertTrue(fired, "the scan never ran, so nothing was tested")
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_inherited_scope_fence_env_cannot_widen_the_scan(self):
        # The pinned fence travels in an environment variable, so an inherited
        # CLAUDE_SCOPE_FENCE from the operator's shell must be cleared rather
        # than silently become the rule the scan enforces.
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text("# H\n```scope\nallowed.py\n```\n",
                                            encoding="utf-8")
            os.environ["CLAUDE_SCOPE_FENCE"] = "*"
            try:
                res = safety.scan([Change(path="forbidden.py", content="x\n")],
                                  _cfg(repo, net_enforce=True))
            finally:
                os.environ.pop("CLAUDE_SCOPE_FENCE", None)
            self.assertTrue(res.blocked, res.reasons)

    def test_ignored_fence_pathspec_is_relative_to_work_repo(self):
        # cfg.repo may sit below the Git root. The ignored query must collect
        # work/OUT.md, not the decoy Git-root OUT.md selected by a git-root
        # pathspec.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _git_init(root)
            repo = root / "work"
            repo.mkdir()
            (root / ".gitignore").write_text("*.md\n", encoding="utf-8")
            (root / "OUT.md").write_text("git-root decoy\n", encoding="utf-8")
            (repo / "OUT.md").write_text("fenced output\n", encoding="utf-8")

            changes = collect_changeset(repo, fence=["OUT.md"])

            self.assertIsNotNone(changes)
            by_path = {change.path: change.content for change in changes}
            self.assertEqual(by_path["OUT.md"], "fenced output\n")
            self.assertNotIn("../OUT.md", by_path)

    def test_fence_directory_ignored_query_keeps_untracked_files_flat(self):
        # The fence query must retain -uall, matching the main status query.
        # Otherwise Git folds pad/ into a directory entry that dedupes poorly
        # and is rejected later as opaque.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            _write_n_files(repo, 3)

            baseline = collect_changeset(repo)
            fenced = collect_changeset(repo, fence=["pad/"])

            self.assertIsNotNone(baseline)
            self.assertIsNotNone(fenced)
            baseline_paths = [change.path for change in baseline]
            fenced_paths = [change.path for change in fenced]
            self.assertEqual(fenced_paths, baseline_paths)
            self.assertNotIn("pad/", fenced_paths)
            self.assertEqual(fenced_paths, ["pad/f0.txt", "pad/f1.txt", "pad/f2.txt"])

    def test_changeset_exactly_at_the_ceiling_is_scanned(self):
        # `>` vs `>=`: the boundary was never pinned, so an off-by-one either
        # refuses a legal dispatch or admits one file past the bound.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator.controller import _MAX_CHANGESET
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            # The snapshot that must land exactly ON the ceiling is the one
            # taken AFTER the turn, and by then the controller has written
            # RESULT.md: handoff + RESULT.md + N-2 pad files == N paths.
            (repo / bus.HANDOFF).write_text(
                "# H\n```tiers\ngate 1: LOW\n```\n```scope\npad/\nRESULT.md\n```\n",
                encoding="utf-8")
            _write_n_files(repo, _MAX_CHANGESET - 2)
            mock = MockBackend(default_low_scenario("demo"))
            mock.scenario.changesets = [None]
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_fence_absence_blocks_before_the_builder_runs(self):
        # Failing after a 1800s builder turn is a 30-minute answer to a question
        # the handoff already answers. The builder must never be invoked.
        handoff = "# H\n```tiers\ngate 1: LOW\n```\nno scope fence here\n"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("scope", out.reason)
            self.assertEqual(mock._cycle[ROLE_BUILDER], 0)  # builder never invoked

    def test_comment_only_fence_blocks_like_no_fence(self):
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\n# TODO fill in\n```\n"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(_cfg(repo, net_enforce=True), mock, mock,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)

    def test_fence_absence_only_warns_in_dryrun(self):
        # dryrun is advisory by contract; it must not acquire a new hard block.
        # On the git path: the injected version passed only because injection
        # bypasses git, in a temp dir that was not even a repo.
        if not _git_available():
            self.skipTest("git not on PATH")
        handoff = "# H\n```tiers\ngate 1: LOW\n```\nno scope fence\n"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            backend = _TamperingBackend(repo, "forbidden.py", "x = 1\n")
            out = Orchestrator(_cfg(repo, net_enforce=False), backend, backend,
                               AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)

    def test_ceiling_boundary_is_exact_on_both_sides(self):
        # `>` vs `>=` was pinned from below only, leaving a one-path permissive
        # gap above. Bound it from both directions against the real collector.
        if not _git_available():
            self.skipTest("git not on PATH")
        from orchestrator.controller import _MAX_CHANGESET, OVERSIZED
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            _write_n_files(repo, _MAX_CHANGESET)
            self.assertIsNot(collect_changeset(repo, max_files=_MAX_CHANGESET),
                             OVERSIZED)
            (repo / "pad" / "one_more.txt").write_text("x\n", encoding="utf-8")
            self.assertIs(collect_changeset(repo, max_files=_MAX_CHANGESET),
                          OVERSIZED)

    def test_inherited_git_dir_cannot_redirect_the_witness(self):
        # GIT_DIR / GIT_WORK_TREE override -C and point git at a different
        # repository, so an inherited value makes the net vet the wrong tree —
        # measured, the work repo's out-of-fence file vanished from the
        # changeset entirely. Routinely set inside git hooks and
        # `git rebase --exec`, so this is a misconfiguration hazard first.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / "work"
            other = Path(d) / "other"
            for r in (work, other):
                r.mkdir()
                _git_init(r)
            (work / "leak.md").write_text("secret-ish\n", encoding="utf-8")
            (other / "decoy.md").write_text("decoy\n", encoding="utf-8")
            saved = {k: os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE")}
            os.environ["GIT_DIR"] = str(other / ".git")
            os.environ["GIT_WORK_TREE"] = str(other)
            try:
                paths = [c.path for c in collect_changeset(work)]
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            self.assertIn("leak.md", paths)
            self.assertNotIn("decoy.md", paths)

    def test_subdirectory_handoff_is_refused(self):
        # The handler resolves the fence as HOME/<basename>, so a sub-directory
        # handoff would leave the controller reading repo/specs/H.md while the
        # handler looks for repo/H.md, finds nothing, and fails OPEN. Refuse the
        # input rather than let the two sides disagree.
        with tempfile.TemporaryDirectory() as d:
            problems = _cfg(Path(d), handoff_name="specs/H.md").validate()
            self.assertTrue(any("handoff_name" in p for p in problems), problems)
            self.assertEqual(_cfg(Path(d), handoff_name="HANDOFF_DELEGATE.md").validate(), [])

    def test_missing_handoff_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = _cfg(Path(d))
            mock = MockBackend(default_low_scenario("demo"))
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)

    def test_custom_handoff_name(self):
        # build reads cfg.handoff_name so a repo that keeps HANDOFF.md as a
        # persistent doc can dispatch an alternate spec without clobbering it.
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            sc = default_low_scenario("demo")
            # HANDOFF.md occupied by an unrelated persistent doc; spec lives elsewhere.
            (repo / bus.HANDOFF).write_text("# P0 master doc — not a handoff\n", encoding="utf-8")
            (repo / "HANDOFF_WEBVIEW.md").write_text(sc.handoffs[0], encoding="utf-8")
            cfg = _cfg(repo, handoff_name="HANDOFF_WEBVIEW.md")
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)
            self.assertTrue((repo / bus.RESULT).is_file())

    def test_safety_net_blocks_out_of_scope(self):
        # The safety net (scope_check) is ALWAYS a hard block in the build path —
        # an out-of-scope change fails closed even though tier-gate is advisory.
        #
        # Driven on the GIT path. The injected-changeset version of this test
        # exercised the one shape production never takes, while its name sold
        # the core guarantee — the shape that hid three defects before.
        if not _git_available():
            self.skipTest("git not on PATH")
        handoff = "# H\n```tiers\ngate 1: LOW\n```\n```scope\nallowed.py\nRESULT.md\n```\n"
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(handoff, encoding="utf-8")
            backend = _TamperingBackend(repo, "forbidden.py", "x = 1\n")
            out = Orchestrator(_cfg(repo), backend, backend, AutoApprove(),
                               log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BLOCKED, out.reason)
            self.assertIn("safety net", out.reason)

    def test_tier_gate_advisory_does_not_block(self):
        # HIGH gate, panel FAIL, but in-scope: tier-gate is advisory in the build
        # path, so it still BUILDs — the in-session Claude review owns the verdict
        # and the HIGH human sign-off happens in-session, not here.
        sc = _high_scenario()
        sc.results[0] = "```verdicts\ngate 1: status=completed tier=HIGH panel=FAIL\n```\n"
        if not _git_available():
            self.skipTest("git not on PATH")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            _git_init(repo)
            (repo / bus.HANDOFF).write_text(sc.handoffs[0], encoding="utf-8")
            cfg = _cfg(repo)
            mock = MockBackend(sc)
            out = Orchestrator(cfg, mock, mock, AutoApprove(), log=lambda m: None).run_from_handoff()
            self.assertEqual(out.status, BUILT, out.reason)


class TestRouting(unittest.TestCase):
    def test_repo_routing_config_resolves_all_profiles(self):
        repo_root = Path(__file__).resolve().parents[2]
        config = routing.load_routing_config(repo_root / "content" / "routing.toml")
        roles = (
            "architect",
            "challenger_high",
            "builder_low",
            "builder_normal",
            "builder_high",
            "reviewer",
        )

        for preset in ("hybrid", "claude_only", "codex_only"):
            for role in roles:
                routing.resolve_profile(config, preset, role)

    def test_hybrid_builder_normal_uses_expected_profile(self):
        repo_root = Path(__file__).resolve().parents[2]
        config = routing.load_routing_config(repo_root / "content" / "routing.toml")
        profile = routing.resolve_profile(config, "hybrid", "builder_normal")

        self.assertEqual(profile.vendor, "codex")
        self.assertEqual(profile.model, config["presets"]["hybrid"]["builder_normal"]["model"])
        self.assertEqual(profile.effort, config["presets"]["hybrid"]["builder_normal"]["effort"])

    def test_claude_only_uses_claude_for_all_roles(self):
        repo_root = Path(__file__).resolve().parents[2]
        config = routing.load_routing_config(repo_root / "content" / "routing.toml")
        roles = (
            "architect",
            "challenger_high",
            "builder_low",
            "builder_normal",
            "builder_high",
            "reviewer",
        )

        for role in roles:
            profile = routing.resolve_profile(config, "claude_only", role)
            self.assertEqual(profile.vendor, "claude")

    def test_harness_wires_routing_config_for_both_targets(self):
        repo_root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((repo_root / "harness.toml").read_text(encoding="utf-8"))
        routing_copy = ["content/routing.toml", "routing.toml"]
        codex_cfg = manifest["targets"]["codex"]

        self.assertNotIn(routing_copy, manifest["targets"]["claude"]["copy"])
        self.assertNotIn(routing_copy, codex_cfg["copy"])
        self.assertEqual(codex_cfg["routing_src"], "content/routing.toml")
        self.assertEqual(codex_cfg["routing_preset"], "codex_only")

    def test_codex_routing_renders_codex_only_preset_and_keeps_profiles(self):
        repo_root = Path(__file__).resolve().parents[2]
        manifest = tomllib.loads((repo_root / "harness.toml").read_text(encoding="utf-8"))
        source = routing.load_routing_config(repo_root / "content" / "routing.toml")
        with tempfile.TemporaryDirectory() as directory:
            plan = []
            codex_adapter._write_routing(repo_root, manifest["targets"]["codex"], Path(directory), plan, False)
            rendered = routing.load_routing_config(Path(directory) / "routing.toml")

        self.assertEqual(plan, [("template", Path(directory) / "routing.toml")])
        self.assertEqual(routing.active_preset_name(rendered), "codex_only")
        self.assertEqual(routing.active_preset_name(source), "claude_only")
        self.assertEqual(rendered["presets"], source["presets"])
        self.assertEqual(rendered["native_agents"], source["native_agents"])

    def test_codex_routing_render_rejects_unknown_preset(self):
        repo_root = Path(__file__).resolve().parents[2]
        cfg = {"routing_src": "content/routing.toml", "routing_preset": "missing"}
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(RuntimeError):
            codex_adapter._write_routing(repo_root, cfg, Path(directory), [], False)

    def test_codex_only_uses_codex_for_all_roles_and_unifies_builder_tiers(self):
        repo_root = Path(__file__).resolve().parents[2]
        config = routing.load_routing_config(repo_root / "content" / "routing.toml")
        for role in ("architect", "challenger_high", "builder_low", "builder_normal", "builder_high", "reviewer"):
            with self.subTest(role=role):
                profile = routing.resolve_profile(config, "codex_only", role)
                self.assertEqual(profile.vendor, "codex")
        builders = [routing.resolve_profile(config, "codex_only", f"builder_{tier}")
                    for tier in ("low", "normal", "high")]
        self.assertEqual({profile.model for profile in builders}, {"gpt-6.1-sol"})
        self.assertEqual([profile.effort for profile in builders],
                         [config["presets"]["codex_only"][f"builder_{tier}"]["effort"]
                          for tier in ("low", "normal", "high")])

    @staticmethod
    def _write_routing(directory: Path, text: str) -> Path:
        path = directory / "routing.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_load_and_resolve_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_routing(
                Path(directory),
                '[routing]\npreset = "hybrid"\n\n'
                '[presets.hybrid.builder_normal]\n'
                'vendor = "codex"\nmodel = "gpt-5.6-terra"\n'
                'effort = "medium"\n',
            )
            config = routing.load_routing_config(path)

        profile = routing.resolve_profile(config, "hybrid", "builder_normal")

        self.assertEqual(
            profile,
            routing.ModelProfile(vendor="codex", model="gpt-5.6-terra", effort="medium"),
        )

    def test_missing_file_raises_without_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "does-not-exist.toml"
            with self.assertRaises(routing.RoutingConfigError):
                routing.load_routing_config(path)

    def test_invalid_toml_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_routing(Path(directory), "[routing\npreset = 'hybrid'\n")
            with self.assertRaises(routing.RoutingConfigError):
                routing.load_routing_config(path)

    def test_malformed_routing_table_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_routing(
                Path(directory), 'routing = "hybrid"\n\n[presets]\n'
            )
            with self.assertRaises(routing.RoutingConfigError):
                routing.load_routing_config(path)

    def test_malformed_preset_table_raises(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {"hybrid": "not-a-table"},
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_profile(config, "hybrid", "builder_normal")

    def test_non_string_profile_values_raise(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {
                "hybrid": {
                    "builder_normal": {
                        "vendor": "codex",
                        "model": 123,
                        "effort": "medium",
                    },
                },
            },
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_profile(config, "hybrid", "builder_normal")

    def test_active_preset_name_reads_declared_preset(self):
        self.assertEqual(
            routing.active_preset_name({"routing": {"preset": "hybrid"}}),
            "hybrid",
        )

    def test_missing_preset_raises(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {"hybrid": {"builder_normal": {}}},
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_profile(config, "nonexistent", "builder_normal")

    def test_missing_logical_role_raises(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {"hybrid": {"builder_normal": {}}},
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_profile(config, "hybrid", "nonexistent_role")

    def test_missing_required_key_raises(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {
                "hybrid": {
                    "builder_normal": {"vendor": "codex", "model": "gpt-5.6-terra"},
                },
            },
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_profile(config, "hybrid", "builder_normal")

    def test_invalid_vendor_raises(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {
                "hybrid": {
                    "builder_normal": {
                        "vendor": "gpt",
                        "model": "gpt-5.6-terra",
                        "effort": "medium",
                    },
                },
            },
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_profile(config, "hybrid", "builder_normal")

    def test_resolve_builder_high_for_vendor_follows_explicit_active_fallback(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {
                "hybrid": {
                    "vendor_fallbacks": {"claude": "claude_only"},
                    "builder_high": {
                        "vendor": "codex",
                        "model": "gpt-5.6-sol",
                        "effort": "high",
                    },
                },
                "claude_only": {
                    "builder_high": {
                        "vendor": "claude",
                        "model": "claude-opus-5",
                        "effort": "high",
                    },
                },
            },
        }

        profile = routing.resolve_builder_high_for_vendor(config, "claude")

        self.assertEqual(
            profile,
            routing.ModelProfile(vendor="claude", model="claude-opus-5", effort="high"),
        )

    def test_resolve_builder_high_for_vendor_missing_raises(self):
        config = {
            "routing": {"preset": "hybrid"},
            "presets": {
                "hybrid": {
                    "builder_high": {
                        "vendor": "codex",
                        "model": "gpt-5.6-sol",
                        "effort": "high",
                    },
                },
            },
        }

        with self.assertRaises(routing.RoutingConfigError):
            routing.resolve_builder_high_for_vendor(config, "claude")

    def test_default_routing_path_prefers_dev_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            content_path = root / "content" / "routing.toml"
            content_path.parent.mkdir()
            content_path.write_text("", encoding="utf-8")
            (root / "routing.toml").write_text("", encoding="utf-8")

            self.assertEqual(routing.default_routing_path(root), content_path)

    def test_default_routing_path_uses_installed_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installed_path = root / "routing.toml"
            installed_path.write_text("", encoding="utf-8")

            self.assertEqual(routing.default_routing_path(root), installed_path)


if __name__ == "__main__":
    unittest.main()
