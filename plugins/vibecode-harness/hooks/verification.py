"""Shared, local project verification for the stop hooks and explicit checks."""

import argparse
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import review_evidence
import review_scope as subjects
from architecture import import_hints, load_rules, violations
from decision import assess
from quality import edit as journal, label, record_check, report, test_digest
from regression import FIX_SUBJECT, capture_inputs, confirm_failure, required_test
from review_policy import BUSINESS_RULE, boundary_issues, classify, review_brief
from scenarios import load_scenarios, scenario_problem
import workflow

JS_TS_PATHSPECS = ("*.ts", "*.tsx", "*.js", "*.jsx", "*.mjs", "*.cjs")
CHEAT_PATTERNS = (
    re.compile(r"@ts-ignore\b"),
    re.compile(r"@ts-expect-error\b"),
    re.compile(r"eslint-disable(?:-next-line|-line)?\b"),
    re.compile(r"\b(?:it|test|describe)\.skip\s*\("),
    re.compile(r"\b(?:it|test|describe)\.only\s*\("),
)


def _version_key(path):
    parts = re.findall(r"\d+", os.path.basename(os.path.dirname(path)))
    return tuple(int(p) for p in parts)


def build_env():
    env = os.environ.copy()
    home = os.path.expanduser("~")
    candidates = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        os.path.join(home, ".local", "node", "bin"),
        os.path.join(home, ".volta", "bin"),
        os.path.join(home, ".bun", "bin"),
        os.path.join(home, ".local", "share", "fnm", "aliases", "default", "bin"),
        os.path.join(home, ".asdf", "shims"),
        os.path.join(home, ".local", "share", "mise", "shims"),
    ]
    nvm_bins = glob.glob(os.path.join(home, ".nvm", "versions", "node", "*", "bin"))
    if nvm_bins:
        nvm_bins.sort(key=_version_key)
        candidates.append(nvm_bins[-1])

    current_path = env.get("PATH", "")
    path_parts = [p for p in current_path.split(os.pathsep) if p]
    extra = [c for c in candidates if os.path.isdir(c) and c not in path_parts]
    if extra:
        env["PATH"] = os.pathsep.join(path_parts + extra)

    env["CI"] = "true"
    return env


def detect_package_manager(root, path_env):
    lock_candidates = []
    if os.path.isfile(os.path.join(root, "pnpm-lock.yaml")):
        lock_candidates.append("pnpm")
    elif os.path.isfile(os.path.join(root, "yarn.lock")):
        lock_candidates.append("yarn")
    elif os.path.isfile(os.path.join(root, "bun.lockb")) or os.path.isfile(
        os.path.join(root, "bun.lock")
    ):
        lock_candidates.append("bun")

    if "npm" not in lock_candidates:
        lock_candidates.append("npm")

    for pm in lock_candidates:
        if shutil.which(pm, path=path_env):
            return pm
    return None


def git(root, *args):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=5,
    )
    if result.returncode:
        raise ValueError(f"git {args[0]} failed: {os.fsdecode(result.stderr).strip()[:300]}")
    return os.fsdecode(result.stdout)


def project_root(cwd):
    folder = Path(cwd).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Invalid project directory")
    try:
        return Path(git(folder, "rev-parse", "--show-toplevel").rstrip("\n"))
    except ValueError:
        if os.environ.get("VIBECODE_VERIFY_NON_GIT") == "1":
            return folder
        raise


def manifest_text(path):
    resolved = path.resolve(strict=True)
    if path.parent not in resolved.parents:
        raise ValueError(f"{path.name} points outside the project. Verify the manifest separately.")
    return resolved.read_text(encoding="utf-8")


