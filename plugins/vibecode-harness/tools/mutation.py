"""Challenge one assertion with one literal edit. Trusted offline tests only.

Copies isolate ordinary file edits, not arbitrary code. Never use as a security sandbox.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
JS = {".js", ".cjs", ".mjs", ".ts", ".cts", ".mts"}
SOURCE = JS | {".py"}
EXIT = {"detected": 0, "survived": 1, "inconclusive": 2}


def load_inputs(root, target, test, include):
    """Read each explicit input once. No repository traversal, links or dependency trees."""
    root = root.resolve(strict=True)
    names = [target, test, *include]
    if len(set(names)) != len(names) or len(names) > 64:
        raise ValueError("use distinct input paths (at most 64)")
    if target.suffix not in SOURCE or test.suffix not in SOURCE:
        raise ValueError("expected Python or Node source files")
    if (target.suffix == ".py") != (test.suffix == ".py"):
        raise ValueError("target and test must use the same runtime")
    files = {}
    remaining = 8 * 1024 * 1024
    for name in names:
        if (name.is_absolute() or any(p.startswith(".") or p == "node_modules" for p in name.parts)
                or name.suffix not in SOURCE | {".json"}):
            raise ValueError("only explicit relative source and JSON paths are supported")
        path = root / name
        if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("missing, linked or non-regular input")
        with path.open("rb") as stream:
            files[name] = stream.read(remaining + 1)
        remaining -= len(files[name])
        if remaining < 0:
            raise ValueError("snapshot exceeds 8 MiB")
    return files


def snapshot(args):
    files = load_inputs(args.root, args.target, args.test, args.include)
    old, new = args.replace
    source = files[args.target].decode("utf-8")
    if not old.strip() or old == new or old not in source or source.find(old) != source.rfind(old):
        raise ValueError("expected a single unambiguous change")
    # Node can omit a simultaneous teardown failure from the reporter event.
    # Restrict the probe to flat tests without lifecycle hooks.
    if args.test.suffix in JS and re.search(
            rb"\b(?:before|after)(?:Each)?\b\s*(?:\(|,|\}|as\b|:)", files[args.test]):
        raise ValueError("use a standalone node:test case without lifecycle hooks")
    return files, source.replace(old, new, 1).encode("utf-8")


def command(args, folder, report):
    test = str(folder / args.test)
    if args.test.suffix == ".py":
        return [sys.executable, "-I", "-S", "-B", str(TOOLS / "mutation-unittest.py"),
                test, args.case, args.expect, str(report)]
    node = shutil.which("node")
    if not node:
        raise ValueError("Node is unavailable")
    flags = ["--experimental-strip-types"] if args.test.suffix in (".ts", ".cts", ".mts") else []
    return [str(Path(node).resolve()), *flags, "--test",
            "--test-name-pattern=^" + re.escape(args.case) + "$",
            "--test-reporter=" + (TOOLS / "mutation-reporter.cjs").as_uri(),
            "--test-reporter-destination=" + str(report), test]


def run_copy(files, timeout, prepare, *, assertion_code=1):
    """Run a fixed local adapter in a fresh copy. The files must already be trusted."""
    with tempfile.TemporaryDirectory(prefix="vibe-probe-") as directory:
        work = Path(directory).resolve()
        folder, report = work / "project", work / "result"
        for name, data in files.items():
            dest = folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        env = dict(PATH=os.defpath, HOME=str(work), TMPDIR=str(work), TEMP=str(work), TMP=str(work))
        cmd = prepare(folder, report, env)
        with subprocess.Popen(cmd, cwd=folder, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, start_new_session=True) as process:
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                return "timeout"
        if (report.resolve() != report or not report.is_file() or report.stat().st_nlink != 1
                or report.stat().st_size > 64):
            return "invalid"
        # Exactly one named result, matching the runner's exit code.
        result = report.read_text(encoding="ascii").strip()
        if (result, code) in (("passed", 0), ("assertion", assertion_code)):
            return result
        return "invalid"


def trial(args, files):
    def prepare(folder, report, env):
        env.update(CASE_NAME=args.case, TEST_PATH=str(folder / args.test), ASSERT_MARKER=args.expect)
        return command(args, folder, report)

    return run_copy(files, args.timeout, prepare)


def evaluate(args):
    runs = {}
    result = {"status": "inconclusive", "runs": runs}
    try:
        if not math.isfinite(args.timeout) or not 0 < args.timeout <= 120:
            raise ValueError("expected a timeout in (0, 120] seconds")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", args.expect):
            raise ValueError("expected a short assertion marker")
        if not args.case.strip() or not args.case.isprintable():
            raise ValueError("supply the exact test name")
        files, mutated = snapshot(args)
        result.update(target=str(args.target), case=args.case, marker=args.expect,
                      test_sha256=hashlib.sha256(files[args.test]).hexdigest(),
                      source_sha256=hashlib.sha256(files[args.target]).hexdigest(),
                      mutant_sha256=hashlib.sha256(mutated).hexdigest())
        runs["baseline"] = trial(args, files)
        if runs["baseline"] != "passed":
            result["reason"] = "the original named test must pass"
            return result
        runs["mutant"] = trial(args, {**files, args.target: mutated})
        runs["control"] = trial(args, files)
        if runs["control"] != "passed":
            result["reason"] = "original test did not pass on replay"
        elif runs["mutant"] == "assertion":
            result["status"] = "detected"
        elif runs["mutant"] == "passed":
            result["status"] = "survived"
        else:
            result["reason"] = "expected assertion not confirmed, inspect the test separately"
    except (ValueError, RuntimeError, OSError) as exc:
        result["reason"] = str(exc)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--target", type=Path, required=True, help="production source relative to root")
    parser.add_argument("--replace", nargs=2, required=True, metavar=("BEFORE", "AFTER"))
    parser.add_argument("--test", type=Path, required=True, help="one trusted offline test file")
    parser.add_argument("--case", required=True, help="Class.test_method or exact top-level node:test name")
    parser.add_argument("--expect", required=True, help="unique first word of the assertion message")
    parser.add_argument("--include", type=Path, action="append", default=[], help="one dependency file")
    parser.add_argument("--timeout", type=float, default=10, help="seconds per run")
    result = evaluate(parser.parse_args())
    print(json.dumps(result, ensure_ascii=False))
    return EXIT[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
