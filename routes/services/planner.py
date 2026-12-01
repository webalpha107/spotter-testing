"""Orchestrates geocoding -> routing (1 external call) -> station matching -> optimization."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
from django.conf import settings

from . import geocoding, osrm, station_index
from .optimizer import Candidate, plan_fuel_stops


@dataclass(frozen=True)
class PlanRequest:
    start: str
    finish: str
    start_fuel_gallons: float | None = None  # None = full tank
    corridor_miles: float | None = None
    stop_penalty: float | None = None
    include_geometry: bool = True


def plan_trip(req: PlanRequest) -> dict:
    cfg = settings.FUEL_PLANNER
    t0 = time.perf_counter()
    range_miles, mpg = cfg["VEHICLE_RANGE_MILES"], cfg["VEHICLE_MPG"]
    corridor = req.corridor_miles or cfg["STATION_CORRIDOR_MILES"]
    stop_penalty = cfg["STOP_PENALTY_USD"] if req.stop_penalty is None else req.stop_penalty

    start = geocoding.resolve(req.start)
    finish = geocoding.resolve(req.finish)
    route = osrm.fetch_route((start.lat, start.lon), (finish.lat, finish.lon))
    t_route = time.perf_counter()

    on_route = station_index.get_index().stations_along(route.coordinates, corridor)
    candidates = [Candidate(s.mile, s.station.price, s) for s in on_route]
    plan = plan_fuel_stops(
        route.distance_miles, candidates, range_miles=range_miles, mpg=mpg,
        start_gallons=req.start_fuel_gallons, stop_penalty=stop_penalty,
        step_miles=station_index.RESAMPLE_STEP_MILES,
    )
    t_done = time.perf_counter()

    capacity = range_miles / mpg
    start_gallons = capacity if req.start_fuel_gallons is None else min(req.start_fuel_gallons, capacity)
    gallons_used = route.distance_miles / mpg
    stops = []
    for n, purchase in enumerate(plan.purchases, start=1):
        rs = purchase.candidate.ref
        st = rs.station
        stops.append({
            "stop_number": n,
            "opis_id": st.opis_id,
            "name": st.name,
            "address": st.address,
            "city": st.city,
            "state": st.state,
            "lat": st.lat,
            "lon": st.lon,
            "price_per_gallon": round(st.price, 4),
            "mile_marker": round(rs.mile, 1),
            "distance_from_route_miles": round(rs.offset_miles, 1),
            "fuel_on_arrival_gallons": round(purchase.fuel_on_arrival, 2),
            "gallons_purchased": round(purchase.gallons, 2),
            "cost": round(purchase.cost, 2),
        })

    result = {
        "start": start.as_dict(),
        "finish": finish.as_dict(),
        "route": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_seconds / 3600, 2),
        },
        "vehicle": {
            "range_miles": range_miles,
            "mpg": mpg,
            "tank_capacity_gallons": capacity,
            "start_fuel_gallons": round(start_gallons, 2),
        },
        "optimizer": {"stop_penalty_usd": stop_penalty, "corridor_miles": corridor},
        "fuel_summary": {
            "total_fuel_cost": round(plan.total_cost, 2),
            "total_gallons_purchased": round(plan.total_gallons_purchased, 2),
            "total_gallons_used": round(gallons_used, 2),
            "number_of_stops": len(stops),
            "average_price_paid": round(plan.total_cost / plan.total_gallons_purchased, 4)
            if plan.total_gallons_purchased else None,
            "stations_considered": len(on_route),
            "note": "Cost covers fuel bought along the route; the vehicle starts with "
                    f"{start_gallons:g} gal and arrives with an empty tank (cheapest plan).",
        },
        "fuel_stops": stops,
        "meta": {
            "routing_api_calls": 1,
            "timing_ms": {
                "geocode_and_route": round((t_route - t0) * 1000, 1),
                "station_matching_and_optimization": round((t_done - t_route) * 1000, 1),
                "total": round((t_done - t0) * 1000, 1),
            },
        },
    }
    if req.include_geometry:
        result["geojson"] = _geojson(route, start, finish, stops)
    return result


def _geojson(route, start, finish, stops) -> dict:
    features = [{
        "type": "Feature",
        "properties": {"kind": "route", "distance_miles": round(route.distance_miles, 1)},
        "geometry": {"type": "LineString",
                     "coordinates": _simplified_coordinates(route.coordinates)},
    }]
    for kind, loc in (("start", start), ("finish", finish)):
        features.append({"type": "Feature", "properties": {"kind": kind, "label": loc.label},
                         "geometry": {"type": "Point", "coordinates": [loc.lon, loc.lat]}})
    for s in stops:
        features.append({
            "type": "Feature",
            "properties": {"kind": "fuel_stop", **{k: s[k] for k in (
                "stop_number", "name", "city", "state", "price_per_gallon", "mile_marker",
                "gallons_purchased", "cost")}},
            "geometry": {"type": "Point", "coordinates": [s["lon"], s["lat"]]},
        })
    return {"type": "FeatureCollection", "features": features}


def _simplified_coordinates(coordinates: list[list[float]]) -> list[list[float]]:
    """Evenly resample the route for output: full OSRM geometry can be several MB."""
    coords = np.asarray(coordinates, dtype=float)
    step = settings.FUEL_PLANNER["OUTPUT_GEOMETRY_STEP_MILES"]
    lat, lon, _ = station_index.resample(coords[:, 1], coords[:, 0], step)
    return np.round(np.column_stack([lon, lat]), 5).tolist()
