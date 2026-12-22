"""Check decision evidence locally. A reviewer determines relevance and accuracy."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

RECORD = re.compile(r"docs/decisions/[a-zA-Z0-9][a-zA-Z0-9_.-]*\.json")
POLICY = re.compile(
    r"(?:^|/)(?:AGENTS\.md|hooks\.json|\.claude-plugin/plugin\.json|workflow_architect\.md|docs/architecture\.md|"
    r"skills/(?:plan-tdd|diff-review|workflow-architect)/SKILL\.md|"
    r"\.vibecode/architecture\.json|\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml)$", re.I
)


def text(value):
    return isinstance(value, str) and value.strip().casefold() not in {
        "", "-", "...", "todo", "tbd", "n/a", "unknown", "нет", "потом", "?"
    }


def require(condition, field):
    if not condition:
        raise ValueError(f"missing or invalid {field}")


def validate(note):
    require(isinstance(note, dict), "decision")
    for field in ("context", "why", "limits", "verify", "rollback"):
        require(text(note.get(field)), field)
    paths = note.get("covers")
    require(isinstance(paths, list) and paths, "covers")
    for path in paths:
        require(text(path) and not Path(path).is_absolute() and ".." not in Path(path).parts
                and Path(path).as_posix() == path, "covers")
    options = note.get("options")
    require(isinstance(options, dict) and len(options) >= 2, "options")
    require(text(note.get("choice")) and note["choice"] in options, "choice")
    criteria = None
    for name, scores in options.items():
        require(text(name) and isinstance(scores, dict) and len(scores) >= 2, "criteria")
        require(all(text(k) and text(v) for k, v in scores.items()), "criteria")
        if criteria is None:
            criteria = scores.keys()
        require(criteria == scores.keys(), "same criteria for all options")

    sources = note.get("sources")
    require(isinstance(sources, dict), "sources")
    gaps = []
    for group in ("docs", "teams", "trials"):
        entries = sources.get(group)
        if isinstance(entries, dict) and set(entries) == {"gap"}:
            require(text(entries["gap"]), group + ".gap")
            gaps.append(group)
            continue
        require(isinstance(entries, list) and entries, group)
        for entry in entries:
            require(isinstance(entry, dict) and text(entry.get("finding")), group + ".finding")
            require(text(entry.get("url")), group + ".url")
            url = urlsplit(entry["url"])
            require(url.scheme in ("https", "http") and url.hostname and url.username is None,
                    group + ".url")
    return gaps


def packages(name, source):
    if name.endswith("package.json"):
        data = json.loads(source)
        return set(data.get("dependencies", {})) | set(data.get("optionalDependencies", {}))
    if name.endswith("pyproject.toml"):
        import tomllib
        data = tomllib.loads(source)
        project = data.get("project", {})
        names = list(project.get("dependencies", []))
        for optional in project.get("optional-dependencies", {}).values():
            names.extend(optional)
        extra = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    else:
        names, extra = source.splitlines(), {}
    return {match[0].lower() for line in [*names, *extra]
            if (match := re.match(r"[a-zA-Z0-9_.-]+", line.strip()))}


def snapshot(root, name, ref, git):
    if ref in (None, "EMPTY"):
        return None
    args = ("ls-tree", "-z", ref) if ref else ("ls-files", "--stage", "-z")
    entry = git(root, *args, "--", ":(literal)" + name)
    if not entry.startswith("100"):
        return None
    return git(root, "show", ref + ":" + name)


def original_blobs(root, base, git, *paths):
    """Comparison by object ID catches exact copies and pure renames."""
    if base in (None, "EMPTY"):
        return set()
    entries = git(root, "ls-tree", "-r", "-z", base, "--", *paths)
    return {entry.split("\t", 1)[0].split()[-1] for entry in entries.split("\0")
            if entry.startswith("100")}


def new_dependency(root, name, scope, git):
    """Include new dependencies hidden by later edits, even when the file is gone."""
    try:
        path = root / name
        texts = []
        if path.is_file() and path.resolve() == path:
            texts.append(path.read_text(encoding="utf-8"))
        local = name in scope.get("unstaged", ()) or name in scope.get("untracked", ())
        staged = name in scope.get("staged", ())
        if name in scope.get("committed", ()) and (staged or local):
            texts.append(snapshot(root, name, scope["head"], git))
        if staged and local:
            texts.append(snapshot(root, name, "", git))
        current = set().union(*(packages(name, s) for s in texts if s is not None))
        before = snapshot(root, name, scope["base"], git)
        return bool(current - (packages(name, before) if before is not None else set()))
    except (ImportError, ValueError, TypeError, AttributeError):
        # An unknown dependency change needs a deliberate review.
        return True


def assess(root, scope, git, *, explicit=None, preview=False):
    """Consider only decision records from this diff, including a previous turn's draft."""
    files = set(scope["files"])
    required = {name for name in files if POLICY.search(name)}
    for name in files:
        if Path(name).name in ("package.json", "pyproject.toml", "requirements.txt"):
            if preview or new_dependency(root, name, scope, git):
                required.add(name)
    records = {name for name in files if RECORD.fullmatch(name)}
    if not required and not records and explicit is None:
        return None
    changed = set().union(*(scope.get(key, ()) for key in
                            ("committed", "staged", "unstaged", "untracked")))
    candidates = {name for name in changed if RECORD.fullmatch(name)}
    if required:
        records |= candidates
    errors, gaps, checked = [], [], []
    if explicit is not None:
        if explicit not in candidates:
            errors.append("expected a changed docs/decisions/<id>.json")
        else:
            records.add(explicit)
    previous = []
    blobs = original_blobs(root, scope["base"], git, "docs/decisions") if records else set()
    for name in candidates:
        original = snapshot(root, name, scope["base"], git)
        if original:
            try:
                previous.append(json.loads(original))
            except (ValueError, RecursionError):
                pass  # Replacing a malformed legacy note must remain possible.
    for name in sorted(records):
        path = root / name
        if name != explicit and not path.exists() and not path.is_symlink():
            continue  # Retired records cannot satisfy a new choice.
        try:
            require(name in candidates and path.resolve() == path and path.is_file()
                    and path.stat().st_size <= 131072, "local decision file")
            data = json.loads(path.read_text(encoding="utf-8"))
            if data in previous or (blobs and git(root, "hash-object", "--no-filters", "--", name).strip() in blobs):
                require(name != explicit, "updated decision content")
                continue
            missing = validate(data)
            if name == explicit:
                require(files.intersection(data["covers"]), "covers for this change")
            required.difference_update(data["covers"])
            gaps.extend(f"{name} {group}" for group in missing)
            checked.append(name)
        except (ValueError, OSError, RuntimeError) as exc:
            errors.append(f"{name} — {exc}")
    if required:
        errors.append("add docs/decisions/<id>.json covering " + ", ".join(sorted(required)))
    return {
        "status": "incomplete" if errors else "limited" if gaps else "documented",
        "records": checked,
        "gaps": gaps,
        "errors": errors,
    }
