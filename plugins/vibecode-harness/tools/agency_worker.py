"""Opt-in local worker. Only run with reviewed, trusted offline adapters."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

PLUGIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PLUGIN / "hooks"), str(PLUGIN / "tools")]
import agency_state as state
import agency_codex
from agency_state import require
import budget
import operations
import progress
from scenarios import unique_keys
from specialist_brief import line
from verification import project_root

ERRORS = (*progress.ERRORS, IndexError, AttributeError)
CHILD_ENV = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}


def git(folder, *args):
    return subprocess.check_output(
        ["git", "-C", str(folder), "-c", "user.name=Agency Integrator",
         "-c", "user.email=integrator@localhost", *args],
        stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60, text=True).rstrip("\n")


def clean(folder):
    require(not git(folder, "status", "--porcelain", "--untracked-files=all", "--ignored"))
    return git(folder, "rev-parse", "HEAD")


def validate_program(root, args, config, kind):
    path = Path(getattr(args, kind))
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_file()
            and os.access(path, os.X_OK) and not path.is_relative_to(root)
            and hashlib.sha256(path.read_bytes()).hexdigest() == config["adapters"][kind])
    return path


def invoke(root, args, config, folder, kind, packet):
    codex = kind != "check" and "codex" in config["adapters"]
    program = validate_program(root, args, config, "codex" if codex else kind)
    payload = json.dumps(packet, ensure_ascii=False).encode()
    require(len(payload) <= 16384)
    with tempfile.TemporaryFile() as output, tempfile.TemporaryDirectory() as temp:
        command = [str(program)]
        if codex:
            command = agency_codex.arguments(program, packet, Path(temp) / "schema.json", config["effort"])
            payload = agency_codex.PROMPT.encode() + payload
        proc = subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=output,
                                stderr=subprocess.DEVNULL, start_new_session=True,
                                env=CHILD_ENV)
        try:
            proc.communicate(payload, timeout=300)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            raise
        if kind == "check":
            require(proc.returncode in (0, 1))
            output.seek(0)
            hint = output.readline(500).decode(errors="replace").strip()
            return proc.returncode == 0, hint if hint.isprintable() and len(hint) <= 400 else ""
        require(proc.returncode == 0 and output.tell() <= (16 * 1024 * 1024 if codex else 8192))
        output.seek(0)
        receipt = agency_codex.read(output) if codex else json.load(output, object_pairs_hook=unique_keys)
    require(set(receipt) == {"request", "version", "decision", "summary", "tokens", "usd_micros"})
    require(receipt["request"] == packet["request"] and receipt["version"] == packet["version"]
            and receipt["decision"] in ("ready", "fix", "blocked"))
    require(len(line(receipt["summary"])) <= 400)
    for k in ("tokens", "usd_micros"):
        require(receipt[k] is None or type(receipt[k]) is int and 0 <= receipt[k] < 2**53)
    outcome = {k: receipt[k] for k in ("decision", "summary", "tokens", "usd_micros")}
    if codex:
        outcome["requested_effort"] = config["effort"]
    return outcome


def prepare(root, folder, base, job):
    """The coordinator alone assembles reviewed dependencies. No write to the source branch."""
    deps = list(dict.fromkeys(job["dependencies"]))
    start = job["version"] or (deps[0] if deps else base)
    git(root, "worktree", "add", "--quiet", "--detach", str(folder), start)
    if not job["version"]:
        for commit in deps[1:]:
            git(folder, "merge", "--no-edit", "--no-stat", commit)
    return clean(folder)


def commit_changes(folder, paths, before):
    require(git(folder, "rev-parse", "HEAD") == before)
    tracked = set(git(folder, "ls-files", "-z", "--", *paths).split("\0"))
    stage = []
    for name in paths:
        path = folder / name
        require(path.resolve() == path and (not path.exists() or path.is_file()))
        if path.exists() or name in tracked:
            stage.append(name)
    if stage:
        git(folder, "add", "--all", "--", *stage)
    changed = git(folder, "diff", "--cached", "--no-renames", "--name-only", "-z", before).split("\0")
    require(changed[:-1] and set(changed[:-1]) <= set(paths))
    git(folder, "commit", "-qm", "Agency step")
    version = clean(folder)
    require(git(folder, "rev-parse", "HEAD^") == before)
    names = git(folder, "diff", "--no-renames", "--name-only", "-z", before, version).split("\0")
    require(names[:-1] and set(names[:-1]) <= set(paths))
    return version


def execute(root, args, config, base, job):
    start = time.monotonic()
    try:
        # Keep ambiguous worktrees intact for manual reconciliation.
        parent = Path.home() / state.BASE / "runs" / state.workspace(root)
        require(parent.resolve() == parent and not parent.is_relative_to(root))
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = parent / job["request"]
        version = prepare(root, folder, base, job)
        role = job["role"]
        packet = dict(job, version=version)
        if role == "engineer":
            result = invoke(root, args, config, folder, role, packet)
            if result["decision"] == "ready":
                version = commit_changes(folder, job["paths"], version)
        else:
            result = dict(decision="ready", summary="checked", tokens=None, usd_micros=None)
        if result["decision"] == "ready" and (role != "qa" or job["id"] == operations.FINAL):
            passed, hint = invoke(root, args, config, folder, "check", dict(packet, version=version))
            require(clean(folder) == version)
            if not passed:
                result.update(decision="fix", summary=line(hint or "Проверка не прошла"))
        if role == "qa" and result["decision"] == "ready":
            result = invoke(root, args, config, folder, role, packet)
        require(clean(folder) == version)
        if role != "monitor":
            git(root, "update-ref", "refs/vibecode/" + job["request"], version, "")
        git(root, "worktree", "remove", str(folder))
        return dict(result, evidence=version, duration_ms=round((time.monotonic() - start) * 1000))
    except ERRORS:
        return None


def current(data, actor, args):
    case = data["cases"][-1]
    require(case["actor"] == actor and case["stage"] == "build" and "automation" in case["plan"]
            and operations.approval(case) == args.approval)
    return case


def verify_origin(root, case):
    actual = progress.stamp(root)
    origin = case["origin"]
    require(actual["branch"] == origin["branch"] and actual["snapshot"] == origin["snapshot"]
            and actual["head"] in (origin["head"], case["automation"].get("head"))
            and not git(root, "status", "--porcelain", "--untracked-files=all"))


def tick(root, actor, args):
    with state.edit(root) as data:
        case = current(data, actor, args)
        plan = case["plan"]
        config = dict(plan["automation"], effort=budget.limits(plan.get("resources", {}))["effort"])
        engine = case["automation"]
        try:
            # Only a pre-dispatch failure is retryable by starting the worker again.
            if not case["pending"] and engine.get("reason") == "codex_sandbox":
                engine.pop("reason")
                engine["state"] = "running"
            if not case["pending"] and engine["state"] != "blocked":
                verify_origin(root, case)
                for role in config["adapters"]:
                    validate_program(root, args, config, role)
            jobs = operations.reserve(data, case, sandbox_ready=lambda: agency_codex.sandbox_ready(
                args.codex, root, case["origin"]["head"], CHILD_ENV))
        except ERRORS:
            operations.block(case, "verify_inputs")
            jobs = []
        if not jobs:
            return operations.status(case)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        results = [pool.submit(execute, root, args, config, case["origin"]["head"], job) for job in jobs]
        for job, result in zip(jobs, results):
            outcome = result.result()
            with state.edit(root) as data:
                case = current(data, actor, args)
                operations.finish(case, job, outcome)
                try:
                    verify_origin(root, case)
                except ERRORS:
                    operations.block(case, "verify_inputs")
    return operations.status(case)


def run(root, actor, args):
    with operations.lease(root):
        previous = None
        while True:
            result = tick(root, actor, args)
            if result != previous and args.serve:
                print(json.dumps(result), flush=True)
                previous = result
            if args.once or result["state"] == "blocked":
                return result
            if result["state"] == "candidate":
                if not args.serve:
                    return result
                time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("approval", "check"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--codex")
    parser.add_argument("--engineer")
    parser.add_argument("--qa")
    parser.add_argument("--session")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    try:
        root = project_root(".")
        actor = args.session
        if os.getenv("CODEX_THREAD_ID"):
            host = progress.session(dict(hook_event_name="UserPromptSubmit",
                                         session_id=os.environ["CODEX_THREAD_ID"]), root)
            require(not actor or actor == host)
            actor = host
        require(actor and progress.DIGEST.fullmatch(actor))
        require((args.codex and not args.engineer and not args.qa)
                or (not args.codex and args.engineer and args.qa))
        plan = current(state.read(root), actor, args)["plan"]["automation"]
        require(("codex" in plan["adapters"]) == bool(args.codex))
        result = run(root, actor, args)
        if not args.serve:
            print(json.dumps(result))
    except ERRORS:
        parser.error("Сверь согласованный план, сессию, активный процесс и открытые резервы")


if __name__ == "__main__":
    main()
