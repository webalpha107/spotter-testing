"""Thin client for the OSRM routing API (free public server, no key required).

A single call returns the full route geometry plus distance/duration, which is
all the planner needs. Responses are cached by rounded coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from .errors import NoRouteError, UpstreamError

METERS_PER_MILE = 1609.344


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_seconds: float
    coordinates: list[list[float]]  # GeoJSON order: [lon, lat]


def fetch_route(start: tuple[float, float], finish: tuple[float, float]) -> Route:
    """``start``/``finish`` are (lat, lon)."""
    cache_key = "osrm:%.5f,%.5f;%.5f,%.5f" % (*start, *finish)
    if (cached := cache.get(cache_key)) is not None:
        return cached

    cfg = settings.FUEL_PLANNER
    coords = f"{start[1]:.6f},{start[0]:.6f};{finish[1]:.6f},{finish[0]:.6f}"
    url = f"{cfg['OSRM_BASE_URL'].rstrip('/')}/route/v1/driving/{coords}"
    try:
        resp = requests.get(
            url,
            params={"overview": "full", "geometries": "geojson", "steps": "false"},
            headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
            timeout=cfg["HTTP_TIMEOUT_SECONDS"],
        )
        payload = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(f"Routing service unavailable: {exc}") from exc

    if payload.get("code") != "Ok" or not payload.get("routes"):
        if resp.status_code >= 500:
            raise UpstreamError(f"Routing service error: {payload.get('message', resp.status_code)}")
        raise NoRouteError(payload.get("message") or "No drivable route found between these locations.")

    best = payload["routes"][0]
    route = Route(
        distance_miles=best["distance"] / METERS_PER_MILE,
        duration_seconds=best["duration"],
        coordinates=best["geometry"]["coordinates"],
    )
    cache.set(cache_key, route)
    return route
