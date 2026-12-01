"""Resolve user-supplied locations to coordinates.

Resolution order (cheapest first):
  1. "lat,lon"            -> parsed directly, no I/O
  2. "City, ST" / "City, State" -> offline Census gazetteer, no I/O
  3. anything else        -> Nominatim (OpenStreetMap), restricted to the US
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from . import gazetteer
from .errors import LocationError, UpstreamError

STATE_NAMES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
    "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}

_LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


@dataclass(frozen=True)
class Location:
    query: str
    label: str
    lat: float
    lon: float
    source: str  # "coordinates" | "gazetteer" | "nominatim"

    def as_dict(self) -> dict:
        return {"query": self.query, "label": self.label, "lat": self.lat, "lon": self.lon,
                "resolved_by": self.source}


def _in_usa(lat: float, lon: float) -> bool:
    # Loose envelope covering the 50 states (incl. Alaska, Hawaii, Aleutians).
    return 18.5 <= lat <= 71.6 and -180.0 <= lon <= -66.8


def resolve(query: str) -> Location:
    query = (query or "").strip()
    if not query:
        raise LocationError("Location must not be empty.")

    if m := _LATLON.match(query):
        lat, lon = float(m.group(1)), float(m.group(2))
        if not _in_usa(lat, lon):
            raise LocationError(f"'{query}' is not inside the USA (expected 'lat,lon').")
        return Location(query, f"{lat:.5f},{lon:.5f}", lat, lon, "coordinates")

    if "," in query:
        city, _, state = query.rpartition(",")
        state = state.strip().upper().replace(".", "")
        state = STATE_NAMES.get(state, state)
        if state in gazetteer.US_STATES and (hit := gazetteer.lookup(city, state)):
            return Location(query, f"{city.strip().title()}, {state}", hit[0], hit[1], "gazetteer")

    return _nominatim(query)


def _nominatim(query: str) -> Location:
    cache_key = f"geocode:{query.lower()}"
    if (cached := cache.get(cache_key)) is not None:
        return cached
    cfg = settings.FUEL_PLANNER
    try:
        resp = requests.get(
            cfg["NOMINATIM_URL"],
            params={"q": query, "countrycodes": "us", "format": "json", "limit": 1},
            headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
            timeout=cfg["HTTP_TIMEOUT_SECONDS"],
        )
        resp.raise_for_status()
        results = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(f"Geocoding service unavailable: {exc}") from exc
    if not results:
        raise LocationError(f"Could not find a US location matching '{query}'.")
    top = results[0]
    location = Location(query, top.get("display_name", query), float(top["lat"]), float(top["lon"]),
                        "nominatim")
    cache.set(cache_key, location)
    return location
