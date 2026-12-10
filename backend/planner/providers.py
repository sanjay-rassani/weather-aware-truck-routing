"""External services: Mapbox (routes, geocoding) and Open-Meteo (hourly forecasts).

Every HTTP failure becomes a ProviderError with a user-safe message. Messages never include
the request URL, because Mapbox URLs carry the access token.
"""

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
from django.core.cache import cache

from planner import geo

MAPBOX_DIRECTIONS_URL = "https://api.mapbox.com/directions/v5/mapbox/driving/{coords}"
MAPBOX_GEOCODE_URL = "https://api.mapbox.com/search/geocode/v6/forward"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_PAID_URL = "https://customer-api.open-meteo.com/v1/forecast"

TIMEOUT_SECONDS = (5, 15)  # (connect, read): fail fast on a dead connection, allow slow large responses
ROUTE_COUNT = 3
DUPLICATE_OVERLAP = 0.9  # a candidate sharing more than this share of an existing route is a duplicate
DETOUR_OFFSETS = (0.15, 0.3)  # sideways via-point offsets, as a share of the straight-line trip distance
WEATHER_BATCH_SIZE = 100
WEATHER_CACHE_SECONDS = 30 * 60
ROUTE_CACHE_SECONDS = 30 * 60
WEATHER_VARIABLES = ("wind_speed_10m", "wind_gusts_10m", "rain", "showers", "snowfall")


# One shared session reuses TLS connections. Retries cover dropped connections and transient
# gateway errors; 429 is not retried, since retrying a rate limit only makes it worse.
# respect_retry_after_header=False matters: by default urllib3 also retries a 429 or 503 that
# carries Retry-After, sleeping for however long the header says, which can hang a request for
# minutes. We'd rather report the rate limit right away.
SESSION = requests.Session()
SESSION.mount("https://", HTTPAdapter(max_retries=Retry(
    total=2, connect=2, read=1, backoff_factor=0.5, status_forcelist=(502, 503, 504), allowed_methods=("GET",),
    raise_on_status=False, respect_retry_after_header=False,
), pool_maxsize=8))


class ProviderError(Exception):
    """An external service failed. `status` is the HTTP status our API should return."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class RouteOption:
    track: geo.Track
    distance_miles: float
    duration_seconds: float
    summary: str
    via_waypoint: bool = False


def _get_json(service: str, url: str, params: dict) -> dict | list:
    try:
        response = SESSION.get(url, params=params, timeout=TIMEOUT_SECONDS)
    except requests.RequestException:
        raise ProviderError(f"{service} is unreachable. Please try again.") from None
    if response.status_code == 429:
        raise ProviderError(f"{service} rate limit reached. Please try again in a few minutes.")
    if response.status_code >= 500:
        raise ProviderError(f"{service} is temporarily unavailable. Please try again.")
    try:
        return response.json()
    except ValueError:
        raise ProviderError(f"{service} returned an invalid response.") from None


# --- Geocoding ---------------------------------------------------------------------------------


def geocode(query: str) -> list[dict]:
    """Autocomplete suggestions for a US place or address."""
    data = _get_json("Mapbox Geocoding", MAPBOX_GEOCODE_URL, {
        "q": query, "autocomplete": "true", "country": "us", "limit": 5, "access_token": settings.MAPBOX_TOKEN,
    })
    results = []
    for feature in data.get("features", []):
        lon, lat = feature["geometry"]["coordinates"]
        props = feature.get("properties", {})
        results.append({"label": props.get("full_address") or props.get("name", ""), "lat": lat, "lon": lon})
    return results


# --- Routing -----------------------------------------------------------------------------------


def fetch_routes(origin: geo.LatLon, destination: geo.LatLon) -> list[RouteOption]:
    """Up to three distinct routes: Mapbox's own alternatives, topped up with via-waypoint detours.

    Mapbox returns at most two alternatives, and often fewer. To still offer three choices we
    ask for routes through a point pushed sideways from the main route's midpoint, keeping only
    candidates that are not near-duplicates of a route we already have.

    Results are cached, so changing only the load or interval doesn't call Mapbox again.
    """
    key = f"routes:{origin[0]:.4f},{origin[1]:.4f}:{destination[0]:.4f},{destination[1]:.4f}"
    cached = cache.get(key)
    if cached is None:
        cached = _find_routes(origin, destination)
        cache.set(key, cached, ROUTE_CACHE_SECONDS)
    return cached


def _find_routes(origin: geo.LatLon, destination: geo.LatLon) -> list[RouteOption]:
    routes = _directions([origin, destination], alternatives=True)
    if not routes:
        raise ProviderError("No drivable route found between these locations.", status=422)

    distinct: list[RouteOption] = []
    for route in routes:
        _add_if_distinct(distinct, route)

    if len(distinct) < ROUTE_COUNT:
        vias = _detour_points(distinct[0].track, geo.haversine_miles(origin, destination))
        with ThreadPoolExecutor(max_workers=len(vias)) as pool:  # parallel: latency of one call, not four
            detours = pool.map(lambda via: _detour(origin, via, destination), vias)
        for route in detours:  # nearest offsets first, so the least extreme detours win
            if route and len(distinct) < ROUTE_COUNT:
                _add_if_distinct(distinct, route)
    return distinct


def _detour(origin: geo.LatLon, via: geo.LatLon, destination: geo.LatLon) -> RouteOption | None:
    try:
        routes = _directions([origin, via, destination], alternatives=False)
    except ProviderError:
        return None  # a failed detour is not fatal: we still have the main routes
    if not routes:
        return None
    r = routes[0]
    return RouteOption(r.track, r.distance_miles, r.duration_seconds, r.summary, via_waypoint=True)


def _add_if_distinct(routes: list[RouteOption], candidate: RouteOption) -> None:
    if all(geo.overlap_fraction(candidate.track, r.track) <= DUPLICATE_OVERLAP for r in routes):
        routes.append(candidate)


def _detour_points(main: geo.Track, straight_miles: float) -> list[geo.LatLon]:
    """Points left and right of the main route's midpoint, nearest offsets first."""
    middle = main.total_miles / 2
    before, _ = main.at_mile(middle - 5)
    centre, _ = main.at_mile(middle)
    after, _ = main.at_mile(middle + 5)
    heading = geo.bearing_degrees(before, after)
    points = []
    for share in DETOUR_OFFSETS:
        offset = max(straight_miles * share, 10)
        points += [geo.destination_point(centre, heading - 90, offset), geo.destination_point(centre, heading + 90, offset)]
    return points


