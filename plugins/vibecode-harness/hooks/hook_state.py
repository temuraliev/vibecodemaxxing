"""Short, atomic read-modify-write transactions shared by local hooks."""

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows still has atomic file replacement.
    fcntl = None


@contextmanager
def update_state(name, override=None, *, default=None, strict=False):
    default = default or Path.home() / ".cache" / "vibecode-harness" / f"{name}.json"
    path = Path((os.environ.get(override) if override else None) or default)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a") as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = {}
        except ValueError:
            if strict:
                raise
            saved = {}
        if strict and not isinstance(saved, dict):
            raise TypeError("Invalid history")
        if not isinstance(saved, dict):
            saved = {}
        state = saved.copy()
        yield state
        if state == saved:
            return
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as temp:
            json.dump(dict(list(state.items())[-200:]), temp)
        try:
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
