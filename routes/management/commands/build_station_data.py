"""One-off data build: geocode the OPIS fuel price CSV.

The provided CSV only has city/state, so stations are positioned at their
city's Census gazetteer centroid. The few cities missing from the gazetteer
are resolved through Nominatim (rate-limited to 1 req/s, results cached on
disk). Output files are committed to the repo, so this only needs re-running
when the price file changes:

    data/us_places.csv          compact gazetteer for request-time lookups
    data/stations_geocoded.csv  one row per station (cheapest listed price)
"""

from __future__ import annotations

import csv
import io
import json
import time
import urllib.request
import zipfile
from decimal import Decimal
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from routes.services import gazetteer

CENSUS_BASE = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/"
CENSUS_FILES = [("2024_Gaz_place_national", 0), ("2024_Gaz_cousubs_national", 1)]

# Postal names that neither the gazetteer nor Nominatim resolve.
MANUAL_COORDS = {
    ("SAINT JOHNS", "FL"): (30.0817, -81.5476),
    ("ETTERS", "PA"): (40.1537, -76.7969),
    ("PUEBLO OF ACOMA", "NM"): (35.0389, -107.3637),  # Sky City, I-40 exit 102
    ("HOT SPRINGS NATIONAL PARK", "AR"): (34.5037, -93.0552),
}


class Command(BaseCommand):
    help = "Geocode the fuel price CSV and build the compact US place gazetteer."

    def add_arguments(self, parser):
        data = Path(settings.BASE_DIR) / "data"
        parser.add_argument("--prices", default=str(data / "fuel-prices-for-be-assessment.csv"))
        parser.add_argument("--raw-dir", default=str(data / "raw"))
        parser.add_argument("--no-nominatim", action="store_true",
                            help="Skip online lookup for cities missing from the gazetteer.")

    def handle(self, *args, **opts):
        raw_dir = Path(opts["raw_dir"])
        raw_dir.mkdir(parents=True, exist_ok=True)
        census_paths = [(self._ensure_census_file(raw_dir, name), prio) for name, prio in CENSUS_FILES]

        self.stdout.write("Building gazetteer index...")
        index = gazetteer.build_index(census_paths)
        gazetteer.write_compact_index(index)
        self.stdout.write(f"  {len(index):,} place keys -> {gazetteer.PLACES_CSV}")

        stations = self._read_prices(Path(opts["prices"]))
        cache_path = raw_dir / "nominatim_cache.json"
        cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}

        counts = {"place": 0, "cousub": 0, "manual": 0, "nominatim": 0, "unresolved": 0, "non_us": 0}
        rows = []
        for st in stations.values():
            if st["state"] not in gazetteer.US_STATES:
                counts["non_us"] += 1
                continue
            hit = index.get((st["state"], gazetteer.normalize(st["city"])))
            manual = MANUAL_COORDS.get((st["city"].upper(), st["state"]))
            if hit:
                lat, lon, priority = hit
                source = "place" if priority < 10 else "cousub"
            elif manual:
                (lat, lon), source = manual, "manual"
            elif not opts["no_nominatim"]:
                lat_lon = self._nominatim(st["city"], st["state"], cache, cache_path)
                if not lat_lon:
                    counts["unresolved"] += 1
                    self.stderr.write(f"  unresolved: {st['city']}, {st['state']} ({st['name']})")
                    continue
                lat, lon = lat_lon
                source = "nominatim"
            else:
                counts["unresolved"] += 1
                continue
            counts[source] += 1
            rows.append({**st, "lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "source": source})

        out = Path(settings.FUEL_PLANNER["STATIONS_CSV"])
        with open(out, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(
                fh, fieldnames=["opis_id", "name", "address", "city", "state", "price", "lat", "lon", "source"]
            )
            writer.writeheader()
            writer.writerows(sorted(rows, key=lambda r: r["opis_id"]))
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(rows):,} stations -> {out}  {counts}"))

    # -- helpers -----------------------------------------------------------
    def _ensure_census_file(self, raw_dir: Path, name: str) -> Path:
        txt = raw_dir / f"{name}.txt"
        if not txt.exists():
            self.stdout.write(f"Downloading {name}.zip from census.gov ...")
            with urllib.request.urlopen(CENSUS_BASE + f"{name}.zip", timeout=60) as resp:
                zipfile.ZipFile(io.BytesIO(resp.read())).extract(f"{name}.txt", raw_dir)
        return txt

    @staticmethod
    def _read_prices(path: Path) -> dict[int, dict]:
        """One entry per OPIS id; duplicate rows keep the cheapest listed price."""
        stations: dict[int, dict] = {}
        with open(path, encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                opis_id = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"].strip()).quantize(Decimal("0.0001"))
                current = stations.get(opis_id)
                if current is None or price < current["price"]:
                    stations[opis_id] = {
                        "opis_id": opis_id,
                        "name": row["Truckstop Name"].strip(),
                        "address": row["Address"].strip(),
                        "city": " ".join(row["City"].split()),
                        "state": row["State"].strip().upper(),
                        "price": price,
                    }
        return stations

    def _nominatim(self, city, state, cache, cache_path):
        key = f"{city}|{state}"
        if key in cache:
            return cache[key]
        cfg = settings.FUEL_PLANNER
        for attempt in range(3):
            time.sleep(1.1 * (attempt + 1))  # Nominatim usage policy: max 1 request/second
            try:
                resp = requests.get(
                    cfg["NOMINATIM_URL"],
                    params={"city": city, "state": state, "countrycodes": "us", "format": "json", "limit": 1},
                    headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
                    timeout=cfg["HTTP_TIMEOUT_SECONDS"],
                )
                resp.raise_for_status()
            except requests.RequestException as exc:
                self.stderr.write(f"  nominatim error for {city}, {state}: {exc}")
                continue
            results = resp.json()
            cache[key] = [float(results[0]["lat"]), float(results[0]["lon"])] if results else None
            cache_path.write_text(json.dumps(cache, indent=1))
            return cache[key]
        return None  # transient failure: not cached, retried on the next run
