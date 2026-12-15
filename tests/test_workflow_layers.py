"""Separate changes made by a workflow from the Git layers already visible at its start."""
from unittest.mock import patch

from test_bound_requirements import CardFixture
import review_scope


class WorkflowLayers(CardFixture):
    def test_working_fingerprints_match_git_including_modes_and_links(self):
        executable = self.src / "run"
        executable.write_bytes(b"#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        link = self.src / "link"
        link.symlink_to("missing target")
        self.git("add", "src")
        fmt = self.git("rev-parse", "--show-object-format")
        for name, mode in (("src/run", "100755"), ("src/link", "120000"), ("src/note", "100644")):
            with self.subTest(name=name):
                entry = review_scope.local_digest(self.root, name, blob_format=fmt)
                self.assertEqual(entry[0], mode)
                self.assertEqual(entry, self.git("ls-files", "--stage", name).split()[:2])

    def inherit(self, name, first=b"one", second=b"two"):
        path = self.src / name
        spec = path.relative_to(self.root).as_posix()
        if first is None:
            self.git("rm", "--cached", "-q", "--", spec)
        else:
            path.write_bytes(first)
            self.git("add", "--", spec)
        if second is None:
            path.unlink()
        else:
            path.write_bytes(second)
        self.begin("fix", "--ui-impact")
        self.subject.unlink()
        if first is None:
            path.unlink()
        else:
            self.git("restore", "--worktree", "--", spec)
        self.submit(self.receipt(self.base, "restored", task=self.task), code=2)
        self.commit()
        self.submit(self.receipt(self.base, "inherited", task=self.task), code=2)
        self.assertFalse(self.quality("report")["reviews"])
        path.write_bytes(b"fresh")
        self.commit()
        self.submit(self.receipt(self.base, "actual", task=self.task))
        self.assertIn("UI", self.merge_check(key="actual")["reason"])

    def test_inherited_index_addition(self):
        self.inherit("draft.py")

    def test_inherited_index_modification(self):
        self.inherit("note")

    def test_inherited_index_deletion(self):
        self.inherit("note", first=None)

    def test_inherited_index_when_working_file_was_missing(self):
        self.inherit("draft.py", second=None)

    def test_inherited_binary_index_and_special_path(self):
        self.inherit("черновик [1]\t.data", b"\x00\xff\xfe\x80", b"\x80\xff\x00")

    def unchanged_on_disk(self, executable=False):
        path = self.src / "draft.py"
        path.write_bytes(b"value = 1\r\n")
        if executable:
            path.chmod(0o755)
        self.begin("fix")
        self.subject.unlink()
        self.git("add", "src/draft.py")
        self.submit(self.receipt(self.base, "staged", task=self.task), code=2)
        self.commit()
        self.submit(self.receipt(self.base, "normalized", task=self.task), code=2)
        path.write_bytes(b"value = 2\r\n")
        self.commit()
        self.submit(self.receipt(self.base, "edited", task=self.task))

    def test_only_converting_inherited_line_endings_in_git_is_not_an_edit(self):
        (self.root / ".gitattributes").write_text("*.py text eol=lf\n")
        self.base = self.commit()
        self.unchanged_on_disk()

    def test_ignoring_the_executable_bit_in_git_is_not_an_edit(self):
        self.git("config", "core.filemode", "false")
        self.unchanged_on_disk(executable=True)

    def test_reverting_a_committed_file_to_base_cannot_seed_a_placeholder(self):
        self.begin()
        self.subject.unlink()
        note = self.src / "note"
        note.write_text("changed")
        self.commit()
        note.write_text("initial")
        self.submit(self.receipt(self.base, "reverted", task=self.task), code=2)
        note.write_text("actual")
        self.submit(self.receipt(self.base, "real", task=self.task))

    def hidden(self, layer):
        (self.src / "total.py").write_text("result=1")
        self.begin("fix", "--ui-impact")
        (self.src / "note").write_text("separate")
        self.git("add", "src/note")
        self.git("commit", "-qm", "note")
        self.subject.write_text("result=2")
        self.git("add", "src/total.py")
        if layer == "commit":
            self.git("commit", "-qm", "save")
        self.subject.write_text("result=1")
        self.mark("status")
        if layer == "commit":
            # Make the original branch's own commit and the separate branch diverge.
            self.git("restore", "src/total.py")
            self.git("switch", "-q", "-c", "carried", self.base)
            self.subject.write_text("result=2")
        else:
            self.git("switch", "-q", "-c", "carried", self.base)
            self.git("restore", "--worktree", "src/total.py")
        self.assertEqual(self.subject.read_text(), "result=2")

    def test_observed_index_hidden_by_an_inherited_working_file(self):
        self.hidden("index")
        self.commit()
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.submit(self.receipt(self.base, "outside", task="other"))
        self.record("outside", task="other")
        self.merge_check(key="outside")

    def test_weaker_card_cannot_take_a_change_seen_in_the_index(self):
        self.hidden("index")
        stronger = self.task
        self.chat = "two"
        self.begin()
        (self.src / "extra.py").write_text("value = 1")
        self.commit()
        self.mark("check")
        self.assertIn(stronger, self.submit(self.receipt(self.base, "weak", task=self.task), code=2)["error"])
        self.record("weak")
        self.mark("finish", code=2)

    def test_observed_commit_hidden_by_an_inherited_working_file(self):
        self.hidden("commit")
        self.commit()
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)

    def pause(self, reviewed=False):
        self.begin("fix", "--ui-impact")
        if reviewed:
            self.submit(self.receipt(self.base, "prior", task=self.task))
        else:
            self.mark("status")
        previous = self.task
        self.subject.unlink()
        self.start("Измени расчёт скидки")
        self.assertNotEqual(self.task, previous)
        self.approve_spec("draft")
        return previous

    def test_paused_card_remembers_a_restored_path(self):
        previous = self.pause()
        self.subject.write_text("result = 2")
        self.commit()
        self.mark("check")
        self.assertIn(previous, self.submit(self.receipt(self.base, "weak", task=self.task), code=2)["error"])
        self.mark("finish", code=2)

    def test_paused_card_remembers_a_review_before_stop(self):
        previous = self.pause(reviewed=True)
        self.subject.write_text("result = 2")
        self.commit()
        self.mark("check")
        self.assertIn(previous, self.submit(self.receipt(self.base, "weak", task=self.task), code=2)["error"])
        self.mark("finish", code=2)

    def test_paused_card_does_not_block_independent_work(self):
        self.pause()
        (self.src / "separate.py").write_text("result = 2")
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.merge_check(code=0)
        self.quality("record", self.task, "accepted", "--base", self.base, "--independent-review", "peer",
                     "--corrections", "0", "--evidence", "example")
        self.assertTrue(self.mark("finish")["accepted"])

    def ignored(self):
        path = self.src / "total.py"
        path.write_text("result=0")
        self.git("add", "src/total.py")
        (self.root / ".gitignore").write_text("/src/total.py\n")
        self.base = self.commit()
        path.write_text("result=1")
        return path

    def test_inherited_deletion_with_ignored_copy(self):
        path = self.ignored()
        self.git("rm", "-q", "--cached", "src/total.py")
        self.begin("fix", "--ui-impact")
        self.submit(self.receipt(self.base, "rewritten", task=self.task), code=2)
        path.unlink()
        self.submit(self.receipt(self.base, "missing", task=self.task), code=2)
        path.write_text("ignored")
        self.commit()
        self.submit(self.receipt(self.base, "committed", task=self.task), code=2)
        self.assertFalse(self.quality("report")["reviews"])
        self.git("add", "-f", "src/total.py")
        self.commit()
        self.submit(self.receipt(self.base, "actual", task=self.task))

    def test_new_git_deletion_over_an_inherited_local_edit(self):
        path = self.ignored()
        self.begin("fix", "--ui-impact")
        path.write_text("result=1")
        self.git("rm", "-q", "--cached", "src/total.py")
        self.submit(self.receipt(self.base, "index", task=self.task))
        self.commit()
        self.submit(self.receipt(self.base, "commit", task=self.task, previous="index"))
        self.assertIn("UI", self.merge_check(key="commit")["reason"])

    def carry_deletion(self, *, committed=False):
        path = self.ignored()
        self.begin("fix", "--ui-impact")
        path.write_text("result=1")
        (self.src / "note").write_text("only on first")
        self.git("add", "src/note")
        self.git("commit", "-qm", "note")
        if committed:
            self.git("restore", "src/total.py")
            self.submit(self.receipt(self.base, "first", task=self.task))
            path.write_text("result=1")
        self.git("rm", "-q", "--cached", "src/total.py")
        if committed:
            self.commit()
        self.mark("status")
        self.git("switch", "-q", "-c", "carried", self.base)
        if committed:
            self.git("rm", "-q", "--cached", "src/total.py")
        self.assertEqual(self.git("status", "--porcelain"), "D  src/total.py")

    def test_git_deletion_cannot_be_hidden_by_an_ignored_file(self):
        self.carry_deletion()
        self.commit()
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)

    def test_weaker_card_cannot_take_a_deletion_under_an_ignored_file(self):
        self.carry_deletion()
        previous = self.task
        self.chat = "two"
        self.begin()
        (self.src / "extra.py").write_text("value = 1")
        self.commit()
        self.mark("check")
        self.assertIn(previous, self.submit(self.receipt(self.base, "weak", task=self.task), code=2)["error"])
        self.record("weak")
        self.mark("finish", code=2)

    def test_committed_deletion_after_review_under_an_ignored_file(self):
        self.carry_deletion(committed=True)
        self.commit()
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)
