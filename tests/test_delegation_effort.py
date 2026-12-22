"""Verify the settings offered at handoff and forwarded to the isolated adapter."""
import subprocess
import sys
from unittest.mock import patch

from test_progress import HOOKS, ProgressFixture

TOOLS = HOOKS.parent / "tools"
sys.path.insert(0, str(TOOLS))
import agency_codex
import budget


class DelegationEffort(ProgressFixture):
    def invoke_budget(self, *args):
        return self.invoke([sys.executable, "-IB", str(TOOLS / "resources.py"), *args])

    def test_only_a_fresh_reservation_supplies_native_settings(self):
        for size, effort in (("light", "low"), ("standard", "medium"), ("complex", "high")):
            args = ("reserve", size, "first", "qa", size)
            admitted = self.invoke_budget(*args)
            self.assertEqual(admitted["decision"], "reserved")
            self.assertEqual(admitted.get("spawn_agent"),
                             {"fork_turns": "none", "reasoning_effort": effort})
            self.assertNotIn("spawn_agent", self.invoke_budget(*args))
            self.assertNotIn("spawn_agent", self.invoke_budget("status", size))
            self.invoke_budget("result", size, "first", "completed", "done")
            self.assertNotIn("spawn_agent", self.invoke_budget(*args))

    def test_both_modes_receive_every_profile_without_switching_models(self):
        for size, expected in (("light", "low"), ("standard", "medium"), ("complex", "high")):
            for role, access in (("engineer", "workspace-write"), ("qa", "read-only")):
                args = agency_codex.arguments("codex", {"role": role}, self.temp / "schema",
                                              budget.limits({"size": size})["effort"])
                self.assertEqual(args[args.index("-c")+1], f'model_reasoning_effort="{expected}"')
                self.assertEqual(args[args.index("--sandbox")+1], access)
                self.assertNotIn("--model", args)
                self.assertNotIn("-m", args)
                self.assertIn("--no-subagents", args)

    def test_unavailable_or_timed_out_probe_is_not_a_pass(self):
        for error in (OSError("bad program"), subprocess.TimeoutExpired("probe", 1)):
            with patch.object(subprocess, "run", side_effect=error):
                self.assertFalse(agency_codex.sandbox_ready("codex", self.root, self.base, {}))
