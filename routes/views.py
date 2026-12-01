import json
from urllib.parse import urlencode

from django.http import HttpRequest, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .forms import RoutePlanForm
from .services.errors import PlannerError
from .services.planner import PlanRequest, plan_trip

_FALSE = {"0", "false", "no", "off"}


def _parse(request: HttpRequest):
    """Accept query params (GET) or a JSON / form body (POST)."""
    if request.method == "POST" and request.content_type == "application/json":
        try:
            data = json.loads(request.body or b"{}")
        except json.JSONDecodeError:
            return None, {"body": ["Invalid JSON."]}
        if not isinstance(data, dict):
            return None, {"body": ["Expected a JSON object."]}
    else:
        data = request.POST if request.method == "POST" else request.GET
    form = RoutePlanForm(data)
    if not form.is_valid():
        return None, form.errors.get_json_data()
    cd = form.cleaned_data
    include_geometry = str(data.get("include_geometry", "true")).strip().lower() not in _FALSE
    return PlanRequest(
        start=cd["start"], finish=cd["finish"], start_fuel_gallons=cd["start_fuel_gallons"],
        corridor_miles=cd["corridor_miles"], stop_penalty=cd["stop_penalty"],
        include_geometry=include_geometry,
    ), None


@csrf_exempt
@require_http_methods(["GET", "POST"])
def plan_route(request: HttpRequest) -> JsonResponse:
    """Plan the cheapest fuel stops between two US locations.

    GET  /api/route/?start=Chicago, IL&finish=Denver, CO
    POST /api/route/  {"start": "Chicago, IL", "finish": "Denver, CO", "start_fuel_gallons": 50}
    """
    plan_req, errors = _parse(request)
    if errors:
        return JsonResponse({"error": "invalid_request", "details": errors}, status=400)
    try:
        result = plan_trip(plan_req)
    except PlannerError as exc:
        return JsonResponse({"error": type(exc).__name__, "message": str(exc)}, status=exc.status_code)

    params = {"start": plan_req.start, "finish": plan_req.finish}
    if plan_req.start_fuel_gallons is not None:
        params["start_fuel_gallons"] = plan_req.start_fuel_gallons
    for name in ("corridor_miles", "stop_penalty"):
        if getattr(plan_req, name) is not None:
            params[name] = getattr(plan_req, name)
    result["map_url"] = request.build_absolute_uri(f"{reverse('route-map')}?{urlencode(params)}")
    return JsonResponse(result)


@require_GET
def route_map(request: HttpRequest):
    """Interactive Leaflet map of the route and its fuel stops (uses the same cache as the API)."""
    plan_req, errors = _parse(request)
    if errors:
        return render(request, "routes/map.html", {"errors": errors}, status=400)
    try:
        result = plan_trip(plan_req)
    except PlannerError as exc:
        return render(request, "routes/map.html", {"error_message": str(exc)}, status=exc.status_code)
    return render(request, "routes/map.html", {"result": result})


@require_GET
def index(request: HttpRequest) -> JsonResponse:
    return JsonResponse({
        "service": "Fuel route planner",
        "endpoints": {
            "plan": request.build_absolute_uri(reverse("plan-route"))
            + "?start=New York, NY&finish=Los Angeles, CA",
            "map": request.build_absolute_uri(reverse("route-map"))
            + "?start=New York, NY&finish=Los Angeles, CA",
        },
        "parameters": {
            "start / finish": '"City, ST", a street address, or "lat,lon" (USA only)',
            "start_fuel_gallons": "optional, default 50 (full tank)",
            "corridor_miles": "optional, default 5",
            "stop_penalty": "optional USD per stop, default 5 (0 = pure cheapest)",
            "include_geometry": "optional, default true",
        },
    }, json_dumps_params={"indent": 2})
