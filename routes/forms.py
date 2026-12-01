from django import forms
from django.conf import settings


class RoutePlanForm(forms.Form):
    start = forms.CharField(max_length=200, help_text='"City, ST", an address, or "lat,lon"')
    finish = forms.CharField(max_length=200)
    start_fuel_gallons = forms.FloatField(
        required=False, min_value=0,
        help_text="Fuel in the tank at departure. Defaults to a full tank.",
    )
    corridor_miles = forms.FloatField(
        required=False, min_value=0.5, max_value=25,
        help_text="Max distance from the route for a station to be considered.",
    )
    stop_penalty = forms.FloatField(
        required=False, min_value=0, max_value=200,
        help_text="USD cost assigned to each extra stop (0 = pure cheapest fuel).",
    )

    def clean_start_fuel_gallons(self):
        value = self.cleaned_data["start_fuel_gallons"]
        cfg = settings.FUEL_PLANNER
        capacity = cfg["VEHICLE_RANGE_MILES"] / cfg["VEHICLE_MPG"]
        if value is not None and value > capacity:
            raise forms.ValidationError(f"Cannot exceed tank capacity ({capacity:g} gallons).")
        return value
