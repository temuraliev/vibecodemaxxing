"""Verify the role catalog and the brief passed to an existing specialist. No agent runs."""

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
ROLE = PLUGIN / "agents/seo_geo.md"
SPECIALTIES = {"search-specialist", "on-page-seo", "backlink-audit", "local-seo",
               "geo-visibility", "search-analytics"}


class SearchAgent(unittest.TestCase):
    def tool(self, *args, packet=None, invalid=False):
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run([sys.executable, "-IB", str(PLUGIN / "tools/specialist_brief.py"), *args],
                                    cwd=work, input=json.dumps(packet), capture_output=True, text=True, timeout=8)
            self.assertEqual(list(Path(work).iterdir()), [])
        self.assertEqual(result.returncode, 2 if invalid else 0, result.stderr)
        if invalid:
            self.assertFalse(result.stdout)
            return
        return json.loads(result.stdout)

    def test_owner_has_one_named_agent_and_can_choose_a_specialty(self):
        roles = self.tool("--list")
        channels = {"search": "search-specialist", "maps": "local-seo", "geo": "geo-visibility",
                    "analytics": "search-analytics", "page": "on-page-seo", "backlinks": "backlink-audit"}
        for client, prefix in (("codex", "$"), ("antigravity", "/")):
            for role, skill in channels.items():
                with self.subTest(role=role, client=client):
                    step = dict(id="one", role=role, task="Проверь путь", accept="Что теряет клиент")
                    packet = dict(project="Shop", topic="Запись", goal="Получить заявку", steps=[step])
                    brief, = self.tool("--client", client, packet=packet)["ready"]
                    self.assertEqual(brief.get("agent"), "seo_geo")
                    self.assertEqual(roles[role]["agent"], brief["agent"])
                    self.assertEqual((brief["access"], brief["dialogue"]), ("read", "owner"))
                    self.assertIn(prefix + skill, brief["message"])
                    self.assertIn("agents/seo_geo.md", brief["message"])
                    step["access"] = "edit"
                    self.tool("--client", client, packet=packet, invalid=True)
            plain = dict(id="one", role="engineering", task="Поиск внутри каталога", accept="Список")
            packet = dict(project="Shop", topic="Поиск", goal="Показать товары", steps=[plain])
            internal, = self.tool("--client", client, packet=packet)["ready"]
            self.assertEqual(internal["agent"], "software_engineer")
            self.assertNotIn("seo_geo", internal["message"])
            self.assertIn(prefix + "plan-tdd", internal["message"])
            plain["agent"] = "seo_geo"
            self.tool("--client", client, packet=packet, invalid=True)

    def test_two_native_profiles_reach_one_policy_and_six_real_skills(self):
        cfg = tomllib.loads((ROOT / ".codex/agents/seo_geo.toml").read_text())
        self.assertEqual(set(cfg), {"name", "description", "developer_instructions"})
        self.assertEqual(cfg["name"], "seo_geo")
        self.assertIn(str(ROLE.relative_to(ROOT)), cfg["developer_instructions"])
        self.assertTrue(cfg["description"].strip())
        entries = json.loads((ROOT / ".agents/agents.json").read_text())["entries"]
        entry, = [e for e in entries if e["path"] == str(ROLE.relative_to(ROOT))]
        self.assertTrue((ROOT / entry["path"]).samefile(ROLE))
        start, meta, body = ROLE.read_text().split("---", 2)
        self.assertFalse(start)
        config = dict(line.split(": ", 1) for line in meta.strip().splitlines())
        self.assertEqual(config["name"], cfg["name"])
        self.assertTrue(config["description"].strip() and body.strip())
        self.assertEqual((config["mainAgent"], config["subagent"]), ("true", "true"))
        paths = [ROLE.parent / p for p in json.loads(config["skills"])]
        self.assertEqual({p.name for p in paths}, SPECIALTIES)
        for directory in paths:
            shortcut = ROOT / ".agents/skills/vibecode-harness" / directory.name
            self.assertTrue((shortcut / "SKILL.md").samefile(directory / "SKILL.md"))
            self.assertIn(directory.name, body)
