"""Exercise the actual worker with a local, non-billable Codex protocol fixture."""
import hashlib
import json
import unittest

import test_agency_operations as operations


class CodexRuntime(unittest.TestCase):
    def setUp(self):
        fixture = operations.Operations()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.command_timeout = 60
        self.fixture = fixture
        self.temp = fixture.temp
        self.mode = fixture.mode

    def codex_command(self, size="complex"):
        stub = self.temp / "codex-fixture"
        stub.write_text("""#!/usr/bin/env python3
import json,os,subprocess,sys
from pathlib import Path
args=sys.argv[1:]
here=Path(__file__).parent
assert "TEST_PRIVATE" not in os.environ
mode=(here/"mode").read_text()
if "sandbox" in args:
    assert args[:1]==["--sandbox"] and args[1] in ("workspace-write","read-only")
    assert args[2:]==["sandbox","--","/usr/bin/git","rev-parse","--verify","HEAD"]
    if mode=="bad-head":
        print("f"*40)
        sys.exit(0)
    if mode==args[1]:
        print("private diagnostic",file=sys.stderr)
        sys.exit(1)
    sys.exit(subprocess.call(args[4:]))
with (here/"invocations").open("a") as out:
    print(json.dumps(args),file=out)
assert args[0]=="exec" and args[-1]=="-" and "--no-subagents" in args
assert "--ephemeral" in args and "--json" in args and "--trust" not in args
assert "decision" in Path(args[args.index("--output-schema")+1]).read_text()
job=json.loads(sys.stdin.read().splitlines()[-1])
mode=args[args.index("--sandbox")+1]
assert mode==("read-only" if job["role"]=="qa" else "workspace-write")
if mode=="workspace-write":
    Path("src/note").write_text("good")
answer=dict(decision="ready",summary="reviewed",version=job["version"],request=job["request"])
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=json.dumps(answer)))))
print(json.dumps(dict(type="turn.completed",usage=dict(input_tokens=350,output_tokens=15,cached_input_tokens=300))))
""")
        stub.chmod(0o700)
        digest = hashlib.sha256(stub.read_bytes()).hexdigest()
        plan = self.fixture.plan(adapters={"codex": digest, "check": self.fixture.adapters["check"]})
        plan["resources"] = {"size": size}
        self.fixture.approve(plan)
        return self.fixture.command()[:5] + ["--codex", str(stub), "--check", str(self.temp / "check")]

    def test_sandbox_before_codex_reservation(self):
        flags = self.codex_command("standard")
        log = self.temp / "invocations"
        blocked = {"state": "blocked", "reason": "codex_sandbox"}
        for mode in ("read-only", "workspace-write", "bad-head"):
            self.mode.write_text(mode)
            result = self.fixture.invoke(flags)
            assert not log.exists(), "sandbox-before-spend"
            self.assertEqual(result, blocked)
            case = self.fixture.case()
            self.assertEqual(case["automation"], blocked)
            self.assertEqual(case["queue"]["pending"], [])
            self.assertEqual(case["queue"]["resources"]["steps"]["first"]["used"], 0)
            self.assertNotIn("private diagnostic", str(case))
        self.mode.write_text("ok")
        self.assertEqual(self.fixture.invoke(flags + ["--once"])["state"], "running")
        self.mode.write_text("read-only")
        self.assertEqual(self.fixture.invoke(flags), blocked)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.mode.write_text("ok")
        candidate = self.fixture.invoke(flags)
        self.assertEqual(candidate["state"], "candidate")
        calls = [json.loads(row) for row in log.read_text().splitlines()]
        self.assertEqual([args[args.index("--sandbox")+1] for args in calls],
                         ["workspace-write", "read-only", "read-only"])
        for args in calls:
            self.assertEqual(args[args.index("-c")+1], 'model_reasoning_effort="medium"')
        self.mode.write_text("read-only")
        self.fixture.change("check-now", {"id": "sample"})
        self.assertEqual(self.fixture.invoke(flags)["checks"], 2)
        self.assertEqual(len(log.read_text().splitlines()), 3)
