"""Resolve workflow obligations for one review target, independent of the calling session."""
import hashlib
import json
import re

import completion
import review_scope
from review_evidence import paths as review_paths, require
from verification import diff_base, git

TASK = r"wf-[0-9a-f]{16}"


class BindingConflict(ValueError):
    """The selected card does not cover the requirements of another task."""

    def __init__(self, task):
        self.task = task
        super().__init__("Review: Use the workflow review task " + task)


def file_version(name, entry):
    value = [name, entry]
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def stored_changes(root, *revisions):
    """Read the recorded side of a diff, including deletions, in one Git call."""
    raw = git(root, "diff", "--no-ext-diff", "--no-renames", "--raw", "--no-abbrev", "-z",
              *revisions, "--")
    fields = raw.rstrip("\0").split("\0") if raw else []
    result = {}
    for meta, name in zip(fields[::2], fields[1::2], strict=True):
        _, mode, _, oid, status = meta.split()
        require(status in {"A", "M", "T", "D"} and mode in {"100644", "100755", "120000", "000000"},
                "Resolve the file's Git layers before reviewing")
        result[name] = None if status == "D" else [mode, oid]
    return result


def versions(root, scope, names, *, all_layers):
    """Observe every changed layer. For approval, use just the effective change."""
    names = set(names)
    if not names:
        return
    fmt = git(root, "rev-parse", "--show-object-format").strip()
    require(fmt in {"sha1", "sha256"}, "Unsupported Git object format")
    layers = []
    for key in ("committed", "staged"):
        if not names.isdisjoint(scope[key]):
            args = ("--cached",) if key == "staged" else (diff_base(root, scope["base"]), scope["head"])
            entries = stored_changes(root, *args)
            require(entries.keys() == set(scope[key]), "Git changed during the workflow check")
            layers.append(entries)
    local = names.intersection(scope["unstaged"] + scope["untracked"])
    for name in names:
        entries = [layer[name] for layer in layers if name in layer]
        if not all_layers:
            entries = [] if name in local else entries[-1:]
        # A tracked file can have different bytes or modes on disk after
        # normalization. A deletion stays a deletion even with an ignored copy.
        if name in local or entries[-1] is not None:
            working = review_scope.local_digest(root, name, blob_format=fmt)
            if working is not None or name in local:
                entries.append(working)
        yield name, {file_version(name, item) for item in entries}


def contents(root, scope):
    """Keep only fingerprints, so an unchanged subset of inherited drafts is still inherited."""
    paths = dict(zip(scope["files"], review_paths(scope)))
    return {paths[name]: sorted(values) for name, values in versions(root, scope, paths, all_layers=True)}


def own_paths(root, row, scope, *, all_layers=False):
    inherited = row.get("inherited") or {}
    require(isinstance(inherited, dict), "Reconcile the workflow's starting files")
    paths = dict(zip(scope["files"], review_paths(scope)))
    if not all_layers and scope["committed"] and (scope["staged"] or scope["unstaged"]):
        # A local edit can undo the entire committed change before the review.
        changed = git(root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z",
                      diff_base(root, scope["base"]), "--")
        net = set(changed.split("\0")) | set(scope["untracked"])
        paths = {name: key for name, key in paths.items() if name in net}
    own = set(paths.values()).difference(inherited)
    compare = [name for name, key in paths.items() if key in inherited]
    if compare:
        for name, values in versions(root, scope, compare, all_layers=all_layers):
            # Remember any new layer, even under an old draft. The final change
            # must be new in both its stored and on-disk representations.
            previous = inherited[paths[name]]
            changed = not values.issubset(previous) if all_layers else values.isdisjoint(previous)
            if changed:
                own.add(paths[name])
    return own


def same_tree(left, right):
    return all(left[k] == right[k] for k in ("head", "snapshot"))


