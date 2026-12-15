"""Exercise the design catalogue and UI planning without a real product or browser."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_harness import CATALOG, ProjectFixture


class DesignSearch(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory(prefix="design search ")
        self.addCleanup(project.cleanup)
        self.root = Path(project.name)
        self.tool = (CATALOG / "frontend-design").resolve().parents[1] / "tools/design.py"

    def lookup(self, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-IB", self.tool, *args],
            cwd=self.root, text=True, capture_output=True, timeout=5,
        )
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        if not code:
            return json.loads(proc.stdout)

    def test_real_catalogues_from_outside_the_harness(self):
        examples = {
            "style": ("editorial", "Style Category"),
            "product": ("ecommerce", "Product Type"),
            "color": ("ecommerce", "Background"),
            "typography": ("editorial", "Heading Font"),
            "ux": ("keyboard focus", "Issue"),
            "landing": ("Comparison Table + CTA", "Pattern Name"),
            "chart": ("trend over time", "Best Chart Type"),
            "web": ("form label", "Issue"),
            "icons": ("shopping cart", "Icon Name"),
            "gsap": ("scroll reveal", "Trigger"),
        }
        for domain, (query, key) in examples.items():
            with self.subTest(domain=domain):
                result = self.lookup(domain, query, "--limit", "1")
                self.assertEqual(result["domain"], domain)
                self.assertEqual(len(result["results"]), 1)
                item = result["results"][0]
                self.assertTrue(item[key])
                self.assertFalse(any("Code" in k or "Import" in k or "Snippet" in k for k in item))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_match_does_not_invent_a_design(self):
        result = self.lookup("color", "qzxjkqzv")
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["results"], [])

    def test_read_only_and_no_project_module_imports(self):
        (self.root / "DESIGN.md").write_text("approved")
        (self.root / "core.py").write_text("raise RuntimeError('wrong module')")
        self.assertIn("Editorial", self.lookup("style", "editorial")["results"][0]["Style Category"])
        self.lookup("style", "editorial", "--persist", code=2)
        self.lookup("../private", "editorial", code=2)
        self.assertEqual((self.root / "DESIGN.md").read_text(), "approved")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["DESIGN.md", "core.py"])


class IndirectUI(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test", "smoke:ui")
        self.base = self.commit()

    def test_copy_and_translations_require_visual_review(self):
        for file in ("src/catalog/stock-label.ts", "src/i18n/ru.json", "locales/en.yaml"):
            with self.subTest(file=file):
                plan = self.check("--plan", "--changed", file)
                self.assertIn("verify-ui", plan["review"]["required"])
                self.assertEqual(plan["checks"][-1]["requires"], "--ui-url")
        self.assertFalse((self.root / "ran").exists())

    def test_effect_can_be_declared_for_an_arbitrary_data_change(self):
        (self.src / "inventory.ts").write_text("export const stock = 2")
        self.assertFalse(self.check("--plan")["review"]["ui"])
        plan = self.check("--ui-impact", "--plan", "--base", self.base)
        self.assertIn("visual", plan["review"]["required"])
        pending = self.check("--ui-impact", "--base", self.base, code=2)
        self.assertEqual(pending["status"], "skipped")
        result = self.check("--ui-url", "http://127.0.0.1:8080", "--base", self.base)
        self.assertTrue(result["review"]["ui"])
        self.assertIn("smoke:ui", (self.root / "ran").read_text())

    def test_sensitive_change_keeps_both_reviews(self):
        (self.src / "logic.ts").write_text("export const discount = 2")
        review = self.check("--ui-impact", "--brief", "--base", self.base)["review"]
        self.assertIn("verify-ui", review["required"])
        self.assertIn("independent", review["required"])

    def test_ui_impact_needs_approval_even_after_return(self):
        (self.src / "inventory.ts").write_text("export const stock = 2")
        flags = ("--base", self.base, "--corrections", "1", "--evidence", "qa-1")
        accept = ("record", "inventory", "accepted", *flags)
        refused = self.quality(*accept, "--ui-impact", code=2)
        self.assertIn("owner decision", refused["error"])
        self.quality("record", "inventory", "returned", *flags, "--ui-impact", "--issue", "overflow")
        self.assertIn("owner decision", self.quality(*accept, code=2)["error"])
        self.quality(*accept, "--owner-approved", code=2)
        self.submit(self.captured(self.base, task="inventory", ui=True, independent=False))
        self.quality(*accept, "--owner-approved", "--review", "peer")
        event = json.loads((self.temp / "quality.json").read_text())["tasks"]["inventory"]
        self.assertTrue(event["ui"])
        self.assertTrue(event["owner_approved"])

    def test_both_stop_formats_defer_missing_browser_for_labels(self):
        self.prompt()
        codex = {"session_id": "copy-test", "hook_event_name": "UserPromptSubmit"}
        self.prompt(**codex)
        (self.src / "stock-label.ts").write_text("export const title = 'Нет в наличии'")
        self.assertEqual(self.stop()["status"], "skipped")
        result = self.stop(**{**codex, "hook_event_name": "Stop"})
        self.assertIn("[skipped]", result["systemMessage"])
