# Fuel Route Planner API (Django)

Give it a start and a finish in the USA. It returns the driving route, the
cheapest places to buy fuel along the way (500-mile range, 10 MPG), the total
fuel cost, and an interactive map.

- **One external routing call per request** ([OSRM](https://project-osrm.org/), free, no API key). Repeat requests and the map view are served from cache, so they make **no** external calls.
- **Locations need no geocoding call** when given as `"City, ST"` or `"lat,lon"`. Those are resolved from an offline US Census gazetteer. Only free-text addresses go to Nominatim.
- **Fast:** after the routing call, matching stations and optimizing take about 20–70 ms. A cached request returns in under 200 ms.

```
GET /api/route/?start=New York, NY&finish=Los Angeles, CA
```
```jsonc
{
  "route":   { "distance_miles": 2810.5, "duration_hours": 50.3 },
  "fuel_summary": { "total_fuel_cost": 710.47, "total_gallons_purchased": 231.05,
                    "number_of_stops": 6, "average_price_paid": 3.075, ... },
  "fuel_stops": [ { "stop_number": 1, "name": "SHEETZ #639", "city": "Youngstown", "state": "OH",
                    "mile_marker": 395.5, "price_per_gallon": 3.059,
                    "fuel_on_arrival_gallons": 10.45, "gallons_purchased": 36.4, "cost": 111.35 }, ... ],
  "geojson": { "type": "FeatureCollection", ... },   // route line + start/finish + stop points
  "map_url": "http://127.0.0.1:8000/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
  "meta": { "routing_api_calls": 1, "timing_ms": { ... } }
}
```

## Quick start

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/) (or plain `pip install -r` from `pyproject.toml`).

```bash
uv sync
uv run python manage.py migrate
uv run python manage.py load_stations      # loads data/stations_geocoded.csv (6,626 stations)
uv run python manage.py runserver
```

Open http://127.0.0.1:8000/map/?start=Chicago,%20IL&finish=Denver,%20CO to see the map, or import
`postman_collection.json` into Postman.

Run the tests with `uv run python manage.py test routes`.

## API

`GET /api/route/` (query string) or `POST /api/route/` (JSON body)

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `start`, `finish` | yes | | `"City, ST"`, `"City, State"`, a street address, or `"lat,lon"`. Must be in the USA. |
| `start_fuel_gallons` | no | `50` (full tank) | Fuel in the tank at departure (0–50). |
| `stop_penalty` | no | `5` | Cost in USD charged for each stop, used only by the optimizer (see below). `0` gives the cheapest plan in pure fuel cost. |
| `corridor_miles` | no | `5` | How far from the route a station can be and still count as on the route. |
| `include_geometry` | no | `true` | Set to `false` to leave the GeoJSON out of the response. |

`GET /map/` takes the same parameters and returns a Leaflet map of the route, with numbered fuel stops and a cost summary.

Errors return JSON with an HTTP status:
- `400` for invalid input or an unknown location
- `422` when there is no drivable route, or the gap between stations is more than 500 miles
- `502` when the routing or geocoding service fails

## How it works

```
start, finish ──► geocoding (gazetteer / lat,lon / Nominatim fallback)
              ──► OSRM route  ◄── the single external call (cached)
              ──► resample polyline every 0.5 mi ──► KD-tree match stations within corridor
              ──► DP optimizer over (stop, fuel level) ──► JSON + GeoJSON + map
```

**Station data (built offline, committed to the repo).** The provided CSV has
city and state but no coordinates. `manage.py build_station_data` places each
station at the centroid of its city from the US Census Gazetteer (places first,
then county subdivisions). The few cities not in the gazetteer (165 stations)
are geocoded once through Nominatim and cached; 4 are set by hand. Duplicate
rows for the same OPIS ID keep the cheapest listed price, and Canadian rows are
dropped. The output, `data/stations_geocoded.csv`, is committed, so setup needs
no network access. The build also writes `data/us_places.csv`, which is used to
resolve `"City, ST"` inputs at request time.

**Matching stations to the route** (`routes/services/station_index.py`).
All stations are held in memory as unit vectors. The route is resampled at an
even 0.5-mile spacing, and one `scipy.spatial.cKDTree` query finds the nearest
route point for every station. That gives both the station's distance from the
route and its mile marker.

**Optimization** (`routes/services/optimizer.py`). A dynamic program over
(stop, fuel level). Fuel is tracked in 0.5-mile units (1,001 levels). Station
mile markers lie on the same 0.5-mile grid, so the DP is exact, and each stop
is a single vectorized NumPy step. The objective is
`fuel cost + stop_penalty × number of stops`:

- With `stop_penalty=0` the result is the cheapest possible plan. The tests check this against an independent implementation of the classic optimal greedy algorithm on 300 random routes.
- The pure optimum often includes stops that save cents. On Seattle → Miami it makes 21 stops, some of them 0.1-gallon top-ups. The default $5 penalty brings that to 8 stops for $3.70 more ($852.94 instead of $849.24).

**Assumptions**
- The vehicle starts with a full tank by default, and the plan arrives with an
  empty tank. `total_fuel_cost` is the fuel bought along the way. Set
  `start_fuel_gallons=0` to price the whole trip; this only works when a station
  lies right at the start.
- A station's position is its city centroid, so its distance from the route is
  approximate. The 5-mile corridor allows for this, and the detour to reach a
  station is not counted in distance or cost.
- Prices are retail prices per gallon taken from the provided file.

## Project layout

```
config/                         Django settings & URLs
routes/
  models.py                     FuelStation
  views.py, forms.py            API + map endpoints, input validation
  services/
    geocoding.py                location parsing / gazetteer / Nominatim
    gazetteer.py                Census gazetteer parsing + name normalisation
    osrm.py                     routing client (cached)
    station_index.py            in-memory KD-tree station matching
    optimizer.py                DP fuel-stop optimizer
    planner.py                  orchestration + response shaping
  management/commands/
    build_station_data.py       offline geocoding of the price CSV
    load_stations.py            CSV -> database
  templates/routes/map.html     Leaflet map
  tests/                        optimizer + API tests (routing mocked)
data/                           price CSV, geocoded stations, compact gazetteer
```

## Configuration

These environment variables are optional:
- `OSRM_BASE_URL`: point at a self-hosted OSRM server for production traffic. The public demo server is rate-limited.
- `DJANGO_SECRET_KEY`
- `DJANGO_DEBUG`
- `DJANGO_ALLOWED_HOSTS`

The vehicle range, MPG, corridor width and stop penalty are set in `FUEL_PLANNER` in `config/settings.py`.
