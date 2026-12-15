"""An agent must surface a missing part of the decision even on a green project."""

import json

from test_harness import ProjectFixture

NOTE = "docs/decisions/store.json"


class DecisionChecks(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.base = self.commit()
        self.file = self.root / NOTE
        self.file.parent.mkdir(parents=True)
        self.data = {
            "covers": ["AGENTS.md"],
            "context": "Two existing consumers of the shared inventory rule on Python 3.12.",
            "sources": {
                key: [{"url": f"https://example.org/{key}", "finding": "Evidence about concurrency."}]
                for key in ("docs", "teams", "trials")
            },
            "options": {
                "existing": {"latency": "one call", "risk": "known retries"},
                "new": {"latency": "two calls", "risk": "new fallback"},
            },
            "choice": "existing",
            "why": "Keeps a single write.",
            "limits": "Load behaviour still unknown.",
            "verify": "Retry the same request.",
            "rollback": "Restore the previous handler.",
        }

    def write(self):
        self.file.write_text(json.dumps(self.data))

    def test_missing_team_practice_even_if_tests_green(self):
        self.check()
        (self.root / "ran").unlink()
        (self.root / "AGENTS.md").write_text("Change development workflow")
        self.assertIn("decision", self.check("--plan")["review"]["required"])
        self.assertIn("AGENTS.md", self.check(code=1)["reason"])
        del self.data["sources"]["teams"]
        self.write()
        self.assertIn("teams", self.check(code=1)["reason"])
        self.assertIn("teams", self.check("--brief")["brief"])
        self.assertFalse((self.root / "ran").exists())
        self.quality("record", "x", "accepted", "--base", self.base, "--corrections", "0",
                     "--independent-review", "r1", "--evidence", "ok", code=2)

    def test_preflight_consistent_criteria_and_explicit_gaps(self):
        self.data["sources"]["trials"] = {"gap": "No independent study on these versions."}
        self.write()
        plan = self.check("--plan", "--changed", "AGENTS.md", "--decision", NOTE)
        self.assertEqual(plan["decision"]["status"], "limited")
        self.assertFalse((self.root / "ran").exists())
        (self.root / "AGENTS.md").write_text("Development workflow")
        self.assertIn("trials", self.check("--brief")["brief"])
        self.assertEqual(self.check()["status"], "passed")
        self.data["options"]["new"].pop("latency")
        self.write()
        self.assertIn("criteria", self.check(code=1)["reason"])

    def test_core_workflow_edits_even_when_only_a_skill_changed(self):
        skill = self.root / "plugins/vibecode-harness/skills/plan-tdd/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Use a new review workflow")
        self.assertIn("SKILL.md", self.check(code=1)["reason"])

    def test_python_runtime_dependency(self):
        for section in ("[project]\ndependencies", "[project.optional-dependencies]\nstore"):
            (self.root / "pyproject.toml").write_text(section + ' = ["storage>=1"]')
            self.assertIn("pyproject.toml", self.check(code=1)["reason"])

    def test_unchanged_copy_does_not_count_as_fresh_research(self):
        self.write()
        base = self.commit()
        (self.root / "AGENTS.md").write_text("New process")
        self.file.with_name("copy.json").write_bytes(self.file.read_bytes())
        self.assertIn("AGENTS.md", self.check("--base", base, code=1)["reason"])

    def test_old_tracked_decision_can_be_revised_for_current_task(self):
        self.write()
        base = self.commit()
        (self.root / "AGENTS.md").write_text("New workflow")
        self.data["why"] = "Updated after comparing the actual team procedures."
        self.write()
        self.commit()
        result = self.check("--base", base, "--decision", NOTE)
        self.assertEqual(result["decision"]["status"], "documented")

    def test_hidden_dependency_in_commit_or_index_requires_review(self):
        manifest = self.root / "package.json"
        original = manifest.read_text()
        data = json.loads(original)
        data["dependencies"] = {"driver": "1"}
        manifest.write_text(json.dumps(data))
        self.git("add", "package.json")
        for state in ("index", "commit"):
            if state == "commit":
                self.git("commit", "-qm", "switch storage")
            manifest.write_text(original)
            with self.subTest(state=state):
                result = self.check("--base", self.base, code=1)
                self.assertIn("package.json", result["reason"])
                self.quality("record", "demo", "accepted", "--base", self.base,
                             "--corrections", "0", "--evidence", "tests",
                             "--independent-review", "r1", code=2)

    def test_replacing_a_decision_and_rejecting_cosmetic_changes(self):
        self.write()
        base = self.commit()
        policy = self.root / "AGENTS.md"
        policy.write_text("Updated workflow")
        self.file.chmod(0o755)
        self.assertIn("AGENTS.md", self.check("--base", base, code=1)["reason"])
        self.file.write_text(json.dumps(self.data, indent=4))
        self.assertIn("AGENTS.md", self.check("--base", base, code=1)["reason"])
        self.file.rename(self.file.with_name("new.json"))
        self.assertIn("AGENTS.md", self.check("--base", base, code=1)["reason"])
        self.data["why"] = "One operation for both consumers."
        self.file = self.file.with_name("new.json")
        self.write()
        self.commit()
        self.assertEqual(self.check("--base", base)["status"], "passed")

    def test_retiring_an_old_decision_alone_is_possible(self):
        self.write()
        base = self.commit()
        self.file.rename(self.file.with_name("next.json"))
        head = self.commit()
        self.script(self.temp / "npm", "exit 0")
        self.submit(self.receipt(base, "r1"))
        result = self.check("--base", base, "--pre-merge", "--reviewed-head", head,
                            "--independent-review", "r1")
        self.assertEqual(result["status"], "passed")

    def test_unrelated_or_unchanged_note_cannot_cover_new_choice(self):
        self.write()
        base = self.commit()
        (self.root / "AGENTS.md").write_text("New workflow")
        self.assertIn("AGENTS.md", self.check("--base", base, code=1)["reason"])
        self.data["covers"] = ["src/unrelated.py"]
        self.write()
        self.assertIn("AGENTS.md", self.check("--base", base, code=1)["reason"])

    def test_explicit_decision_and_malformed_sources(self):
        (self.src / "service.py").write_text("pass")
        self.assertIn("decision", self.check("--decision", NOTE, code=1)["reason"].lower())
        self.data["covers"] = ["src/service.py"]
        for invalid in ([], {"gap": "TODO"}, [{"url": "file:///tmp/no", "finding": "x"}]):
            with self.subTest(source=invalid):
                self.data["sources"]["docs"] = invalid
                self.write()
                self.assertIn("docs", self.check("--decision", NOTE, code=1)["reason"])
        self.file.unlink()
        self.file.symlink_to(self.temp / "outside")
        self.assertIn("decision", self.check("--decision", NOTE, code=1)["reason"].lower())

    def test_only_new_runtime_dependency_requires_choice(self):
        manifest = self.root / "package.json"
        data = json.loads(manifest.read_text())
        data["dependencies"] = {"db": "1"}
        manifest.write_text(json.dumps(data))
        self.commit()
        data["dependencies"]["db"] = "1.1"
        manifest.write_text(json.dumps(data))
        self.assertEqual(self.check()["status"], "passed")
        data["dependencies"]["another"] = "2"
        manifest.write_text(json.dumps(data))
        self.assertIn("package.json", self.check(code=1)["reason"])

    def test_each_stop_format_detects_omission_and_retry(self):
        self.prompt()
        self.prompt(session_id="other", hook_event_name="UserPromptSubmit")
        (self.root / "AGENTS.md").write_text("Update policy")
        self.assertEqual(self.stop()["status"], "failed")
        self.assertEqual(self.stop(session_id="other", hook_event_name="Stop")["decision"], "block")
        self.write()
        self.assertEqual(self.stop(continuationActive=True)["status"], "passed")
        event = self.stop(session_id="other", hook_event_name="Stop", stop_hook_active=True)
        self.assertIn("[passed]", event["systemMessage"])

    def test_ordinary_change_has_no_research_requirement(self):
        (self.src / "label.py").write_text("title = 'ok'")
        self.assertNotIn("decision", self.check()["review"]["required"])
        self.assertIn("decision", self.check("--decision", "", code=1)["reason"].lower())

    def test_hook_commands_require_review_even_with_a_complete_decision(self):
        config = "plugins/vibecode-harness/hooks.json"
        path = self.root / config
        path.parent.mkdir(parents=True)
        path.write_text("{}")
        self.data["covers"] = [config]
        self.write()
        self.assertIn("independent", self.check("--plan")["review"]["required"])
        self.quality("record", "demo", "accepted", "--base", self.base,
                     "--corrections", "0", "--evidence", "tests", code=2)
