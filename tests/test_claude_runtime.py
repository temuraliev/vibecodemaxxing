"""Exercise the actual worker with a local, non-billable stand-in for the Claude Code CLI."""
import hashlib
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_agency_operations as operations
from test_progress import HOOKS

PLUGIN = HOOKS.parent
sys.path.insert(0, str(PLUGIN / "tools"))
import agency_claude
import agency_worker
SAFE = ["--restricted", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
        "--no-session-persistence"]
# The answer envelope was recorded from Claude Code 2.1.352 against a local server.
STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

here = Path(__file__).parent
args = sys.argv[1:]
modes = json.loads((here / "claude-mode").read_text())
if args[:2] == ["auth", "status"]:
    print("private-account@example.test")
    sys.exit(modes.get("login", 0))
prompt = sys.stdin.read()
job = json.loads(prompt.splitlines()[-1])
key, role = job["id"], job["role"]
log = here / "claude-calls"
seen = [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []
turn = sum(row["id"] == key and row["role"] == role for row in seen)
with log.open("a") as out:
    print(json.dumps(dict(id=key, role=role, args=args, job=job, prompt=prompt.rsplit("\n", 1)[0],
                          env=dict(os.environ), cwd=os.getcwd())), file=out)
steps = modes.get(key + "/" + role, modes.get(role, "ok"))
mode = steps if isinstance(steps, str) else steps[min(turn, len(steps) - 1)]


def finish(code=0, **extra):
    row = dict(type="result", subtype="success", is_error=False, api_error_status=None,
               terminal_reason="completed", num_turns=3, total_cost_usd=0.5, result="done",
               usage=dict(input_tokens=100, cache_creation_input_tokens=20, cache_read_input_tokens=30,
                          output_tokens=7, server_tool_use={}), modelUsage={"claude-fixture-1": {}})
    print(json.dumps(row | extra))
    sys.exit(code)


if role == "engineer":
    target = Path(job["paths"][0])
    target.write_bytes({"refuse": b"partial", "huge": b"x" * 128 * 1024, "half": b"x" * 70 * 1024,
                        "legacy": "Итог\n".encode("cp1251")}.get(mode, b"good"))
    if mode == "refuse":
        (target.parent / "scratch").write_text("left behind")
if mode == "refuse":
    finish(1, is_error=True, terminal_reason="api_error", api_error_status=429, modelUsage={},
           result="You've hit your limit \u00b7 resets 10pm")
if mode == "garbage":
    sys.exit("private diagnostic")
if mode == "turns":
    finish(1, is_error=True, subtype="error_max_turns", terminal_reason="max_turns")
answer = dict(decision="ready", summary="Готово, 100\u00a0000 строк\nбез дублей", version=job["version"],
              request=job["request"])
if role == "qa" and mode in ("fix", "blocked"):
    answer.update(decision=mode, summary="correct invoice")
if mode == "alien":
    answer["version"] = "0" * 40
finish(structured_output=answer)
'''


class ClaudeRuntime(unittest.TestCase):
    def setUp(self):
        fixture = operations.Operations()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.temp = fixture.temp
        self.stub = self.temp / "claude-fixture"
        self.stub.write_text(STUB)
        self.stub.chmod(0o700)
        self.adapters = {"claude": hashlib.sha256(self.stub.read_bytes()).hexdigest(),
                         "check": fixture.adapters["check"]}
        self.modes()

    def modes(self, **modes):
        (self.temp / "claude-mode").write_text(json.dumps({k.replace("_", "/"): v for k, v in modes.items()}))

    def prepare(self, *steps, size="complex", **options):
        plan = self.fixture.plan(list(steps) or None, adapters=self.adapters, **options)
        plan["resources"] = {"size": size}
        self.fixture.approve(plan)

    def pair(self):
        self.fixture.paths["second"] = ["src/second"]
        self.prepare(operations.step(), operations.step("second"))

    def flags(self):
        return self.fixture.command()[:5] + ["--claude", str(self.stub), "--check", str(self.temp / "check")]

    def run_worker(self, *options):
        return self.fixture.invoke(self.flags() + list(options))

    def calls(self):
        log = self.temp / "claude-calls"
        return [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []

    def order(self):
        return [row["id"] + "/" + row["role"] for row in self.calls()]

    def attempts(self):
        journal, = (self.fixture.home / ".local/state/vibecode-harness/agency").glob("*.json")
        return json.loads(journal.read_text())["cases"][-1]["attempts"]

    def leftovers(self):
        return list((self.fixture.home / ".local/state/vibecode-harness/agency/runs").glob("*/local-*"))

    def test_roles_are_confined_and_the_cycle_is_accounted(self):
        self.prepare()
        result = self.run_worker()
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(self.order(), ["first/engineer", "first/qa", "integrate/qa"])
        engineer, review, final = self.calls()
        for call in (engineer, review, final):
            args = call["args"]
            self.assertEqual(args[0], "-p")
            for flag in SAFE:
                self.assertIn(flag, args)
            values = {name: args[args.index(name) + 1] for name in
                      ("--permission-prompts", "--output-format", "--effort", "--add-dir", "--tools")}
            self.assertEqual(values["--permission-prompts"], "none")
            self.assertEqual(values["--output-format"], "json")
            self.assertEqual(values["--effort"], "high")
            self.assertEqual(values["--add-dir"], str(PLUGIN))
            self.assertEqual(values["--tools"], "Read,Glob,Grep" + (",Edit,Write" if call is engineer else ""))
            schema = json.loads(args[args.index("--json-schema") + 1])
            self.assertEqual(schema["properties"]["decision"]["enum"], ["ready", "fix", "blocked"])
            self.assertEqual(schema["properties"]["summary"]["maxLength"], 400)
            self.assertFalse({"--model", "--bare", "--dangerously-skip-permissions"} & set(args))
            self.assertFalse({"HOME", "TEST_PRIVATE", "CODEX_THREAD_ID"} & set(call["env"]))
            # Without this limit the client keeps retrying a refusal until the worker gives up on an unknown outcome.
            self.assertEqual(call["env"]["CLAUDE_CODE_MAX_RETRIES"], "5")
            self.assertEqual(call["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
            self.assertEqual(call["env"]["DISABLE_AUTOUPDATER"], "1")
            self.assertIn("/vibecode-harness:", call["job"]["brief"])
            self.assertIn(str(PLUGIN), call["prompt"])
            for word in ("AGENTS.md", "CLAUDE.md", "данные", "blocked"):
                self.assertIn(word, call["prompt"])
        rules = engineer["args"][engineer["args"].index("--allowedTools") + 1:]
        self.assertEqual(rules[:2], ["Edit(/src/note)", "--add-dir"])
        self.assertNotIn("--allowedTools", review["args"] + final["args"])
        self.assertNotIn("changes", engineer["job"])
        self.assertIn("+good", review["job"]["changes"])
        self.assertIn("+good", final["job"]["changes"])
        rows = self.attempts()
        for row in rows:
            self.assertEqual((row["tokens"], row["usd_micros"], row["model"], row["requested_effort"]),
                             (157, None, "claude-fixture-1", "high"))
        self.assertEqual(rows[0]["summary"], "Готово, 100 000 строк без дублей")
        self.assertNotIn("private-account", str(self.fixture.case()) + str(rows))

    def test_each_review_receives_only_its_own_step_and_the_build_receives_all(self):
        self.pair()
        self.assertEqual(self.run_worker()["state"], "candidate")
        seen = {row["id"]: row["job"]["changes"] for row in self.calls() if row["role"] == "qa"}
        self.assertIn("src/note", seen["first"])
        self.assertNotIn("src/second", seen["first"])
        self.assertNotIn("src/note", seen["second"])
        self.assertIn("src/note", seen["integrate"])
        self.assertIn("src/second", seen["integrate"])

    def test_login_is_checked_before_any_reservation(self):
        self.prepare(size="standard")
        blocked = {"state": "blocked", "reason": "claude_login"}
        self.modes(login=1)
        for _ in range(2):
            self.assertEqual(self.run_worker(), blocked)
        case = self.fixture.case()
        self.assertEqual(case["queue"]["pending"], [])
        self.assertEqual(case["queue"]["resources"]["steps"]["first"]["used"], 0)
        self.assertEqual(self.calls(), [])
        self.modes()
        self.assertEqual(self.run_worker()["state"], "candidate")
        # A ready build is checked locally even when the account is unavailable.
        self.modes(login=1)
        self.fixture.change("check-now", {"id": "sample"})
        self.assertEqual(self.run_worker()["checks"], 2)

    def test_service_refusal_waits_for_an_explicit_retry_of_the_same_step(self):
        self.prepare()
        self.modes(first_engineer=["refuse", "ok"], first_qa=["refuse", "ok"])
        refused = {"state": "blocked", "reason": "claude_unavailable"}
        self.assertEqual(self.run_worker(), refused)
        self.assertEqual(self.leftovers(), [])
        case = self.fixture.case()
        self.assertEqual(case["queue"]["pending"], [])
        self.assertFalse(case["queue"]["reconcile"])
        self.assertEqual(case["queue"]["resources"]["steps"]["first"]["used"], 1)
        self.assertEqual({k: case["stopped_by"][k] for k in ("id", "role", "decision")},
                         dict(id="first", role="engineer", decision="unavailable"))
        self.assertIn("resets 10pm", case["stopped_by"]["summary"])
        # A supervisor that starts the same command again must not spend another attempt.
        self.assertEqual(self.run_worker(), refused)
        self.assertEqual(self.order(), ["first/engineer"])
        self.assertEqual(self.run_worker("--retry"), refused)
        self.assertEqual(self.order(), ["first/engineer", "first/engineer", "first/qa"])
        self.assertEqual(self.run_worker("--retry")["state"], "candidate")
        self.assertEqual(self.order()[3:], ["first/qa", "integrate/qa"], "accepted work is not repeated")
        first, second = [row for row in self.calls() if row["id"] == "first" and row["role"] == "qa"]
        self.assertEqual(first["job"]["version"], second["job"]["version"])
        self.assertNotIn("stopped_by", self.fixture.case())

    def test_exhausted_limits_replace_the_retryable_reason(self):
        for size, modes, reason in (
                ("complex", dict(first_qa="fix", first_engineer=["ok", "refuse"]), "no_progress"),
                ("light", dict(first_qa="refuse"), "budget")):
            with self.subTest(size):
                (self.temp / "claude-calls").unlink(missing_ok=True)
                self.prepare(size=size)
                self.modes(**modes)
                self.assertEqual(self.run_worker(), {"state": "blocked", "reason": reason})
                self.assertEqual(self.fixture.case()["stopped_by"]["decision"], "unavailable")
                count = len(self.calls())
                self.assertEqual(self.run_worker("--retry")["reason"], reason)
                self.assertEqual(len(self.calls()), count)

    def test_parallel_refusal_keeps_the_neighbour_and_the_stricter_reason(self):
        for refused, other in (("first", "second"), ("second", "first")):
            for outcome, reason in (("ok", "claude_unavailable"), ("turns", "uncertain"),
                                    ("huge", "claude_unavailable")):
                with self.subTest(refused=refused, outcome=outcome):
                    self.setUp()
                    self.pair()
                    self.modes(**{refused + "_engineer": ["refuse", "ok"], other + "_engineer": outcome})
                    self.assertEqual(self.run_worker(), {"state": "blocked", "reason": reason})
                    self.assertEqual(self.fixture.case()["queue"]["reconcile"], reason == "uncertain")
                    if outcome == "turns":
                        continue
                    self.assertEqual(self.fixture.case()["stopped_by"]["id"], refused)
                    result = self.run_worker("--retry")
                    self.assertEqual(self.order().count(other + "/engineer"), 1, "neighbour is not repeated")
                    if outcome == "ok":
                        self.assertEqual(result["state"], "candidate")
                    else:
                        # The oversized neighbour stops the plan. Its own summary explains why.
                        self.assertEqual(result["reason"], "review_required")
                        self.assertEqual(self.fixture.case()["stopped_by"]["id"], other)

    def test_unknown_outcomes_still_require_reconciliation(self):
        for mode in ("garbage", "turns", "alien"):
            with self.subTest(mode):
                self.setUp()
                self.prepare()
                self.modes(engineer=mode)
                self.assertEqual(self.run_worker(), {"state": "blocked", "reason": "uncertain"})
                case = self.fixture.case()
                self.assertTrue(case["queue"]["reconcile"])
                self.assertEqual(len(case["queue"]["pending"]), 1)
                self.assertEqual(len(self.leftovers()), 1)
                self.assertNotIn("private diagnostic", str(case))
                self.assertEqual(self.run_worker("--retry")["reason"], "uncertain")
                self.assertEqual(len(self.calls()), 1)

    def test_oversized_and_legacy_encoded_changes(self):
        self.prepare()
        self.modes(engineer="huge")
        self.assertEqual(self.run_worker(), {"state": "blocked", "reason": "review_required"})
        self.assertEqual(self.order(), ["first/engineer"], "no model call for an unreadable review")
        stop = self.fixture.case()["stopped_by"]
        self.assertEqual((stop["role"], stop["decision"]), ("qa", "blocked"))
        self.assertIn("128 КиБ", stop["summary"])
        self.assertEqual(self.fixture.case()["queue"]["resources"]["steps"]["first"]["used"], 2)
        (self.temp / "claude-calls").unlink()
        self.fixture.paths["first"] = ["src/legacy"]
        self.prepare()
        self.modes(engineer="legacy")
        self.assertEqual(self.run_worker()["state"], "candidate")
        self.assertIn("\ufffd", self.calls()[1]["job"]["changes"])

    def test_a_build_over_the_limit_asks_for_smaller_plans(self):
        self.pair()
        self.modes(engineer="half")
        self.assertEqual(self.run_worker(), {"state": "blocked", "reason": "review_required"})
        self.assertEqual(len(self.calls()), 4, "both steps fit, only their sum does not")
        stop = self.fixture.case()["stopped_by"]
        self.assertEqual((stop["id"], stop["decision"]), ("integrate", "blocked"))
        self.assertIn("несколько планов", stop["summary"])
        self.assertNotIn("Раздели шаг", stop["summary"])

    def test_sign_in_check_ends_before_a_waiting_hook_does(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("claude", 1)) as run:
            self.assertFalse(agency_claude.signed_in(self.stub, self.temp, {}))
        self.assertLess(run.call_args.kwargs["timeout"], 10)

    def test_the_limit_counts_bytes_and_nothing_is_cut(self):
        self.prepare()
        head = self.run_worker()["head"]
        packet = dict(base=self.fixture.base, version=head, paths=["src/note"])
        whole = agency_worker.changes(self.fixture.root, packet)
        self.assertIn("+good", whole)
        with patch.object(agency_claude, "DIFF_LIMIT", len(whole.encode())):
            self.assertEqual(agency_worker.changes(self.fixture.root, packet), whole)
        with patch.object(agency_claude, "DIFF_LIMIT", len(whole.encode()) - 1):
            self.assertIsNone(agency_worker.changes(self.fixture.root, packet))

    def test_plan_rejects_mixed_adapters_and_rule_files(self):
        plan = self.fixture.plan(adapters=dict(self.adapters, codex="1" * 64))
        self.fixture.change("propose", plan, error=True)
        for name in ("AGENTS.md", "src/CLAUDE.md"):
            self.fixture.paths["first"] = [name]
            self.fixture.change("propose", self.fixture.plan(adapters=self.adapters), error=True)
        # The same paths stay available to the reviewed external programs.
        self.fixture.change("propose", self.fixture.plan())

    def test_flags_must_match_the_approved_program(self):
        self.prepare()
        base, check = self.flags()[:5], ["--check", str(self.temp / "check")]
        for wrong in (["--codex", str(self.stub)], ["--claude", str(self.stub), "--qa", str(self.temp / "qa")],
                      ["--claude", str(self.stub), "--t3", str(self.stub)]):
            self.assertNotEqual(self.launch(base + wrong + check), 0)
        self.assertEqual(self.calls(), [])
        self.stub.write_text(STUB + "\n# changed")
        self.assertEqual(self.run_worker()["reason"], "verify_inputs")

    def launch(self, command):
        return subprocess.run(command, cwd=self.fixture.src, env=self.fixture.env, capture_output=True,
                              timeout=30).returncode
