"""Regression cases for the independent review. Only disposable repositories."""

import shutil
import subprocess
import sys
from pathlib import Path

from test_harness import HOOKS, ProjectFixture
from test_visual import png


class ScopeTests(ProjectFixture):
    def test_index_cannot_borrow_a_dependency_from_another_file(self):
        self.script(
            self.root / "scripts/verify.sh",
            "python3 -B -c 'from src.main import total; assert total == 2'",
        )
        dependency = self.src / "types.py"
        dependency.write_text("VALUE = 1")
        base = self.commit()
        (self.src / "main.py").write_text("from .types import VALUE as total")
        self.git("add", "src/main.py")
        dependency.write_text("VALUE = 2")
        for kind in ("unstaged", "untracked"):
            if kind == "untracked":
                self.git("rm", "--cached", "src/types.py")
            with self.subTest(kind=kind):
                result = self.check("--base", base, code=2)
                self.assertIn("index", result["reason"].lower())
                self.assertEqual(self.stop()["status"], "skipped")
        self.git("add", "src/types.py")
        self.assertEqual(self.check("--base", base)["status"], "passed")

    def test_hidden_index_and_commit_still_require_independent_review(self):
        self.package("test")
        file = self.src / "math.ts"
        file.write_text("export const n = 1\n")
        base = self.commit()
        self.prompt()
        file.write_text("// @ts-ignore\nexport const calculateDiscount = x => x * 2\n")
        self.git("add", "src/math.ts")
        for version in ("index", "commit"):
            if version == "commit":
                self.git("commit", "-qm", "discount")
            file.write_text("export const n = 1\n")
            with self.subTest(version=version):
                result = self.check("--base", base, code=1)
                self.assertIn("@ts-ignore", result["reason"])
                self.assertIn("independent", result["review"]["required"])
                self.assertEqual(self.stop()["status"], "failed")
                result = self.quality(
                    "record",
                    "demo",
                    "accepted",
                    "--base",
                    base,
                    "--evidence",
                    "example",
                    "--corrections",
                    "0",
                    code=2,
                )
                self.assertIn("Independent", result["error"])

    def test_architecture_check_reads_index_and_commit(self):
        self.package("test")
        file = self.src / "lib.ts"
        file.write_text("'use client'\n")
        base = self.commit()
        file.write_text("'use client'\nimport fs from 'node:fs'\n")
        self.git("add", "src/lib.ts")
        file.write_text("'use client'\n")
        self.assertIn("node:fs", self.check("--base", base, code=1)["reason"])
        self.git("commit", "-qm", "lib")
        self.assertIn("node:fs", self.check("--base", base, code=1)["reason"])

    def test_untested_index_reports_incomplete(self):
        self.package("test")
        base = self.commit()
        file = self.src / "index.ts"
        file.write_text("export const n = 2")
        self.git("add", "src/index.ts")
        file.write_text("export const n = 3")
        self.assertIn("index", self.check("--base", base, code=2)["reason"].lower())
        self.git("add", "src/index.ts")
        self.assertEqual(self.check("--base", base)["status"], "passed")

    def test_exact_sha_and_branch_diverge(self):
        (self.src / "keep.ts").touch()
        self.package("test")
        parent = self.commit()
        (self.src / "checkout.tsx").touch()
        base = self.commit()
        self.git("branch", "target", base)
        self.git("checkout", "-q", "--detach", parent)
        for ref in (base, base[:10]):
            scope = self.check("--base", ref, "--scope")
            self.assertEqual(scope["base"], base)
            self.assertIn("src/checkout.tsx", scope["committed"])
        self.assertEqual(self.check("--base", "target", "--scope")["base"], parent)
        self.assertEqual(self.check("--base", base)["review"]["risk"], "high")
        self.quality(
            "record",
            "removed",
            "accepted",
            "--base",
            base,
            "--evidence",
            "trial",
            "--corrections",
            "0",
            code=2,
        )


