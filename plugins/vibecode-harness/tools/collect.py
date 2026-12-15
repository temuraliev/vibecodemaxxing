"""Collect real test and browser observations for one local review, never from Stop."""

import argparse
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

TOOLS = Path(__file__).resolve().parent
sys.path[:0] = [str(TOOLS.parent / "hooks"), str(TOOLS)]
import collected
import mutation
import quality
import review_evidence
import review_scope
import scenarios
import verification
import visual
from collected import require, sha


def cases(name, source):
    """Match only unambiguous declarations the isolated runners can select."""
    methods = {}
    shared = source.splitlines(keepends=True)
    if name.endswith(".py"):
        count = 0
        for line, end, case in review_scope.python_tests(source):
            require(case, "unsupported Python test declaration")
            methods[line] = case
            count += 1
            for i in range(line - 1, end):
                shared[i] = ""
    else:
        count = len(re.findall(r"\b(?:test|it|describe)(?:\s*\.\s*\w+)*\s*\(", source))
        for i, line in enumerate(shared):
            match = re.match(r"""^\s*test\s*\(\s*(['"])([^\\'"]+)\1\s*,""", line)
            if match:
                methods[i + 1] = match[2]
                # Without a JS parser only single-line declarations can be separated safely.
                if re.search(r"\)\s*;?\s*$", line):
                    shared[i] = ""
    require(len(methods) == count and len(set(methods.values())) == count, "ambiguous test declarations")
    return methods, "".join(shared)


def identity(root, base, key):
    name, number = key.rsplit(":", 1)
    old, shared = cases(name, verification.git(root, "show", base + ":" + name))
    current, now = cases(name, scenarios.read_local(root / name, 8 * 1024**2))
    case = old.get(int(number))
    if max(len(old), len(current)) > 1:
        require(shared == now, "ambiguous shared code in " + key)
        require(case, "ambiguous test group " + key)
    else:
        require(len(old) == 1, "unsupported test group " + key)
        case = next(iter(old.values()))
    require(case in current.values(), "missing or ambiguous test " + key)
    return Path(name), case


def reviewed_path(root, name):
    require(not name.is_absolute() and ".." not in name.parts, "expected a relative project path")
    tracked = verification.git(root, "ls-files", "-co", "--exclude-standard", "-z", "--",
                               ":(literal)" + name.as_posix())
    require(tracked == name.as_posix() + "\0", "outside the reviewed snapshot: " + str(name))


def collect_test(root, base, key, plan):
    require(isinstance(plan, dict) and set(plan) <= {"case", "target", "replace", "expect", "include"},
            "expected one mutation plan per test")
    test, case = identity(root, base, key)
    require(plan.get("case", case) == case, "different test for " + key)
    target = Path(scenarios.text(plan["target"]))
    require(not review_scope.is_test(str(target)), "mutate a production source, not a test")
    change = plan["replace"]
    require(isinstance(change, list) and len(change) == 2 and all(isinstance(s, str) for s in change),
            "expected a literal replacement pair")
    deps = plan.get("include", [])
    require(isinstance(deps, list), "expected a list of explicit inputs")
    includes = [Path(scenarios.text(name)) for name in deps]
    for path in (test, target, *includes):
        reviewed_path(root, path)
    result = mutation.evaluate(argparse.Namespace(
        root=root, target=target, test=test, case=case, expect=scenarios.text(plan["expect"]),
        include=includes, replace=change, timeout=10))
    require(result["status"] == "detected" and result["runs"] == collected.CONTROLS,
            f"{key} {case}: {result['status']} {result.get('reason', '')} {result['runs']}")
    return result


def versions(folder, pattern):
    return sorted((p for p in folder.glob("*") if re.fullmatch(pattern, p.name)),
                  key=lambda p: tuple(map(int, p.name.split("."))), reverse=True)


