"""In-memory spatial matching of fuel stations against a route polyline.

All stations (~6.6k) are loaded once per process into NumPy arrays. For each
request the route is resampled to evenly spaced points (every 0.5 mi), so a
station's nearest resampled point directly gives both its distance from the
route and its mile marker along it. Everything is vectorized, so matching a
cross-country route takes a few tens of milliseconds.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

EARTH_RADIUS_MILES = 3958.7613
RESAMPLE_STEP_MILES = 0.5


@dataclass(frozen=True)
class StationRecord:
    id: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: float
    lat: float
    lon: float


@dataclass(frozen=True)
class RouteStation:
    station: StationRecord
    mile: float  # distance from the route origin
    offset_miles: float  # distance from the route polyline


class StationIndex:
    def __init__(self, records: list[StationRecord]):
        self.records = records
        lat = np.radians([r.lat for r in records])
        lon = np.radians([r.lon for r in records])
        self.xyz = _to_xyz(lat, lon)

    def __len__(self) -> int:
        return len(self.records)

    def stations_along(self, coordinates: list[list[float]], corridor_miles: float) -> list[RouteStation]:
        """Return stations within ``corridor_miles`` of the route, sorted by mile."""
        if not self.records or len(coordinates) < 2:
            return []
        coords = np.asarray(coordinates, dtype=float)  # [lon, lat]
        samples_lat, samples_lon, sample_miles = resample(coords[:, 1], coords[:, 0], RESAMPLE_STEP_MILES)
        route_xyz = _to_xyz(np.radians(samples_lat), np.radians(samples_lon))

        # Euclidean (chord) distance between unit vectors is monotonic with
        # great-circle distance, so a KD-tree nearest-neighbour query is exact.
        max_chord = 2 * np.sin(corridor_miles / EARTH_RADIUS_MILES / 2)
        chord, nearest = cKDTree(route_xyz).query(self.xyz, k=1, distance_upper_bound=max_chord)
        hits = np.nonzero(np.isfinite(chord))[0]

        found = [
            RouteStation(
                self.records[i],
                mile=float(sample_miles[nearest[i]]),
                offset_miles=float(2 * EARTH_RADIUS_MILES * np.arcsin(chord[i] / 2)),
            )
            for i in hits
        ]
        found.sort(key=lambda s: (s.mile, s.station.price))
        return found


def resample(lat_deg: np.ndarray, lon_deg: np.ndarray, step_miles: float):
    """Resample a polyline to points every ``step_miles`` (plus the final point)."""
    cumulative = np.concatenate([[0.0], np.cumsum(haversine_miles(lat_deg[:-1], lon_deg[:-1], lat_deg[1:], lon_deg[1:]))])
    total = cumulative[-1]
    targets = np.append(np.arange(0.0, total, step_miles), total)
    return np.interp(targets, cumulative, lat_deg), np.interp(targets, cumulative, lon_deg), targets


def haversine_miles(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def _to_xyz(lat_rad: np.ndarray, lon_rad: np.ndarray) -> np.ndarray:
    cos_lat = np.cos(lat_rad)
    return np.column_stack([cos_lat * np.cos(lon_rad), cos_lat * np.sin(lon_rad), np.sin(lat_rad)])


_index: StationIndex | None = None
_lock = threading.Lock()


def get_index() -> StationIndex:
    """Process-wide index, built lazily from the database on first use."""
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                from routes.models import FuelStation

                records = [
                    StationRecord(s.id, s.opis_id, s.name, s.address, s.city, s.state, float(s.price),
                                  s.latitude, s.longitude)
                    for s in FuelStation.objects.all().iterator()
                ]
                _index = StationIndex(records)
    return _index


def reset_index() -> None:
    global _index
    with _lock:
        _index = None
