"""Read the latest locally collected runs. No test or browser execution in a hook."""

import hashlib
import json
import os
import re
import struct
from pathlib import Path

DIGEST = re.compile(r"[0-9a-f]{64}")
VIEWPORTS = {"mobile": (390, 844), "desktop": (1280, 800)}
CONTROLS = {"baseline": "passed", "mutant": "assertion", "control": "passed"}


def require(ok, message):
    if not ok:
        raise ValueError("Evidence: " + message)


def browser_timeout(actions=1):
    """Total budget for an explicitly requested collection. Stop never calls this."""
    seconds = os.environ.get("VIBECODE_BROWSER_TIMEOUT", "")
    if not seconds:
        return 20 + 20 * actions
    require(re.fullmatch(r"[1-9][0-9]{0,2}", seconds) and int(seconds) <= 300,
            "VIBECODE_BROWSER_TIMEOUT must be 1..300 seconds")
    return int(seconds)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def folder(root, run):
    from quality import location

    ledger = location(root).absolute()
    require(digest(run), "invalid collection ID")
    path = ledger.with_name(ledger.name + ".evidence") / run
    require(not path.is_relative_to(root) and path.resolve() == path, "use a private directory outside the project")
    return path


def validate_index(index, identifier):
    require(isinstance(index, dict), "invalid collection index")
    for task, slot in index.items():
        require(identifier(task) and isinstance(slot, dict)
                and set(slot) == {"review", "run", "sha256", "target", "ui"}
                and identifier(slot["review"]) and digest(slot["run"])
                and (slot["sha256"] is None or digest(slot["sha256"]))
                and isinstance(slot["target"], dict) and type(slot["ui"]) is bool, "invalid collection")


def file_bytes(path, limit):
    require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
            "missing or linked material")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "oversized material")
    return raw


def check_screen(directory, entry):
    # The collector decoded the full PNG. At admission recheck the exact bytes and dimensions.
    name = entry["shot"]
    require(isinstance(name, str) and re.fullmatch(r"[a-z0-9-]+\.png", name), "invalid image name")
    raw = file_bytes(directory / name, 12 * 1024**2)
    require(sha(raw) == entry["sha256"] and raw.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
            and len(raw) >= 33 and struct.unpack(">II", raw[16:24]) == VIEWPORTS.get(entry["device"]),
            "screenshot changed or wrong viewport")
    require(entry["expected"] == entry["observed"] and entry["before"] != entry["observed"]
            and entry["observed"].strip(), "no observed UI change")
    # Keep potentially sensitive visible text out of the metrics ledger.
    return {**{k: entry[k] for k in ("shot", "screen", "device", "action", "sha256")},
            **{k: sha(entry[k].encode()) for k in ("expected", "observed")}}


def results(root, state, row):
    slot = state.get("captures", {}).get(row["task"])
    if not slot or (slot["target"] != row["target"] and slot["review"] != row["id"]):
        require("capture_sha256" not in row, "missing collection for this review")
        return {}, []
    require(slot["review"] == row["id"] and slot["target"] == row["target"] and slot["sha256"],
            "need a complete collection for this review")
    require(row.get("capture_sha256") == slot["sha256"], "reviewer must confirm this exact collection")
    directory = folder(root, slot["run"])
    raw = file_bytes(directory / "manifest.json", 1024 * 1024)
    require(sha(raw) == slot["sha256"], "collection changed")
    report = json.loads(raw)
    require(report["run"] == slot["run"] and digest(report["plan_sha256"])
            and report["review"] == {k: row[k] for k in ("id", "task", "target", "previous", "returns")},
            "different review, history or revision")
    tests = {}
    for key, check in report["tests"].items():
        require(check["status"] == "detected" and check["runs"] == CONTROLS
                and all(digest(check[k]) for k in ("source_sha256", "mutant_sha256", "test_sha256"))
                and check["source_sha256"] != check["mutant_sha256"], "incomplete controls for " + key)
        # Each run ID resolves to an immutable manifest, test group and named trial.
        ref = (slot["sha256"] + ":" + key).encode()
        tests[key] = dict(status="verified", caught=sha(ref + b":mutant"), passed=sha(ref + b":control"))
    ui = [check_screen(directory, case) for case in report["ui"]]
    require(bool(ui) == slot["ui"], "missing browser run")
    return tests, ui


def bind(root, state, row, *, missing=None):
    """Fill the empty evidence fields at import. Revalidate them at both decision points."""
    if row["verdict"] != "ready":
        return
    require(isinstance(row["tests"], dict) and isinstance(row["ui"], list), "invalid evidence fields")
    declared = {}
    for key, entry in row["tests"].items():
        require(isinstance(entry, dict), "invalid test result")
        if entry.get("status") == "retired":
            require(key in row["test_changes"], "unexpected retirement")
            path = root / key.rsplit(":", 1)[0]
            require(not path.exists() and not path.is_symlink(), "cannot retire a live test file")
        else:
            declared[key] = entry
    tests, ui = results(root, state, row)
    if missing is not None:
        if "tests" in missing or (row["tests"] and not declared):
            declared = tests
        if "ui" in missing:
            row["ui"] = ui
        row["ui_required"] |= bool(ui)
    require(declared == tests and row["ui"] == ui, "use the actual collected controls and actions")
    if missing is not None:
        row["tests"].update(tests)
