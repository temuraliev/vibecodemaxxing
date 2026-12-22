"""The cross-project report exposes only curated fields and accounted usage."""
import subprocess
import sys

import test_agency_flow as flow
from test_progress import ProgressFixture, ROOT, progress


class Board(ProgressFixture):
    agency = flow.AgencyFlow.agency
    case = flow.AgencyFlow.case
    change = flow.AgencyFlow.change
    open_case = flow.AgencyFlow.open_case
    approve = flow.AgencyFlow.approve

    def board(self):
        return self.agency("board", cwd=ROOT)["items"][0]

    def test_control_commands_are_bound_to_actual_session(self):
        for codex in (True, False):
            self.client(codex)
            self.open_case()
            actor = progress.session(dict(hookEventName="PreInvocation", conversationId=self.chat), self.root)
            session = "" if codex else " --session " + actor
            for name in ("board", "check-now", "reconcile", "assist", "expense"):
                base = f"python3 -IB {flow.CLI} {name}"
                flags = " --html" if name == "board" else " --revision 2 --data '{}'"
                self.assertFalse(self.bash(base + session + flags), name)
                self.assertTrue(self.bash(base + " --session " + "1"*64 + flags))
                self.assertTrue(self.bash(base + session + flags + " && touch other"))
                if name != "board":
                    self.assertTrue(self.bash(base + session + " --html"))

    def test_accounted_and_unknown_costs_are_separate(self):
        self.open_case()
        self.approve(dict(flow.sample_plan(), steps=[dict(id="r", role="qa", task="private-example", accept="ok")]))
        self.assertIsNone(self.board()["cost"]["usd_micros"])
        self.assertNotIn("private-example", str(self.board()))
        reserve = self.change("reserve", dict(id="r", client="codex"))
        self.assertEqual(self.board()["tasks"][0]["role"], "qa")
        link = dict(id="r", space="t3-demo", thread="chat", run="job",
                    request=reserve["delivery"]["clientRequestId"])
        self.change("dispatch", link)
        self.change("result", dict(link, status="completed", summary="private-example", evidence="ok"))
        bill = dict(id="bill", category="model", usd_micros=1300, tokens=74, request=link["request"])
        self.change("expense", dict(bill, request="unrelated"), error=True)
        self.change("expense", bill)
        self.change("expense", bill)
        self.change("expense", dict(bill, id="other"), error=True)
        self.change("expense", dict(id="hour", category="labor", usd_micros=15000000))
        self.change("expense", dict(id="hour", category="labor", usd_micros=1), error=True)
        item = self.board()
        self.assertNotIn("private-example", str(item))
        self.assertNotIn(link["request"], str(item))
        self.assertEqual(item["cost"]["usd_micros"], 15001300)
        self.assertEqual(item["cost"]["tokens"], 74)
        self.assertEqual(item["cost"]["unpriced"], 0)
        self.assertEqual(item["tasks"][0]["used"], 1)

    def test_withdrawal_cannot_be_billed(self):
        self.open_case()
        self.approve(dict(flow.sample_plan(), steps=[dict(id="r", role="qa", task="check", accept="ok")]))
        reserve = self.change("reserve", dict(id="r", client="codex"))
        row, = reserve["queue"]["pending"]
        self.ask(row["withdraw"])
        self.change("expense", dict(id="bill", category="model", usd_micros=1000000, tokens=50,
                                    request=row["request"]), error=True)
        self.assertEqual(self.board()["cost"]["attempts"], 0)

    def test_html_report_escapes_hostile_data_and_has_no_demo_clients(self):
        self.open_case()
        self.change("follow-up", dict(owner="lead", next="</script><img src=x>", due="2026-10-10"))
        result = subprocess.run([sys.executable, "-IB", str(flow.CLI), "board", "--html"], cwd=ROOT,
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("</script><img", result.stdout)
        self.assertNotIn("Кафе · пример", result.stdout)
        self.assertIn("demo", result.stdout)
        self.assertNotIn(str(self.temp), result.stdout)

    def test_effect_report_after_assessment_only(self):
        self.open_case()
        self.approve()
        ready = self.change("technical", {"evidence": "receipt"})
        self.ask(ready["reply"])
        self.change("operator", {"evidence": "ok"})
        self.change("measure", dict(before=None, after=flow.period(True)))
        self.assertNotIn("before", self.board()["effect"])
        self.change("measure", dict(before=flow.period(), after=flow.period(True)))
        item = self.board()
        self.assertEqual(item["effect"]["after"]["seconds_per_case"], 150)
        self.assertEqual(item["effect"]["before"]["cases"], 10)
        self.assertNotIn("log-a", str(item))
        self.assertEqual(item["attention"], "owner")

    def test_weekly_manual_continuations_are_not_owner_approvals(self):
        self.open_case()
        self.approve()
        self.change("assist", dict(id="once", kind="relay"))
        self.change("assist", dict(id="once", kind="relay"))
        self.change("assist", dict(id="once", kind="repeat"), error=True)
        ready = self.change("technical", {"evidence": "receipt"})
        self.ask(ready["reply"])
        self.change("operator", {"evidence": "ok"})
        decision = self.change("measure", dict(before=flow.period(), after=flow.period(True)))
        self.assertEqual(self.board()["week"]["closed"], 0)
        self.ask(decision["reply"])
        item = self.board()
        self.assertEqual(item["week"]["closed"], 1)
        self.assertEqual(item["week"]["manual"], 1)
        self.assertEqual(item["week"]["met"], 1)
        self.assertEqual(item["week"]["repeat"], 0)
        self.assertEqual(item["week"]["relay"], 1)
        self.chat = "neighbour"
        self.assertEqual(self.agency("context")["summary"]["stage"], "closed")
