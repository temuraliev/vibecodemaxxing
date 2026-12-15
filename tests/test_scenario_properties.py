"""Generated histories for the teaching fixture and the real report checker."""

import itertools
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class BookingProperties(unittest.TestCase):
    longMessage = False  # Put the named rule first in assertion messages.

    def test_histories(self):
        from example_booking import Desk

        # A slot, customer and request key identify a retry across either channel.
        actions = list(itertools.product(("web", "bot"), ("A", "B")))
        for length in range(1, 5):
            for history in itertools.product(actions, repeat=length):
                for capacity in (0, 1, 2):
                    desk = Desk(capacity)
                    calls = {"web": desk.web, "bot": desk.bot}
                    for step, (channel, client) in enumerate(history, start=1):
                        prefix = history[:step]
                        # Reference: the first N distinct requests win. No production helpers.
                        winners = list(dict.fromkeys(user for _, user in prefix))[:capacity]
                        expected = winners.index(client) + 1 if client in winners else None
                        result = calls[channel](client, "request-1")
                        self.assertEqual(
                            (result, desk.bookings, desk.charges, desk.remaining),
                            (expected, {(user, "request-1"): n for n, user in enumerate(winners, 1)},
                             winners, capacity - len(winners)),
                            f"reservation-rule capacity={capacity} history={prefix}",
                        )

    def test_lost_reply_and_replay_after_refusal(self):
        from example_booking import Desk

        desk = Desk(1)
        desk.web("A", "one")  # Caller never received the return value.
        number = desk.bookings[("A", "one")]
        self.assertIsNone(desk.bot("B", "one"))
        self.assertIsNone(desk.web("A", "two"))
        self.assertEqual(desk.bot("A", "one"), number)
        self.assertEqual((len(desk.bookings), desk.charges), (1, ["A"]))

    def test_two_callers_contend_for_one_seat(self):
        from example_booking import Desk

        desk = Desk(1)
        start = threading.Barrier(2, timeout=3)

        def request(book, client):
            start.wait()
            return book(client, "one")

        with ThreadPoolExecutor(max_workers=2) as pool:
            web = pool.submit(request, desk.web, "A")
            bot = pool.submit(request, desk.bot, "B")
            results = {"A": web.result(), "B": bot.result()}
        self.assertCountEqual(results.values(), [1, None])
        winner = next(user for user, number in results.items() if number == 1)
        self.assertEqual(desk.bookings, {(winner, "one"): 1})
        self.assertEqual((desk.remaining, desk.charges), (0, [winner]))


class ReportProperties(unittest.TestCase):
    longMessage = False

    def test_required_entries(self):
        hooks = Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/hooks"
        sys.path.insert(0, str(hooks))
        self.addCleanup(sys.path.remove, str(hooks))
        from scenarios import scenario_problem

        def case(name, kind):
            child = {"passed": "", "failed": "<failure/>", "skipped": "<skipped/>",
                     "duplicate": "", "missing": ""}[kind]
            count = {"duplicate": 2, "missing": 0}.get(kind, 1)
            return f'<testcase classname="Desk" name="{name}">{child}</testcase>' * count

        outcomes = ("passed", "failed", "skipped", "duplicate", "missing")
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "report.xml"
            for states in itertools.product(outcomes, repeat=2):
                wanted = dict(zip(("web", "bot"), states))
                rows = [case(name, state) for name, state in wanted.items()]
                for order in itertools.permutations([*rows, case("unrelated", "passed")]):
                    path.write_text("<testsuite>" + "".join(order) + "</testsuite>")
                    required = [dict(id="seat", entry=k, classname="Desk", name=k, status="pending")
                                for k in wanted]
                    problem = scenario_problem(path, required)
                    self.assertEqual({s["entry"]: s["status"] for s in required},
                                     wanted, f"entry-status {states}")
                    self.assertEqual(problem is None, states == ("passed", "passed"),
                                     f"report-verdict {states}")
