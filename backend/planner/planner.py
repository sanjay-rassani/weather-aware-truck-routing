"""Trip planning: routes -> checkpoints -> weather at each ETA -> risk -> summaries -> ranking.

The result is a JSON-ready dict (see PLAN.md, "Response contract").
"""

import math
from datetime import datetime, timedelta

from planner import geo, providers
from planner.risk import RiskLevel, assess

INTERVAL_CHOICES = (10, 25, 50)
FORECAST_HOURS = 48
CHECKPOINT_GRID_DEG = 0.1  # ~7 mi: close to the forecast models' resolution
CORRIDOR_GRID_DEG = 0.2  # coarser grid for the heatmap keeps weather lookups within free-tier limits
CORRIDOR_OFFSET_MILES = 20
CORRIDOR_STATIONS_PER_ROUTE = 40
ROUTE_NAMES = "ABC"
RISK_LABELS = [level.label for level in RiskLevel] + ["Unknown"]

# Ranking criteria in priority order: (summary key, noun, comparative phrase, compare precision).
# No Travel miles come first: a documented safety addition to the assessment's order (PLAN.md).
RANKING = (
    ("no_travel_miles", "No Travel miles", "fewer No Travel miles", 1),
    ("severe_miles", "Severe miles", "fewer Severe miles", 1),
    ("high_miles", "High miles", "fewer High miles", 1),
    ("average_risk", "average risk", "lower average risk", 2),
    ("duration_hours", "travel time", "shorter travel time", 2),
)


def _prepare(origin: geo.LatLon, destination: geo.LatLon, departure: datetime, interval_miles: int) -> dict:
    """Routes, their checkpoints, and the weather grid cells and time window needed to score them."""
    options = providers.fetch_routes(origin, destination)
    stops = [geo.checkpoints(option.track, interval_miles) for option in options]
    corridor = _corridor_cells(options)
    checkpoint_cells = [geo.snap(stop.point, CHECKPOINT_GRID_DEG) for route in stops for stop in route]

    # One weather window covers every checkpoint ETA and the 0-48 h slider.
    window_start = departure.replace(minute=0, second=0, microsecond=0)
    longest_hours = max(option.track.total_seconds for option in options) / 3600
    return {
        "options": options,
        "stops": stops,
        "corridor": corridor,
        "cells": list(dict.fromkeys(checkpoint_cells + corridor)),
        "window_start": window_start,
        "window_hours": max(FORECAST_HOURS, math.ceil(longest_hours)) + 1,
    }


def forecast_request(origin: geo.LatLon, destination: geo.LatLon, departure: datetime, interval_miles: int) -> dict:
    """What the browser should fetch from Open-Meteo: the URL, query parameters and grid cells."""
    trip = _prepare(origin, destination, departure, interval_miles)
    return {
        "url": providers.OPEN_METEO_URL,
        "params": providers.weather_params(trip["window_start"], trip["window_hours"]),
        "cells": [[lat, lon] for lat, lon in trip["cells"]],
        "batch_size": providers.WEATHER_BATCH_SIZE,
    }


def plan_trip(
    origin: geo.LatLon,
    destination: geo.LatLon,
    departure: datetime,
    load_lb: int,
    interval_miles: int,
    forecasts: list | None = None,
) -> dict:
    """Score and rank the routes. `forecasts` are browser-fetched Open-Meteo results; without
    them the server fetches the weather itself."""
    trip = _prepare(origin, destination, departure, interval_miles)
    options, stops, corridor = trip["options"], trip["stops"], trip["corridor"]
    window_start, window_hours = trip["window_start"], trip["window_hours"]
    offset = (departure - window_start).total_seconds()  # departure's position inside the first hour
    if forecasts is None:
        weather = providers.fetch_weather(trip["cells"], window_start, window_hours)
    else:
        weather = providers.parse_forecasts(forecasts, trip["cells"], window_hours)

    routes = [
        _build_route(ROUTE_NAMES[i], option, stops[i], weather, departure, offset, load_lb)
        for i, option in enumerate(options)
    ]
    ranked = rank_routes(routes)
    for position, route in enumerate(ranked, start=1):
        route["rank"] = position

    return {
        "departure": _iso(departure),
        "load_lb": load_lb,
        "interval_miles": interval_miles,
        "recommendation": {"route_id": ranked[0]["id"], "reasons": explain(ranked)},
        "routes": routes,
        "heatmap": _heatmap(corridor, weather, offset, load_lb),
        "warnings": _warnings(routes, ranked[0]),
    }