def project_commands(root, env, review, *, bot_only=False):
    script = root / "scripts" / "verify.sh"
    shell_gate = script.is_file() and os.access(script, os.X_OK)

    commands = [["./scripts/verify.sh"]] if shell_gate else []
    # An aggregate owns the standard suite, not separate UI/architecture checks.
    standard = not (shell_gate or bot_only)
    package = root / "package.json"
    if package.is_file():
        manifest = json.loads(manifest_text(package))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("scripts", {}), dict):
            raise ValueError("Invalid package.json scripts")
        scripts = {
            key
            for key, value in manifest.get("scripts", {}).items()
            if isinstance(value, str) and value.strip()
        }
        aggregate = next((name for name in ("verify", "quality:quick") if name in scripts), None)
        keys = []
        if standard:
            keys = (
                [aggregate]
                if aggregate
                else [key for key in ("typecheck", "lint", "check", "test") if key in scripts]
            )
        if "check:architecture" in scripts:
            keys.append("check:architecture")
        if review["ui"] and "smoke:ui" in scripts:
            keys.append("smoke:ui")
        if keys:
            manager = detect_package_manager(root, env.get("PATH", ""))
            if not manager:
                raise ValueError("Package manager unavailable")
            prefix = [manager] if manager == "yarn" else [manager, "run"]
            commands.extend([*prefix, key] for key in keys)

    pyproject = root / "pyproject.toml"
    if standard and pyproject.is_file():
        config = manifest_text(pyproject)
        interpreter = root / ".venv" / "bin" / "python"
        python = str(interpreter) if interpreter.is_file() else sys.executable
        if re.search(r"(?m)^\s*\[tool\.ruff(?:\.|\])", config):
            folders = [name for name in ("src", "tests") if (root / name).is_dir()]
            commands.append([python, "-m", "ruff", "check", *(folders or ["."])])
        if re.search(r"(?m)^\s*\[tool\.pytest(?:\.|\])", config):
            commands.append([python, "-m", "pytest", "-q"])
    return commands


def command_plan(root, env, scope, review, screenshots=None):
    """Keep the project gate. Run the separate bot suite in its own directory."""
    bot = root / "bots/iiko-bufet"
    files = scope["files"]
    nested = [path for path in files if path.startswith("bots/iiko-bufet/")]
    checks = []
    if nested:
        if not (bot / "tests/test_e2e.py").is_file() or bot.resolve() != bot:
            raise ValueError("Missing or unavailable bot test suite")
        local = bot / ".venv/bin/python"
        python = str(local) if local.is_file() else sys.executable
        checks.append((bot, [python, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]))
    bot_only = bool(nested) and len(nested) == len(files)
    checks.extend((root, cmd) for cmd in project_commands(root, env, review, bot_only=bot_only))
    refs = root / "docs/ui-baselines"
    names = []
    if (screenshots or review["ui"]) and refs.is_dir():
        names = sorted(p.name for p in refs.iterdir() if p.is_dir())
    if screenshots or names:
        visual = Path(__file__).resolve().parents[1] / "tools/visual.py"
        # A preceding build or test must not silently narrow the comparison.
        required = ["--require=" + name for name in names]
        checks.append(
            (
                root,
                [
                    sys.executable,
                    "-B",
                    str(visual),
                    "suite",
                    *required,
                    screenshots or "<screenshots>",
                ],
            )
        )
    return checks


def indexed_baselines(root):
    paths = git(root, "ls-files", "-z", "--", "docs/ui-baselines/")
    return {p for p in paths.split("\0") if p.endswith(("/reference.json", "/screen.png"))}


def missing_baselines(root, scope, index):
    """A missing reference directory cannot remove itself from the expected set."""
    prefix = "docs/ui-baselines/"
    paths = index.copy()
    for rev in {scope["base"], scope["head"]} - {"EMPTY", None}:
        paths.update(git(root, "ls-tree", "-r", "--name-only", "-z", rev, "--", prefix).split("\0"))
    expected = {Path(p).parent.name for p in paths if p.endswith("/reference.json")}
    return {
        name
        for name in expected
        if not all(
            f"{prefix}{name}/{file}" in index and (root / prefix / name / file).is_file()
            for file in ("reference.json", "screen.png")
        )
    }


def bot_focus(folder, files):
    """Keep long offline integration scenarios out of the host's 25-second budget."""
    for token, test in (
        ("procurement", "test_procurement.py"),
        ("restore", "test_restore.py"),
        ("", "test_unified.py"),
    ):
        if (folder / "tests" / test).is_file() and any(token in path for path in files):
            return test
    return None