class RetryTests(ProjectFixture):
    def test_fresh_prompt_does_not_replace_lost_failure_or_pending_ui_scope(self):
        self.package("test", "smoke:ui")
        self.commit()
        for codex in (True, False):
            for case in ("failure", "without-start", "browser"):
                with self.subTest(codex=codex, case=case):
                    start, end, retry = self.events(codex)
                    key = "session_id" if codex else "conversationId"
                    name = f"case-{codex}-{case}"
                    start[key] = end[key] = name
                    if case != "without-start":
                        self.prompt(**start)
                    if case == "browser":
                        (self.src / (name + ".tsx")).touch()
                        self.assert_status(end, "skipped")
                    else:
                        (self.src / (name + ".ts")).write_text(
                            "// @ts-ignore\nconst calculateDiscount = 3\n"
                        )
                        self.assert_status(end, "failed")
                        Path(self.env["VIBECODE_TURN_STATE_FILE"]).unlink()
                    self.commit()
                    self.prompt(**start)
                    (self.root / (name + ".md")).touch()
                    reply = self.stop(**end, **retry)
                    message = reply.get("systemMessage") or reply["reason"]
                    self.assertIn("--base", message)
                    if codex:
                        self.assertIn("[skipped]", message)
                    else:
                        self.assertEqual(reply["status"], "skipped")

    def test_missing_retry_history_cannot_yield_success(self):
        self.package("test")
        self.commit()
        (self.src / "note.md").touch()
        for codex in (True, False):
            _, end, retry = self.events(codex)
            self.assert_status({**end, **retry}, "skipped")

    def events(self, codex):
        if codex:
            return (
                {"hook_event_name": "UserPromptSubmit", "session_id": "test"},
                {"hook_event_name": "Stop", "session_id": "test"},
                {"stop_hook_active": True},
            )
        return {}, {}, {"continuationActive": True}

    def assert_status(self, event, status):
        result = self.stop(**event)
        if "hook_event_name" in event:
            self.assertIn("[" + status + "]", result.get("systemMessage") or result["reason"])
        else:
            self.assertEqual(result["status"], status, result)

    def test_failure_retains_original_base_across_commit(self):
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.commit()
        for codex in (True, False):
            for repeat in (True, False):
                with self.subTest(codex=codex, repeat=repeat):
                    start, end, retry = self.events(codex)
                    session = f"case-{codex}-{repeat}"
                    key = "session_id" if codex else "conversationId"
                    start[key] = end[key] = session
                    if repeat:
                        self.prompt(**start)
                    file = self.src / (session + ".ts")
                    file.write_text("// @ts-ignore\nexport const calculateDiscount = 3\n")
                    self.assert_status(end, "failed")
                    self.commit()
                    if repeat:
                        self.prompt(**start)
                    self.assert_status({**end, **retry}, "failed")
                    (self.root / (session + ".md")).touch()
                    self.assert_status({**end, **retry}, "failed")
                    file.write_text("export const calculateDiscount = 3\n")
                    self.commit()
                    self.assert_status({**end, **retry}, "passed")

    def test_retry_ignores_only_unchanged_preexisting_files(self):
        self.package("test")
        self.commit()
        for codex in (True, False):
            with self.subTest(codex=codex):
                start, end, retry = self.events(codex)
                old = self.src / "old.ts"
                old.write_text("// @ts-ignore\n")
                self.prompt(**start)
                (self.src / "new.ts").write_text("export const num = 1\n")
                self.script(self.temp / "npm", "exit 1")
                self.assert_status(end, "failed")
                self.script(self.temp / "npm", "exit 0")
                self.assert_status({**end, **retry}, "passed")
                self.prompt(**start)
                old.write_text("// @ts-ignore\nexport const edited = 1\n")
                self.assert_status(end, "failed")
                old.unlink()
                self.assert_status({**end, **retry}, "passed")


