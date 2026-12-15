"""Architecture and pre-merge behaviour in small local repositories."""

import json

from test_harness import ProjectFixture


class ProjectBoundaries(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.config = self.root / ".vibecode/architecture.json"
        self.config.parent.mkdir()
        self.config.write_text(json.dumps({"forbid": [
            {"from": "src/web/", "to": "src/db/", "reason": "Call the inventory API"}
        ]}))
        self.web = self.src / "web"
        self.db = self.src / "db"
        self.web.mkdir()
        self.db.mkdir()
        (self.db / "stock.ts").write_text("export const stock = 1")
        (self.db / "stock.py").write_text("stock = 1")
        (self.web / "page.ts").write_text("export const page = 1")
        self.commit()

    def test_arrow_points_from_caller_to_forbidden_module(self):
        page = self.web / "page.ts"
        page.write_text("export {stock} from '../db/stock'")
        self.assertIn("architecture", self.check("--plan")["review"]["required"])
        result = self.check(code=1)
        self.assertIn("src/web/page.ts → src/db/stock.ts", result["reason"])
        self.assertIn("inventory API", result["reason"])
        self.assertFalse((self.root / "ran").exists())
        page.write_text("import type { Stock } from '../db/stock'")
        self.assertEqual(self.check()["status"], "passed")

    def test_python_import_is_checked_on_both_hosts(self):
        (self.web / "bot.py").write_text("from db.stock import stock")
        self.assertIn("src/db/stock.py", self.stop()["reason"])
        self.assertEqual(self.stop(session_id="codex", hook_event_name="Stop")["decision"], "block")

    def test_invalid_or_partial_analysis_cannot_pass(self):
        self.config.write_text('{"forbid": []}')
        self.commit()
        self.assertIn("architecture.json", self.check(code=2)["reason"])
        self.config.write_text(json.dumps({"forbid": [
            {"from": "src/web/", "to": "src/db/", "reason": "test"}
        ]}))
        self.commit()
        (self.web / "broken.py").write_text("def partial(")
        self.assertIn("src/web/broken.py", self.check(code=2)["reason"])

    def test_no_silent_external_config(self):
        outside = self.temp / "policy.json"
        self.config.rename(outside)
        self.config.symlink_to(outside)
        self.commit()
        self.assertIn("architecture.json", self.check(code=2)["reason"])

    def test_missing_or_symlinked_target_cannot_satisfy_config(self):
        target = self.db / "stock.py"
        target.unlink()
        self.assertIn("stock.py", self.check(code=2)["reason"])
        target.symlink_to(self.db / "stock.ts")
        self.commit()
        self.assertIn("stock.py", self.check(code=2)["reason"])

    def test_relative_js_spelling_for_ts_and_returned_require(self):
        page = self.web / "page.ts"
        for line in ("import { stock } from '../db/stock.js'",
                     "export function read() { return require('../db/stock') }",
                     "export default require('../db/stock')",
                     "function load() {\n  return require('../db/stock')\n}"):
            with self.subTest(line=line):
                page.write_text(line)
                self.assertIn("inventory API", self.check(code=1)["reason"])
        page.write_text("""const sample = "function read() { return require('../db/stock') }" """)
        self.assertEqual(self.check()["status"], "passed")


class PreMerge(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.script(self.temp / "npm", 'echo "$*" >> .git/ran')
        self.base = self.commit()
        (self.src / "main.py").write_text("answer = 42")
        self.head = self.commit()
        self.merge = ("--pre-merge", "--base", self.base)

    def proof(self, base=None):
        token = self.peer_review(base or self.base, self.head, ui=(self.src / "button.tsx").exists())
        return ("--reviewed-head", self.head, "--independent-review", token)

    def test_exact_snapshot_and_independent_evidence(self):
        self.assertIn("review", self.check(*self.merge, code=2)["reason"].lower())
        self.assertNotIn("passed", self.check("--pre-merge", *self.proof(), code=2)["status"])
        self.assertFalse((self.root / ".git/ran").exists())
        self.assertEqual(self.check(*self.merge, *self.proof())["status"], "passed")
        (self.src / "other.py").touch()
        self.assertIn("clean", self.check(*self.merge, *self.proof(), code=2)["reason"])
        self.commit()
        self.assertIn("HEAD", self.check(*self.merge, *self.proof(), code=2)["reason"])

    def test_changes_during_checks_invalidate_result(self):
        self.script(self.temp / "npm", 'echo "answer = 43" > src/main.py')
        self.assertIn("changed", self.check(*self.merge, *self.proof(), code=2)["reason"])

    def test_fix_commit_does_not_depend_on_remembering_the_flag(self):
        self.git("commit", "--amend", "-qm", "fix(stock): count reservations once")
        self.head = self.git("rev-parse", "HEAD")
        self.assertIn("regression", self.check(*self.merge, *self.proof(), code=2)["reason"])
        self.assertFalse((self.root / ".git/ran").exists())

    def test_permissions_alone_cannot_count_as_a_regression(self):
        test = self.src / "test_answer.py"
        test.write_text("from main import answer\ndef test_answer(): assert answer == 42")
        base = self.commit()
        test.chmod(0o755)
        self.head = self.commit()
        result = self.check("--pre-merge", "--base", base, *self.proof(base), "--fix", "answer",
                            "--regression-test", "src/test_answer.py", "--failure-evidence",
                            "before", code=2)
        self.assertIn("regression", result["reason"])
        test.rename(self.src / "test_new.py")
        self.head = self.commit()
        result = self.check("--pre-merge", "--base", base, *self.proof(base), "--fix", "answer",
                            "--regression-test", "src/test_new.py", "--failure-evidence",
                            "before", code=2)
        self.assertIn("regression", result["reason"])

    def test_ui_needs_owner_and_code_review(self):
        (self.src / "button.tsx").touch()
        self.head = self.commit()
        pending = self.check(*self.merge, *self.proof(), code=2)
        self.assertIn("owner", pending["reason"])
        self.assertEqual(pending["review"]["independent"], "supplied")
        self.assertEqual(self.check(*self.merge, *self.proof(), "--owner-approved")["status"], "passed")

    def test_fix_needs_regression_and_failure_evidence(self):
        fix = (*self.merge, "--fix", "count")
        self.assertIn("regression", self.check(*fix, *self.proof(), code=2)["reason"])
        test = self.src / "test_main.py"
        test.write_text("from main import answer\ndef test_answer(): assert answer == 42")
        self.head = self.commit()
        evidence = ("--failure-evidence", "before-1", "--regression-test")
        self.check(*fix, *self.proof(), *evidence, "src/main.py", code=2)
        # A run label and a changed file alone do not prove this test ran.
        result = self.check(*fix, *self.proof(), *evidence, "src/test_main.py", code=2)
        self.assertIn("failure", result["reason"].lower())

    def test_russian_repair_subject_requires_the_same_proof(self):
        self.git("commit", "--amend", "-qm", "Исправлено подтверждение повторной брони")
        self.head = self.git("rev-parse", "HEAD")
        self.assertIn("regression", self.check(*self.merge, *self.proof(), code=2)["reason"])