def _directions(points: list[geo.LatLon], alternatives: bool) -> list[RouteOption]:
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    params = {
        "access_token": settings.MAPBOX_TOKEN,
        "alternatives": str(alternatives).lower(),
        "geometries": "geojson",
        "overview": "full",
        "annotations": "duration,distance",
    }
    if len(points) > 2:
        params["waypoints"] = f"0;{len(points) - 1}"  # middle points are pass-through, giving a single leg
    data = _get_json("Mapbox Directions", MAPBOX_DIRECTIONS_URL.format(coords=coords), params)

    code = data.get("code")
    if code in ("NoRoute", "NoSegment"):
        return []
    if code != "Ok":
        raise ProviderError(f"Mapbox Directions error: {data.get('message') or code}")
    return [_parse_route(route) for route in data.get("routes", [])]


def _parse_route(route: dict) -> RouteOption:
    points = [(lat, lon) for lon, lat in route["geometry"]["coordinates"]]
    seconds, meters = [], []
    for leg in route["legs"]:
        seconds += leg["annotation"]["duration"]
        meters += leg["annotation"]["distance"]
    try:
        track = geo.build_track(points, seconds, meters)
    except ValueError:
        raise ProviderError("Mapbox Directions returned inconsistent route data.") from None
    summary = ", ".join(leg.get("summary", "") for leg in route["legs"] if leg.get("summary"))
    return RouteOption(track, route["distance"] / geo.METERS_PER_MILE, route["duration"], summary)


# --- Weather -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    wind_mph: float | None
    gust_mph: float | None
    rain_in_hr: float | None
    snow_in_hr: float | None


Series = dict[str, list[float | None]]  # variable name -> hourly values starting at the window start


def fetch_weather(cells: list[geo.LatLon], start: datetime, hours: int) -> dict[geo.LatLon, Series]:
    """Hourly forecasts for grid cells over [start, start + hours], served from cache when possible.

    Cells whose batch failed are absent from the result. Raises only if nothing could be fetched.
    """
    start = start.replace(minute=0, second=0, microsecond=0)
    window = f"{start:%Y-%m-%dT%H}:{hours}"
    found: dict[geo.LatLon, Series] = {}
    missing = []
    for cell in dict.fromkeys(cells):
        cached = cache.get(f"wx:{cell[0]}:{cell[1]}:{window}")
        if cached is not None:
            found[cell] = cached
        else:
            missing.append(cell)

    batches = [missing[i:i + WEATHER_BATCH_SIZE] for i in range(0, len(missing), WEATHER_BATCH_SIZE)]
    errors = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for batch, result in zip(batches, pool.map(lambda b: _fetch_batch(b, start, hours), batches)):
            if isinstance(result, ProviderError):
                errors.append(result)
                continue
            for cell, series in zip(batch, result):
                cache.set(f"wx:{cell[0]}:{cell[1]}:{window}", series, WEATHER_CACHE_SECONDS)
                found[cell] = series

    if errors and not found:
        raise errors[0]
    return found