class GateTests(ProjectFixture):
    def baseline_pair(self):
        shots = self.temp / "shots"
        shots.mkdir()
        for name in ("desktop", "mobile"):
            picture = shots / (name + ".png")
            picture.write_bytes(png(b"\xff"))
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    HOOKS.parent / "tools/visual.py",
                    "approve",
                    name,
                    picture,
                    "--owner-approved",
                    "--keep",
                    "photo",
                    "--avoid",
                    "border",
                ],
                cwd=self.root,
                env=self.env,
                check=True,
                capture_output=True,
                timeout=5,
            )
        return shots, self.root / "docs/ui-baselines"

    def test_verification_cannot_reduce_the_expected_screen_set(self):
        shots, refs = self.baseline_pair()
        script = self.root / "scripts/verify.sh"
        self.script(script, "exit 0")
        base = self.commit()
        (self.src / "Card.tsx").touch()
        self.git("rm", "-r", "--cached", "docs/ui-baselines/mobile")
        self.git("commit", "-qm", "untrack baseline")
        with self.subTest("untracked copy"):
            self.assertIn(
                "mobile", self.check("--base", base, "--screenshots", shots, code=1)["reason"]
            )
        self.git("add", "docs/ui-baselines/mobile")
        self.git("commit", "-qm", "restore baseline")
        self.script(script, "mv docs/ui-baselines/mobile .git/mobile")
        (shots / "mobile.png").unlink()
        self.assertIn(
            "mobile", self.check("--base", base, "--screenshots", shots, code=1)["reason"]
        )
        self.assertFalse((refs / "mobile").exists())

    def test_shell_script_preserves_architecture_and_browser(self):
        self.package("test", "check:architecture", "smoke:ui")
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.commit()
        (self.src / "Card.tsx").touch()
        result = self.check(code=2)
        self.assertEqual(
            [x["command"] for x in result["checks"]],
            ["./scripts/verify.sh", "npm run check:architecture", "npm run smoke:ui"],
        )
        self.assertIn("--ui-url", result["reason"])
        self.assertEqual(self.check("--ui-url", "http://127.0.0.1:3100")["status"], "passed")

    def test_bot_preserves_explicit_visual_check_and_all_pending_checks(self):
        self.package("test", "smoke:ui")
        bot = self.root / "bots/iiko-bufet"
        (bot / "tests").mkdir(parents=True)
        for name in ("test_e2e.py", "test_unified.py"):
            (bot / "tests" / name).write_text(
                "import unittest\nclass Example(unittest.TestCase):\n    def test_ok(self): pass\n"
            )
        self.commit()
        (bot / "main.py").touch()
        with self.subTest("explicit screenshots"):
            self.assertIn("visual.py", self.check("--screenshots", "missing", code=1)["reason"])
        (self.src / "Card.tsx").touch()
        for fields in ({}, {"hook_event_name": "Stop", "session_id": "codex"}):
            with self.subTest(fields=fields):
                result = self.stop(**fields)
                message = result.get("systemMessage") or result["reason"]
                self.assertIn("--ui-url", message)
                self.assertIn("full bot", message.lower())
        self.script(self.temp / "npm", "exit 1")
        failure = self.stop(hook_event_name="Stop", session_id="codex")
        self.assertIn("[failed]", failure["reason"])
        self.assertIn("--ui-url", failure["reason"])
        self.assertIn("full bot", failure["reason"].lower())

    def test_missing_one_or_all_baselines_requires_owner_decision(self):
        self.package("test")
        shots, refs = self.baseline_pair()
        base = self.commit()
        metadata = refs / "mobile/reference.json"
        metadata.unlink()
        with self.subTest("partial loss"):
            self.assertIn("mobile", self.check("--base", base, code=1)["reason"])
        self.git("restore", "docs/ui-baselines/mobile/reference.json")
        (self.src / "Card.tsx").touch()
        (shots / "mobile.png").unlink()
        args = ("--base", base, "--screenshots", shots)
        self.check(*args, code=1)
        shutil.rmtree(refs / "mobile")
        self.assertIn("mobile", self.check(*args, code=1)["reason"])
        self.assertEqual(self.check(*args, "--approved-removal", "mobile")["status"], "passed")
        shutil.rmtree(refs / "desktop")
        self.commit()
        self.assertIn("desktop", self.check("--base", base, code=1)["reason"])
        self.check("--base", base, "--approved-removal", "mobile", code=1)
        self.check("--base", base, "--approved-removal", "mobile", "--approved-removal", "desktop")

    def test_project_command_cannot_untrack_a_required_screen(self):
        shots, refs = self.baseline_pair()
        self.script(self.root / "scripts/verify.sh", "git rm --cached -qr docs/ui-baselines/mobile")
        base = self.commit()
        (self.src / "Card.tsx").touch()
        result = self.check("--base", base, "--screenshots", shots, code=1)
        self.assertIn("mobile", result["reason"])
        self.assertTrue((refs / "mobile/screen.png").is_file())


