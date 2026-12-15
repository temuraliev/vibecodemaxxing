"""Explore short action histories against a trusted offline rule. No source edits."""

import argparse
import hashlib
import itertools
import json
import re
import shutil
import sys
import time
from pathlib import Path

from mutation import TOOLS, load_inputs, run_copy

EXIT = {"clear": 0, "counterexample": 1, "inconclusive": 2}
ACTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}")
MAX_NUMBER = 2**53 - 1  # Exact integers in both runtimes.


def histories(args):
    if not (1 <= args.depth <= 6 and 1 <= args.limit <= 256):
        raise ValueError("depth must be 1..6 and limit 1..256")
    if args.replay is not None:
        steps = json.loads(args.replay)
        if not isinstance(steps, list) or not 1 <= len(steps) <= 6 or not all(
            (isinstance(v, str) and ACTION.fullmatch(v)) or (type(v) is int and abs(v) <= MAX_NUMBER)
            for v in steps
        ):
            raise ValueError("expected a short JSON array of synthetic actions")
        return 1, [steps]
    if args.boundary is not None:
        n = args.boundary
        if abs(n) >= MAX_NUMBER:
            raise ValueError("boundary neighbours must be safe integers")
        actions = [n - 1, n, n + 1]
    else:
        actions = args.action
        if (len(actions) > 8 or len(set(actions)) != len(actions)
                or not all(ACTION.fullmatch(v) for v in actions)):
            raise ValueError("provide up to eight distinct synthetic action labels")
    lengths = range(1, args.depth + 1)
    total = sum(len(actions) ** size for size in lengths)
    return total, (list(seq) for size in lengths for seq in itertools.product(actions, repeat=size))


def worker(args, files):
    if args.target.suffix == ".py":
        return [sys.executable, "-I", "-S", "-B", str(TOOLS / "counterexample-python.py")]
    node = shutil.which("node")
    if not node:
        raise ValueError("Node is unavailable")
    typescript = any(p.suffix in (".ts", ".cts", ".mts") for p in files)
    flags = ["--experimental-strip-types"] if typescript else []
    return [str(Path(node).resolve()), *flags, str(TOOLS / "counterexample-node.cjs")]


def search(args):
    result = {"status": "inconclusive", "examined": 0, "reproduced": False}
    deadline = time.monotonic() + args.budget
    try:
        if not (0 < args.timeout <= 15 and 0 < args.budget <= 120):
            raise ValueError("timeout must be in (0, 15] and budget in (0, 120]")
        total, sequences = histories(args)
        files = load_inputs(args.root, args.target, args.oracle, args.include)
        cmd = worker(args, files)
        versions = {str(p): hashlib.sha256(data).hexdigest() for p, data in files.items()}
        digest = hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()
        result.update(total=total, inputs_sha256=digest, target=str(args.target), oracle=str(args.oracle))

        def probe(steps):
            def prepare(folder, report, env):
                return [*cmd, str(folder / args.target), str(folder / args.oracle),
                        json.dumps(steps), str(report)]

            left = deadline - time.monotonic()
            if left <= 0:
                raise ValueError("time budget exhausted")
            # A false check is a normal worker completion. A late exception must invalidate it.
            verdict = run_copy(files, min(left, args.timeout), prepare, assertion_code=0)
            if verdict not in ("passed", "assertion") or time.monotonic() > deadline:
                raise ValueError("timeout or invalid check, inspect the oracle and its inputs")
            return verdict == "passed"

        if not probe([]):
            raise ValueError("empty initial state failed the control")
        for steps in sequences:
            if result["examined"] >= args.limit:
                raise ValueError("history limit reached before completing the search")
            result["steps"] = steps
            passed = probe(steps)
            result["examined"] += 1
            if not passed:
                if probe(steps) or not probe([]):
                    raise ValueError("failure or empty control changed on replay")
                result.update(status="counterexample", reproduced=True)
                return result
            del result["steps"]
        if not probe([]):
            raise ValueError("empty control changed on replay")
        result["status"] = "clear"
    except (ValueError, RuntimeError, OSError) as exc:
        result["reason"] = str(exc)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--oracle", type=Path, required=True, help="file exporting check(module, steps)")
    parser.add_argument("--include", type=Path, action="append", default=[])
    domain = parser.add_mutually_exclusive_group(required=True)
    domain.add_argument("--action", action="append", help="repeat once per synthetic action")
    domain.add_argument("--boundary", type=int, help="try n-1, n, n+1")
    domain.add_argument("--replay", help="one JSON array from a previous result")
    parser.add_argument("--depth", type=int, default=3)
    parser.add_argument("--limit", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=3, help="seconds per execution")
    parser.add_argument("--budget", type=float, default=30, help="seconds for the search")
    result = search(parser.parse_args())
    print(json.dumps(result, ensure_ascii=False))
    return EXIT[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
