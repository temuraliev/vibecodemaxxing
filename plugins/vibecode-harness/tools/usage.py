"""On-demand local usage. No credentials, transcript export, pricing or provider calls."""
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from zoneinfo import ZoneInfo

FIELDS = ("events", "fresh", "cached", "cache_write", "output")
ROLES = {"default", "worker", "explorer", "qa_engineer", "ui_ux_designer", "software_engineer",
         "workflow-architect", "seo_geo", "general-purpose", "Explore", "Plan"}
EFFORTS = {"minimal", "low", "medium", "high", "xhigh", "max", "persistent"}
INVALID = (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError)


def alias(key):
    return hashlib.sha256(os.fsencode(key)).hexdigest()[:16]


def stamp(record):
    value = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Missing timezone")
    return value.timestamp()


def number(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid count")
    return value


def local(path):
    return (path.is_absolute() and path.resolve() == path and path.is_file()
            and path.stat().st_nlink == 1)


def worktrees():
    def git(*args):
        return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)
    common = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    repo = git(*common)
    current = os.fsdecode(git("rev-parse", "--show-toplevel").removesuffix(b"\n"))
    primary = git("rev-parse", "--absolute-git-dir") == repo
    roots = {current: alias(current)}
    unresolved = 0
    for item in git("worktree", "list", "--porcelain", "-z").split(b"\0"):
        if not item.startswith(b"worktree "):
            continue
        path = os.fsdecode(item[9:])
        if path == current:
            continue
        # With --separate-git-dir the first entry can name the metadata
        # directory. Only the primary checkout can reliably identify itself.
        if item[9:] + b"\n" == repo and primary:
            continue
        try:
            if git("-C", path, *common, "--show-toplevel") == repo + item[9:] + b"\n":
                roots[path] = alias(path)
                continue
        except subprocess.CalledProcessError:
            pass
        unresolved += 1
    return alias(repo), roots, unresolved


class Report:
    def __init__(self, roots, start, end):
        self.roots, self.start, self.end = roots, start, end
        self.gaps = Counter()
        self.rows = {}

    def add(self, cwd, task, agent, child, role, effort, fresh, cached, write, output):
        counts = [1, *map(number, (fresh, cached, write, output))]
        key = (self.roots[cwd], alias(task) if task else None, alias(agent), "child" if child else "main",
               (role if role in ROLES else "unknown") if child else "lead",
               effort if effort in EFFORTS else "unknown")
        self.rows.setdefault(key, Counter()).update(dict(zip(FIELDS, counts)))

    def result(self, available):
        status = "observed" if self.rows else "no_events"
        if self.gaps:
            status = "partial"
        if not available:
            status = "unavailable"
        agents = []
        totals = Counter(dict.fromkeys(FIELDS, 0))
        by_task, by_role = {}, {}
        for key, counts in sorted(self.rows.items(), key=lambda item: item[0][2]):
            agents.append(dict(zip(("worktree", "task", "agent", "kind", "role", "effort"), key)) | counts)
            totals.update(counts)
            for group, value in ((by_task, key[1] or "unlinked"), (by_role, key[4])):
                row = group.setdefault(value, Counter())
                row.update(counts)
                row["sessions"] += 1
        return dict(status=status, gaps=dict(self.gaps), totals=dict(totals) if available else None,
                    by_task=by_task, by_role=by_role, agents=agents)


def codex_events(report, path, identity):
    # The cumulative counter repeats on quota refreshes. Prime it using earlier days too.
    previous = None
    with path.open("rb") as stream:
        for line in stream:
            if b'"token_count"' not in line:
                continue
            try:
                record = json.loads(line)
                event = record["payload"]
                if record["type"] != "event_msg" or event["type"] != "token_count" or not event.get("info"):
                    continue
                when = stamp(record)
                info = event["info"]
                total = number(info["total_token_usage"]["total_tokens"])
                if total == previous or when >= report.end:
                    continue
                if when < report.start:
                    previous = total
                    continue
                last = info["last_token_usage"]
                delta = number(last["total_tokens"])
                cached = number(last.get("cached_input_tokens", 0))
                report.add(*identity, number(last["input_tokens"]) - cached, cached,
                           last.get("cache_write_input_tokens", 0), last["output_tokens"])
                if previous is not None and total - previous != delta:
                    report.gaps["counter_jump"] += 1
                previous = total
            except INVALID:
                report.gaps["bad_event"] += 1


