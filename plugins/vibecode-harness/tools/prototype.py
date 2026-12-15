"""Run one declared action on a self-contained prototype, without a project runner."""
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect
import scenarios
from collected import VIEWPORTS, require, sha


def check_browser():
    """Prove that the actual collector can see an offline click and tap. No project inputs."""
    html = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
    <button id="check" onclick="document.querySelector('#result').textContent='Ready'">Test</button>
    <output id="result">Waiting</output>"""
    step = dict(screen="probe", action="click", page="probe.html", click="#check",
                result="#result", expected="Ready", html=html)
    with tempfile.TemporaryDirectory(prefix="vibe-probe-") as directory:
        results = collect.run_browser([step], None, Path(directory))
        devices = [item["device"] for item in results]
        require(devices == list(VIEWPORTS), "incomplete readiness probe")
        return dict(status="passed", devices=devices)


def observe(root, page, test):
    require(test == page + ".ui-test.json", "expected the declared action file")
    collect.reviewed_path(root, Path(test))
    raw = scenarios.read_local(root / test, 8192)
    action = json.loads(raw, object_pairs_hook=scenarios.unique_keys)
    scenarios.fields(action, "click", "result", "expected")
    for key in ("click", "result"):
        require(re.fullmatch(r"#[a-zA-Z][a-zA-Z0-9_-]{0,127}", scenarios.text(action[key])),
                "expected an element ID for " + key)
    step = dict(screen="prototype", page=page, action="click", **action)
    require(not Path(tempfile.gettempdir()).resolve().is_relative_to(root), "keep screenshots outside Git")
    directory = Path(tempfile.mkdtemp(prefix="vibe-prototype-"))
    try:
        results = collect.collect_browser(root, [step], None, directory)
        # Bind the actual in-memory inputs, including a temporary edit reverted during the run.
        return dict(page=sha(step["html"].encode()), test=sha(raw.encode()),
                    shots={item["device"]: str(directory / item["shot"]) for item in results})
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


if __name__ == "__main__":
    probe = sys.argv[1:] == ["--check-browser"]
    try:
        require(probe or (len(sys.argv) == 3 and sys.argv[1] != "--check-browser"),
                "expected --check-browser or a prototype and its action file")
        print(json.dumps(check_browser() if probe else observe(Path.cwd(), *sys.argv[1:])))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(json.dumps({"status": "unavailable" if probe else "incomplete", "error": str(exc)[:320]}))
        raise SystemExit(2)
