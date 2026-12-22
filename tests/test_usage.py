"""Local-only usage fixtures. The report must not emit anything from a conversation."""
import hashlib
import json
import re
import sqlite3
import subprocess
import sys

from test_harness import HOOKS, ProjectFixture

CLI = HOOKS.parent / "tools/resources.py"
BEFORE = "2026-03-01T18:59:59Z"
START = "2026-03-01T19:00:00Z"
END = "2026-03-02T19:00:00Z"


def count(stamp, total, fresh=7, cache=30, output=3):
    last = dict(input_tokens=fresh + cache, cached_input_tokens=cache,
                output_tokens=output, total_tokens=fresh + cache + output, reasoning_output_tokens=1)
    return dict(timestamp=stamp, type="event_msg", payload=dict(
        type="token_count", info=dict(total_token_usage=dict(total_tokens=total), last_token_usage=last)))


def log(path, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in events))


class Usage(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.home = self.temp / "home"
        self.env["HOME"] = str(self.home)
        self.codex = self.home / ".codex"
        self.codex.mkdir(parents=True)
        self.db = sqlite3.connect(self.codex / "state_5.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            create table threads(id text, cwd text, rollout_path text, created_at int, updated_at int,
                                 thread_source text, agent_role text, reasoning_effort text);
            create table thread_spawn_edges(parent_thread_id text, child_thread_id text);
        """)

    def thread(self, key, events, cwd=None, parent=None, role=None):
        path = self.codex / "sessions" / (key + ".jsonl")
        log(path, events)
        self.db.execute("insert into threads values(?,?,?,0,2000000000,?,?,?)",
                        (key, str(cwd or self.root), str(path), "subagent" if parent else "user", role, "medium"))
        if parent:
            self.db.execute("insert into thread_spawn_edges values(?,?)", (parent, key))
        self.db.commit()
        return path

    def report(self, cwd=None):
        result = subprocess.run([sys.executable, "-IB", CLI, "report", "--day", "2026-03-02"],
                                cwd=cwd or self.root, env=self.env, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, "offline usage report must run " + result.stderr)
        for text in ("private-example", str(self.temp), "msg_1", "request-1"):
            self.assertNotIn(text, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_calendar_dupes_worktrees_and_roles(self):
        (self.src / "note").write_text("ok")
        self.commit()
        linked = self.temp / "checkout"
        self.git("worktree", "add", "-q", "--detach", str(linked))
        self.thread("private-example", [count(BEFORE, 40), count(START, 40), count(START, 80),
                                        count(START, 80), count(END, 120)])
        self.thread("child", [count(START, 40), count(START, 80)], linked, "private-example", "worker")
        self.thread("other", [count(START, 40)], str(self.root) + "-ops")
        report = self.report(linked)
        self.assertEqual(report["providers"]["claude"]["status"], "unavailable")
        data = report["providers"]["codex"]
        self.assertEqual(data["status"], "observed")
        self.assertEqual(data["totals"], dict(events=3, fresh=21, cached=90, cache_write=0, output=9))
        self.assertEqual(len(data["agents"]), 2)
        self.assertEqual(len({r["task"] for r in data["agents"]}), 1)
        self.assertEqual(len({r["worktree"] for r in data["agents"]}), 2)
        self.assertEqual({r["role"] for r in data["agents"]}, {"lead", "worker"})
        self.assertEqual(data["by_role"]["worker"]["fresh"], 14)
        self.assertEqual(data["by_task"][data["agents"][0]["task"]]["events"], 3)
        self.assertEqual(self.report()["project"], report["project"])
        self.db.execute("delete from thread_spawn_edges")
        self.db.commit()
        self.assertEqual(self.report()["providers"]["codex"]["by_task"]["unlinked"]["events"], 2)

    def test_claude_separate_cache_stream_and_nested_agent(self):
        folder = self.home / ".claude/projects" / re.sub("[^a-zA-Z0-9]", "-", str(self.root))
        event = dict(timestamp=START, cwd=str(self.root), type="assistant", requestId="request-1",
                     sessionId="private-example", message=dict(id="msg_1", content="private-example",
                     usage=dict(input_tokens=2, cache_creation_input_tokens=10, cache_read_input_tokens=80,
                                output_tokens=1)))
        final = json.loads(json.dumps(event))
        final["message"]["usage"]["output_tokens"] = 11
        log(folder / "session.jsonl", [event, final, final, dict(event, cwd=str(self.root) + "-ops")])
        child = dict(event, agentId="child", requestId="two", message=dict(event["message"], id="msg_2"))
        log(folder / "session/subagents/agent-x.jsonl", [child])
        data = self.report()["providers"]["claude"]
        self.assertEqual(data["status"], "observed")
        self.assertEqual(data["totals"], dict(events=2, fresh=4, cached=160, cache_write=20, output=12))
        self.assertEqual(len(data["agents"]), 2)
        self.assertEqual(len({r["task"] for r in data["agents"]}), 1)

    def test_token_count_can_follow_usage_details(self):
        first = count(START, 40)
        first["payload"] = dict(info=first["payload"]["info"], type="token_count")
        self.thread("a", [first])
        self.assertEqual(self.report()["providers"]["codex"]["totals"]["events"], 1)

    def test_external_git_dir_is_not_a_checkout(self):
        (self.src / "note").write_text("ok")
        self.commit()
        meta = self.temp / "metadata"
        self.git("init", "-q", "--separate-git-dir", str(meta))
        peer = self.temp / "linked"
        self.git("worktree", "add", "-q", "--detach", str(peer))
        for key, cwd in (("primary", self.root), ("peer", peer), ("invalid", meta)):
            self.thread(key, [count(START, 40)], cwd)
            folder = self.home / ".claude/projects" / re.sub("[^a-zA-Z0-9]", "-", str(cwd))
            log(folder / "agent.jsonl", [dict(timestamp=START, cwd=str(cwd), type="assistant",
                requestId=key, sessionId=key, message=dict(id=key, usage=dict(input_tokens=2, output_tokens=1)))])
        primary = self.report()
        self.assertEqual(primary["checkouts"], 2)
        linked = self.report(peer)
        for provider in ("codex", "claude"):
            self.assertEqual(primary["providers"][provider]["totals"]["events"], 2)
            # With an external gitdir Git cannot always resolve the primary checkout from a peer.
            data = linked["providers"][provider]
            if linked["checkouts"] == 1:
                self.assertEqual(data["status"], "partial")
                self.assertEqual(data["gaps"]["unresolved_checkout"], 1)
                self.assertEqual(data["totals"]["events"], 1)
            else:
                self.assertEqual(data["totals"]["events"], 2)
            self.assertNotIn(hashlib.sha256(str(meta).encode()).hexdigest()[:16],
                             {r["worktree"] for r in primary["providers"][provider]["agents"]})

    def test_valid_recovery_after_incomplete_usage(self):
        incomplete = count(START, 80)
        del incomplete["payload"]["info"]["last_token_usage"]
        self.thread("b", [count(START, 40), incomplete, count(START, 80), count(START, 80)])
        data = self.report()["providers"]["codex"]
        self.assertEqual(data["status"], "partial")
        self.assertEqual(data["totals"]["events"], 2)

    def test_missing_corrupt_or_untrusted_is_not_a_zero_cost_claim(self):
        self.assertEqual(self.report()["providers"]["codex"]["status"], "no_events")
        self.thread("missing", []).unlink()
        unsafe = self.thread("link", [])
        unsafe.unlink()
        target = self.temp / "outside"
        log(target, [count(START, 40)])
        unsafe.symlink_to(target)
        path = self.thread("valid", [count(START, 40), count(START, 80, fresh=-1)])
        with path.open("a") as out:
            out.write('{"type":"event_msg","payload":{"type":"token_count"')
        data = self.report()["providers"]["codex"]
        self.assertEqual(data["status"], "partial")
        self.assertEqual(data["totals"]["events"], 1)
        self.assertGreaterEqual(sum(data["gaps"].values()), 3)
        self.db.execute("drop table threads")
        self.assertEqual(self.report()["providers"]["codex"]["status"], "unavailable")
