"""Offline US place gazetteer built from US Census Gazetteer files.

Used for two things:
  * geocoding the fuel stations once at build time (the CSV has no coordinates)
  * resolving "City, ST" request inputs without calling any external API
"""

from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings

PLACES_CSV = Path(settings.BASE_DIR) / "data" / "us_places.csv"

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA",
    "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
}

# Legal/statistical area descriptors Census appends to names ("Tomah city").
_SUFFIXES = sorted(
    [
        "city and borough", "consolidated government", "metropolitan government",
        "metro government", "unified government", "urban county", "charter township",
        "unorganized territory", "city", "town", "village", "cdp", "borough",
        "municipality", "plantation", "township", "ccd", "location", "grant",
        "purchase", "gore", "precinct", "district",
    ],
    key=len,
    reverse=True,
)


def normalize(name: str) -> str:
    """Canonical lookup key: 'Mc Calla' == 'McCalla', 'Saint Johns' == 'St. Johns'."""
    s = name.upper().replace(".", " ").replace("'", "").replace("-", " ")
    s = re.sub(r"\bSAINTE\b", "STE", s)
    s = re.sub(r"\bSAINT\b", "ST", s)
    s = re.sub(r"\bFT\b", "FORT", s)
    s = re.sub(r"\bMOUNT\b", "MT", s)
    return re.sub(r"[^A-Z0-9]", "", s)


def census_name_variants(raw: str) -> list[tuple[str, int]]:
    """Return (name, rank) variants for a Census NAME; lower rank = more exact."""
    raw = re.sub(r"\s*\(balance\)\s*$", "", raw.strip())
    lower = raw.lower()
    for suffix in _SUFFIXES:
        if lower.endswith(" " + suffix):
            raw = raw[: -len(suffix) - 1]
            break
    variants = [(raw, 0)]
    # "Nashville-Davidson metropolitan government" -> also "Nashville"
    for part in re.split(r"[/-]", raw):
        part = re.sub(r"\s+county$", "", part.strip(), flags=re.I)
        if part and part != raw:
            variants.append((part, 1))
    # "Boise City" -> also "Boise"
    if raw.lower().endswith(" city"):
        variants.append((raw[:-5], 2))
    return variants


def build_index(census_files: list[tuple[Path, int]]) -> dict[tuple[str, str], tuple[float, float, int]]:
    """Parse Census gazetteer TSVs into {(state, key): (lat, lon, priority)}.

    ``priority`` combines file priority (places before county subdivisions) and
    variant rank, so exact incorporated-place matches always win.
    """
    index: dict[tuple[str, str], tuple[float, float, int, float]] = {}
    for path, file_priority in census_files:
        with open(path, encoding="utf-8") as fh:
            reader = csv.reader(fh, delimiter="\t")
            header = {h.strip(): i for i, h in enumerate(next(reader))}
            for row in reader:
                state = row[header["USPS"]].strip()
                if state not in US_STATES:
                    continue
                lat = float(row[header["INTPTLAT"]])
                lon = float(row[header["INTPTLONG"]])
                area = float(row[header["ALAND_SQMI"]])
                for name, rank in census_name_variants(row[header["NAME"]]):
                    key = (state, normalize(name))
                    priority = file_priority * 10 + rank
                    current = index.get(key)
                    # Prefer better priority, then the smaller (denser) area.
                    if current is None or (priority, area) < (current[2], current[3]):
                        index[key] = (lat, lon, priority, area)
    return {k: (v[0], v[1], v[2]) for k, v in index.items()}


def write_compact_index(index: dict, path: Path = PLACES_CSV) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["state", "key", "lat", "lon", "priority"])
        for (state, key), (lat, lon, priority) in sorted(index.items()):
            writer.writerow([state, key, f"{lat:.6f}", f"{lon:.6f}", priority])


@lru_cache(maxsize=1)
def load_compact_index(path: Path = PLACES_CSV) -> dict[tuple[str, str], tuple[float, float]]:
    index = {}
    with open(path, encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            index[(row["state"], row["key"])] = (float(row["lat"]), float(row["lon"]))
    return index


def lookup(city: str, state: str) -> tuple[float, float] | None:
    return load_compact_index().get((state.strip().upper(), normalize(city)))
