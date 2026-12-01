import csv
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from routes.models import FuelStation
from routes.services.station_index import reset_index


class Command(BaseCommand):
    help = "Load data/stations_geocoded.csv into the FuelStation table (replaces existing rows)."

    def add_arguments(self, parser):
        parser.add_argument("--csv", default=str(settings.FUEL_PLANNER["STATIONS_CSV"]))

    def handle(self, *args, **opts):
        path = Path(opts["csv"])
        with open(path, encoding="utf-8") as fh:
            stations = [
                FuelStation(
                    opis_id=int(r["opis_id"]), name=r["name"], address=r["address"], city=r["city"],
                    state=r["state"], price=Decimal(r["price"]), latitude=float(r["lat"]),
                    longitude=float(r["lon"]), geocode_source=r["source"],
                )
                for r in csv.DictReader(fh)
            ]
        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(stations, batch_size=1000)
        reset_index()
        self.stdout.write(self.style.SUCCESS(f"Loaded {len(stations):,} stations from {path}"))