def observe(root, row, scope, actual):
    """Remember work seen between reviews without advancing the transfer checkpoint."""
    seen = row.get("observed")
    if (row.get("closed") or same_tree(row["origin"], actual) or (seen and same_tree(seen, actual))):
        return
    paths = own_paths(root, row, scope, all_layers=True)
    if paths:
        if seen:
            paths.update(seen["paths"])
        row["observed"] = dict(head=actual["head"], snapshot=actual["snapshot"], paths=sorted(paths))


def separate_branch(root, origin, branch, scope, seen):
    """A branch tip alone can't show which uncommitted changes travelled with the checkout."""
    base, head = origin["head"], scope["head"]
    if (not seen or branch == origin["branch"] or base in ("EMPTY", head) or head == "EMPTY"
            or scope["base"] != base or not scope["files"]):
        return False
    ref = "refs/heads/" + origin["branch"]
    tip = git(root, "rev-parse", "--revs-only", "--end-of-options", ref).strip()
    if not tip or tip != seen["head"] or tip in (base, head) or git(root, "merge-base", tip, head).strip() != base:
        return False
    changed = git(root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, tip, "--")
    return bool(changed) and set(changed.rstrip("\0").split("\0")).isdisjoint(scope["files"])


def related_cards(root, branch, tasks, reviews, scope, version):
    """A branch switch or interrupted turn doesn't separate changes in a shared tree."""
    touched = set(review_paths(scope))
    for candidate in tasks.values():
        if completion.changed(candidate) and same_tree(candidate["current"], version):
            yield candidate
            continue
        origin = candidate["origin"]
        if candidate.get("closed"):
            continue
        seen = candidate.get("observed")
        journal = candidate.get("journal", candidate["task"])
        # Pre-upgrade journals may contain an empty or inherited first review.
        prior = [r for r in reviews if r["task"] == journal and r["paths"] and not same_tree(origin, r["target"])]
        # A temporary restore can leave the transfer checkpoint untouched.
        # Keep both the observed and the reviewed paths even on a paused card.
        if ((seen and not touched.isdisjoint(seen["paths"]))
                or any(not touched.isdisjoint(r["paths"]) for r in prior)):
            yield candidate
            continue
        if candidate.get("paused_unmodified") or same_tree(origin, version) or (prior and touched):
            continue
        if not separate_branch(root, origin, branch, scope, seen):
            yield candidate


def check_binding(root, name, row, tasks, state, scope, version, action):
    """A second label or card must not select weaker conditions for the same work."""
    reviews = state.get("reviews", [])
    known = [r for r in reviews if "requirements" in r and r["target"] == version]
    branch = review_scope.branch(root, scope["head"], git) if tasks else None
    if row:
        require(version["base"] == row["origin"]["base"], "Use the original workflow base")
        require(not row.get("closed") or version == completion.target(row), "Closed workflow has another version")
        available = set(completion.workflow_flags(row, state, version=version))
    else:
        if re.fullmatch(TASK, name):
            require(action != "accept" and any(r["task"] == name for r in known),
                    "Use the original checkout for each new workflow version and for acceptance")
        require(not known or action != "accept", "Record acceptance with the checked workflow in its original checkout")
        available = {flag for r in known for flag in r["requirements"]}
    for candidate in related_cards(root, branch, tasks, reviews, scope, version):
        if row and candidate["task"] == row["task"]:
            continue
        if not row and not known and action == "import" and "journal" not in candidate:
            # Supply the old card's rules now. Only link-review can bind the label.
            require(version["base"] == candidate["origin"]["base"], "Use the original workflow base")
            row = candidate
            available = set(completion.workflow_flags(row, state, version=version))
            continue
        if not (row or known) or not available.issuperset(completion.workflow_flags(candidate, state, version=version)):
            raise BindingConflict(candidate.get("journal", candidate["task"]))
    if row and action == "import":
        require(branch == row["origin"]["branch"], "Use the original workflow branch")
        require(not same_tree(row["origin"], version) and own_paths(root, row, scope),
                "The workflow needs a change to its starting files or a new file")
    return row
