"""Exercise the local handoff interface without contacting T3 or a model."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
TOOL = PLUGIN / "tools/specialist_brief.py"


def step(key, role, **extra):
    return dict(id=key, role=role, task="Разбери путь гостя", accept="Укажи барьер и проверку", **extra)


def plan(*steps):
    return dict(project="Клуб", topic="Бронирование", goal="Гость видит свободные места", steps=steps)


class SpecialistBrief(unittest.TestCase):
    def run_tool(self, *args, data=None, error=False):
        with tempfile.TemporaryDirectory() as work:
            p = subprocess.run([sys.executable, "-IB", str(TOOL), *args], cwd=work, text=True,
                               input=json.dumps(data, ensure_ascii=False), capture_output=True, timeout=5)
            self.assertEqual(list(Path(work).iterdir()), [])
        if error:
            self.assertEqual(p.returncode, 2)
            self.assertEqual(p.stdout, "")
            self.assertIn("specialist_brief.py: error:", p.stderr)
            self.assertNotIn("sensitive-example", p.stderr)
            self.assertNotIn("Traceback", p.stderr)
        else:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

    def test_isolated_inputs_with_two_ready_specialists(self):
        packet = plan(step("seats", "design", inputs=["hall.md"]),
                      step("address", "maps", inputs=["listing.csv"]))
        result = self.run_tool("--client", "codex", data=packet)
        design, maps = result["ready"]
        self.assertNotEqual(design["title"], maps["title"])
        for item, skill, own, other in [(design, "frontend-design", "hall.md", "listing.csv"),
                                        (maps, "local-seo", "listing.csv", "hall.md")]:
            self.assertIn("$" + skill, item["message"])
            self.assertIn(own, item["message"])
            self.assertNotIn(other, item["message"])
            self.assertIn(packet["goal"], item["message"])
            self.assertIn(packet["steps"][0]["accept"], item["message"])
            self.assertEqual(item["access"], "read")
        self.assertEqual(result, self.run_tool("--client", "codex", data=packet))

    def test_authorized_design_work_does_not_approve_the_reference(self):
        layout = step("layout", "design", access="edit")
        build = step("build", "engineering", after=["layout"], access="edit",
                     hold="Нужно утверждение эталона")
        review = step("audit", "review", after=["build"])
        packet = plan(layout, build, review)

        def ready():
            return [item["id"] for item in self.run_tool("--client", "codex", data=packet)["ready"]]

        self.assertEqual(ready(), ["layout"])
        layout.update(state="active", ref="design-thread")
        self.assertEqual(ready(), [])
        layout.update(state="done", ref="approved-candidate.html")
        self.assertEqual(ready(), [])
        build.pop("hold")
        build["inputs"] = ["Утверждённый эталон approved-candidate.html"]
        self.assertEqual(ready(), ["build"])
        build.update(state="done", ref="revision-1")
        self.assertEqual(ready(), ["audit"])

    def test_existing_writer_takes_precedence_even_if_listed_last(self):
        first = step("one", "engineering", access="edit")
        second = step("two", "debug", access="edit")
        for current in (None, "two"):
            if current:
                second.update(state="active", ref="existing-thread")
            result = self.run_tool("--client", "codex", data=plan(first, second))
            self.assertEqual([x["id"] for x in result["ready"]], [] if current else ["one"])
            self.assertIn("one" if current else "two", result["waiting"])

    def test_owner_gets_choices_while_architect_collects_technical_results(self):
        technical = ["engineering", "review", "debug", "ui", "product"]
        direct = ["design", "search", "maps", "analytics", "geo"]
        packet = plan(*(step(key, key) for key in technical + direct))
        for client in ("codex", "antigravity"):
            result = self.run_tool("--client", client, data=packet)
            self.assertEqual({x["id"]: x["dialogue"] for x in result["ready"]},
                             {k: "owner" if k in direct else "architect" for k in technical + direct})
            for item in result["ready"]:
                self.assertEqual("напрямую с владельцем" in item["message"], item["id"] in direct)
        override = plan(step("help", "debug", dialogue="owner"))
        item = self.run_tool("--client", "codex", data=override)["ready"][0]
        self.assertIn("напрямую с владельцем", item["message"])
        self.run_tool("--client", "codex", data=plan(step("x", "debug", dialogue="client")), error=True)

    def test_client_delivery_requires_scoped_evidence_even_after_analysis(self):
        analysis = step("study", "business", state="done", ref="sensitive-example")
        packet = plan(analysis, step("pilot", "engineering", access="edit", after=["study"]))
        for client in ("codex", "antigravity"):
            for evidence in (None, {}, {"scope_ref": "approved", "new_ui": False},
                             {"measure_ref": "plan", "new_ui": False},
                             {"scope_ref": "approved", "measure_ref": "plan"}):
                data = packet if evidence is None else dict(packet, engagement=evidence)
                result = self.run_tool("--client", client, data=data)
                self.assertFalse(result["ready"])
                self.assertIn("pilot", result["waiting"])
            evidence = dict(scope_ref="sensitive-example", measure_ref="study-only", new_ui=False)
            data = dict(packet, engagement=evidence)
            result = self.run_tool("--client", client, data=data)
            self.assertEqual([x["id"] for x in result["ready"]], ["pilot"])
            self.assertNotIn("sensitive-example", str(result))
            self.assertNotIn("study-only", str(result))
            for extra in ({"new_ui": 1}, {"scope_ref": True}, {"measure_ref": " "},
                          {"comments": "sensitive-example"}, {"choice_ref": ".vibe-private/notes"}):
                self.run_tool("--client", client, data=dict(packet, engagement={**evidence, **extra}), error=True)

    def test_client_design_completion_cannot_replace_either_owner_decision(self):
        screen = step("screen", "design", access="edit")
        build = step("build", "engineering", access="edit", after=["screen"])
        data = plan(screen, build)
        data["engagement"] = evidence = dict(new_ui=True, scope_ref="scope", measure_ref="protocol")

        def ready():
            return [x["id"] for x in self.run_tool("--client", "codex", data=data)["ready"]]

        self.assertEqual(ready(), [])
        evidence["choice_ref"] = "choice-2"
        self.assertEqual(ready(), ["screen"])
        screen.update(state="done", ref="prototype")
        self.assertEqual(ready(), [])
        extra = step("more", "design", access="edit", after=["screen"])
        additional = dict(data, steps=[screen, extra])
        self.assertFalse(self.run_tool("--client", "codex", data=additional)["ready"])
        evidence["reference_ref"] = "approval-v2"
        self.assertEqual(ready(), ["build"])
        self.assertEqual(self.run_tool("--client", "codex", data=additional)["ready"][0]["id"], "more")
        build["hold"] = "Сменился источник данных"
        self.assertEqual(ready(), [])

    def test_published_client_pilot_and_resume_in_both_clients(self):
        guide = (PLUGIN / "specialist-chats.md").read_text()
        for client in ("codex", "antigravity"):
            data = json.loads(guide.split("```json\n", 2)[2].split("```", 1)[0])
            study, pilot, check = data["steps"]

            def ready():
                return [x["id"] for x in self.run_tool("--client", client, data=data)["ready"]]

            self.assertEqual(ready(), ["study"])
            study.update(state="done", ref="findings")
            self.assertEqual(ready(), [])
            data["engagement"].update(scope_ref="local-pilot", measure_ref="study-plan")
            self.assertEqual(ready(), ["pilot"])
            pilot.update(state="active", ref="implementation-chat")
            self.assertEqual(ready(), [])
            pilot.update(state="done", ref="pilot-build")
            self.assertEqual(ready(), ["check"])
            check.update(state="done", ref="check-result")
            self.assertEqual(ready(), [])

    def test_analysis_qa_and_operations_are_read_only(self):
        for role, skill in (("business", "business-analyst"), ("qa", "diff-review"), ("ops", "diff-review")):
            for client, prefix in (("codex", "$"), ("antigravity", "/")):
                data = plan(step("one", role))
                item = self.run_tool("--client", client, data=data)["ready"][0]
                self.assertIn(prefix + skill, item["message"])
                self.assertEqual((item["dialogue"], item["access"]), ("architect", "read"))
                self.run_tool("--client", client, data=plan(step("one", role, access="edit")), error=True)

    def test_same_role_is_not_dispatched_twice_and_refs_stay_local(self):
        first = step("concepts", "design")
        second = step("colors", "design")
        packet = plan(first, second, step("copy", "product"))
        for state, expected in (("todo", ["concepts", "copy"]), ("active", ["copy"]),
                                ("done", ["colors", "copy"])):
            if state != "todo":
                first.update(state=state, ref="sensitive-example")
            result = self.run_tool("--client", "codex", data=packet)
            self.assertEqual([x["id"] for x in result["ready"]], expected)
            self.assertNotIn("sensitive-example", str(result))
        first.pop("state")
        self.run_tool("--client", "codex", data=packet, error=True)

    def test_published_example_waits_for_both_owner_decisions(self):
        guide = (PLUGIN / "specialist-chats.md").read_text()
        data = json.loads(guide.split("```json\n", 1)[1].split("```", 1)[0])
        layout, screen, build = data["steps"]

        def ready():
            return [x["id"] for x in self.run_tool("--client", "codex", data=data)["ready"]]

        self.assertEqual(ready(), ["layout"])
        layout.update(state="done", ref="concepts.pdf")
        self.assertEqual(ready(), [])
        screen.pop("hold")
        screen["inputs"] = ["Выбран второй вариант"]
        self.assertEqual(ready(), ["screen"])
        screen.update(state="done", ref="reference.html")
        self.assertEqual(ready(), [])
        build.pop("hold")
        build["inputs"] = ["Эталон reference.html утверждён"]
        self.assertEqual(ready(), ["build"])

    def test_catalog_matches_the_shared_clients(self):
        catalog = self.run_tool("--list")
        for role, skill in {"design": "frontend-design", "engineering": "plan-tdd",
                            "debug": "systematic-debug", "review": "diff-review",
                            "ui": "verify-ui", "product": "spec-interview", "search": "search-specialist",
                            "maps": "local-seo", "geo": "geo-visibility", "analytics": "search-analytics"}.items():
            self.assertEqual(catalog[role]["skill"], skill)
        for role, profile in catalog.items():
            name = profile["skill"]
            skill = PLUGIN / "skills" / name / "SKILL.md"
            self.assertTrue(skill.is_file(), role)
            if name != "skill-creator":  # provided by Codex itself
                entry = ROOT / ".agents" / "skills" / "vibecode-harness" / name / "SKILL.md"
                self.assertEqual(entry.resolve(), skill)
        agy = self.run_tool("--client", "antigravity", data=plan(step("layout", "design")))
        self.assertIn("/frontend-design", agy["ready"][0]["message"])
        self.assertNotIn("$frontend-design", agy["ready"][0]["message"])

    def test_invalid_packages_cannot_leak_even_the_first_brief(self):
        normal = step("one", "design")
        for bad in (step("two", "review", access="edit"), step("two", "missing"),
                    step("two", "ui", after=["typo"]), step("two", "product", after=["two"]),
                    step("two", "ui", state="done"), step("one", "maps"),
                    step("two", "review", inputs=[".vibe-private/index.md"]),
                    step("two", "debug", inputs=["sensitive-example" * 250]),
                    step("two", "search", transcript="sensitive-example"),
                    step("two", "engineering", state="done", ref="x", after=["one"])):
            with self.subTest(bad=bad["role"]):
                self.run_tool("--client", "codex", data=plan(normal, bad), error=True)
        writers = [step(key, "engineering", access="edit", state="active", ref="chat-" + key)
                   for key in ("one", "two")]
        self.run_tool("--client", "codex", data=plan(*writers), error=True)


if __name__ == "__main__":
    unittest.main()
