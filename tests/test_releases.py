"""Only supplied observations can close post-release follow-up."""

import json

from test_harness import ProjectFixture


class Releases(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.head = self.commit()
        self.release = ("release", "web-17")
        self.details = ("--revision", self.head, "--signal", "reservation-rate",
                        "--rollback", "previous-build", "--evidence", "deploy-17")
        self.open = (*self.release, "deployed", *self.details)

    def test_tests_cannot_confirm_a_release(self):
        output = self.quality(*self.open)
        self.assertEqual(output["releases"]["pending"], ["web-17"])
        self.assertEqual(output["releases"]["open"]["web-17"]["signal"], "reservation-rate")
        self.assertIn("previous-build", self.check("--brief")["brief"])
        self.assertIn("web-17", self.check("--brief")["brief"])
        self.check()
        self.assertEqual(self.quality("report")["releases"]["healthy"], 0)
        report = self.quality(*self.release, "healthy", "--evidence", "observation-1")
        self.assertEqual(report["releases"]["pending"], [])
        self.assertEqual(report["releases"]["healthy"], 1)
        self.assertEqual(report["accepted"], 0)
        self.assertNotIn("web-17", self.check("--brief")["brief"])

    def test_incident_survives_rollback_and_needs_regression_on_first_occurrence(self):
        self.quality(*self.open)
        self.quality(*self.release, "healthy", "--evidence", "observation-1")
        event = (*self.release, "regressed", "--evidence", "incident-1")
        self.quality(*event, code=2)
        report = self.quality(*event, "--issue", "double-booking")
        self.assertEqual(report["releases"]["regressed"], ["web-17"])
        self.assertEqual(report["lessons"][0]["action"], "add regression test")
        report = self.quality(*self.release, "rolled-back", "--evidence", "deploy-18")
        self.assertEqual(report["releases"]["incidents"], 1)
        self.assertEqual(report["releases"]["rolled_back"], 1)
        self.assertIn("double-booking", self.check("--brief")["brief"])
        regression = self.src / "test_booking.py"
        regression.write_text("def test_last_place(): assert True")
        self.quality("link", "double-booking", "src/test_booking.py", "--evidence", "suite-9")
        self.assertEqual(self.quality("report")["lessons"][0]["action"], "linked")
        self.quality(*self.release, "healthy", "--evidence", "invalid", code=2)
        self.assertFalse((self.root / "ran").exists())

    def test_missing_metadata_duplicate_or_corrupt_history(self):
        self.quality(*self.release, "deployed", "--evidence", "only", code=2)
        self.quality(*self.release, "healthy", "--evidence", "no-release", code=2)
        self.quality(*self.open)
        ledger = self.temp / "quality.json"
        previous = ledger.read_bytes()
        self.quality(*self.open, code=2)
        self.assertEqual(previous, ledger.read_bytes())
        state = json.loads(previous)
        state["releases"]["web-17"]["events"] = []
        ledger.write_text(json.dumps(state))
        previous = ledger.read_bytes()
        self.quality("report", code=2)
        self.assertEqual(previous, ledger.read_bytes())
