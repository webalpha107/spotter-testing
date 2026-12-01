import math
import random

from django.test import SimpleTestCase

from routes.services.errors import InfeasibleRouteError
from routes.services.optimizer import Candidate, plan_fuel_stops

RANGE, MPG = 500.0, 10.0


def greedy_reference(total, stops, start_gallons):
    """Independent oracle: classic provably-optimal greedy (no stop penalty)."""
    cap = RANGE / MPG
    stops = sorted(stops, key=lambda c: c.mile) + [Candidate(total, -math.inf)]
    pos, price, fuel, i, cost = 0.0, math.inf, start_gallons, 0, 0.0
    while pos < total:
        reach = pos + (cap if math.isfinite(price) else fuel) * MPG + 1e-9
        cheaper = cheapest = None
        for j in range(i, len(stops)):
            if stops[j].mile > reach:
                break
            if stops[j].price < price:
                cheaper = j
                break
            if cheapest is None or stops[j].price < stops[cheapest].price:
                cheapest = j
        if cheaper is not None:
            t = cheaper
            buy = max(0.0, (stops[t].mile - pos) / MPG - fuel)
        elif cheapest is not None:
            t, buy = cheapest, cap - fuel
        else:
            return None
        cost += buy * price if buy > 0 else 0.0
        fuel += buy - (stops[t].mile - pos) / MPG
        pos, price, i = stops[t].mile, stops[t].price, t + 1
    return cost


class OptimizerTests(SimpleTestCase):
    def plan(self, total, stops, **kw):
        return plan_fuel_stops(total, stops, range_miles=RANGE, mpg=MPG, **kw)

    def test_short_trip_needs_no_fuel(self):
        plan = self.plan(300, [Candidate(100, 3.0)])
        self.assertEqual(plan.purchases, [])
        self.assertEqual(plan.total_cost, 0)

    def test_buys_only_what_is_needed_at_the_cheap_station(self):
        # 700 mi trip, full tank (500 mi): must buy 200 mi worth = 20 gal.
        plan = self.plan(700, [Candidate(300, 4.0), Candidate(400, 3.0)])
        self.assertEqual(len(plan.purchases), 1)
        self.assertEqual(plan.purchases[0].candidate.price, 3.0)
        self.assertAlmostEqual(plan.purchases[0].gallons, 20.0)
        self.assertAlmostEqual(plan.total_cost, 60.0)

    def test_fills_up_before_expensive_stretch(self):
        # Cheap at mile 100, expensive at mile 500; destination at 1000.
        plan = self.plan(1000, [Candidate(100, 3.0), Candidate(500, 5.0)], start_gallons=10)
        cheap = plan.purchases[0]
        self.assertEqual(cheap.candidate.mile, 100)
        self.assertAlmostEqual(cheap.gallons, 50.0)  # arrives empty, fills to 50
        self.assertAlmostEqual(plan.purchases[1].gallons, 40.0)  # 900 mi left after 500 mi tank
        self.assertAlmostEqual(plan.total_cost, 50 * 3.0 + 40 * 5.0)

    def test_infeasible_gap_raises(self):
        with self.assertRaises(InfeasibleRouteError):
            self.plan(1200, [Candidate(300, 3.0)])  # 900 mi gap after the only station

    def test_empty_start_without_station_raises(self):
        with self.assertRaises(InfeasibleRouteError):
            self.plan(100, [Candidate(50, 3.0)], start_gallons=0)

    def test_stop_penalty_removes_micro_top_ups(self):
        stops = [Candidate(400, 3.10), Candidate(450, 3.05), Candidate(480, 3.00)]
        free = self.plan(900, stops, stop_penalty=0)
        penalised = self.plan(900, stops, stop_penalty=5)
        self.assertLessEqual(len(penalised.purchases), len(free.purchases))
        self.assertEqual(len(penalised.purchases), 1)
        self.assertLess(penalised.total_cost - free.total_cost, 5)

    def test_matches_greedy_oracle_on_random_routes(self):
        rng = random.Random(42)
        checked = 0
        for _ in range(300):
            total = rng.choice([450, 900, 1500, 2800]) + rng.randint(0, 200) * 0.5
            n = rng.randint(3, 60)
            stops = [Candidate(rng.randint(1, int(total * 2) - 1) * 0.5, round(rng.uniform(2.7, 4.6), 3))
                     for _ in range(n)]
            start = rng.choice([None, 0.0, 12.5, 37.0])
            expected = greedy_reference(total, stops, 50.0 if start is None else start)
            if expected is None:
                with self.assertRaises(InfeasibleRouteError):
                    self.plan(total, stops, start_gallons=start)
                continue
            plan = self.plan(total, stops, start_gallons=start, stop_penalty=0)
            self.assertAlmostEqual(plan.total_cost, expected, delta=0.01)
            self._assert_plan_is_drivable(plan, total, 50.0 if start is None else start)
            checked += 1
        self.assertGreater(checked, 100)

    def _assert_plan_is_drivable(self, plan, total, start):
        fuel, pos = start, 0.0
        for p in plan.purchases:
            self.assertGreater(p.gallons, 0.01)
            fuel -= (p.candidate.mile - pos) / MPG
            self.assertGreaterEqual(fuel, -1e-6)
            self.assertAlmostEqual(fuel, p.fuel_on_arrival, places=6)
            fuel += p.gallons
            self.assertLessEqual(fuel, 50 + 1e-6)
            pos = p.candidate.mile
        self.assertGreaterEqual(fuel - (total - pos) / MPG, -0.06)  # within one 0.5-mi unit
