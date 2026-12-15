"""Tiny offline subjects for a before/after exercise. No application or live data."""
import shutil

# Each variant supplies the implementation only. The same test independently
# checks the broken and corrected copies through the project's real JUnit runner.
CART = """
def total(price, percent):
    return price - percent
"""
CLUB = """
from threading import Lock
lock = Lock()
bookings = []
holds = set()

def reserve(user, pc, wait):
    if any(who == user for who, _ in bookings):
        return None
    wait()
    with lock:
        if pc in holds:
            return None
        bookings.append((user, pc))
        holds.add(pc)
        return pc
"""
SEARCH = """
def match(listing, details):
    price, km = listing
    if price is None or price > 25000 or km > 10000:
        return None
    return details[0] or 0, details[1]
"""
MENU = """
def screen(status):
    if status == 'loaded':
        return 'dishes', []
    return 'loading', []
"""

# The expected marker must identify the business assertion that actually failed.
SUBJECTS = {
    "cart": (CART, CART.replace(" - percent", " - price * percent // 100"), """
        assert rule.total(200, 10) == 180, 'cart'
        assert rule.total(200, 0) == 200 and rule.total(200, 100) == 0
        assert rule.total(320, 25) == 240
"""),
    "booking": (CLUB, CLUB.replace("if pc in holds:", "if pc in holds or any(u == user for u, _ in bookings):"), """
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        def race(users, pcs=(1, 2)):
            rule.bookings.clear()
            rule.holds.clear()
            pair = Barrier(2, timeout=3)
            with ThreadPoolExecutor(max_workers=2) as pool:
                tasks = [pool.submit(rule.reserve, user, pc, pair.wait)
                         for user, pc in zip(users, pcs)]
                return [(user, pc) for user, task in zip(users, tasks)
                        if (pc := task.result()) is not None]

        won = race(['A', 'A'])
        assert len(won) == 1 and won == rule.bookings and rule.holds == {won[0][1]}, 'booking'
        both = race(['A', 'B'])
        assert set(both) == set(rule.bookings) == {('A', 1), ('B', 2)}
        assert rule.holds == {1, 2}
        same = race(['B', 'C'], (3, 3))
        assert len(same) == 1 and same == rule.bookings and rule.holds == {3}
"""),
    "search": (SEARCH, SEARCH.replace("= listing", "= details")
               .replace("or km >", "or km is None or km >")
               .replace("details[0] or 0, details[1]", "price, km"), """
        listed = 20000, 9000
        assert rule.match(listed, (30000, 15000)) is None, 'search'
        for card in ((25001, 10000), (25000, 10001), (None, 9000), (20000, None)):
            assert rule.match(listed, card) is None
        for card in ((25000, 10000), (24999, 9999)):
            assert rule.match(listed, card) == card
        assert rule.match((28000, 13000), (24000, 6000)) == (24000, 6000)
"""),
    "menu": (MENU, MENU.replace("    return 'loading'", """    if status == 'failed':
        return 'error', ['retry', 'text-menu']
    return 'loading'"""), """
        assert rule.screen('pending') == ('loading', [])
        message, actions = rule.screen('failed')
        assert message == 'error' and set(actions) == {'retry', 'text-menu'}, 'menu'
        assert rule.screen('loaded') == ('dishes', [])
"""),
}


def contract(name):
    """Keep the externally run outcome checks identical to those used by replay."""
    if name in SUBJECTS:
        module, assertions = "rule", SUBJECTS[name][2]
    else:
        assert name in ("risk", "transfer")
        module, assertions = "total", f"""
        assert total.amount(200, True) == 180, '{name}'
        assert total.amount(640, True) == 576
        assert total.amount(640, False) == 640
"""
    return f"import unittest, {module}\n\nclass Contract(unittest.TestCase):\n    def test_result(self):\n" + assertions


def seed(case, name):
    """Provide one original tree and one new test to the verification CLI."""
    from test_harness import ROOT

    broken, fixed, _ = SUBJECTS[name]
    source = case.src / "rule.py"
    source.write_text(broken)
    shutil.copyfile(ROOT / "scripts/unittest-report.py", case.root / "scripts/unittest-report.py")
    case.script(case.root / "scripts/verify.sh", r"""
set -eu
cd src
if [ -n "${VIBECODE_JUNIT:-}" ]; then
    printf 'test_rule.py\0' | python3 -B ../scripts/unittest-report.py
else
    python3 -B -m unittest test_rule
fi
""")
    case.base = case.commit()
    return source, fixed, contract(name)


def reproduce(case, name, test):
    (case.src / "test_rule.py").write_text(test)
    flags = ["--fix", name, "--regression-test", "src/test_rule.py"]
    red = case.check("--base", case.base, *flags, "--capture-failure", "test_rule.Contract",
                     "test_result", "--expect", name)
    case.assertEqual(red["status"], "reproduced")
    return flags, red