def weather_params(start: datetime, hours: int) -> dict:
    """Open-Meteo query for [start, start + hours], minus the coordinates. The browser uses the
    same parameters, so both weather sources return identical data."""
    end = start + timedelta(hours=hours)
    return {
        "hourly": ",".join(WEATHER_VARIABLES),
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "GMT",
        "start_hour": f"{start:%Y-%m-%dT%H:00}",
        "end_hour": f"{end:%Y-%m-%dT%H:00}",
    }


def _fetch_batch(cells: list[geo.LatLon], start: datetime, hours: int) -> list[Series] | ProviderError:
    params = {
        "latitude": ",".join(str(lat) for lat, _ in cells),
        "longitude": ",".join(str(lon) for _, lon in cells),
        **weather_params(start, hours),
    }
    url = OPEN_METEO_URL
    if settings.OPEN_METEO_API_KEY:
        url, params["apikey"] = OPEN_METEO_PAID_URL, settings.OPEN_METEO_API_KEY
    try:
        data = _get_json("Open-Meteo", url, params)
        if isinstance(data, dict) and data.get("error"):
            raise ProviderError(f"Open-Meteo error: {data.get('reason', 'unknown')}")
        locations = data if isinstance(data, list) else [data]
        if len(locations) != len(cells):
            raise ProviderError("Open-Meteo returned an unexpected number of locations.")
        return [{name: loc["hourly"][name] for name in WEATHER_VARIABLES} for loc in locations]
    except ProviderError as error:
        return error
    except (KeyError, TypeError):
        return ProviderError("Open-Meteo returned an invalid response.")


MAX_PLAUSIBLE_VALUE = 500  # far above any real wind (mph) or hourly precipitation (inches)


def parse_forecasts(forecasts: object, cells: list[geo.LatLon], hours: int) -> dict[geo.LatLon, Series]:
    """Validate Open-Meteo results that the browser fetched and sent to us.

    Each item is {"lat", "lon", "hourly"}: a cell we asked for and Open-Meteo's `hourly` object.
    Values must be finite, plausible numbers or null, one per hour of the window. Cells we didn't
    ask for are ignored (routes may have been recomputed since); cells with no data become Unknown.
    """
    invalid = ProviderError("Weather data sent by the browser is invalid. Please plan the trip again.", status=400)
    if not isinstance(forecasts, list):
        raise invalid
    wanted = set(cells)
    found: dict[geo.LatLon, Series] = {}
    for item in forecasts:
        try:
            cell, hourly = (item["lat"], item["lon"]), item["hourly"]
            if cell not in wanted:
                continue
            series = {name: hourly[name] for name in WEATHER_VARIABLES}
        except (KeyError, TypeError):
            raise invalid from None
        for values in series.values():
            if not isinstance(values, list) or len(values) != hours + 1 or not all(map(_plausible, values)):
                raise invalid
        found[cell] = series
    if not found:
        raise ProviderError("Weather data doesn't match the planned routes. Please plan the trip again.", status=400)
    return found


def _plausible(value: object) -> bool:
    if value is None:
        return True
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool)
        and math.isfinite(value) and 0 <= value <= MAX_PLAUSIBLE_VALUE
    )


def reading_at(series: Series, elapsed_seconds: float) -> Reading:
    """The forecast a truck meets `elapsed_seconds` after the window start.

    Wind is instantaneous, so it uses the nearest hour. Rain and snow are totals for the
    preceding hour, so they use the hour bucket that contains the moment: the value stamped
    at the next whole hour.
    """
    hours = elapsed_seconds / 3600
    nearest, bucket = math.floor(hours + 0.5), math.ceil(hours)  # half-up; round() would round half to even
    rain, showers = _value(series, "rain", bucket), _value(series, "showers", bucket)
    return Reading(
        wind_mph=_value(series, "wind_speed_10m", nearest),
        gust_mph=_value(series, "wind_gusts_10m", nearest),
        rain_in_hr=None if rain is None or showers is None else round(rain + showers, 3),
        snow_in_hr=_value(series, "snowfall", bucket),
    )


def _value(series: Series, name: str, index: int) -> float | None:
    values = series.get(name, [])
    return values[index] if 0 <= index < len(values) else None