def _build_route(route_id, option, stops, weather, departure, offset, load_lb) -> dict:
    checkpoints = []
    miles_by_risk = dict.fromkeys(RISK_LABELS, 0.0)
    weighted_score = known_miles = 0.0

    for stop in stops:
        series = weather.get(geo.snap(stop.point, CHECKPOINT_GRID_DEG), {})
        reading = providers.reading_at(series, offset + stop.elapsed_seconds)
        result = assess(reading.wind_mph, reading.rain_in_hr, reading.snow_in_hr, load_lb)

        miles_by_risk[result.label] += stop.covered_miles
        if result.level is not None:
            weighted_score += int(result.level) * stop.covered_miles
            known_miles += stop.covered_miles

        checkpoints.append({
            "mile": round(stop.mile, 1),
            "lat": round(stop.point[0], 5),
            "lon": round(stop.point[1], 5),
            "eta": _iso(departure + timedelta(seconds=stop.elapsed_seconds)),
            "weather": {
                "wind_mph": reading.wind_mph,
                "gust_mph": reading.gust_mph,
                "rain_in_hr": reading.rain_in_hr,
                "snow_in_hr": reading.snow_in_hr,
            },
            "risk": result.label,
            "risk_score": None if result.level is None else int(result.level),
            "reasons": result.reasons,
        })

    track = option.track
    return {
        "id": route_id,
        "name": f"Route {route_id}",
        "roads": option.summary,
        "via_waypoint": option.via_waypoint,
        "arrival": _iso(departure + timedelta(seconds=option.duration_seconds)),
        "summary": {
            "distance_miles": round(option.distance_miles, 1),
            "duration_hours": round(option.duration_seconds / 3600, 2),
            "no_travel_miles": round(miles_by_risk["No Travel"], 1),
            "severe_miles": round(miles_by_risk["Severe"], 1),
            "high_miles": round(miles_by_risk["High"], 1),
            "unknown_miles": round(miles_by_risk["Unknown"], 1),
            "average_risk": round(weighted_score / known_miles, 2) if known_miles else None,
            "distribution": {label: round(miles, 1) for label, miles in miles_by_risk.items()},
        },
        "geometry": {"type": "LineString", "coordinates": [[round(lon, 5), round(lat, 5)] for lat, lon in track.points]},
        "hourly_positions": [[round(lon, 5), round(lat, 5)] for lat, lon in geo.hourly_positions(track, FORECAST_HOURS)],
        "checkpoints": checkpoints,
    }


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _ranking_key(route: dict) -> tuple:
    summary = route["summary"]
    return tuple(
        math.inf if summary[key] is None else round(summary[key], digits)
        for key, _, _, digits in RANKING
    )


def rank_routes(routes: list[dict]) -> list[dict]:
    """Best first, comparing criteria strictly in priority order.

    Python's sort is stable, so routes equal on every criterion keep the provider's order.
    """
    return sorted(routes, key=_ranking_key)


def explain(ranked: list[dict]) -> list[str]:
    """One sentence per other route, naming the first criterion that separated it from the winner."""
    best = ranked[0]
    best_key = _ranking_key(best)
    reasons = []
    for other in ranked[1:]:
        other_key = _ranking_key(other)
        for i, (key, _, comparative, _) in enumerate(RANKING):
            if best_key[i] != other_key[i]:
                tied = [noun for _, noun, _, _ in RANKING[:i]]
                lead = f"ties on {_join(tied)}, but has" if tied else "has"
                reasons.append(
                    f"Beats {other['name']}: {lead} {comparative} "
                    f"({_format(key, best['summary'][key])} vs {_format(key, other['summary'][key])})."
                )
                break
        else:
            reasons.append(f"Ties {other['name']} on every criterion; listed first by the routing service.")
    return reasons


def _format(key: str, value: float | None) -> str:
    if value is None:
        return "unknown"
    if key == "average_risk":
        return f"{value:.2f}"
    if key == "duration_hours":
        return f"{value:.1f} h"
    return f"{value:g} mi"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _corridor_cells(options: list[providers.RouteOption]) -> list[geo.LatLon]:
    cells: dict[geo.LatLon, None] = {}
    for option in options:
        spacing = max(10.0, option.track.total_miles / CORRIDOR_STATIONS_PER_ROUTE)
        for point in geo.corridor_points(option.track, spacing, CORRIDOR_OFFSET_MILES):
            cells[geo.snap(point, CORRIDOR_GRID_DEG)] = None
    return list(cells)


def _heatmap(cells: list[geo.LatLon], weather: dict, offset: float, load_lb: int) -> dict:
    """Risk score (0-4, or None if unknown) at every corridor cell for each hour after departure."""
    points = []
    for cell in cells:
        series = weather.get(cell)
        if not series:
            continue
        risk = []
        for hour in range(FORECAST_HOURS + 1):
            reading = providers.reading_at(series, offset + hour * 3600)
            level = assess(reading.wind_mph, reading.rain_in_hr, reading.snow_in_hr, load_lb).level
            risk.append(None if level is None else int(level))
        points.append({"lat": cell[0], "lon": cell[1], "risk": risk})
    return {"hours": FORECAST_HOURS, "points": points}


def _warnings(routes: list[dict], best: dict) -> list[str]:
    warnings = []
    if len(routes) < len(ROUTE_NAMES):
        warnings.append(f"Only {len(routes)} distinct route(s) exist between these locations.")
    for route in routes:
        if route["via_waypoint"]:
            warnings.append(
                f"{route['name']} is a detour through an extra waypoint: the routing service returned "
                "fewer than three alternatives."
            )
        if route["summary"]["unknown_miles"]:
            warnings.append(
                f"Weather is unavailable for {route['summary']['unknown_miles']:g} mi of {route['name']}; "
                "those checkpoints are marked Unknown and excluded from average risk."
            )
    if best["summary"]["no_travel_miles"]:
        warnings.append("Every route crosses No Travel conditions. Consider delaying departure.")
    return warnings
