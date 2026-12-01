from django.db import models


class FuelStation(models.Model):
    """A truck stop with a geocoded position and its (cheapest listed) diesel price."""

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=120)
    state = models.CharField(max_length=2, db_index=True)
    price = models.DecimalField(max_digits=7, decimal_places=4)
    latitude = models.FloatField()
    longitude = models.FloatField()
    # "place" / "cousub" = Census gazetteer centroid, "nominatim" = OSM lookup.
    geocode_source = models.CharField(max_length=20)

    class Meta:
        ordering = ["opis_id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) ${self.price}"
