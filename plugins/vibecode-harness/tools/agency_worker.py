"""Opt-in local worker. Only run with reviewed, trusted offline adapters."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import lru_cache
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
import agency_claude
import agency_codex
import agency_notify
from agency_state import require
import budget
import operations
import progress
from scenarios import unique_keys
from specialist_brief import line
from verification import project_root

ERRORS = (*progress.ERRORS, IndexError, AttributeError)
CHILD_ENV = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
SERVE_PAUSE = 5
NOTICE_PAUSES = (0, 15, 60)


def git(folder, *args):
    return subprocess.check_output(
        ["git", "-C", str(folder), "-c", "user.name=Agency Integrator",
         "-c", "user.email=integrator@localhost", *args],
        stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60, text=True).rstrip("\n")


def clean(folder):
    require(not git(folder, "status", "--porcelain", "--untracked-files=all", "--ignored"))
    return git(folder, "rev-parse", "HEAD")


def local_program(root, name):
    path = Path(name)
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_file()
            and os.access(path, os.X_OK) and not path.is_relative_to(root))
    return path


@lru_cache(maxsize=8)
def digest(path, stamp):
    with path.open("rb") as program:
        return hashlib.file_digest(program, "sha256").hexdigest()


def fingerprint(path):
    """A client takes hundreds of megabytes. Read it once and again only after a change."""
    info = path.stat()
    # File timestamps move in steps, so one more edit could look the same. Remember only a settled file.
    settled = time.time_ns() - info.st_ctime_ns > 10**9
    read = digest if settled else digest.__wrapped__
    return read(path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def validate_program(root, args, config, kind):
    path = local_program(root, getattr(args, kind))
    require(fingerprint(path) == config["adapters"][kind])
    return path


def changes(folder, packet):
    """The reviewer has no Git. Pass exact bytes without external filters, or nothing at all."""
    with tempfile.TemporaryFile() as output:
        subprocess.run(["git", "-C", str(folder), "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                        packet["base"], packet["version"], "--", *packet["paths"]], stdin=subprocess.DEVNULL,
                       stdout=output, stderr=subprocess.DEVNULL, timeout=60, check=True)
        if output.tell() <= agency_claude.DIFF_LIMIT:
            output.seek(0)
            return output.read().decode(errors="replace")


def invoke(root, args, config, folder, kind, packet):
    client = next((k for k in ("codex", "claude") if k in config["adapters"]), None) if kind != "check" else None
    program = validate_program(root, args, config, client or kind)
    payload = json.dumps(packet, ensure_ascii=False).encode()
    require(len(payload) <= 16384)
    env = CHILD_ENV
    with tempfile.TemporaryFile() as output, tempfile.TemporaryDirectory() as temp:
        command = [str(program)]
        if client == "codex":
            command = agency_codex.arguments(program, packet, Path(temp) / "schema.json", config["effort"])
            payload = agency_codex.PROMPT.encode() + payload
        elif client == "claude":
            if kind == "qa":
                packet = dict(packet, changes=changes(folder, packet))
                if packet["changes"] is None:
                    # Smaller steps do not make a smaller build, so the advice differs.
                    advice = ("Сборка больше 128 КиБ. Раздели оставшуюся работу на несколько планов"
                              if packet["id"] == operations.FINAL else
                              "Изменения шага больше 128 КиБ. Раздели шаг, чтобы проверяющий увидел их целиком")
                    return dict(decision="blocked", tokens=None, usd_micros=None, requested_effort=config["effort"],
                                summary=advice)
            command = agency_claude.arguments(program, packet, config["effort"])
            payload = agency_claude.PROMPT.encode() + json.dumps(packet, ensure_ascii=False).encode()
            env = CHILD_ENV | agency_claude.ENV
        proc = subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=output,
                                stderr=subprocess.DEVNULL, start_new_session=True,
                                env=env)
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
        require(output.tell() <= (16 * 1024 * 1024 if client else 8192))
        output.seek(0)
        extra = {}
        if client == "claude":
            receipt = agency_claude.read(proc.returncode, output)
            if receipt["decision"] == "unavailable":
                return dict(receipt, requested_effort=config["effort"])
            extra["model"] = receipt.pop("model")
        else:
            require(proc.returncode == 0)
            receipt = agency_codex.read(output) if client else json.load(output, object_pairs_hook=unique_keys)
    require(set(receipt) == {"request", "version", "decision", "summary", "tokens", "usd_micros"})
    require(receipt["request"] == packet["request"] and receipt["version"] == packet["version"]
            and receipt["decision"] in ("ready", "fix", "blocked"))
    require(len(line(receipt["summary"])) <= 400)
    for k in ("tokens", "usd_micros"):
        require(receipt[k] is None or type(receipt[k]) is int and 0 <= receipt[k] < 2**53)
    outcome = {k: receipt[k] for k in ("decision", "summary", "tokens", "usd_micros")} | extra
    if client:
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
        if result["decision"] == "unavailable":
            # The program ended by itself without an answer. Its draft is not evidence.
            git(root, "worktree", "remove", "--force", str(folder))
        else:
            require(clean(folder) == version)
            if role != "monitor":
                git(root, "update-ref", "refs/vibecode/" + job["request"], version, "")
            git(root, "worktree", "remove", str(folder))
        return dict(result, evidence=version, duration_ms=round((time.monotonic() - start) * 1000))
    except ERRORS:
        return None


def active(case, actor, args):
    return (case["actor"] == actor and case["stage"] == "build" and "automation" in case["plan"]
            and operations.approval(case) == args.approval)


def current(data, actor, args):
    case = data["cases"][-1]
    require(active(case, actor, args))
    return case


def probe(root, args, config, head):
    """Free local checks right before a reservation. Return the reason to stop."""
    if "codex" in config["adapters"] and not agency_codex.sandbox_ready(args.codex, root, head, CHILD_ENV):
        return "codex_sandbox"
    if "claude" in config["adapters"] and not agency_claude.signed_in(args.claude, root,
                                                                    CHILD_ENV | agency_claude.ENV):
        return "claude_login"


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
            # A free pre-dispatch failure is checked again. A refused paid run needs an explicit decision.
            retry = ("codex_sandbox", "claude_login", *(["claude_unavailable"] if args.retry else []))
            args.retry = False
            if not case["pending"] and engine.get("reason") in retry:
                engine.pop("reason")
                engine.pop("cause", None)
                engine["state"] = "running"
            if not case["pending"] and engine["state"] != "blocked":
                verify_origin(root, case)
                for role in config["adapters"]:
                    validate_program(root, args, config, role)
            jobs = operations.reserve(data, case, probe=lambda: probe(root, args, config, case["origin"]["head"]))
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


def announce(root, actor, args):
    """One approach. True when nothing is left to deliver, False for a later try, None when tries are spent."""
    try:
        with state.edit(root) as data:
            case = data["cases"][-1]
            row = operations.notice(case) if active(case, actor, args) else None
            if not row or row["sent"]:
                return True
            key, tries, space = row["key"], row["tries"], case["space"]
            message = agency_notify.text(root, case, operations.status(case), key)

        def mark(**values):
            with state.edit(root) as data:
                case = current(data, actor, args)
                row = operations.notice(case)
                require(row and row["key"] == key)
                row.update(values)

        place = agency_notify.look(args.t3, args.thread, space, key)
        if place == "open" and tries < len(NOTICE_PAUSES):
            # Count first. A crash after the send must not repeat it without a limit.
            mark(tries=tries + 1)
            agency_notify.send(args.t3, args.thread, message)
            place = "delivered"
        if place != "delivered":
            return None if place == "open" else False
        mark(sent=True)
        return True
    except ERRORS:
        return False


def told(root, actor, args):
    for pause in NOTICE_PAUSES:
        time.sleep(pause)
        outcome = announce(root, actor, args)
        if outcome is not False:
            break
    return outcome


def run(root, actor, args):
    with operations.lease(root):
        previous, later = None, 0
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
                if args.thread and time.monotonic() >= later:
                    waiting = announce(root, actor, args) is False
                    later = time.monotonic() + NOTICE_PAUSES[-1] if waiting else float("inf")
                time.sleep(SERVE_PAUSE)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("approval", "check"):
        parser.add_argument("--" + name, required=True)
    for name in ("codex", "claude", "engineer", "qa", "session", "t3", "thread"):
        parser.add_argument("--" + name)
    parser.add_argument("--retry", action="store_true")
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
        plan = current(state.read(root), actor, args)["plan"]["automation"]
        require({k for k in ("codex", "claude", "engineer", "qa", "check") if getattr(args, k)}
                == set(plan["adapters"]))
        require(bool(args.t3) == bool(args.thread))
        if args.t3:
            local_program(root, args.t3)
        for kind in plan["adapters"]:
            # The first read is slow. Finish it before the journal is locked, hooks wait only seconds.
            with suppress(OSError):
                fingerprint(Path(getattr(args, kind)))
        result = run(root, actor, args)
        if not args.serve:
            print(json.dumps(result), flush=True)
    except ERRORS:
        parser.error("Сверь согласованный план, сессию, активный процесс и открытые резервы")
    # The lease is free again, so the coordinator can already act on this stop.
    if args.thread and result["state"] in ("blocked", "candidate") and not told(root, actor, args):
        print("Уведомление координатору не доставлено", file=sys.stderr)
        sys.exit(3)


if __name__ == "__main__":
    main()
