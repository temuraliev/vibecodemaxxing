"""Run one standard unittest in the disposable tree and report only its verdict."""

import ast
import importlib.util
import sys
import unittest
from pathlib import Path


def run(path, case, marker):
    cls, method = case.split(".")
    # Python silently overwrites earlier definitions. Fail closed on ambiguous names.
    tree = ast.parse(path.read_bytes())
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls]
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    if len(classes) != 1 or sum(isinstance(n, functions) and n.name == method
                                for n in classes[0].body) != 1:
        return "invalid"
    sys.path[:0] = [str(path.parent), str(Path.cwd()), str(Path.cwd() / "src")]
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    selected = getattr(module, cls)
    if (not issubclass(selected, unittest.TestCase) or not method.startswith("test")
            or selected.__module__ != spec.name or selected.__name__ != cls):
        return "invalid"
    test = selected(method)
    body = getattr(test, method).__code__
    if body.co_filename != str(path) or body.co_name != method:
        return "invalid"

    class Result(unittest.TestResult):
        observed = "invalid"

        def addSuccess(self, item):
            super().addSuccess(item)
            self.observed = "passed"

        def addFailure(self, item, err):
            _, exception, trace = err
            frames = []
            while trace:
                # Ignore unittest's own assertion helpers, but keep application frames.
                if "__unittest" not in trace.tb_frame.f_globals:
                    frames.append(trace.tb_frame.f_code)
                trace = trace.tb_next
            if (body in frames and frames[-1].co_filename == str(path)
                    and isinstance(exception, AssertionError)
                    and str(exception).split()[:1] == [marker]):
                self.observed = "assertion"
            super().addFailure(item, err)

    result = Result()
    unittest.TestSuite([test]).run(result)
    if (result.testsRun != 1 or result.errors or result.skipped or result.expectedFailures
            or result.unexpectedSuccesses or len(result.failures) != (result.observed == "assertion")):
        return "invalid"
    return result.observed


if __name__ == "__main__":
    state = run(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    Path(sys.argv[4]).write_text(state, encoding="ascii")
    sys.exit(0 if state == "passed" else 1)
