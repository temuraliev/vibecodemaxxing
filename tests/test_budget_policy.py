"""Check the stop threshold and the adjacent allowed case without any runtime."""
from itertools import product
from pathlib import Path
import sys
import unittest


def check(module, steps):
    # A repeat is a replay of a receipt, not another completed attempt.
    results = [s for s in steps if s != "repeat"]
    budget = 4
    expected = None
    if "XX" in "".join("Y" if s == "completed" else "X" for s in results):
        expected = "no_progress"
    elif len(results) >= budget:
        expected = "budget"
    balance = module.balance(budget, results, 0)
    return (balance["pause"] == expected and balance["used"] == len(results)
            and balance["remaining"] == max(0, budget - len(results)))


class BudgetPolicy(unittest.TestCase):
    def test_limit_is_inclusive_and_stall_survives_late_success(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/tools"))
        import budget
        for n in range(7):
            for steps in product(("completed", "failed", "cancelled"), repeat=n):
                assert check(budget, steps), "budget-boundary " + repr(steps)
        self.assertIsNone(budget.balance(4, ["completed"] * 2, 1)["pause"])
        self.assertEqual(budget.balance(4, ["completed"] * 2, 2)["pause"], "budget")