class PolicyTests(ProjectFixture):
    def test_import_statements_and_multiline_literals(self):
        self.package("test")
        self.commit()
        page = self.src / "example.js"
        with self.subTest("same line"):
            page.write_text("'use client'; import fs from 'node:fs';")
            self.assertIn("node:fs", self.check(code=1)["reason"])
        page.write_text("'use client';\nconst example = `\nimport fs from 'node:fs'\n`;")
        self.assertEqual(self.check()["status"], "passed")

    def test_real_ui_paths_require_the_browser_and_owner(self):
        self.package("test", "smoke:ui")
        base = self.commit()
        for path in ("src/app/page.js", "src/gonzo_bot/customs/static/app.js"):
            with self.subTest(path=path):
                screen = self.root / path
                screen.parent.mkdir(parents=True, exist_ok=True)
                screen.write_text("export function Page() { return <main>Hi</main> }\n")
                self.assertTrue(self.check("--plan", "--changed", path)["review"]["ui"])
                self.assertIn("--ui-url", self.check(code=2)["reason"])
                self.quality(
                    "record",
                    "ui",
                    "accepted",
                    "--base",
                    base,
                    "--evidence",
                    "example",
                    "--corrections",
                    "0",
                    code=2,
                )
            screen.unlink()

    def test_business_changes_and_unrelated_paths(self):
        self.package("test")
        bot = self.root / "bots/iiko-bufet"
        (bot / "tests").mkdir(parents=True)
        (bot / "tests/test_e2e.py").touch()
        self.commit()
        for path, high in (
            ("bots/iiko-bufet/bot/access.py", True),
            ("docs/author.md", False),
            ("src/hooks/useStatus.ts", False),
            ("src/authorize.ts", True),
            ("plugins/vibecode-harness/hooks/quality.py", True),
        ):
            with self.subTest(path=path):
                review = self.check("--plan", "--changed", path)["review"]
                self.assertEqual("independent" in review["required"], high)
        for text in ("return unitPrice * quantity", "return user.email"):
            with self.subTest(text=text):
                (self.src / "item.ts").write_text(text)
                self.assertIn("independent", self.check("--plan")["review"]["required"])

    def test_import_comments_are_not_executable_code(self):
        self.package("test")
        self.commit()
        page = self.src / "page.tsx"
        page.write_text("'use client';\n/*\nimport fs from 'node:fs'\n*/\n")
        with self.subTest("commented"):
            self.assertEqual(self.check()["status"], "passed")
        page.write_text("'use client'; // React component\nimport fs from 'node:fs'\n")
        self.assertIn("node:fs", self.check(code=1)["reason"])

    def test_compact_client_imports(self):
        self.package("test")
        self.commit()
        page = self.src / "compact.js"
        for source in (
            "import{readFile}from'node:fs';",
            "import'node:fs';",
            "export*from'node:fs';",
        ):
            with self.subTest(source=source):
                page.write_text("'use client';" + source)
                self.assertIn("node:fs", self.check(code=1)["reason"])
        page.write_text("'use client';import type{Stats}from'node:fs';")
        self.assertEqual(self.check()["status"], "passed")
