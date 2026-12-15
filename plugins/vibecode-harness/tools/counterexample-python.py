"""Internal worker. One trusted, synchronous property on synthetic inputs."""

import importlib.util
import json
import sys
from pathlib import Path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    source, oracle, history, report = sys.argv[1:]
    sys.path[:0] = [str(Path(source).parent), str(Path(oracle).parent), str(Path.cwd())]
    subject = load("_probe_target", source)
    check = load("_probe_oracle", oracle).check
    value = check(subject, json.loads(history))
    if type(value) is not bool:
        raise TypeError("check must return a boolean")
    with open(report, "x", encoding="ascii") as output:
        output.write("passed" if value else "assertion")
