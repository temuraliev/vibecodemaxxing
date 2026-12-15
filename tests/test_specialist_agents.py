"""Cross-client profiles and actual T3 brief generation. Never start an agent."""
import json
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
TOOL = PLUGIN / "tools/specialist_brief.py"
# Public assignment kinds remain stable when their recipient gets a native profile.
ROUTES = {
    "workflow-architect": {"business", "product"},
    "ui_ux_designer": {"design"},
    "software_engineer": {"engineering", "react", "debug", "architecture", "bootstrap", "skills"},
    "qa_engineer": {"qa", "review", "ui", "ops"},
    "seo_geo": {"search", "page", "backlinks", "maps", "geo", "analytics"},
}
EDITABLE = {"design", "engineering", "react", "debug", "bootstrap", "skills"}


def agent_path(name):
    return PLUGIN / "agents" / (name.replace("-", "_") + ".md")


def command(*args, packet=None, invalid=False):
    result = subprocess.run([sys.executable, "-IB", str(TOOL), *args], input=json.dumps(packet),
                            text=True, capture_output=True, timeout=10)
    if invalid:
        if result.returncode != 2 or result.stdout or "Traceback" in result.stderr:
            raise AssertionError((result.returncode, result.stdout, result.stderr))
        return
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


def plan(*roles):
    return dict(project="Demo", topic="Поставка", goal="Проверить накладную",
                steps=[dict(id=r, role=r, task="Разбери шаг", accept="Итог воспроизводим",
                            inputs=[f"example-{r}.txt"]) for r in roles])


class SpecialistAgents(unittest.TestCase):
    def test_native_entries_share_real_instructions_and_scoped_skills(self):
        manifest = json.loads((ROOT / ".agents/agents.json").read_text())
        paths = [ROOT / e["path"] for e in manifest["entries"]]
        self.assertCountEqual(paths, [agent_path(n) for n in ROUTES])
        catalog = command("--list")
        for name, roles in ROUTES.items():
            with self.subTest(agent=name):
                doc = agent_path(name)
                cfg = tomllib.loads((ROOT / ".codex/agents" / doc.with_suffix(".toml").name).read_text())
                self.assertEqual(set(cfg), {"name", "description", "developer_instructions"})
                self.assertEqual(cfg["name"], name)
                self.assertTrue(cfg["description"].strip())
                self.assertIn(str(doc.relative_to(ROOT)), cfg["developer_instructions"])
                start, header, body = doc.read_text().split("---", 2)
                self.assertEqual(start, "")
                meta = dict(line.split(": ", 1) for line in header.strip().splitlines())
                self.assertEqual(meta["name"], name)
                self.assertEqual((meta["subagent"], meta["mainAgent"]), ("true", "true"))
                self.assertTrue(meta["description"].strip() and body.strip())
                folders = [(doc.parent / path).resolve() for path in json.loads(meta["skills"])]
                required = {catalog[r]["skill"] for r in roles}
                self.assertLessEqual(required, {d.name for d in folders})
                self.assertEqual(len(folders), len(set(folders)))
                for folder in folders:
                    self.assertEqual(folder.parent, PLUGIN / "skills")
                    self.assertIn(folder.name, body)
                    self.assertIn(f"name: {folder.name}\n", (folder / "SKILL.md").read_text())
                    if folder.name != "skill-creator":  # Codex supplies its own system skill.
                        alias = ROOT / ".agents/skills/vibecode-harness" / folder.name
                        self.assertTrue(alias.samefile(folder))

    def test_every_focus_routes_to_the_right_profile_without_escalation(self):
        catalog = command("--list")
        expected = {role: agent for agent, roles in ROUTES.items() for role in roles}
        self.assertEqual(set(catalog), set(expected))
        for client, prefix in [("codex", "$"), ("antigravity", "/")]:
            result = command("--client", client, packet=plan(*sorted(expected)))
            self.assertFalse(result["authorizes_actions"])
            self.assertTrue(result["preview_only"])
            self.assertCountEqual([v["id"] for v in result["ready"]], list(expected))
            for item in result["ready"]:
                role = item["id"]
                agent = expected[role]
                with self.subTest(client=client, role=role):
                    self.assertEqual(catalog[role]["agent"], agent)
                    self.assertEqual(item["agent"], agent)
                    self.assertEqual(item["access"], "read")
                    self.assertEqual(catalog[role]["editable"], role in EDITABLE)
                    self.assertIn("agents/" + agent_path(agent).name, item["message"])
                    self.assertIn(prefix + catalog[role]["skill"], item["message"])
                    self.assertIn("Только чтение", item["message"])
                    self.assertIn("Без запуска других чатов", item["message"])
                    self.assertIn(f"example-{role}.txt", item["message"])
                    self.assertEqual(item["message"].count("example-"), 1)
                    self.assertLessEqual(len(item["message"]), 1800)

    def test_a_job_cannot_choose_its_own_agent_or_grant_a_reviewer_edits(self):
        for client in ("codex", "antigravity"):
            for role, extra in (("design", {"agent": "software_engineer"}),
                                ("qa", {"access": "edit"}), ("architecture", {"access": "edit"}),
                                ("product", {"access": "edit"}), ("ui", {"access": "edit"})):
                packet = plan("engineering", role)
                packet["steps"][1].update(extra)
                command("--client", client, packet=packet, invalid=True)

    def test_handoff_of_one_invoice_keeps_independent_steps_and_one_writer(self):
        packet = plan("design", "engineering", "qa")
        design, build, qa = packet["steps"]
        design["access"] = build["access"] = "edit"
        qa["after"] = ["engineering"]
        for current, name in [(design, "ui_ux_designer"), (build, "software_engineer"), (qa, "qa_engineer")]:
            item, = command("--client", "codex", packet=packet)["ready"]
            self.assertEqual(item["agent"], name)
            self.assertEqual(item["access"], "read" if current is qa else "edit")
            self.assertNotIn("private-reference", item["message"])
            current.update(state="done", ref="private-reference")
