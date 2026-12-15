"""Bind a trusted, explicit failure capture to one fix and one unchanged test."""

import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from decision import original_blobs, snapshot
from quality import label, test_digest
from scenarios import collect_suite, junit_tree, matches_file, read_local, text, unique_keys

FIX_SUBJECT = re.compile(
    r"^(?:(?:fix|bugfix|hotfix)(?:\([^)]+\))?!?:|исправ(?:лен[аоы]?|лени[ея]|ил[аи]?|ить)\b)",
    re.I | re.M,
)


def test_version(root, scope, args, git):
    filename = args.regression_test
    if not (args.base and args.fix and filename in scope["files"] and scope["base"]):
        raise ValueError("Provide --base, a fix ID, a changed regression test and prior failure evidence")
    digest = test_digest(root, filename)
    if not digest:
        raise ValueError("Expected a readable local regression test")
    before = snapshot(root, filename, scope["base"], git)
    after = read_local(root / filename, 8 * 1024 * 1024)
    blob = git(root, "hash-object", "--no-filters", "--", filename).strip()
    if (not after.strip() or after.strip() == (before or "").strip()
            or blob in original_blobs(root, scope["base"], git)):
        raise ValueError("Expected new or updated regression test content")
    return {"fix": label(args.fix), "base": scope["base"], "regression_test": filename,
            "test_sha256": digest}


def capture_inputs(root, scope, args, git):
    if (scope["base"] != scope["head"] or scope["base"] == "EMPTY"
            or scope["files"] != [args.regression_test] or not args.expect
            or (scope["staged"] and scope["unstaged"])):
        raise ValueError("Capture at the original base with only the changed test and --expect MARKER")
    version = test_version(root, scope, args, git)
    classname, name = args.capture_failure
    return dict(version, classname=text(classname), name=text(name), marker=label(args.expect))


def confirm_failure(path, claim):
    """Only an unambiguous assertion failure counts. Never export log contents."""
    try:
        tree = junit_tree(path)
        tests = []
        collect_suite(tree, tests)
    except (ET.ParseError, OSError, ValueError, RuntimeError, LookupError) as exc:
        raise ValueError(f"Missing or invalid failure JUnit report ({exc})") from exc
    pair = claim["classname"], claim["name"]
    statuses = [status for key, status in tests if key == pair]
    if statuses != ["failed"] or sum(s == "failed" for _, s in tests) != 1:
        raise ValueError("Expected one failure of the named regression test")
    # Reject suite errors, skipped ancestors, and XML from an unrelated case.
    if next(tree.iter("error"), None) is not None or len(list(tree.iter("failure"))) != 1:
        raise ValueError("Unexpected additional failure or error in the report")
    for suite in tree.iter():
        if suite.tag not in ("testsuite", "testsuites"):
            continue
        contains_failure = next(suite.iter("failure"), None) is not None
        if int(suite.get("errors", "0")) or int(suite.get("failures", int(contains_failure))) != contains_failure:
            raise ValueError("Unexpected suite errors or failures")
        outcomes = ("failed", "failure") if contains_failure else ("passed", "success", "skipped")
        if any(suite.get(k, default).lower() not in allowed for k, default, allowed in (
                ("status", "run", ("run", *outcomes)),
                ("result", "completed", ("completed", *outcomes)))):
            raise ValueError("Unexpected suite status")
    cases = [t for t in tree.iter("testcase") if (t.get("classname"), t.get("name")) == pair]
    if len(cases) != 1:
        raise ValueError("Ambiguous regression test")
    case = cases[0]
    failures = case.findall("failure")
    if (len(failures) != 1 or any(n.tag not in ("failure", "system-out", "system-err", "properties")
                                 for n in case)
            or any(case.get(k, "0").lower() not in ("0", "false") for k in ("skipped", "disabled"))
            or case.get("status", "run").lower() not in ("run", "failed", "failure")
            or case.get("result", "completed").lower() not in ("completed", "failed", "failure")
            or not matches_file(case, claim["regression_test"])):
        raise ValueError("Expected an assertion failure in the specified test file")
    failure = failures[0]
    kind, message = failure.get("type"), failure.get("message", "")
    assertion = (kind in ("AssertionError", "builtins.AssertionError")
                 or (kind is None and message.startswith("AssertionError: "))
                 or (kind == "testCodeFailure"
                     and "cause: AssertionError [ERR_ASSERTION]:" in (failure.text or "")))
    marker = re.escape(claim["marker"])
    if not assertion or not re.match(rf"^(?:AssertionError: )?{marker}(?![\w.-])", message):
        raise ValueError("Expected the specific regression assertion and marker")


def required_test(root, scope, args, git):
    version = test_version(root, scope, args, git)
    if not args.failure_evidence:
        raise ValueError("Provide --failure-evidence from --capture-failure for the regression test")
    try:
        path = Path(args.failure_evidence).absolute()
        proof = json.loads(read_local(path, 65536), object_pairs_hook=unique_keys)
        if (not isinstance(proof, dict) or proof.get("status") != "reproduced"
                or any(proof.get(k) != v for k, v in version.items())):
            raise ValueError("wrong base, issue or regression test version")
        return {"id": version["fix"], "entry": "regression", "status": "pending",
                "classname": text(proof["classname"]), "name": text(proof["name"]),
                "marker": label(text(proof["marker"])), "file": version["regression_test"],
                "test_sha256": version["test_sha256"]}
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        raise ValueError(f"Invalid failure evidence for the regression test ({exc})") from exc
