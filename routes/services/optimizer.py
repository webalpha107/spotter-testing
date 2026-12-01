"""Minimum-cost refuelling plan along a fixed route.

Dynamic programme over (stop, fuel level). Fuel is tracked in units of
``step_miles`` of range (0.5 mi = 0.05 gal at 10 mpg); because station mile
markers come from the route resampled at the same step, distances between
stops are whole units and the DP is exact, not an approximation.

Objective:  sum(gallons_i * price_i)  +  stop_penalty * number_of_stops

With ``stop_penalty = 0`` this is the pure cheapest plan (identical to the
classic greedy "fill or buy just enough" solution). A small penalty (default
$5, roughly the value of ~10 minutes of a driver's time) stops the optimizer
from recommending pointless 0.3-gallon top-ups that save a few cents, while
barely moving the total fuel cost.

Each stop is processed with O(levels) vectorized NumPy work, so a 3,000-mile
route with ~350 candidate stations solves in a few milliseconds.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .errors import InfeasibleRouteError


@dataclass(frozen=True)
class Candidate:
    mile: float
    price: float
    ref: object = None  # opaque payload (e.g. the matched station)


@dataclass(frozen=True)
class Purchase:
    candidate: Candidate
    gallons: float
    fuel_on_arrival: float

    @property
    def cost(self) -> float:
        return self.gallons * self.candidate.price


@dataclass(frozen=True)
class FuelPlan:
    purchases: list[Purchase]
    total_gallons_purchased: float
    total_cost: float


def plan_fuel_stops(
    total_miles: float,
    candidates: Sequence[Candidate],
    *,
    range_miles: float,
    mpg: float,
    start_gallons: float | None = None,
    stop_penalty: float = 0.0,
    step_miles: float = 0.5,
) -> FuelPlan:
    capacity_gal = range_miles / mpg
    start_gal = capacity_gal if start_gallons is None else min(max(start_gallons, 0.0), capacity_gal)

    cap = int(round(range_miles / step_miles))
    levels = np.arange(cap + 1)
    gal_per_unit = step_miles / mpg
    start_units = int(math.floor(start_gal / gal_per_unit + 1e-9))
    dest_pos = int(math.ceil(total_miles / step_miles - 1e-9))

    # One candidate per position (the cheapest), strictly before the destination.
    best_at: dict[int, Candidate] = {}
    for c in candidates:
        pos = int(round(c.mile / step_miles))
        if 0 <= pos < dest_pos and (pos not in best_at or c.price < best_at[pos].price):
            best_at[pos] = c
    stops = sorted(best_at.items())

    # cost[f] = min cost to be at the current point holding f units of fuel.
    cost = np.full(cap + 1, np.inf)
    cost[start_units] = 0.0
    position = 0
    decisions: list[tuple[int, Candidate, np.ndarray, np.ndarray]] = []

    for pos, cand in stops:
        cost = _drive(cost, pos - position)
        if not np.isfinite(cost).any():
            raise _gap_error(position * step_miles, pos * step_miles, range_miles)
        unit_price = cand.price * gal_per_unit
        # Buy up to level g from arrival level f <= g: cost[f] + (g - f) * unit_price.
        shifted = cost - levels * unit_price
        running_min = np.minimum.accumulate(shifted)
        from_level = np.maximum.accumulate(np.where(shifted <= running_min, levels, 0))
        buy_cost = running_min + levels * unit_price + stop_penalty
        # Strictly better (beyond float noise) and an actual purchase, never a 0-gallon "stop".
        stopped = (buy_cost < cost - 1e-9) & (from_level < levels)
        cost = np.where(stopped, buy_cost, cost)
        decisions.append((pos - position, cand, stopped, from_level))
        position = pos

    cost = _drive(cost, dest_pos - position)
    if not np.isfinite(cost).any():
        raise _gap_error(position * step_miles, total_miles, range_miles)

    # Backtrack from the cheapest arrival state (ties -> least fuel left over).
    level = int(np.argmin(cost))
    level_after = level + (dest_pos - position)  # fuel when leaving the last point
    purchases: list[Purchase] = []
    for distance, cand, stopped, from_level in reversed(decisions):
        if stopped[level_after]:
            arrival = int(from_level[level_after])
            purchases.append(Purchase(cand, (level_after - arrival) * gal_per_unit, arrival * gal_per_unit))
        else:
            arrival = level_after
        level_after = arrival + distance
    purchases.reverse()

    total_gallons = sum(p.gallons for p in purchases)
    return FuelPlan(purchases, total_gallons, sum(p.cost for p in purchases))


def _drive(cost: np.ndarray, distance: int) -> np.ndarray:
    """Consume ``distance`` units: new[f] = old[f + distance]."""
    if distance <= 0:
        return cost
    out = np.full_like(cost, np.inf)
    if distance < cost.size:
        out[: cost.size - distance] = cost[distance:]
    return out


def _gap_error(from_mile: float, to_mile: float, range_miles: float) -> InfeasibleRouteError:
    return InfeasibleRouteError(
        f"No reachable fuel station between mile {from_mile:.0f} and mile {to_mile:.0f} "
        f"with a {range_miles:.0f}-mile range (try a wider corridor_miles or more start fuel)."
    )
