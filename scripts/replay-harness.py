#!/usr/bin/env python3
"""Replay fixed event contracts against a trusted local stage-9-or-later harness."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]


def fingerprint(root, paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def snapshot(root, destination):
    """Keep imports relative to the selected tree, even in helpers that derive ROOT from __file__."""
    plugin = root / "plugins/vibecode-harness"
    runtime = [root / ".codex/hooks.json", root / "scripts/unittest-report.py", plugin / "hooks.json",
               *(plugin / "hooks").glob("*.py"), *(plugin / "tools").glob("*.py"),
               *(plugin / "tools").glob("*.cjs")]
    fixtures = [HERE / "tests" / name for name in ("test_stage11.py", "stage11_projects.py",
                "stage11_cases.py", "test_progress.py", "test_harness.py", "test_visual.py")]
    fixtures.append(Path(__file__).resolve())

    def copy_and_hash(source, paths):
        copies = []
        for path in paths:
            target = destination / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            copies.append(shutil.copyfile(path, target))
        return fingerprint(destination, copies)

    return copy_and_hash(root, runtime), copy_and_hash(HERE, fixtures)


def replay(root, destination):
    harness, suite = snapshot(root, destination)
    sys.path.insert(0, str(destination / "tests"))
    from test_stage11 import Antigravity, Codex, CASES

    clients = {}
    for client in (Codex, Antigravity):
        results = clients[client.__name__] = {}
        for case in CASES:
            result = unittest.TestResult()
            client("test_" + case).run(result)
            if (result.errors or result.skipped or result.expectedFailures
                    or result.unexpectedSuccesses or result.testsRun != 1):
                status = "inconclusive"
            elif result.failures:
                status = "failed"
            else:
                status = "passed"
            results[case] = status
            for _, detail in result.errors + result.failures:
                print(detail, file=sys.stderr)
    return dict(kind="event-replay", suite=suite, harness=harness, clients=clients)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Trusted local harness repository, e.g. .")
    try:
        root = parser.parse_args().root.resolve(strict=True)
        if not (root / "plugins/vibecode-harness/hooks/progress.py").is_file():
            parser.error("Expected a checkout with workflow checkpoints")
        with tempfile.TemporaryDirectory(prefix="vibe-replay-") as home:
            path = os.environ.get("PATH", os.defpath)
            os.environ.clear()
            os.environ.update(HOME=home, PATH=path, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            report = replay(root, Path(home) / "harness")
    except (OSError, ImportError, SyntaxError, ValueError, RuntimeError) as exc:
        # Reserve code 1 for a complete report containing failed expectations.
        parser.error(f"Cannot prepare replay: {exc}")
    print(json.dumps(report, indent=2))
    statuses = {s for cases in report["clients"].values() for s in cases.values()}
    return 2 if "inconclusive" in statuses else int(statuses != {"passed"})


if __name__ == "__main__":
    sys.exit(main())
