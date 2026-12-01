from decimal import Decimal
from unittest import mock

import numpy as np
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from routes.models import FuelStation
from routes.services import geocoding, station_index
from routes.services.errors import LocationError
from routes.services.osrm import Route


def straight_route(lat, lon_start, lon_end, n=400):
    lons = np.linspace(lon_start, lon_end, n)
    return [[float(x), lat] for x in lons]


class GeocodingTests(TestCase):
    def test_city_state_uses_offline_gazetteer(self):
        with mock.patch("routes.services.geocoding.requests.get") as http:
            loc = geocoding.resolve("Chicago, IL")
        http.assert_not_called()
        self.assertEqual(loc.source, "gazetteer")
        self.assertAlmostEqual(loc.lat, 41.84, delta=0.2)

    def test_full_state_name_and_saint_normalisation(self):
        self.assertEqual(geocoding.resolve("St. Louis, Missouri").source, "gazetteer")
        self.assertEqual(geocoding.resolve("Saint Louis, MO").source, "gazetteer")

    def test_lat_lon_input(self):
        loc = geocoding.resolve("39.7392, -104.9903")
        self.assertEqual((loc.lat, loc.lon, loc.source), (39.7392, -104.9903, "coordinates"))

    def test_rejects_coordinates_outside_usa(self):
        with self.assertRaises(LocationError):
            geocoding.resolve("48.85, 2.35")  # Paris


class StationMatchingTests(TestCase):
    def test_finds_stations_within_corridor_with_mile_markers(self):
        records = [
            station_index.StationRecord(1, 1, "On route", "", "A", "KS", 3.0, 38.0, -98.0),
            station_index.StationRecord(2, 2, "Near", "", "B", "KS", 3.1, 38.05, -97.0),  # ~3.5 mi off
            station_index.StationRecord(3, 3, "Far", "", "C", "KS", 2.0, 38.5, -97.5),  # ~35 mi off
        ]
        idx = station_index.StationIndex(records)
        found = idx.stations_along(straight_route(38.0, -99.0, -96.0), corridor_miles=5)
        self.assertEqual([s.station.name for s in found], ["On route", "Near"])
        # 1 degree of longitude at 38N is ~54.5 miles.
        self.assertAlmostEqual(found[0].mile, 54.5, delta=1.0)
        self.assertAlmostEqual(found[1].offset_miles, 3.45, delta=0.3)


class PlanRouteApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Stations along a straight east-west road at latitude 38N.
        for i, (lon, price) in enumerate([(-104.0, 3.9), (-101.0, 3.1), (-98.0, 3.5), (-95.0, 2.9)]):
            FuelStation.objects.create(
                opis_id=i + 1, name=f"Stop {i + 1}", city="Town", state="KS", price=Decimal(str(price)),
                latitude=38.0, longitude=lon, geocode_source="place",
            )

    def setUp(self):
        cache.clear()
        station_index.reset_index()
        coords = straight_route(38.0, -105.0, -94.0, n=2000)
        self.route = Route(distance_miles=600.0, duration_seconds=36000, coordinates=coords)

    def call(self, **params):
        with mock.patch("routes.services.planner.osrm.fetch_route", return_value=self.route) as fetch:
            resp = self.client.get(reverse("plan-route"), {"start": "38.0,-105.0", "finish": "38.0,-94.0", **params})
        return resp, fetch

    def test_returns_plan_map_and_cost(self):
        resp, fetch = self.call()
        self.assertEqual(resp.status_code, 200)
        fetch.assert_called_once()
        data = resp.json()
        # Real geometry is ~600 mi; 500 mi full tank -> buy ~10 gal at the cheapest reachable stop.
        summary = data["fuel_summary"]
        self.assertGreater(summary["total_gallons_purchased"], 0)
        self.assertEqual(data["fuel_stops"][0]["name"], "Stop 2")  # Stop 4 is beyond the 500 mi tank
        self.assertIn("/map/?", data["map_url"])
        kinds = [f["properties"]["kind"] for f in data["geojson"]["features"]]
        self.assertEqual(kinds.count("route"), 1)
        self.assertEqual(kinds.count("fuel_stop"), len(data["fuel_stops"]))

    def test_empty_start_tank_buys_at_first_station(self):
        resp, _ = self.call(start_fuel_gallons=6, include_geometry="false")
        data = resp.json()
        self.assertNotIn("geojson", data)
        self.assertEqual(data["fuel_stops"][0]["name"], "Stop 1")
        self.assertAlmostEqual(
            data["fuel_summary"]["total_gallons_purchased"] + 6,
            data["fuel_summary"]["total_gallons_used"], delta=0.2,
        )

    def test_post_json(self):
        with mock.patch("routes.services.planner.osrm.fetch_route", return_value=self.route):
            resp = self.client.post(reverse("plan-route"),
                                    {"start": "38.0,-105.0", "finish": "38.0,-94.0"},
                                    content_type="application/json")
        self.assertEqual(resp.status_code, 200)

    def test_validation_errors(self):
        resp = self.client.get(reverse("plan-route"), {"start": "Denver, CO"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("finish", resp.json()["details"])
        resp, _ = self.call(start_fuel_gallons=80)
        self.assertEqual(resp.status_code, 400)

    def test_map_page_renders(self):
        with mock.patch("routes.services.planner.osrm.fetch_route", return_value=self.route):
            resp = self.client.get(reverse("route-map"), {"start": "38.0,-105.0", "finish": "38.0,-94.0"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "route-data")
        self.assertContains(resp, "Stop 2")
