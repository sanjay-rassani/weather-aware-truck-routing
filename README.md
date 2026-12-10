# Weather-Aware Truck Routing

A React + Django app that helps a truck driver choose the safest of three routes. It checks the forecast **at the time the truck will actually reach each checkpoint**, applies the assessment's weather and load rules, and recommends a route by Severe miles, High miles, average risk and travel time.

**Live app:** https://weather-aware-truck-routing-xgs2.onrender.com/

**Walkthrough (Loom):** [Part 1](https://www.loom.com/share/7a13aeb158b14b5a8e20b1d7f92cd262) · [Part 2](https://www.loom.com/share/e5288f29472947ce98cc33f4bb1612fb) · [Part 3](https://www.loom.com/share/aa1702905fb848788aeba141b209e117)

> The free Render plan sleeps when idle, so the first load can take about a minute.

![Route comparison with checkpoint details](docs/screenshot.png)

## What it does

- **Inputs:** origin and destination (US address autocomplete), departure date/time, load weight, checkpoint interval (10 / 25 / 50 mi).
- **Three routes** from Mapbox Directions, each with distance, travel time, arrival, Severe/High miles, average risk and a risk-distribution bar.
- **Checkpoints** every N miles. Each has an ETA, the forecast at that ETA (wind, gusts, rain, snow), a risk level, and the reasons for that level, e.g. *"Wind 38 mph → High"*, *"Load 42,000 lb > 40,000 lb with wind 35–44 mph → Severe"*.
- **Recommendation** with a plain-language reason for each route it beats.
- **Interactive map:** all routes, risk-coloured checkpoints, popups, and selection kept in sync with the side panel.
- **Corridor weather heatmap** with a **0–48 h forecast slider** (and a play button). Markers show where each truck would be at that hour.

![Corridor heatmap 12 hours after departure](docs/heatmap.png)

## How it works

```
POST /api/forecasts   (server)
  1. Routes       Mapbox Directions: up to 3 distinct routes (see "Getting three routes"), cached 30 min
  2. Checkpoints  every 10/25/50 mi along each route, plus the destination
  3. Cells        the weather grid cells and time window those checkpoints and the heatmap need
Browser
  4. Weather      fetches those cells' hourly forecasts from Open-Meteo, 100 per request
POST /api/plan        (server, with the forecasts)
  5. ETAs         departure + driving time to that point, from Mapbox's per-segment durations
  6. Risk         each checkpoint classified at its ETA using the risk and load rules
  7. Summaries    miles per risk level, average risk
  8. Ranking      priority order, plus an explanation
  9. Heatmap      risk level per corridor cell for each hour 0–48 after departure
```

All the logic (routes, ETAs, risk, ranking) runs in the backend. The frontend displays the result, and moving the slider makes no network requests.

### Why the browser fetches the weather

Open-Meteo's free tier limits requests per IP address. Cloud hosts like Render send all outbound traffic from IPs shared by many apps, and on the deployed app those IPs were already over Open-Meteo's quota, so every plan failed. Fetching from the browser gives each visitor their own quota. Open-Meteo needs no key, so no secret reaches the browser, and the Mapbox token stays on the server.

The backend still owns the request: it tells the browser exactly which URL, parameters and cells to fetch. It then validates the returned forecasts strictly: only cells it asked for, one finite, plausible number (or null) per hour, the right variables. A visitor who tampered with the data would only mislead themselves.

If `OPEN_METEO_API_KEY` is set, or a client calls `/api/plan` without forecasts, the server fetches the weather itself, using the same code path that's tested.

### Risk rules (`backend/planner/risk.py`)

| Condition | Low | Moderate | High | Severe | No Travel |
|---|---|---|---|---|---|
| Wind (mph) | < 25 | 25–34 | 35–44 | 45–54 | ≥ 55 |
| Rain (in/hr) | < 0.10 | 0.10–0.25 | 0.25–0.50 | 0.50–1.00 | > 1.00 |
| Snow (in/hr) | < 0.5 | 0.5–1.0 | 1.0–2.0 | 2.0–3.0 | > 3.0 |

Load rules: wind ≥ 55 mph → No Travel for any load; wind 45–54 mph and load > 30,000 lb → No Travel; wind 35–44 mph and load > 40,000 lb → Severe.

**Interpretations of points the spec leaves open:**

- **Shared boundaries** (e.g. rain 0.25 sits in both Moderate and High). The wind row (`<25`, `25–34`) shows each band includes its lower bound, so that rule applies everywhere: 0.25 in/hr is High and 34.9 mph is Moderate. The No Travel column is followed literally: wind ≥ 55 is inclusive, while rain > 1.00 and snow > 3.0 are exclusive, so 1.00 in/hr is still Severe.
- **Load thresholds are strict:** exactly 30,000 or 40,000 lb does not trigger them. Load rules can only raise the wind level, never lower it.
- **Checkpoint risk** is the worst of wind (after load rules), rain and snow.
- **Wind** means sustained 10 m wind speed, as in the table. Gusts are shown but not classified, since that would be a rule the spec doesn't contain.
- **Rain** = Open-Meteo `rain + showers` (liquid, preceding hour). **Snow** = `snowfall` in inches per hour.
- **Missing data:** if any reading is missing, the checkpoint is **Unknown**. It isn't treated as safe, it's excluded from average risk, and a warning reports how many miles are affected.

### Recommendation (`backend/planner/planner.py`)

Routes are sorted on a tuple, compared strictly in priority order. There is no weighted score.

1. **Fewest No Travel miles.** This is my addition, for safety. Read literally, the spec would prefer a route with 10 No Travel miles over one with 20 Severe miles, which contradicts the meaning of "No Travel".
2. Fewest Severe miles
3. Fewest High miles
4. Lowest average risk
5. Shortest travel time

- **Miles per risk level:** each checkpoint represents the road from halfway to the previous checkpoint to halfway to the next, so the miles add up exactly to the route length.
- **Average risk** is an ordinal score (Low 0, Moderate 1, High 2, Severe 3, No Travel 4), averaged and weighted by miles.
- **Ties:** miles are compared to 0.1 mi and average risk to 0.01, so floating-point noise can't decide. Python's sort is stable, so a complete tie keeps Mapbox's route order.
- **Explanation:** for each other route, the app names the first criterion that separated it from the winner, e.g. *"Beats Route A: ties on No Travel miles, but has fewer Severe miles (0 mi vs 25 mi)."*

### ETAs and forecast timing

- Mapbox returns a duration for every segment of the route, so ETAs reflect slow stretches instead of an average speed.
- Wind is an instantaneous value, so it uses the **nearest** forecast hour.
- Rain and snow are totals for the preceding hour, so they use the hour bucket **containing** the ETA.

### Getting three routes

Mapbox returns at most two alternatives, and often fewer (Dallas → Denver gets two). When there are fewer than three routes:

- The backend requests extra routes through via-points 15% and 30% of the trip distance to either side of the main route's midpoint. These requests run in parallel.
- Candidates that overlap an existing route by more than 90% are dropped.
- These routes are labelled **Detour** in the UI, with the extra time, and a warning explains why they exist.

### Heatmap and slider

- The corridor is sampled on and 20 mi either side of each route, snapped to a 0.2° grid. For each cell, the backend sends the risk level for every hour 0–48 after departure.
- On the map, each cell is a blurred circle coloured by its **exact** risk level, so the colours always match the checkpoints and legend.
- MapLibre's built-in `heatmap` layer was deliberately not used. It colours by point density, which would make clusters of Low-risk cells look High-risk.
- Each hour is stored as a feature property (`h0`…`h48`), so the slider only swaps one paint expression on the GPU. There is no network request and no data re-upload.

## Third-party services

| Service | Used for | Key | Limits |
|---|---|---|---|
| [Mapbox Directions API](https://docs.mapbox.com/api/navigation/directions/) | Routes, per-segment durations and distances | `MAPBOX_TOKEN` (server-side only) | Free monthly tier; at most 2 alternatives per request; car profile, so durations are car-based |
| [Mapbox Geocoding API v6](https://docs.mapbox.com/api/search/geocoding/) | Address autocomplete (US only) | same token, proxied through `/api/geocode` | Free monthly tier |
| [Open-Meteo Forecast API](https://open-meteo.com/en/docs) | Hourly wind, gusts, rain, showers, snowfall | none: fetched by the visitor's browser (optional `OPEN_METEO_API_KEY` switches to server-side fetching from the paid endpoint) | Free tier: non-commercial, < 10,000 calls/day, 600/min; **each location counts as a call** |
| [MapLibre GL JS](https://maplibre.org/) | WebGL map, routes, checkpoints, heatmap | none | Open source |
| [OpenFreeMap](https://openfreemap.org/) | Basemap tiles (Positron style) | none | Free, no key |

To stay within Open-Meteo's quota:
- Weather is fetched once per unique grid cell: 0.1° for checkpoints, 0.2° for the heatmap. Overlapping routes share cells. A Denver → Salt Lake City plan needs about 300 cells.
- Up to 100 locations go in each request, two requests at a time, checkpoint cells first.
- A coast-to-coast trip at 10-mile checkpoints needs about 1,150 cells, more than the 600-per-minute limit. On the first rate-limit response the browser says so, waits a minute once, and carries on. If a batch still fails, only those cells become Unknown, and heatmap cells are lost before checkpoint cells.
- Forecasts and routes are cached in memory for 30 minutes, so changing only the load or interval returns in well under a second.

Python dependencies: Django, requests, gunicorn, whitenoise, python-dotenv. JavaScript dependencies: React and maplibre-gl.

## Project structure

```
backend/
  config/            settings, urls, wsgi
  planner/
    risk.py          thresholds, load rules, reasons (no I/O; fully unit-tested)
    geo.py           distances, checkpoints, ETA interpolation, corridor points, route overlap
    providers.py     Mapbox and Open-Meteo clients: retries, timeouts, caching, user-safe errors,
                     validation of browser-sent forecasts
    planner.py       forecast_request() and plan_trip(): the pipeline above, ranking, explanation, heatmap
    views.py         /api/forecasts, /api/plan, /api/geocode, /api/health with input validation
    tests/           110 tests
frontend/src/
  App.jsx            page state (plain useState)
  api.js             API client, including the browser-side Open-Meteo fetch
  display.js         risk and route colours, formatting
  components/        TripForm, PlaceInput, RouteList, RouteMap, ForecastSlider
Dockerfile           builds React, then serves the API and app with gunicorn
render.yaml          Render deployment blueprint
```

There's no database, because nothing needs to be stored.

## API

`POST /api/forecasts` takes the trip below and returns what the browser should fetch: `{"source": "browser", "url", "params", "cells": [[lat, lon], …], "batch_size"}`, or `{"source": "server"}` if the server has a paid Open-Meteo key.

`POST /api/plan` takes the same trip, plus optional `"forecasts": [{"lat", "lon", "hourly": {variable: [hourly values]}}]` with one item per requested cell.

```json
{ "origin_lat": 39.74, "origin_lon": -104.99, "destination_lat": 40.76, "destination_lon": -111.89,
  "departure": "2026-12-10T14:00:00Z", "load_lb": 42000, "interval_miles": 25 }
```

- **200:** `recommendation` (route id and reasons), `routes` (summary, geometry, checkpoints, hourly truck positions), `heatmap` (cells with 49 hourly risk levels) and `warnings`.
- **Validation:** load 0–80,000 lb; interval 10, 25 or 50; departure from 1 hour ago to 7 days ahead; origin and destination must differ.
- **Errors:** `400` invalid input (one message per field) or invalid forecasts, `422` no drivable route, `502` an external service failed or rate-limited us (reported immediately, never waited on). Messages never include API keys.

`GET /api/geocode?q=denver` returns up to 5 US places. `GET /api/health` is the health check.

## Running locally

Requires Python 3.12+ and Node 20+. You need a free [Mapbox token](https://account.mapbox.com/access-tokens/).

```bash
cp .env.example .env              # set MAPBOX_TOKEN (and DJANGO_SECRET_KEY)

# Terminal 1: API on http://127.0.0.1:8000
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py runserver

# Terminal 2: app on http://localhost:5173 (proxies /api to Django)
cd frontend
npm install
npm run dev
```

**Tests:** `cd backend && .venv/bin/python manage.py test`. The suite covers every threshold boundary, the load rules, checkpoint spacing, ETAs, ranking and tie-breaks, missing weather, external API failures and invalid input. All external calls are mocked.

**Production build locally:**

```bash
docker build -t truck-routing .
docker run -p 8080:8000 --env-file .env -e DJANGO_DEBUG=false truck-routing   # http://localhost:8080
```

## Deployment (Render)

1. Push the repository to GitHub.
2. In Render, choose **New → Blueprint** and select the repository. `render.yaml` defines a Docker web service, a generated `DJANGO_SECRET_KEY` and a health check.
3. Enter `MAPBOX_TOKEN` when prompted. Render's hostname is allowed automatically.

The app runs one gunicorn worker with 8 threads, so all requests share the in-memory cache.

## Known limitations

- **Car travel times.** Mapbox has no truck profile, so durations assume car speeds and no truck restrictions.
- **Detour routes can be long** when only one sensible road exists (e.g. Seattle → Portland). They are labelled, not hidden.
- **Forecast resolution.** Weather is sampled on a 0.1° grid (about 7 mi), which is close to the forecast models' resolution.
- **Free-tier weather quota** allows a few dozen fresh trip plans per day. Repeated plans come from the cache.
- **The cache is in memory**, so it resets on restart and isn't shared across instances. That's fine for one instance; scaling out would need Redis.
