"""Run the harness's normal file list and emit JUnit for explicit fix verification."""

import os
import re
import sys
import unittest
from multiprocessing import Pool
from pathlib import Path
from xml.etree import ElementTree as ET


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.suite = ET.Element("testsuite")

    def case(self, test):
        classname, _, name = test.id().rpartition(".")
        module = sys.modules.get(type(test).__module__)
        file = getattr(module, "__file__", None)
        attrs = {"classname": classname, "name": name}
        if file:
            attrs["file"] = os.path.relpath(file, Path.cwd().parent)
        return ET.SubElement(self.suite, "testcase", attrs)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.case(test)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        # Keep traceback and assertion data in the console. Export only a short marker.
        marker = re.match(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}(?=\s|$)", str(err[1]))
        ET.SubElement(self.case(test), "failure", type=err[0].__name__,
                      message=marker[0] if marker else "")

    def addError(self, test, err):
        super().addError(test, err)
        ET.SubElement(self.case(test), "error")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        ET.SubElement(self.case(test), "skipped")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        ET.SubElement(self.case(test), "skipped")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        ET.SubElement(self.case(test), "error")


def run_file(path):
    sys.path[0] = os.getcwd()
    runner = unittest.TextTestRunner(verbosity=2, resultclass=RecordedResult)
    result = unittest.main(module=None, argv=["unittest", path], testRunner=runner, exit=False).result
    # Failed subtests count against the suite even if they have no standalone identity.
    # Match unittest's "no tests ran" exit, including when a sibling file passed.
    empty = not (result.testsRun or result.skipped)
    result.suite.set("errors", str(len(result.errors) + len(result.unexpectedSuccesses) + int(empty)))
    result.suite.set("failures", str(len(result.failures)))
    return result.suite, result.wasSuccessful() and not empty


if __name__ == "__main__":
    report = Path(os.environ.pop("VIBECODE_JUNIT"))
    files = [os.fsdecode(p) for p in sys.stdin.buffer.read().split(b"\0") if p]
    root = ET.Element("testsuites")
    ok = bool(files)
    with Pool(processes=7, maxtasksperchild=1) as workers:
        for suite, passed in workers.imap(run_file, files):
            root.append(suite)
            ok &= passed
    with report.open("xb") as stream:
        ET.ElementTree(root).write(stream, encoding="utf-8", xml_declaration=True)
    sys.exit(0 if ok else 1)
