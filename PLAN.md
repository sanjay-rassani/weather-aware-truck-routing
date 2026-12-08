# Weather-Aware Truck Routing — Implementation Plan

Status: **approved** (2026-12-08). Decisions approved as recommended — see [Approved decisions](#approved-decisions).

---

# Phase 1: Assessment analysis

## What the PDF actually requires

| Area | Requirement | Notes |
|---|---|---|
| Inputs | Origin, destination, departure date/time, load weight | |
| Routes | **3 route options** from a routing API | Getting exactly 3 is the main technical risk (see below) |
| Sampling | Weather every **10 / 25 / 50 mi**, at the truck's **ETA** at each checkpoint | The user picks the interval |
| Risk | Thresholds table + load rules | Some boundaries are ambiguous (see below) |
| Recommendation | Fewest Severe mi → fewest High mi → lowest avg risk → shortest time | "Average risk" isn't defined |
| Map | All routes, checkpoints, risk levels, ETAs, summaries | |
| Heatmap | Weather heatmap along the **trip corridor**, with a **0–48 h forecast slider** | |
| Deliverables | GitHub repo, hosted app, 5–10 min Loom | README and `.env.example` are additions, and good ones |
| Scoring | 40% logic · **40% UI/map/heatmap smoothness and performance** · 15% code quality · 5% docs | "Prioritize correctness and clarity over extra features" |

The word "performance" in the 40% UI line shapes the design. The slider must feel instant, so no network call can happen when it moves.

## Ambiguities and proposed interpretations

1. **Overlapping endpoints** (Rain `0.10–0.25` next to `0.25–0.50`). The wind row is unambiguous (`<25`, `25–34`, `≥55`), so it shows the convention: lower bound inclusive. Apply that to every band. The top band keeps its explicit `>`:
   - Rain: `<0.10` Low · `[0.10, 0.25)` Moderate · `[0.25, 0.50)` High · `[0.50, 1.00]` Severe · `>1.00` No Travel
   - Snow: same pattern, with 3.0 counting as Severe
   - Wind: `[25, 35)` Moderate and so on, so 34.6 mph counts as Moderate, not a gap.
2. **Combining conditions.** Checkpoint risk = the worst of wind, rain and snow. The load rules can only raise the wind level, never lower it. "Load" means load weight as entered, and `>30,000` / `>40,000` are strict, so exactly 30,000 lb doesn't trigger.
3. **Wind measure.** Sustained 10 m wind, which is what the table describes. Gusts are shown in the popup but not classified, because classifying them would be a rule the PDF doesn't contain.
4. **Rain rate** = Open-Meteo `rain + showers` (both liquid, in/hr, preceding hour). **Snow rate** = `snowfall` (depth, in/hr).
5. **"Severe miles" and No Travel.** Read literally, a route with 10 No Travel miles beats one with 20 Severe miles. That contradicts what "No Travel" means. **Decision:** rank by No Travel miles first as a documented safety rule, then follow the PDF order exactly.
6. **Miles per checkpoint.** Each checkpoint covers half the gap to its previous and next neighbour, so the attributed miles add up exactly to route distance.
7. **Average risk.** An ordinal score (Low 0, Moderate 1, High 2, Severe 3, No Travel 4), averaged and weighted by distance.
8. **Tie-breaking.** Miles are compared rounded to 0.1, average risk to 0.01 (to avoid float noise). The final tie-break is the provider's route order, so the result is fully deterministic.
9. **What the slider means.** Hours after departure (0–48). The heatmap shows the forecast for the whole corridor at that hour. A truck marker on each route shows where the truck would be at that moment, which links the slider to the ETA concept.
10. **Missing weather.** Checkpoints without data are marked **Unknown**, excluded from the average, and reported as "unknown miles" with a warning. If weather fails entirely, the API returns a 502, because a recommendation would be meaningless.
11. **Departure window.** From now (with a little tolerance) up to +7 days, so ETA + 48 h stays inside the reliable forecast range.
12. **Time zones.** The browser sends UTC, and ETAs are displayed in the browser's time zone with a label.
13. **Region.** US only (the PDF's miles and pounds imply it), enforced in geocoding.

---

# Phase 2: Technology and API selection

## What was checked

| Need | Option | Finding | Verdict |
|---|---|---|---|
| Alternative routes | **OpenRouteService** | Has a truck (HGV) profile, but the public API **caps alternative routes at 100 km** | ❌ Unusable for long-haul |
| | **Google Routes API** | Up to 3 alternatives; 10k free Essentials requests/month; needs a billing account | Viable but heavier to set up |
| | **Mapbox Directions** | `alternatives=true` returns **up to 2 alternatives (3 routes total)**, **not guaranteed**. Per-segment `annotations=duration,distance` makes ETAs accurate | ✅ **Selected** |
| | OSRM demo server | Not for production use | ❌ |
| Geocoding / autocomplete | **Mapbox Geocoding** | Same token, `autocomplete=true`, US filter | ✅ One provider for both |
| Weather | **Open-Meteo** | No key; hourly `wind_speed_10m`, `rain`, `showers`, `snowfall`; mph/inch units; many locations per request; US data comes from HRRR/GFS. Free tier: **<10k calls/day, 5k/hour, 600/min, non-commercial**, and **each location counts as a call** | ✅ **Selected**, with mitigations |
| Map | **MapLibre GL JS** | WebGL, GPU-rendered heatmap layer built in, no key | ✅ |
| Basemap tiles | **OpenFreeMap** (Positron style) | Free vector tiles, no key, so no token in the frontend | ✅ (fallback: CARTO raster) |

## Limitations that affect the assessment

1. **Mapbox doesn't always return 3 routes.** When it returns fewer, the backend asks for extra routes through a via-waypoint pushed sideways from the main route's midpoint, on each side. It drops near-duplicates (over 90% overlap). The UI labels these routes "Alternative via waypoint". This guarantees 3 routes for normal trips. For some trips (e.g. across a single bridge) only near-identical routes may exist, and the UI will say so.
2. **Mapbox uses car speeds** and has no truck profile, so travel times are car-based. This is documented rather than inventing a truck speed factor.
3. **Open-Meteo quota.** A 1,500 mi trip at 10 mi spacing is roughly 450 checkpoints plus heatmap points. Mitigations:
   - Snap all points to a 0.1° grid and dedupe. Overlapping routes share cells.
   - Make one weather fetch per unique cell that covers the whole time window. It feeds both the checkpoints and the heatmap.
   - Cache cells in Django's in-memory cache for 30 minutes.
   - Support an optional `OPEN_METEO_API_KEY` for the paid endpoint.

   Even so, the free tier supports only a few dozen plans a day on the hosted demo, which is fine for an assessment. The free-tier terms are also non-commercial, which matches this use.
4. **Snowfall units.** Not yet confirmed whether `precipitation_unit=inch` also converts `snowfall`. Check against a live response in M3 before trusting it.
5. **Accounts.** Mapbox needs an account and token; confirm the exact free Directions quota on signup.

## Architecture (lean)

```
React (Vite)  ──POST /api/plan──▶  Django (plain views, no DRF, no DB)
   │          ──GET /api/geocode─▶     ├─ providers.py ─▶ Mapbox Directions/Geocoding
   │                                   │                ─▶ Open-Meteo (batched, cached)
MapLibre + OpenFreeMap tiles           ├─ geo.py      (distance, checkpoints, ETA, corridor)
                                       ├─ risk.py     (pure classification + reasons)
                                       └─ planner.py  (orchestrate, summarize, rank, explain)
```

- **No database.** The app stores nothing. Django runs without a database or auth apps, and tests use `SimpleTestCase`.
- **Validation** uses a Django `forms.Form` on the JSON body, so there's no extra dependency.
- **API keys stay on the backend.** The frontend calls only our own API and the keyless tile server.
- **One request does all the work.** `/api/plan` returns routes, checkpoints, summaries, the recommendation and the heatmap grid in one go. Each heatmap point carries 49 hourly risk values (`h0`…`h48`) as feature properties.
- **Why the slider is smooth.** Moving it calls `setPaintProperty('heatmap-weight', ['get', 'h' + hour])`. That is a GPU-only change: no network call, no data re-upload, no React re-render of the map.
- **Deployment.** One multi-stage Dockerfile (Node builds the React app; Python serves it with gunicorn + whitenoise), deployed on **Render**. One URL, no CORS. Render's free tier sleeps after inactivity (about 50 s cold start); the $7 tier is recommended for the evaluation window.

## Response contract (abridged)

```json
{
  "recommended_route_id": "B",
  "recommendation_reason": "Route B has 0 Severe miles vs 25 (A) and 40 (C).",
  "routes": [{
    "id": "B", "geometry": {"type": "LineString", "...": "..."},
    "distance_miles": 781.2, "duration_hours": 11.9, "arrival": "...",
    "summary": {"no_travel_miles": 0, "severe_miles": 0, "high_miles": 12.5,
                "average_risk": 0.41, "distribution": {"Low": 600, "...": 0}, "unknown_miles": 0},
    "checkpoints": [{"mile": 25, "lat": 0, "lon": 0, "eta": "...",
                     "weather": {"wind_mph": 38, "gust_mph": 51, "rain_in_hr": 0.02, "snow_in_hr": 0},
                     "risk": "Severe",
                     "reasons": ["Wind 38 mph → High", "Load 42,000 lb > 40,000 with wind 35–44 → Severe"]}]
  }],
  "heatmap": {"start": "...", "points": [{"lat": 0, "lon": 0, "h": [0, 1, 1, 2]}]},
  "warnings": []
}
```

## Project structure

```
backend/
  manage.py, requirements.txt         # django, requests, gunicorn, whitenoise, python-dotenv
  config/settings.py, urls.py, wsgi.py
  planner/
    risk.py        # thresholds, load rules, classify() -> (level, reasons)
    geo.py         # haversine, checkpoints at interval, ETA interpolation, corridor points
    providers.py   # Mapbox routes (+via fallback), geocode, Open-Meteo batch+cache
    planner.py     # plan_trip(): build routes → weather → risk → summary → rank → explain
    views.py       # /api/plan, /api/geocode, /api/health, input form
    tests/         # test_risk, test_geo, test_providers, test_planner, test_views
frontend/
  index.html, package.json, vite.config.js
  src/ main.jsx, App.jsx, api.js, risk.js (colors/labels), styles.css
       components/ TripForm.jsx, PlaceInput.jsx, RouteMap.jsx, RouteList.jsx, ForecastSlider.jsx
Dockerfile, .env.example, .gitignore, README.md
```

About 25 source files. The frontend is plain JavaScript (JSX) with one CSS file: no Tailwind, no state library, no UI kit.

---

# Phase 3: Milestones

| # | What | Files | Tests / verification | Done when |
|---|---|---|---|---|
| **M0** | Scaffolding: git init, Django without a DB, Vite React, env handling, `/api/health` | `config/*`, `frontend/*`, `.env.example`, `.gitignore` | `manage.py test` runs; both dev servers start; the frontend fetches health through the Vite proxy | Clean skeleton with no secrets in git |
| **M1** | **Risk module**: banding, load rules, worst-of combination, reasons, ordinal scores | `risk.py`, `test_risk.py` | Table-driven tests on **every boundary** (24.99/25/34.99/35/44.99/45/54.99/55; 0.25, 0.50, 1.00, 1.0001; 3.0/3.01), load edges (30,000 vs 30,001 and 40,000 vs 40,001 at 35/44/45/54 mph), plus missing values | 100% branch coverage of `risk.py`; every reason string reads correctly |
| **M2** | **Geometry**: cumulative distance and time from Mapbox annotations, checkpoints every N miles plus the destination, ETA by interpolation, per-checkpoint mile attribution, corridor points, grid snapping, route-overlap check | `geo.py`, `test_geo.py` | Synthetic straight-line routes with known distance/duration: checkpoint count and spacing for 10/25/50, ETA math, attributed miles summing to the total, routes shorter than one interval | Accurate to <0.1 mi and <1 min on synthetic data |
| **M3** | **Providers**: Mapbox Directions (alternatives + via fallback + dedupe), geocoding, batched Open-Meteo with cache, hour lookup (precip uses the hour bucket containing the ETA) | `providers.py`, `test_providers.py` | Mocked HTTP: fewer than 3 routes triggers the fallback, timeouts/5xx/NoRoute raise clean errors, partial weather failure. **A manual live call to confirm units (snowfall in inches)** | Live Dallas→Denver call returns 3 routes; unit check recorded |
| **M4** | **Planner + API**: summaries, ranking (No Travel → Severe → High → avg → time), explanation, validation, error mapping (400/422/502) | `planner.py`, `views.py`, `test_planner.py`, `test_views.py` | Ranking at each priority level, ties, the float-rounding case, unknown weather, invalid inputs (same origin and destination, bad interval, negative or absurd load, past or far-future departure), provider failures → 502 | `curl` on a real trip returns the full contract; latency measured cold and cached |
| **M5** | **Form + results panel**: debounced autocomplete, datetime, load, interval, loading/error states, route comparison cards, recommendation explanation, risk distribution bar, checkpoint table | `App.jsx`, `TripForm.jsx`, `PlaceInput.jsx`, `RouteList.jsx`, `api.js`, `styles.css` | Manual run in the browser against the real backend | The whole flow works without the map |
| **M6** | **Map**: 3 distinct routes (recommended one emphasised), coloured checkpoint markers, popups (ETA, weather, risk, reasons), selection synced between list and map, fit to bounds | `RouteMap.jsx`, `risk.js` | Manual + a headless screenshot check | Clicking a route or card highlights it in both places |
| **M7** | **Heatmap + slider**: corridor heatmap from `h0..h48`, slider driving only a paint property, truck position markers, legend | `RouteMap.jsx`, `ForecastSlider.jsx` | Drag the slider across all 49 steps: no network calls (DevTools), no visible jank | Smooth slider; heatmap matches checkpoint risk at matching hours |
| **M8** | **Polish**: responsive layout, empty states, accessibility (labels, keyboard), copy | `styles.css`, components | Manual at mobile and desktop widths | Looks like a product |
| **M9** | **Deploy + docs**: Dockerfile, Render, README (setup, architecture, risk interpretations, API limitations), Loom script, interview Q&A based on the real code | `Dockerfile`, `README.md` | Hosted URL tested from a clean browser | Live app works without the local machine |

The Loom is recorded by the developer; an outline will be prepared. Interview notes are kept during development and turned into a Q&A at the end.

---

# Approved decisions

1. **No Travel ranking:** No Travel miles rank as priority 0, ahead of the PDF's order (documented safety rule).
2. **Providers:** Mapbox (routing + geocoding) and Open-Meteo (weather), with the disclosed limits. A Mapbox token is needed in `.env` before M3.
3. **Hosting:** a single Render service (free tier has cold starts; $7/month avoids them).
4. **Frontend language:** plain JavaScript (JSX).
5. **The PDF:** kept out of the repository via `.gitignore`.

---

# Sources

- [openrouteservice API restrictions](https://openrouteservice.org/restrictions/)
- [ORS forum: alternative routes limitation](https://ask.openrouteservice.org/t/alternative-routes-limitation-issues/6688)
- [Mapbox Directions API](https://docs.mapbox.com/api/navigation/directions)
- [Mapbox pricing](https://www.mapbox.com/pricing/)
- [Google Routes: alternative routes](https://developers.google.com/maps/documentation/routes/alternative-routes)
- [Google Routes API usage and billing](https://developers.google.com/maps/documentation/routes/usage-and-billing)
- [Open-Meteo terms](https://open-meteo.com/en/terms)
- [Open-Meteo forecast docs](https://open-meteo.com/en/docs)
- [Open-Meteo ECMWF docs (variable units)](https://open-meteo.com/en/docs/ecmwf-api)
- [Open-Meteo: multiple locations](https://openmeteo.substack.com/p/weather-data-for-multiple-locations)
- [HERE truck routing](https://docs.here.com/routing/docs/routing-v8-truck-routing)
