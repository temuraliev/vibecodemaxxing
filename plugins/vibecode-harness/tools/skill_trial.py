"""Replay a skill proposal offline. No write to the skill or the approval ledger."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks"))
from agency_state import require, signature
import quality
from scenarios import fields, read_local, unique_keys
import skill_feedback
from verification import project_root


def sample(runner, instructions, task):
    packet = dict(instructions=instructions, input=task)
    with tempfile.TemporaryDirectory() as work:
        start = time.monotonic_ns()
        raw = subprocess.check_output([str(runner)], cwd=work, input=json.dumps(packet).encode(),
                                      stderr=subprocess.DEVNULL, env={"PATH": os.defpath, "LANG": "C.UTF-8"},
                                      timeout=60)
        duration = time.monotonic_ns() - start
    require(len(raw) <= 65536)
    row = json.loads(raw, object_pairs_hook=unique_keys)
    fields(row, "answer", "tokens", "usd_micros")
    for key in ("tokens", "usd_micros"):
        require(row[key] is None or type(row[key]) is int and 0 <= row[key] < 2**53)
    return dict(row, elapsed_ms=duration / 1e6)


def evaluate(root, runner, name, cases):
    proposals = skill_feedback.proposals(quality.read(root))
    proposal = next((p for p in proposals if p["id"] == name), None)
    require(proposal and runner.is_absolute() and runner.resolve(strict=True) == runner
            and runner.is_file() and not runner.is_relative_to(root))
    require(isinstance(cases, list) and 2 <= len(cases) <= 20)
    evidence = []
    for case in cases:
        fields(case, "evidence", "input", "expected")
        require(case["evidence"] is None or case["evidence"] in proposal["examples"])
        evidence.append(case["evidence"])
    require(None in evidence and proposal["example"] in evidence)
    require(len({signature(case["input"]) for case in cases}) == len(cases))
    skill = proposal["skill"]
    path = (PLUGIN / "agents/workflow_architect.md" if skill == "workflow-architect"
            else PLUGIN / "skills" / skill / "SKILL.md")
    require(path.is_relative_to(PLUGIN) and ".." not in path.parts)
    current = read_local(path, 131072)
    variants = dict(none="", current=current, candidate=current.rstrip() + "\n\n" + proposal["suggestion"] + "\n")
    results = {k: [] for k in variants}
    for i, case in enumerate(cases):
        names = list(variants)
        offset = i % len(names)
        for key in names[offset:] + names[:offset]:
            row = sample(runner, variants[key], case["input"])
            row["passed"] = signature(row.pop("answer")) == signature(case["expected"])
            results[key].append(row)
    report = {}
    for key, rows in results.items():
        total = dict(passed=sum(r["passed"] for r in rows), sha256=hashlib.sha256(variants[key].encode()).hexdigest())
        for field in ("tokens", "usd_micros", "elapsed_ms"):
            values = [row[field] for row in rows]
            total[field] = None if None in values else sum(values)
        report[key] = total
    wins = report["candidate"]["passed"] > max(report["current"]["passed"], report["none"]["passed"])
    regression = any((a["passed"] or b["passed"]) and not c["passed"]
                     for a, b, c in zip(*results.values()))
    return dict(proposal=name, skill=skill, suggestion=proposal["suggestion"], examples=len(cases),
                sample=signature(cases), variants=report, regression=regression, applied=False,
                recommendation="review" if wins and not regression else "keep")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("proposal")
    parser.add_argument("--runner", type=Path, required=True)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536)
        report = evaluate(project_root("."), args.runner, args.proposal, json.loads(raw, object_pairs_hook=unique_keys))
        print(json.dumps(report, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError):
        parser.error("Проверь открытое предложение, примеры, контрольный случай и локальный исполнитель")


if __name__ == "__main__":
    main()
