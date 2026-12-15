"""Independent acceptance rules for short histories, including pre-upgrade cards."""
import itertools
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/hooks"))
import completion


def check(subject, actions):
    """Also used as the offline oracle for tools/counterexamples.py."""
    row = dict(intent="fix", checks="pending", current="initial")
    eligible = False
    ui = False
    last = None
    for i, action in enumerate(actions):
        if action == "edit":
            row["current"] = str(i)
            eligible = False
        elif action == "ui":
            ui = True
            eligible = eligible and last == "both"
        elif action == "partial":
            # A filtered pass adds no evidence. It cannot certify a new version.
            subject.record_checks(row, dict(status="passed", checks=[dict(status="passed")]), False)
        else:
            assert action in {"both", "regression", "routine", "expired", "failed"}
            last = action
            eligible = action == "both" or (action == "regression" and not ui)
            status = {"expired": "skipped", "failed": "failed"}.get(action, "passed")
            result = dict(status=status, timed_out=action == "expired", checks=[dict(status=status)],
                          review=dict(ui=action == "both"))
            if action in ("both", "regression"):
                result["regression"] = dict(status="passed")
            subject.record_checks(row, result, True)
        if subject.has_full_check(row, ui) is not eligible:
            return False
    return True


class Readiness(unittest.TestCase):
    def test_histories(self):
        actions = "edit ui partial both regression routine expired failed".split()
        for size in range(5):
            for steps in itertools.product(actions, repeat=size):
                assert check(completion, steps), f"history {steps}"

    def test_proof_matrix(self):
        for intent, sticky, ui, proof, screen, checking, current, passed in itertools.product(
                ("feature", "fix"), (None, False, True), *[(False, True)] * 6):
            row = dict(intent=intent, checks="passed" if passed else "failed", current="b",
                       checked_version="b" if current else "a", checked_ui=screen,
                       checking="running" if checking else None, checked_regression=proof)
            if sticky is not None:
                row["regression_required"] = sticky
            expected = (passed and current and not checking and (not ui or screen)
                        and (proof or (intent != "fix" and not sticky)))
            assert completion.has_full_check(row, ui) is expected, f"proof-matrix {row}"