def browser_runtime():
    node = shutil.which("node")
    require(node and Path(node).is_absolute(), "Node is missing from PATH")
    chrome = os.environ.get("VIBECODE_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    t3 = Path.home() / ".t3"
    if not chrome and sys.platform == "linux":
        shells = versions(t3 / "tools/chrome-headless-shell/linux64", r"\d+(?:\.\d+){3}")
        chrome = next((str(p / "chrome-headless-shell") for p in shells
                       if (p / "chrome-headless-shell").is_file()), None)
    require(chrome and Path(chrome).is_absolute() and Path(chrome).is_file() and os.access(chrome, os.X_OK),
            "Chrome unavailable. Set VIBECODE_CHROME to a trusted absolute executable path")
    explicit = os.environ.get("VIBECODE_PLAYWRIGHT_CORE")
    runtimes = versions(t3 / "runtime/versions", r"\d+\.\d+\.\d+")
    candidates = [Path(explicit)] if explicit else [p / "node_modules/playwright-core" for p in runtimes]
    core = next((p for p in candidates if p.is_absolute() and (p / "package.json").is_file()), None)
    require(core, "Set VIBECODE_PLAYWRIGHT_CORE to a trusted absolute Playwright Core directory")
    return [str(Path(node).resolve()), str(TOOLS / "collect-browser.cjs"), str(core), chrome]


def browser_input(root, steps, url):
    if url:
        address = urlsplit(url)
        require(address.scheme in {"http", "https"} and address.hostname in {"127.0.0.1", "::1"}
                and address.port and not address.path.strip("/") and not address.query and not address.fragment
                and address.username is None and address.password is None, "expected a loopback test origin")
    actions = set()
    for step in steps:
        scenarios.fields(step, "screen", "page", "action", "click", "result", "expected")
        review_evidence.labels(step, "screen", "action")
        require(all(len(scenarios.text(v)) <= 512 for v in step.values()), "long browser field")
        pair = step["screen"], step["action"]
        require(pair not in actions, "duplicate browser action")
        actions.add(pair)
        page = step["page"]
        if url:
            require(re.fullmatch(r"/(?!/)[\w./%-]*", page), "expected a local route without query")
        else:
            p = root / page
            require(p.is_relative_to(root) and not Path(page).is_absolute() and p.suffix.lower() in (".html", ".htm"),
                    "expected an in-project HTML file")
            reviewed_path(root, Path(page))
            step["html"] = scenarios.read_local(p, 1024 * 1024)


def collect_browser(root, steps, url, directory):
    if not steps:
        return []
    browser_input(root, steps, url)
    return run_browser(steps, url, directory)


def run_browser(steps, url, directory):
    """Run only prepared inputs or the built-in offline readiness probe."""
    cmd = browser_runtime()
    timeout = collected.browser_timeout(len(steps))
    # Allow extra rendering time on an explicitly slower host. The budget for
    # observing the application's response to a click stays the same.
    scale = max(1, timeout / (20 + 20 * len(steps)))
    payload = json.dumps(dict(steps=steps, origin=url, devices=collected.VIEWPORTS,
                              renderScale=scale)).encode()
    with tempfile.TemporaryDirectory(prefix="vibe-browser-") as home:
        env = dict(PATH=os.defpath, HOME=home, TMPDIR=home, TEMP=home, TMP=home)
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              cwd=directory, env=env, start_new_session=True) as proc:
            try:
                out, _ = proc.communicate(payload, timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
                raise ValueError(f"browser timed out after {timeout}s. Check VIBECODE_BROWSER_TIMEOUT")
    try:
        data = json.loads(out)
    except ValueError as exc:
        raise ValueError("Check Node and VIBECODE_PLAYWRIGHT_CORE. Browser did not return JSON") from exc
    require(proc.returncode == 0 and isinstance(data, list), "browser: " + str(data)[:280])
    expected = [(s, device) for s in steps for device in collected.VIEWPORTS]
    require(len(data) == len(expected), "incomplete browser results")
    for index, (item, (step, device)) in enumerate(zip(data, expected)):
        step_index = index // len(collected.VIEWPORTS)
        require(item["device"] == device and item["shot"] == f"{device}-{step_index}.png"
                and item["observed"] == step["expected"]
                and item["before"] != item["observed"], "unexpected action outcome")
        item.update({k: step[k] for k in ("screen", "action", "expected", "page", "click", "result")})
        raw, size, _ = visual.read_png(directory / item["shot"])
        require(size == collected.VIEWPORTS[device], "unexpected browser viewport")
        item["sha256"] = sha(raw)
        collected.check_screen(directory, item)
    return data


def review_context(root, args, state):
    scope = verification.review_scope(root, args.base)
    review_evidence.check_layers(scope)
    target = review_scope.target(root, scope, verification.git)
    rows = state.get("reviews", [])
    require(not any(row["id"] == args.review for row in rows), "review already submitted")
    previous = next((row for row in reversed(rows) if row["task"] == args.task), {})
    task = state.get("tasks", {}).get(args.task, {})
    ui = (verification.scope_review(root, scope)["ui"] or task.get("ui")
          or "ui" in review_evidence.recorded_requirements(state, args.task, target))
    context = dict(task=args.task, id=args.review, previous=previous.get("id"), target=target,
                   returns=review_evidence.returns(task))
    return scope, context, ui


def collect(root, args):
    source = Path(args.plan).absolute()
    require(not source.is_relative_to(root), "use a trusted plan outside the project")
    raw = scenarios.read_local(source, 128 * 1024)
    plan = json.loads(raw, object_pairs_hook=scenarios.unique_keys)
    scenarios.fields(plan, "tests", "ui")
    tests, steps = plan["tests"], plan["ui"]
    require(isinstance(tests, dict) and isinstance(steps, list) and (steps or tests)
            and len(tests) <= 64 and len(steps) <= 12, "expected up to 64 tests and 12 actions")
    run = secrets.token_hex(32)
    directory = collected.folder(root, run)
    # Reserve under lock. A retry or failed run never falls back to an old success.
    with quality.edit(root) as state:
        scope, review, ui = review_context(root, args, state)
        slot = dict(run=run, sha256=None, review=args.review, target=review["target"], ui=bool(steps or ui))
        state["captures"] = {**state.get("captures", {}), args.task: slot}
    require(not ui or steps, "missing browser scenario")
    changes = review_scope.test_changes(root, scope, verification.git)
    live = {k for k in changes if (root / k.rsplit(":", 1)[0]).exists()}
    require(set(tests) == live, "supply one plan per live changed group: " + ", ".join(sorted(live)))
    directory.mkdir(mode=0o700, parents=True)
    try:
        # Never hold the history lock while running either adapter.
        results = {k: collect_test(root, scope["base"], k, v) for k, v in tests.items()}
        observations = collect_browser(root, steps, args.ui_url, directory)
        report = dict(run=run, plan_sha256=sha(raw.encode()), review=review, tests=results, ui=observations)
        data = json.dumps(report, ensure_ascii=False, indent=2).encode()
        manifest = directory / "manifest.json"
        with manifest.open("xb") as f:
            f.write(data)
        with quality.edit(root) as state:
            require(state.get("captures", {}).get(args.task) == slot, "collection superseded")
            _, current, needs_ui = review_context(root, args, state)
            require(current == review and (not needs_ui or steps), "review or checkout changed during collection")
            state["captures"] = {**state["captures"], args.task: {**slot, "sha256": sha(data)}}
            collected.results(root, state, dict(review, capture_sha256=sha(data)))
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return dict(status="collected", manifest=str(manifest), sha256=sha(data),
                review={**{k: v for k, v in review.items() if k != "returns"}, "capture_sha256": sha(data)},
                controls=list(results), screenshots=[i["shot"] for i in observations])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", help="explicit local JSON inputs outside the repository")
    parser.add_argument("--base", required=True)
    parser.add_argument("--task", required=True, type=quality.label)
    parser.add_argument("--review", required=True, type=quality.label)
    parser.add_argument("--ui-url", help="origin of an already running trusted loopback test instance")
    args = parser.parse_args()
    try:
        root = verification.project_root(".")
        print(json.dumps(collect(root, args), ensure_ascii=False))
        return 0
    except (OSError, KeyError, TypeError, SyntaxError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="incomplete", reason=str(exc)), ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
