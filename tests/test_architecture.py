"""Architecture evidence should help local review without running the project."""

from test_harness import ProjectFixture


class ArchitectureReview(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test", "check:architecture")

    def test_existing_client_reaches_changed_module_via_reexport(self):
        (self.src / "Card.tsx").write_text("'use client'\nimport { label } from './shared'\n")
        folder = self.src / "shared"
        folder.mkdir()
        (folder / "index.ts").write_text("export{label}from'../label';")
        helper = self.src / "label.ts"
        helper.write_text("export const label = 'available'")
        base = self.commit()
        helper.write_text("import fs from 'node:fs'\nexport const label = fs.readFileSync('a')")
        self.commit()
        brief = self.check("--base", base, "--brief")["brief"]
        self.assertIn("src/Card.tsx → src/shared/index.ts → src/label.ts → node:fs", brief)
        self.assertFalse((self.root / "ran").exists())
        self.assertIn("check:architecture", brief)

    def test_large_semicolon_free_module_preserves_multiline_imports(self):
        (self.src / "catalog.ts").write_text(
            "export {\n readFile as load\n} from 'node:fs'\n"
            + "".join(f"export const v{i}=1\n" for i in range(10000))
        )
        self.commit()
        page = self.src / "client.ts"
        page.write_text("'use client'\nimport defaults, {\n load as read\n} from './catalog'")
        self.assertIn("src/client.ts → src/catalog.ts → node:fs", self.check("--brief")["brief"])
        for line in ("export * as f from 'node:fs'", "import fs, * as f from 'node:fs'"):
            with self.subTest(line=line):
                page.write_text("'use client'\n" + line)
                self.assertIn("node:fs", self.check(code=1)["reason"])

    def test_windows_newlines_and_server_directive_after_strict(self):
        page = self.src / "Card.tsx"
        page.write_bytes(b"'use client'\r\nimport './query'\r\n")
        query = self.src / "query.ts"
        query.write_bytes(b"import './db'\r\n")
        self.commit()
        (self.src / "db.ts").write_text("import 'pg'")
        self.assertIn("src/Card.tsx → src/query.ts → src/db.ts → pg", self.check("--brief")["brief"])
        for prefix in (b"", b"'use strict'; ", b"'use strict'\r\n"):
            query.write_bytes(prefix + b"'use server'\r\nimport './db'\r\n")
            self.assertNotIn("→ pg", self.check("--brief")["brief"])

    def test_new_client_paths_include_existing_helpers_but_not_unrelated_problems(self):
        (self.src / "reader.js").write_text("const driver = require('pg')")
        (self.src / "old.js").write_text("'use client'; import './other'")
        (self.src / "other.js").write_text("import 'node:fs'")
        self.commit()
        (self.src / "new.js").write_text("'use client'; require('./reader.js')")
        brief = self.check("--brief")["brief"]
        self.assertIn("src/new.js → src/reader.js → pg", brief)
        self.assertNotIn("node:fs", brief)
        self.assertNotIn("src/old.js", brief)
        self.assertFalse((self.root / "ran").exists())

    def test_client_does_not_follow_types_comments_or_server_actions(self):
        self.commit()
        (self.src / "Card.tsx").write_text(
            "'use client'\nimport type { DB } from './data'\n/* import './data' */\n"
            "import {save} from './actions'\nimport './util'\n"
        )
        (self.src / "actions.ts").write_text("/* API */ 'use server'; import './data'")
        (self.src / "data.ts").write_text("import 'server-only'")
        (self.src / "util.ts").write_text("import './Card'\nexport type { DB } from './data'")
        brief = self.check("--brief")["brief"]
        self.assertIn("src/Card.tsx → src/actions.ts", brief)
        self.assertNotIn("→ server-only", brief)
        self.assertNotIn("src/Card.tsx → src/data.ts", brief)

    def test_inline_type_specifiers_can_still_load_the_runtime_module(self):
        self.commit()
        page = self.src / "Card.tsx"
        page.write_text(
            "'use client'\nimport {type Stats, type PathLike as Path} from 'node:fs'\n"
            "export { type Info } from './data'\n"
        )
        (self.src / "data.ts").write_text("import 'pg'")
        # A verbatim transform can retain import {} even when all names are types.
        self.assertIn("→ pg", self.check("--brief")["brief"])
        self.assertIn("node:fs", self.check(code=1)["reason"])
        page.write_text("'use client'\nimport {type Stats, readFile} from 'node:fs'")
        self.assertIn("node:fs", self.check(code=1)["reason"])

    def test_module_bindings_may_use_unicode_and_escapes(self):
        self.commit()
        for binding in (r"\u0066s", r"\u{66}s", "e\u0301", "* as e\u0301"):
            with self.subTest(binding=binding):
                (self.src / "Card.tsx").write_text(f"'use client'\nimport {binding} from 'node:fs'")
                self.assertIn("node:fs", self.check(code=1)["reason"])

    def test_local_python_imports_and_previous_dependency_paths(self):
        (self.src / "jobs").mkdir()
        (self.src / "jobs/run.py").write_text("from worker import run")
        self.commit()
        (self.src / "jobs/worker.py").write_text("def run(): pass")
        self.assertIn("src/jobs/run.py → src/jobs/worker.py", self.check("--brief")["brief"])
        plan = self.check("--plan", "--changed", "requirements/ci/linux.txt")
        self.assertIn("independent", plan["review"]["required"])

    def test_python_callers_of_shared_rule_are_named_without_executing_them(self):
        pkg = self.src / "shop"
        pkg.mkdir()
        (pkg / "__init__.py").touch()
        (pkg / "api.py").write_text("from shop.stock import count\n")
        (pkg / "bot.py").write_text("from . import stock\nopen('ran', 'w').close()")
        (pkg / "admin.py").write_text("from .stock import count as total")
        (pkg / "notes.py").write_text("note = 'import shop.stock'")
        rule = pkg / "stock.py"
        rule.write_text("count = 1")
        self.commit()
        rule.write_text("count = 2")
        self.git("add", "src/shop/stock.py")
        brief = self.check("--brief")["brief"]
        for caller in ("bot", "api", "admin"):
            self.assertIn(f"src/shop/{caller}.py → src/shop/stock.py", brief)
        self.assertNotIn("notes.py", brief)
        self.assertFalse((self.root / "ran").exists())

    def test_partial_analysis_and_out_of_repo_files(self):
        (self.root / ".gitignore").write_text("ignored.py\n")
        target = self.temp / "outside.py"
        target.write_text("from app import answer")
        self.commit()
        (self.src / "linked.py").symlink_to(target)
        (self.src / "broken.py").write_text("def unfinished(")
        (self.src / "ignored.py").write_text(target.read_text())
        (self.src / "heavy.py").write_text("from app import answer\n#" + "x" * 500000)
        (self.src / "app.py").write_text("answer = 42")
        (self.src / "caller.py").write_text("import app")
        brief = self.check("--brief")["brief"]
        self.assertIn("src/caller.py → src/app.py", brief)
        self.assertIn("пропущен", brief.lower())
        for name in ("linked", "ignored", "heavy"):
            self.assertNotIn(f"{name}.py →", brief)

    def test_dependencies_in_both_stacks_get_explicit_review(self):
        self.commit()
        for name in ("package.json", "web/pnpm-lock.yaml", "pyproject.toml", "uv.lock", "poetry.lock"):
            with self.subTest(name=name):
                plan = self.check("--plan", "--changed", name)
                self.assertIn("independent", plan["review"]["required"])
        (self.root / "pyproject.toml").write_text('[project]\ndependencies = ["example"]\n')
        self.assertIn("зависимост", self.check("--brief")["brief"])
        ordinary = self.check("--plan", "--changed", "src/app.py")
        self.assertNotIn("independent", ordinary["review"]["required"])

    def test_dependency_checks_use_the_projects_own_manifests(self):
        self.commit()
        for name, content in (
            ("package.json", '{"scripts":{"check:architecture":"example"}}'),
            ("pyproject.toml", "[tool.pytest.ini_options]\n"),
        ):
            with self.subTest(name=name):
                path = self.root / name
                outside = self.temp / name
                outside.write_text(content)
                path.unlink(missing_ok=True)
                path.symlink_to(outside)
                for mode in ("--brief", "--plan"):
                    result = self.check(mode, code=2)
                    self.assertIn(name, result["reason"])
                    self.assertIn("outside", result["reason"])
                    self.assertNotIn("brief", result)
                path.unlink()
                outside.rename(self.src / name)
                path.symlink_to(self.src / name)
                self.assertIn("check:architecture", self.check("--brief")["brief"])
        self.assertFalse((self.root / "ran").exists())

    def test_hook_formats_keep_fast_checks_and_surface_dependency_risk(self):
        self.commit()
        self.prompt()
        self.prompt(session_id="codex", hook_event_name="UserPromptSubmit")
        (self.root / "uv.lock").write_text("version = 1")
        self.assertIn("independent", self.stop()["reason"])
        codex = self.stop(session_id="codex", hook_event_name="Stop")
        self.assertIn("independent", codex["systemMessage"])