def codex(report):
    home = Path.home() / ".codex"
    index = home / "state_5.sqlite"
    if not local(index):
        return False
    marks = ",".join("?" for _ in report.roots)
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        rows = db.execute(f"""SELECT id, cwd, rollout_path, thread_source, agent_role, reasoning_effort
            FROM threads WHERE cwd IN ({marks}) AND created_at < ? AND updated_at >= ?""",
                          (*report.roots, report.end, report.start)).fetchall()
        parents = {}
        try:
            parents = dict(db.execute(f"""SELECT child_thread_id, parent_thread_id
                FROM thread_spawn_edges JOIN threads ON id=child_thread_id WHERE cwd IN ({marks})""",
                                      tuple(report.roots)))
        except sqlite3.Error:
            report.gaps["missing_tree"] += 1
    seen = set()
    for agent, cwd, file, kind, role, effort in rows:
        try:
            path = Path(file)
            if path in seen:
                report.gaps["duplicate_log"] += 1
                continue
            if (not path.is_relative_to(home / "sessions") and not path.is_relative_to(home / "archived_sessions")
                    or path.suffix != ".jsonl" or not local(path)):
                report.gaps["missing_log"] += 1
                continue
            seen.add(path)
            task, visited = agent, set()
            while task in parents and task not in visited:
                visited.add(task)
                task = parents[task]
            if task in visited:
                report.gaps["invalid_tree"] += 1
                task = None
            child = kind == "subagent" or agent in parents
            if child and agent not in parents:
                report.gaps["unlinked_child"] += 1
                task = None
            codex_events(report, path, (cwd, task, agent, child, role, effort))
        except (OSError, *INVALID):
            report.gaps["unreadable_log"] += 1
    return True


def claude(report):
    home = Path.home() / ".claude/projects"
    # Directory names can collide. Every assistant record must also match an exact Git root.
    directories = {home / re.sub("[^a-zA-Z0-9]", "-", cwd) for cwd in report.roots}
    latest = {}
    found = False
    for folder in directories:
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        for path in sorted(folder.rglob("*.jsonl")):
            if not local(path):
                report.gaps["missing_log"] += 1
                continue
            found = True
            try:
                with path.open("rb") as stream:
                    for line in stream:
                        if b'"assistant"' not in line:
                            continue
                        try:
                            row = json.loads(line)
                            if row["type"] != "assistant" or row["cwd"] not in report.roots:
                                continue
                            message = row["message"]
                            if not message.get("usage"):
                                continue
                            task = row["sessionId"]
                            agent = row.get("agentId") or (path.stem if "subagents" in path.parts else task)
                            key = (message["id"], row.get("requestId"))
                            if not task or not key[0]:
                                raise ValueError("Missing identity")
                            when = stamp(row)
                            if key in latest and latest[key][0] > when:
                                continue
                            usage = message["usage"]
                            latest[key] = (when, (row["cwd"], task, agent, agent != task, row.get("agentType"),
                                                 None, usage["input_tokens"], usage.get("cache_read_input_tokens", 0),
                                                 usage.get("cache_creation_input_tokens", 0), usage["output_tokens"]))
                        except INVALID:
                            report.gaps["bad_event"] += 1
            except OSError:
                report.gaps["unreadable_log"] += 1
    for when, values in latest.values():
        if report.start <= when < report.end:
            try:
                report.add(*values)
            except INVALID:
                report.gaps["bad_event"] += 1
    return found or bool(report.gaps)


def daily(day):
    zone = ZoneInfo("Asia/Tashkent")
    day = date.fromisoformat(day) if day else datetime.now(zone).date()
    start = datetime.combine(day, time(), tzinfo=zone)
    project, roots, unresolved = worktrees()
    providers = {}
    for source in (codex, claude):
        report = Report(roots, start.timestamp(), (start + timedelta(days=1)).timestamp())
        try:
            available = source(report)
        except (sqlite3.Error, OSError, *INVALID):
            report.gaps["source_error"] += 1
            available = bool(report.rows)
        if unresolved:
            report.gaps["unresolved_checkout"] = unresolved
        providers[source.__name__] = report.result(available)
    return dict(day=str(day), timezone=zone.key, project=project, checkouts=len(roots), providers=providers,
                task_basis="session_tree", subscription_cost=None)
