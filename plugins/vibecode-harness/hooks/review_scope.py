"""Reproducible review subjects and conservative prompts for changed tests."""

import ast
import hashlib
import json
import os
import re
import stat
from collections import Counter
from pathlib import Path

TEST = re.compile(r"^(?:test.*|.+_test)\.py$|(?:^|[._-])(?:test|spec|e2e)(?:[._-].*)?\.[cm]?[jt]sx?$", re.I)
CASE = re.compile(r"^\s*(?:it|test|describe)(?:\.\w+)*\s*\(")
SOURCE = re.compile(r"\.(?:py|[cm]?[jt]sx?|css|html|vue|svelte|sql|sh)$", re.I)


def local_digest(root, name, *, blob_format=None):
    """Include modes and link targets. Never open symlink destinations or special files."""
    path = root / name
    if path.parent.resolve() != path.parent:
        raise ValueError("Review path crosses a symlink")
    try:
        info = path.lstat()
        mode = info.st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        target = os.readlink(path)
        if not blob_format:
            return [mode, target]
        data = os.fsencode(target)
        digest = hashlib.new(blob_format, b"blob %d\0" % len(data) + data)
        return ["120000", digest.hexdigest()]
    if not stat.S_ISREG(mode):
        raise ValueError("Unsupported local file in review scope")
    digest = hashlib.new(blob_format or "sha256")
    if blob_format:
        # Compare working bytes with an index object without running filters
        # or writing an object. The default review snapshot stays unchanged.
        digest.update(b"blob %d\0" % info.st_size)
        mode = "100755" if mode & stat.S_IXUSR else "100644"
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return [mode, digest.hexdigest()]


def target(root, scope, git, *, omit_working=None, omit_test=None):
    """The committed trees are fixed by their object IDs. Include the index independently."""
    names = set(scope["unstaged"]) | set(scope["untracked"]) | set(scope["staged"])
    # Only the prototype and its declared action may change. Always include the index.
    names.discard(omit_working)
    names.discard(omit_test)
    local = [(name, local_digest(root, name)) for name in sorted(names)]
    index = git(root, "diff", "--cached", "--raw", "--no-abbrev", "--no-renames", "-z", "--")
    data = json.dumps([index, local], separators=(",", ":")).encode()
    return dict(base=scope["base"], head=scope["head"], snapshot=hashlib.sha256(data).hexdigest())


def branch(root, head, git):
    args = ("symbolic-ref", "--short", "HEAD") if head == "EMPTY" else ("rev-parse", "--abbrev-ref", "HEAD")
    return git(root, *args).strip()


def python_tests(source):
    """Keep class identity when different unittest classes have identical method bodies."""
    tree = ast.parse(source)
    owners = {child: cls.name for cls in tree.body if isinstance(cls, ast.ClassDef) for child in cls.body}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith("test"):
            start = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
            yield start, fn.end_lineno, owners[fn] + "." + fn.name if fn in owners else None


def segments(name, text):
    """One old expectation group per test declaration, including shared setup."""
    lines = text.splitlines(keepends=True)
    starts = {0}
    identities = {}
    if name.lower().endswith(".py"):
        try:
            for start, _, case in python_tests(text):
                starts.add(start - 1)
                identities[start - 1] = case
        except (SyntaxError, UnicodeError, RecursionError):
            yield 0, (None, text)
            return
    else:
        starts.update(i for i, line in enumerate(lines) if CASE.search(line))
    offsets = sorted(starts)
    for start, end in zip(offsets, offsets[1:] + [len(lines)]):
        section = "".join(lines[start:end])
        if section.strip():
            yield start + 1, (identities.get(start), section)


def is_test(name):
    path = Path(name)
    return TEST.search(path.name) or (SOURCE.search(name) and
                                      any(p in {"tests", "test", "__tests__", "e2e"} for p in path.parts[:-1]))


def test_changes(root, scope, git):
    """Compare old test sections to the current copies. New cases cannot erase old expectations."""
    files = [p for p in scope["files"] if is_test(p)]
    if not files or scope["base"] in (None, "EMPTY"):
        return []
    # Enumerate modified/deleted files in the original range, including both sides of renames.
    old = git(root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "--diff-filter=MDT",
              "-z", scope["base"], "--")
    result = []
    for name in sorted(set(old.split("\0")).intersection(files)):
        path = root / name
        before = git(root, "show", scope["base"] + ":" + name)
        current = ""
        if path.resolve() == path and path.is_file():
            current = os.fsdecode(path.read_bytes())
        now = Counter(text for _, text in segments(name, current))
        changed = []
        for line, section in segments(name, before):
            if now[section]:
                now[section] -= 1
            else:
                changed.append(f"{name}:{line}")
        # A new wrapper, configuration or declaration can suppress an unchanged assertion.
        result.extend(changed or [f"{name}:0"])
    return result


def source_state(scope):
    """Ignore new runtime artefacts, but don't certify a different source tree."""
    return [name for name in scope["files"] if SOURCE.search(name)]


def working_sources(root, scope):
    return {name: local_digest(root, name) for name in source_state(scope)}
