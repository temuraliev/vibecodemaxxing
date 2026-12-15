"""Opt-in acceptance cases and the JUnit subset produced by a trusted project run."""

import json
from xml.etree import ElementTree as ET

from decision import snapshot
from quality import label

CONFIG = ".vibecode/scenarios.json"


def read_local(path, limit):
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("expected a local regular file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file too large")
    return data.decode("utf-8-sig")


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate key {key}")
        result[key] = value
    return result


def fields(obj, *keys):
    if not isinstance(obj, dict) or set(obj) != set(keys):
        raise ValueError("expected fields " + ", ".join(keys))


def items(value):
    if not isinstance(value, list) or not value:
        raise ValueError("expected a non-empty list")
    return value


def text(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("expected non-empty single-line text")
    return value


def parse_scenarios(raw):
    if raw is None:
        return []
    if len(raw) > 65536:
        raise ValueError("file too large")
    data = json.loads(raw.removeprefix("\ufeff"), object_pairs_hook=unique_keys)
    fields(data, "flows")
    cases, tests, result = set(), set(), []
    for flow in items(data["flows"]):
        fields(flow, "entries", "cases")
        entries = [label(text(v)) for v in items(flow["entries"])]
        if len(set(entries)) != len(entries):
            raise ValueError("duplicate entry")
        for case in items(flow["cases"]):
            fields(case, "id", "when", "expect", "state", "tests")
            contract = tuple(text(case[key]) for key in ("when", "expect", "state"))
            name = label(text(case["id"]))
            if name in cases:
                raise ValueError(f"duplicate scenario {name}")
            cases.add(name)
            fields(case["tests"], *entries)
            for entry in entries:
                test = case["tests"][entry]
                fields(test, "classname", "name")
                pair = (text(test["classname"]), text(test["name"]))
                if pair in tests:
                    raise ValueError(f"duplicate test for {name}/{entry}")
                tests.add(pair)
                result.append({"id": name, "entry": entry, **test, "contract": contract})
    return result


def load_scenarios(root, scope, git):
    """Compare by case and entry, independently of ordering and XML results."""
    path = root / CONFIG
    try:
        raw = read_local(path, 65536) if path.exists() or path.is_symlink() else None
        current = parse_scenarios(raw)
        changed = {}
        # Stop reviews this turn. An explicit --base includes all earlier edits.
        if scope["base"] and CONFIG in scope["files"]:
            baseline = parse_scenarios(snapshot(root, CONFIG, scope["base"], git))
            lookup = {(s["id"], s["entry"]): s for s in current}
            for old in baseline:
                key = old["id"], old["entry"]
                new = lookup.get(key)
                if old != new:
                    changed["/".join(key)] = "changed" if new else "removed"
        for item in current:
            del item["contract"]
            item["status"] = "pending"
        return current, changed
    except (ValueError, OSError, RuntimeError) as exc:
        raise ValueError(f"{CONFIG}: {exc}") from exc


class ReportBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("unexpected XML document type")


def outcome(node):
    tags = {child.tag for child in node}
    status = node.get("status", "passed").lower()
    result = node.get("result", "completed").lower()
    if (tags | {status, result}) & {"error", "failure", "failed"}:
        return "failed"
    if status not in ("run", "passed", "success") or result not in ("completed", "passed", "success"):
        return "skipped"
    if node.tag == "testcase":
        if tags - {"system-out", "system-err", "properties"}:
            return "skipped"
        if any(node.get(k, "0").lower() not in ("false", "0") for k in ("skipped", "disabled")):
            return "skipped"
    return "passed"


def collect_suite(suite, tests, inherited_skip=False):
    """Count named skips in each subtree. An unrelated skip cannot explain a missing one."""
    start = len(tests)
    skipped = 0
    state = outcome(suite)
    inherited_skip |= state == "skipped"
    failed = state == "failed" or any(int(suite.get(key, "0")) for key in ("errors", "failures"))
    for child in suite:
        if child.tag in ("testsuite", "testsuites"):
            child_skips, child_failed = collect_suite(child, tests, inherited_skip)
            skipped += child_skips
            failed |= child_failed
        elif child.tag == "testcase":
            status = outcome(child)
            if inherited_skip and status == "passed":
                status = "skipped"
            tests.append(((child.get("classname"), child.get("name")), status))
            skipped += status == "skipped"
            failed |= status == "failed"
    if "tests" in suite.attrib and int(suite.get("tests")) != len(tests) - start:
        raise ValueError("inconsistent suite size")
    for key in ("disabled", "skipped"):
        if not 0 <= int(suite.get(key, "0")) <= skipped:
            raise ValueError(f"unaccounted {key} tests")
    return skipped, failed


def junit_tree(path):
    raw = read_local(path, 8 * 1024 * 1024)
    if "\x00" in raw:
        raise ValueError("expected UTF-8 XML")
    root = ET.fromstring(raw, parser=ET.XMLParser(target=ReportBuilder()))
    if root.tag not in ("testsuite", "testsuites"):
        raise ValueError("expected testsuite or testsuites")
    return root


def matches_file(case, filename):
    """Prevent same-name tests from another file posing as a regression."""
    if "file" in case.attrib:
        return case.get("file").removeprefix("./") == filename
    origin = case.get("classname", "")
    if origin == filename or case.get("name", "").startswith(filename + "::"):
        return True
    if filename.endswith(".py"):
        # pytest's default JUnit format often supplies the full module instead.
        module = filename[:-3].replace("/", ".")
        return origin == module or origin.startswith(module + ".")
    return False


def junit_results(path, regression=None):
    root = junit_tree(path)
    if regression:
        for case in root.iter("testcase"):
            if (case.get("classname") == regression["classname"] and case.get("name") == regression["name"]
                    and not matches_file(case, regression["file"])):
                raise ValueError("regression test file mismatch")
    tests = []
    _, failed = collect_suite(root, tests)
    return tests, failed


def scenario_problem(path, scenarios, regression=None, *, interrupted=False):
    """Match exact test identities once. A green process exit alone is insufficient."""
    requirements = [*scenarios, regression] if regression else scenarios
    required = {}
    for item in requirements:
        required.setdefault((item["classname"], item["name"]), []).append(item)
    try:
        tests, failed = junit_results(path, regression)
    except (ET.ParseError, OSError, ValueError, RuntimeError, LookupError) as exc:
        if interrupted:
            return None  # The writer may have been stopped in the middle of the file.
        return f"JUnit: invalid or missing fresh VIBECODE_JUNIT report ({exc})"
    if interrupted and not failed:
        return None  # No positive verdict or missing-test diagnosis on a partial run.
    for pair, status in tests:
        for item in required.get(pair, ()):
            item["status"] = status if item["status"] == "pending" else "duplicate"
    problems = []
    for item in requirements:
        if item["status"] == "pending":
            item["status"] = "missing"
        if item["status"] != "passed":
            problems.append(f"{item['id']}/{item['entry']} {item['classname']}.{item['name']}"
                            f" ({item['status']})")
    if problems:
        return "JUnit: " + ", ".join(problems[:10])
    if failed:
        return "JUnit: failing tests in the project report"
    return None