def changed_sources(root, scope, *, risk=False):
    """Compare each candidate snapshot with the same original revision."""
    suffixes = tuple(spec[1:] for spec in JS_TS_PATHSPECS) + ((".py", ".sql") if risk else ())
    files = {name for name in scope["files"] if name.endswith(suffixes)}
    base = diff_base(root, scope["base"])
    for group, revisions in (
        ("committed", (base, scope["head"])),
        ("staged", ("--cached", base)),
        ("unstaged", (base,)),
    ):
        specs = [":(literal)" + name for name in scope[group] if name in files]
        if not specs:
            continue
        patch = git(
            root,
            "diff",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            "--unified=0",
            *revisions,
            "--",
            *specs,
        )
        path = "unknown"
        for line in patch.splitlines():
            if line.startswith("+++ b/"):
                path = line[6:]
            elif line.startswith("+") or (
                risk and line.startswith("-") and not line.startswith("--- ")
            ):
                yield path, line[1:]
    for name in files.intersection(scope["untracked"]):
        file = root / name
        if file.is_file() and file.resolve() == file:
            with file.open(encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    yield name, line


def find_diff_cheating(root, scope):
    if os.environ.get("VIBECODE_ALLOW_SUPPRESSIONS") == "1":
        return []
    findings = []
    for path, line in changed_sources(root, scope):
        if re.search(r"vibecode-allow:\s*\S", line):
            continue
        for pattern in CHEAT_PATTERNS:
            match = pattern.search(line)
            if match:
                findings.append(f"{path}: {match.group()}")
                break
        if len(findings) == 10:
            break
    return findings


def revisions(root, revision):
    head = git(root, "rev-parse", "--revs-only", "HEAD").strip() or "EMPTY"
    if not revision:
        return head, head
    if revision == "EMPTY":
        return "EMPTY", head
    if head == "EMPTY":
        raise ValueError("Missing HEAD for review")
    ref = git(root, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()
    # A pinned commit stays pinned even after a reset, rebase or branch switch.
    if ref.startswith(revision.lower()):
        return ref, head
    # A target branch may have advanced since the task began.
    return git(root, "merge-base", ref, head).strip(), head


def diff_base(root, base):
    if base == "EMPTY":
        return git(root, "hash-object", "-t", "tree", "--stdin").strip()
    return base


def review_scope(root, revision):
    base, head = revisions(root, revision)

    def files(*args):
        names = git(root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", *args, "--")
        return names.rstrip("\0").split("\0") if names else []

    committed = files(diff_base(root, base), head) if base != head else []
    staged = files("--cached")
    unstaged = files()
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    untracked = [name for name in untracked if name]
    return {
        "root": str(root),
        "base": base,
        "head": head,
        "committed": committed,
        "staged": staged,
        "unstaged": unstaged,
        "untracked": untracked,
        "files": sorted(set(committed + staged + unstaged + untracked)),
    }


def run_command(command, root, env, timeout):
    with subprocess.Popen(
        command,
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    ) as process:
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Package managers spawn children which can keep the output pipe open.
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.communicate()
            return None, "timed out"
        if process.returncode:
            tail = "\n".join(output.strip().splitlines()[-50:])[-4000:]
            return process.returncode, f"exit {process.returncode}\n{tail}".strip()
    return 0, None


def exhausted(result, dirty_only):
    result["timed_out"] = True
    result["status"] = "skipped" if dirty_only else "failed"
    result["reason"] = ("Лимит автоматической проверки исчерпан. Нужен полный прогон "
                        "через check карточки или verification.py --base START_SHA."
                        if dirty_only else "Verification time budget exhausted")


def uses_pytest(command):
    return command[1:] == ["-m", "pytest", "-q"]


def capture_failure(root, args):
    """Explicit reproduction only. Never check out a revision or run this on Stop."""
    deadline = time.monotonic() + args.timeout
    scope = review_scope(root, args.base)
    claim = capture_inputs(root, scope, args, git)
    env = build_env()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    commands = project_commands(root, env, {"ui": False})
    for command in commands:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("Failure capture timed out")
        # A previous successful command cannot supply a later command's failure.
        with TemporaryDirectory(prefix="vibe-red-") as directory:
            junit = Path(directory).resolve() / "results.xml"
            env["VIBECODE_JUNIT"] = str(junit)
            if uses_pytest(command):
                command = [*command, f"--junit-xml={junit}"]
            code, _ = run_command(command, root, env, remaining)
            if code == 0:
                continue
            if code != 1:
                raise ValueError("Expected assertion failure exit 1 during capture")
            confirm_failure(junit, claim)
            after = review_scope(root, args.base)
            if after != scope or capture_inputs(root, after, args, git) != claim:
                raise ValueError("Base or test changed during failure capture")
            return {"status": "reproduced", **claim}
    raise ValueError("No project command reproduced the expected assertion")


def path_key(name):
    return hashlib.sha256(os.fsencode(name)).hexdigest()


def verification_files(scope, prior=None):
    generated = {
        p
        for p in scope["untracked"]
        if "__pycache__" in Path(p).parts and p.endswith((".pyc", ".pyo"))
    }
    committed = set(scope["committed"])
    return [
        p
        for p in scope["files"]
        if p not in generated and (not prior or p in committed or path_key(p) not in prior)
    ]


def scope_review(root, scope, *, preview=False, ui_impact=False):
    review = classify(scope["files"], ui_impact=ui_impact)
    if not preview and scope["base"] and not review["signals"] and scope["files"]:
        changes = changed_sources(root, scope, risk=True)
        if any(BUSINESS_RULE.search(line) for _, line in changes):
            return classify(scope["files"], sensitive_edit=True, ui_impact=ui_impact)
    return review


def merge_evidence(root, scope, args, review):
    """Require externally supplied evidence for an isolated, reviewed commit."""
    import completion
    import progress

    if not args.base or scope["head"] == "EMPTY" or not scope["committed"]:
        raise ValueError("Pre-merge requires --base and a committed change")
    if scope["staged"] or scope["unstaged"] or scope["untracked"]:
        raise ValueError("Pre-merge requires a clean checkout")
    if args.reviewed_head != scope["head"] or not args.independent_review:
        raise ValueError("Supply the reviewed HEAD and independent review evidence")
    key = label(args.independent_review)
    with journal(root) as state:
        entry = next((r for r in state.get("reviews", []) if r["id"] == key), None)
        if not entry:
            raise ValueError("missing or superseded review ID")
        name = entry["task"]
        with progress.review_binding(root, name, state, scope, entry["target"], "merge") as card:
            high, ui, fix = completion.requirements(card, state, name, review, version=entry["target"])
            completion.reflect_requirements(review, high, ui, fix)
            receipt = review_evidence.admit(root, scope, git, state, key, task=name, ui=ui)
    review["independent"] = "supplied"
    return {"base": scope["base"], "head": scope["head"],
            "independent_review": receipt["id"], "task": receipt["task"], "verdict": receipt["verdict"],
            "target": receipt["target"], "owner_approved": args.owner_approved,
            "regression_required": fix}


def counterexample_hints(files, scenarios):
    """Planning advice only. A trusted oracle and a separate explicit invocation are required."""
    if not any(re.search(r"\.(?:py|[cm]?[jt]s)$", name) or name == ".vibecode/scenarios.json"
               for name in files):
        return []
    hints = [
        "Если меняется правило, задай независимое ожидание. Для доверенного автономного кода "
        "запусти tools/counterexamples.py отдельно. Проверь повтор после потери ответа, "
        "другого клиента и обе стороны границы. Укажи пределы поиска."
    ]
    entries = {}
    for case in scenarios:
        entries.setdefault(case["id"], []).append(case["entry"])
    for name, channels in entries.items():
        if len(channels) > 1:
            hints.append(f"{name} — попробуй один ключ через {channels[0]}, затем через {channels[1]}. "
                         "Сверь ответ и число записей после каждого шага.")
            if len(hints) >= 4:
                break
    return hints


def verify(
    root,
    *,
    timeout=25,
    revision=None,
    plan=False,
    dirty_only=False,
    changed=None,
    ui_impact=False,
    ui_url=None,
    brief=False,
    screenshots=None,
    approved_removals=(),
    approved_scenarios=(),
    prior=None,
    decision=None,
    merge=None,
    repair=None,
    intent=None,
    high_risk=False,
    parts=None,
    observations=None,
):
    started = time.monotonic()
    deadline = started + timeout
    env = build_env()
    result = {"root": str(root), "status": "skipped", "checks": []}
    try:
        try:
            scope = review_scope(root, revision)
            scope["files"] = verification_files(scope, prior)
        except ValueError:
            if revision or os.environ.get("VIBECODE_VERIFY_NON_GIT") != "1":
                raise
            scope = {"base": None, "head": None, "files": []}
        if changed:
            if not plan or any(Path(p).is_absolute() or ".." in Path(p).parts for p in changed):
                raise ValueError("--changed requires a dry plan and project-relative paths")
            scope["files"] = changed
        base = scope["base"]
        review = result["review"] = scope_review(
            root, scope, preview=bool(changed),
            ui_impact=bool(ui_impact or ui_url or screenshots or intent in workflow.UI)
        )
        if high_risk and review["risk"] != "high":
            review.update(risk="high")
            review["signals"].append("declared high risk")
            review["required"].append("independent")
        if intent:
            result["workflow"] = workflow.plan(intent, ui=review["ui"], high=review["risk"] == "high",
                                               root=root, files=scope["files"], parts=parts)
        review["independent"] = (
            "pending" if merge or "independent" in review["required"] else "not-required"
        )
        if base and not changed:
            if brief:
                result["review_target"] = subjects.target(root, scope, git)
                if observations:
                    result["observed"] = workflow.inspect_record(
                        root, observations, result["workflow"], result["review_target"]
                    )
            cases = subjects.test_changes(root, scope, git)
            if cases:
                result["test_changes"] = cases
                review["required"].append("test-review")
                review["test_review"] = "pending"
        if review["ui"]:
            review["ui_evidence"] = "pending"
        if merge:
            original_review = merge_evidence(root, scope, merge, review)
            result["pre_merge"] = dict(original_review)
            if "test_review" in review:
                review["test_review"] = "supplied"
            if review["ui"]:
                review["ui_evidence"] = "supplied"
            if review["ui"] and not merge.owner_approved:
                raise ValueError("UI changes need an owner decision")
            revisions = scope["head"] if base == "EMPTY" else base + ".." + scope["head"]
            if original_review["regression_required"] or FIX_SUBJECT.search(
                    git(root, "log", "--format=%s", revisions, "--")):
                repair = merge
        regression = None
        if repair:
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            if "regression" not in review["required"]:
                review["required"].append("regression")
            regression = result["regression"] = required_test(root, scope, repair, git)
            if merge:
                result["pre_merge"].update(fix=repair.fix, regression_test=repair.regression_test,
                                           failure_evidence="reproduced")
        rules = load_rules(root)
        if rules:
            review["required"].append("architecture")
        evidence = assess(root, scope, git, explicit=decision, preview=bool(changed))
        if evidence:
            result["decision"] = evidence
            review["required"].append("decision")
            if evidence["errors"] and not (brief or (plan and decision is None)):
                result.update(status="failed", reason="Decision evidence: " + " / ".join(evidence["errors"]))
                return result
        commands = command_plan(root, env, scope, review, screenshots)
        scenarios, changes = load_scenarios(root, scope, git)
        if changes:
            result["scenario_changes"] = changes
        if approved_scenarios:
            if not revision or set(approved_scenarios) - changes.keys():
                raise ValueError("Scenario approval requires --base and a changed case/entry")
            result["approved_scenario_changes"] = sorted(set(approved_scenarios))
        outstanding = changes.keys() - set(approved_scenarios)
        if outstanding and not (plan or brief):
            result.update(status="failed", reason="Missing scenario change approval: "
                          + ", ".join(sorted(outstanding)[:10]))
            return result
        if scenarios:
            result["scenarios"] = scenarios
            review["required"].append("scenarios")
        needs_report = bool(scenarios or regression)
        deferred = []
        for i, (folder, cmd) in enumerate(commands):
            check = {"command": shlex.join(cmd), "status": "skipped"}
            if needs_report and uses_pytest(cmd):
                check["junit"] = True
                check["command"] += ' --junit-xml="$VIBECODE_JUNIT"'
            if folder != root:
                check["cwd"] = str(folder.relative_to(root))
                focus = bot_focus(folder, scope["files"])
                if focus:
                    quick = [*cmd, "-p", focus]
                    if dirty_only:
                        deferred.append(
                            {
                                **check,
                                "pending": "Run verification.py --base START_SHA for the full bot suite",
                            }
                        )
                        commands[i] = (folder, quick)
                        check = {**check, "command": shlex.join(quick)}
                    else:
                        check["stop_command"] = shlex.join(quick)
            if cmd[-1] == "smoke:ui":
                check["requires"] = "--ui-url"
                if not ui_url:
                    check["pending"] = "Supply --ui-url for the local browser check"
            if cmd[-1] == "<screenshots>":
                check["requires"] = "--screenshots"
                check["pending"] = "Supply --screenshots for visual comparison"
            result["checks"].append(check)
        result["checks"].extend(deferred)
        baseline_index = set()
        if base and not changed and (review["ui"] or screenshots or approved_removals):
            baseline_index = indexed_baselines(root)
            missing = missing_baselines(root, scope, baseline_index)
            unapproved = missing - set(approved_removals)
            if unapproved:
                result.update(
                    status="failed",
                    reason="Missing approved UI baselines: " + ", ".join(sorted(unapproved)),
                )
                return result
            if set(approved_removals) - missing:
                raise ValueError("Approved removal must name an actually removed baseline")
            if any((root / "docs/ui-baselines" / name).exists() for name in approved_removals):
                raise ValueError("Only complete baseline directories can be retired")
        if plan or brief:
            hints = import_hints(root, scope, git) if base else []
            if hints:
                result["impact"] = hints
            probes = counterexample_hints(scope["files"], scenarios)
            if probes:
                result["counterexamples"] = probes
            if brief:
                history = report(root)
                result["brief"] = "\n".join([review_brief(scope, result), *hints, *probes])
                if intent:
                    result["brief"] += "\nСверь фактические действия с планом. " + workflow.summary(result["workflow"])
                    if observations:
                        seen = result["observed"]
                        if not seen["routed"]:
                            result["brief"] += "\nПроверь выбор скилов и порядок первого применения."
                        if seen["gap"]:
                            result["brief"] += "\n" + seen["gap"]
                if review["ui"] or "test_changes" in result:
                    result["brief"] += (
                        "\nДо импорта готового заключения собери реальные результаты через tools/collect.py "
                        "для этой версии, задачи и ревью. Проверь план вне проекта. "
                        "Ручные метки запусков и снимки не заменяют сбор."
                    )
                if "test_changes" in result:
                    result["brief"] += (
                        "\nПроверь прежнее ожидание на ошибочном и рабочем примерах для каждой группы — "
                        + ", ".join(result["test_changes"])
                    )
                latest = {r["task"]: r for r in history["reviews"]}
                for task, row in latest.items():
                    if row["target"]["base"] != base:
                        continue
                    result["brief"] += f"\nПоследнее ревью {task} — {row['id']} ({row['verdict']})."
                    for item in row["findings"]:
                        if item["status"] in review_evidence.OPEN:
                            result["brief"] += (f"\nПерепроверь {item['id']} ({item['severity']}) — "
                                                f"{item['reason']}, свидетельство {item['evidence']}.")
                if changes:
                    summary = ", ".join(f"{key} ({value})" for key, value in changes.items())
                    result["brief"] += "\nСверь изменение обязательных сценариев с решением владельца — " + summary
                if scenarios:
                    names = [f"{s['id']}/{s['entry']} → {s['classname']}.{s['name']}"
                             for s in scenarios]
                    result["brief"] += (
                        "\nСверь .vibecode/scenarios.json со свежим отчётом JUnit. "
                        "Проверь утверждения о результате и состоянии в самих тестах. "
                        + ", ".join(names[:10]) + (" …" if len(names) > 10 else "")
                    )
                if rules:
                    result["brief"] += "\nПроверь направления импортов по .vibecode/architecture.json."
                if evidence:
                    result["brief"] += (
                        "\nПроверь применимость источников, опыт команд, испытания, "
                        "равные критерии и основания выбора. Статус обоснования — "
                        + evidence["status"] + ". "
                        + " / ".join(evidence["records"] + evidence["errors"] + evidence["gaps"])
                    )
                for state, message in (("pending", "Нужны наблюдения после выпуска"),
                                       ("regressed", "Подтверждена регрессия в выпуске")):
                    names = history["releases"][state]
                    for name in names:
                        release = history["releases"]["open"][name]
                        result["brief"] += (
                            f"\n{message} — {name}, версия {release['revision']}, "
                            f"сигнал {release['signal']}, план отката {release['rollback']}."
                        )
                for lesson in history["lessons"]:
                    if lesson["action"] != "linked":
                        action = (
                            "пересмотри тест" if lesson["test"] else "добавь тест на повторение"
                        )
                        kind = "Регрессия" if lesson["incidents"] else "Повторная ошибка"
                        result["brief"] += f"\n{kind} {lesson['issue']} — {action}."
                for proposal in history["skill_proposals"]:
                    example = proposal["example"]
                    kind = "Повторный разбор" if proposal["recheck"] else "Предложение"
                    result["brief"] += (
                        f"\n{kind} {proposal['id']} для {proposal['skill']} — {proposal['gap']}, "
                        f"пример {example}, задач {proposal['tasks']}, инцидентов {proposal['incidents']}. "
                        f"{proposal['suggestion']} {proposal['comparison']}"
                    )
            result["reason"] = "Plan only" if commands else "No supported project checks"
            return result
        if ui_url:
            url = urlsplit(ui_url)
            if (
                url.scheme not in {"http", "https"}
                or url.hostname not in {"127.0.0.1", "::1"}
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
                or url.path not in ("", "/")
                or not url.port
            ):
                raise ValueError("Expected a loopback UI URL with a port")
            env["SMOKE_BASE_URL"] = ui_url
        if base:
            if dirty_only and not revision and not scope["files"]:
                result["reason"] = "Clean working tree"
                return result
            findings = find_diff_cheating(root, scope)
            if findings:
                result.update(
                    status="failed",
                    reason="Suppressed checks or skipped tests:\n" + "\n".join(findings),
                )
                return result
            issues = list(boundary_issues(root, scope, git))
            if rules:
                issues.extend(violations(root, git, rules))
            if issues:
                result.update(status="failed", reason="Architecture:\n" + "\n".join(issues[:10]))
                return result
            dirty = set(scope["unstaged"]).union(scope["untracked"])
            # A staged file may depend on a different file that only exists locally.
            if scope["staged"] and dirty:
                result["reason"] = (
                    "Untested index differs from the working tree. Verify the staged snapshot "
                    "in isolation. Local-only changes: " + ", ".join(sorted(dirty)[:10])
                )
                return result
        elif rules:
            raise ValueError("Configured architecture checks require a Git checkout")
        if not commands:
            result["reason"] = "No supported project checks"
            return result
        before = subjects.working_sources(root, scope) if base and not (dirty_only or merge) else None
        with TemporaryDirectory(prefix="vibe-junit-") if needs_report else nullcontext() as directory:
            if needs_report:
                junit = Path(directory).resolve() / "results.xml"
                env["VIBECODE_JUNIT"] = str(junit)
            for (folder, command), check in zip(commands, result["checks"]):
                if check.get("pending"):
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    exhausted(result, dirty_only)
                    break
                if check.get("junit"):
                    command = [*command, f"--junit-xml={junit}"]
                try:
                    code, error = run_command(command, folder, env, remaining)
                except OSError as exc:
                    error = str(exc)
                else:
                    # The runner has no exit code when *our* budget expires.
                    # A program can print "timed out" and genuinely fail.
                    if code is None:
                        exhausted(result, dirty_only)
                        if dirty_only:
                            break
                if error:
                    check["status"] = "failed"
                    result.update(status="failed", reason=f"{check['command']} failed ({error})")
                    break
                check["status"] = "passed"
            completed = all(check["status"] == "passed" for check in result["checks"])
            if needs_report and (completed or junit.exists()):
                problem = scenario_problem(junit, scenarios, regression, interrupted=result.get("timed_out"))
                if problem:
                    reason = problem + (". " + result["reason"] if "reason" in result else "")
                    # Preserve a confirmed failure, even if a later command ran out of time.
                    result.pop("timed_out", None)
                    result.update(status="failed", reason=reason)
            if result["status"] == "failed" or result.get("timed_out"):
                return result
        if regression and test_digest(root, regression["file"]) != regression["test_sha256"]:
            raise ValueError("Regression test changed during verification")
        if baseline_index:
            removed = baseline_index - indexed_baselines(root)
            if removed:
                result.update(
                    status="failed",
                    reason="UI baselines untracked during verification: "
                    + ", ".join(sorted(removed)),
                )
                return result
        if merge and (git(root, "rev-parse", "HEAD").strip() != scope["head"]
                      or git(root, "status", "--porcelain", "--untracked-files=normal")):
            raise ValueError("Checkout changed during pre-merge verification")
        if merge:
            if merge_evidence(root, review_scope(root, revision), merge, review) != original_review:
                raise ValueError("Review changed during pre-merge verification")
        if before is not None:
            current = review_scope(root, revision)
            if (current["head"] != scope["head"] or current["base"] != scope["base"]
                    or subjects.working_sources(root, current) != before):
                raise ValueError("Source changed during verification. Check the updated version")
        if any(c["status"] == "skipped" for c in result["checks"]):
            result["reason"] = "Verification incomplete"
            return result
        result["status"] = "passed"
        result["reason"] = "Passed " + ", ".join(item["command"] for item in result["checks"])
        if scenarios:
            result["reason"] += f". JUnit: {len(scenarios)} required tests passed"
        if regression:
            result["reason"] += f". Regression: {regression['classname']}.{regression['name']} passed"
    except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
        result["reason"] = str(exc)
    finally:
        if not (plan or brief) and result.get("reason") != "Clean working tree":
            # Codex only receives the reason, including when an earlier command failed.
            skipped = [
                c.get("pending", c["command"]) for c in result["checks"] if c["status"] == "skipped"
            ]
            if skipped:
                result["reason"] += ". Pending: " + ". ".join(skipped)
            record_check(root, result, round((time.monotonic() - started) * 1000))
    return result


def check_arguments(parser):
    """Options accepted by both full verification and a workflow's explicit check."""
    parser.add_argument("--fix")
    parser.add_argument("--failure-evidence", help="Trusted JSON output of --capture-failure")
    parser.add_argument("--regression-test")
    parser.add_argument("--approved-scenario-change", action="append", default=[],
                        metavar="ID/ENTRY", help="Approved change or retirement of a specific case and entry")
    parser.add_argument("--decision", help="Changed docs/decisions/<id>.json for a significant choice")
    parser.add_argument(
        "--ui-impact", action="store_true",
        help="Include UI review for indirect changes to rendered content or behavior",
    )
    parser.add_argument("--ui-url", help="Run the UI smoke check against this local test server")
    parser.add_argument(
        "--approved-removal",
        action="append",
        default=[],
        help="Name of a retired UI baseline explicitly approved for removal",
    )
    parser.add_argument(
        "--screenshots", help="Directory of current PNGs named after approved references"
    )
    parser.add_argument("--timeout", type=int, default=300)


def regression_requested(args):
    return any(x is not None for x in (args.fix, args.failure_evidence, args.regression_test))


def check_options(args):
    return dict(timeout=args.timeout, decision=args.decision, repair=args if regression_requested(args) else None,
                ui_impact=args.ui_impact, ui_url=args.ui_url,
                screenshots=str(Path(args.screenshots).resolve()) if args.screenshots else None,
                approved_removals=args.approved_removal, approved_scenarios=args.approved_scenario_change)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", default=".")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--plan", action="store_true", help="List checks without executing project code"
    )
    mode.add_argument(
        "--scope", action="store_true", help="Capture a starting point or list all task changes"
    )
    mode.add_argument("--brief", action="store_true", help="Prepare a local review brief only")
    mode.add_argument("--pre-merge", action="store_true", help="Verify an isolated, reviewed commit")
    mode.add_argument("--capture-failure", nargs=2, metavar=("CLASS", "NAME"),
                      help="Reproduce a specific failing assertion at --base with only the test edited")
    parser.add_argument("--expect", help="First token of the expected assertion message")
    parser.add_argument("--reviewed-head")
    parser.add_argument("--independent-review")
    parser.add_argument("--owner-approved", action="store_true")
    check_arguments(parser)
    parser.add_argument("--changed", action="append", help="Preview a path in --plan only")
    parser.add_argument("--intent", choices=workflow.ROUTES, help="Suggest a workflow in a plan or brief")
    parser.add_argument("--high-risk", action="store_true", help="Raise risk for a plan or brief")
    parser.add_argument("--part", action="append", nargs="+", help="Proposed independent file group")
    parser.add_argument("--observations", help="Check a local observer report in a review brief")
    parser.add_argument("--base", help="Review additions since this commit, including local edits")
    args = parser.parse_args()
    try:
        root = project_root(args.cwd)
        if (args.intent or args.high_risk or args.part or args.observations) and not (args.plan or args.brief):
            raise ValueError("Workflow suggestions require --plan or --brief")
        if args.part and not (args.plan and args.intent and args.changed):
            raise ValueError("--part requires --plan, --intent and --changed")
        if args.observations is not None and not (args.observations and args.brief and args.intent and args.base):
            raise ValueError("--observations requires --brief, --intent and --base")
        if not args.pre_merge and (args.reviewed_head is not None or args.independent_review is not None
                                   or args.owner_approved):
            raise ValueError("Review evidence requires --pre-merge")
        repair = regression_requested(args)
        if args.capture_failure:
            if (args.failure_evidence is not None or args.changed or args.decision or args.ui_impact
                    or args.approved_scenario_change or args.approved_removal or args.ui_url or args.screenshots):
                raise ValueError("Capture only the original failure")
            print(json.dumps(capture_failure(root, args), ensure_ascii=False))
            return 0
        if args.expect is not None or (repair and (args.scope or args.plan or args.brief)):
            raise ValueError("Use --expect with --capture-failure and verify a fix on a full run")
        if args.scope:
            scope = review_scope(root, args.base)
            scope["review_target"] = subjects.target(root, scope, git)
            scope["test_changes"] = subjects.test_changes(root, scope, git)
            print(json.dumps(scope, ensure_ascii=False))
            return 0
        result = verify(
            root,
            revision=args.base,
            plan=args.plan,
            changed=args.changed,
            intent=args.intent,
            high_risk=args.high_risk,
            parts=args.part,
            observations=args.observations,
            merge=args if args.pre_merge else None,
            brief=args.brief,
            **check_options(args),
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"status": "skipped", "checks": [], "reason": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    if (args.plan and result["checks"] and result["reason"] == "Plan only") or "brief" in result:
        return 0
    return {"passed": 0, "failed": 1, "skipped": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
