import math
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from planner import geo, providers
from planner.providers import ProviderError

MILE_DEG = 180 / (math.pi * geo.EARTH_RADIUS_MILES)
TOKEN = "secret-test-token"
DALLAS, DENVER = (32.78, -96.80), (39.74, -104.99)


def response(payload, status=200):
    return Mock(status_code=status, json=Mock(return_value=payload))


def mapbox_route(lon: float, miles: int = 100, summary: str = "I 35") -> dict:
    """A route due north along `lon`, one vertex per 5 miles, driven at 60 mph."""
    count = miles // 5
    coords = [[lon, 40 + i * 5 * MILE_DEG] for i in range(count + 1)]
    return {
        "geometry": {"coordinates": coords},
        "distance": miles * geo.METERS_PER_MILE,
        "duration": miles * 60,
        "legs": [{"summary": summary, "annotation": {"duration": [300] * count, "distance": [5 * geo.METERS_PER_MILE] * count}}],
    }


def directions(*routes, code="Ok"):
    return response({"code": code, "routes": list(routes)})


@override_settings(MAPBOX_TOKEN=TOKEN, OPEN_METEO_API_KEY="")
class RouteTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch("planner.providers.SESSION.get")
    def test_three_mapbox_routes_need_no_detours(self, get):
        get.return_value = directions(mapbox_route(-100), mapbox_route(-99.5), mapbox_route(-100.5))
        routes = providers.fetch_routes(DALLAS, DENVER)
        self.assertEqual(len(routes), 3)
        self.assertEqual(get.call_count, 1)
        self.assertFalse(any(r.via_waypoint for r in routes))
        self.assertEqual(get.call_args.kwargs["params"]["alternatives"], "true")

    @patch("planner.providers.SESSION.get")
    def test_missing_routes_are_topped_up_with_distinct_detours(self, get):
        def fake_get(url, params, timeout):
            if params["alternatives"] == "true":
                return directions(mapbox_route(-100), mapbox_route(-99.5))
            via_lon = float(url.rsplit("/", 1)[1].split(";")[1].split(",")[0])
            # Detours are tried west first. West ones rejoin route A (a duplicate); the
            # nearer east one finds a new road; the far east one finds no road at all.
            if via_lon < -100:
                return directions(mapbox_route(-100))
            if via_lon < -99.6:
                return directions(mapbox_route(-100.5, summary="US 81"))
            return directions(code="NoRoute")

        get.side_effect = fake_get
        routes = providers.fetch_routes((40, -100), (41.4, -100))
        self.assertEqual(len(routes), 3)
        self.assertEqual([r.via_waypoint for r in routes], [False, False, True])
        self.assertEqual(routes[2].summary, "US 81")
        detour_params = [c.kwargs["params"] for c in get.call_args_list if c.kwargs["params"]["alternatives"] == "false"]
        self.assertTrue(detour_params and all(p["waypoints"] == "0;2" for p in detour_params))

    @patch("planner.providers.SESSION.get")
    def test_failed_detours_still_return_available_routes(self, get):
        get.side_effect = lambda url, params, timeout: (
            directions(mapbox_route(-100)) if params["alternatives"] == "true" else response({}, status=503)
        )
        routes = providers.fetch_routes(DALLAS, DENVER)
        self.assertEqual(len(routes), 1)

    @patch("planner.providers.SESSION.get")
    def test_route_parsing(self, get):
        get.return_value = directions(mapbox_route(-100, miles=100, summary="I 35"), mapbox_route(-99.5), mapbox_route(-99))
        route = providers.fetch_routes(DALLAS, DENVER)[0]
        self.assertAlmostEqual(route.distance_miles, 100)
        self.assertAlmostEqual(route.duration_seconds, 6000)
        self.assertAlmostEqual(route.track.total_miles, 100)
        self.assertEqual(route.track.points[0], (40, -100))  # converted from Mapbox [lon, lat]
        self.assertEqual(route.summary, "I 35")

    @patch("planner.providers.SESSION.get")
    def test_no_route_is_a_422(self, get):
        for code in ("NoRoute", "NoSegment"):
            get.return_value = directions(code=code)
            with self.subTest(code=code), self.assertRaises(ProviderError) as ctx:
                providers.fetch_routes(DALLAS, DENVER)
            self.assertEqual(ctx.exception.status, 422)

    @patch("planner.providers.SESSION.get")
    def test_mapbox_error_code_is_a_502(self, get):
        get.return_value = response({"code": "InvalidInput", "message": "Coordinate is invalid"}, status=422)
        with self.assertRaisesMessage(ProviderError, "Mapbox Directions error: Coordinate is invalid"):
            providers.fetch_routes(DALLAS, DENVER)

    @patch("planner.providers.SESSION.get")
    def test_inconsistent_annotations_are_rejected(self, get):
        bad = mapbox_route(-100)
        bad["legs"][0]["annotation"]["duration"].pop()
        get.return_value = directions(bad)
        with self.assertRaisesMessage(ProviderError, "inconsistent"):
            providers.fetch_routes(DALLAS, DENVER)


@override_settings(MAPBOX_TOKEN=TOKEN)
class HttpFailureTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def assert_fails(self, get_mock, message):
        with self.assertRaises(ProviderError) as ctx:
            providers.fetch_routes(DALLAS, DENVER)
        self.assertIn(message, str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertEqual(ctx.exception.status, 502)

    @patch("planner.providers.SESSION.get")
    def test_timeout(self, get):
        get.side_effect = requests.Timeout(f"https://api.mapbox.com/...?access_token={TOKEN}")
        self.assert_fails(get, "unreachable")

    @patch("planner.providers.SESSION.get")
    def test_rate_limit(self, get):
        get.return_value = response({}, status=429)
        self.assert_fails(get, "rate limit")

    @patch("planner.providers.SESSION.get")
    def test_server_error(self, get):
        get.return_value = response({}, status=500)
        self.assert_fails(get, "temporarily unavailable")

    @patch("planner.providers.SESSION.get")
    def test_invalid_json(self, get):
        get.return_value = Mock(status_code=200, json=Mock(side_effect=ValueError))
        self.assert_fails(get, "invalid response")


@override_settings(MAPBOX_TOKEN=TOKEN)
class GeocodeTests(SimpleTestCase):
    @patch("planner.providers.SESSION.get")
    def test_parses_features(self, get):
        get.return_value = response({"features": [
            {"geometry": {"coordinates": [-96.8, 32.78]}, "properties": {"full_address": "Dallas, Texas, United States"}},
            {"geometry": {"coordinates": [-84.8, 33.9]}, "properties": {"name": "Dallas"}},
        ]})
        self.assertEqual(providers.geocode("dall"), [
            {"label": "Dallas, Texas, United States", "lat": 32.78, "lon": -96.8},
            {"label": "Dallas", "lat": 33.9, "lon": -84.8},
        ])
        params = get.call_args.kwargs["params"]
        self.assertEqual((params["country"], params["autocomplete"]), ("us", "true"))


def open_meteo_location(hours=3, rain=0.1):
    values = [rain] * (hours + 1)
    return {"hourly": {"wind_speed_10m": [10] * (hours + 1), "wind_gusts_10m": [20] * (hours + 1),
                       "rain": values, "showers": values, "snowfall": [0] * (hours + 1)}}


@override_settings(OPEN_METEO_API_KEY="")
class WeatherTests(SimpleTestCase):
    start = datetime(2026, 12, 10, 14, 37, tzinfo=timezone.utc)

    def setUp(self):
        cache.clear()

    @patch("planner.providers.SESSION.get")
    def test_batches_requests_and_requests_the_window(self, get):
        get.side_effect = lambda url, params, timeout: response(
            [open_meteo_location()] * len(params["latitude"].split(","))
        )
        cells = [(30 + i * 0.1, -100.0) for i in range(250)]
        result = providers.fetch_weather(cells, self.start, hours=3)
        self.assertEqual(len(result), 250)
        self.assertEqual(get.call_count, 3)  # batches of 100, 100, 50
        params = get.call_args_list[0].kwargs["params"]
        self.assertEqual((params["start_hour"], params["end_hour"]), ("2026-12-10T14:00", "2026-12-10T17:00"))
        self.assertEqual((params["wind_speed_unit"], params["precipitation_unit"]), ("mph", "inch"))

    @patch("planner.providers.SESSION.get")
    def test_duplicate_cells_are_fetched_once_and_cache_is_reused(self, get):
        get.return_value = response([open_meteo_location()])
        providers.fetch_weather([(30.0, -100.0), (30.0, -100.0)], self.start, hours=3)
        providers.fetch_weather([(30.0, -100.0)], self.start, hours=3)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs["params"]["latitude"], "30.0")

    @patch("planner.providers.SESSION.get")
    def test_single_location_response_is_an_object(self, get):
        get.return_value = response(open_meteo_location())
        self.assertEqual(len(providers.fetch_weather([(30.0, -100.0)], self.start, hours=3)), 1)

    @patch("planner.providers.SESSION.get")
    def test_partial_failure_leaves_cells_missing(self, get):
        get.side_effect = [response([open_meteo_location()] * 100), response({}, status=503)]
        cells = [(30 + i * 0.1, -100.0) for i in range(150)]
        with patch("planner.providers.ThreadPoolExecutor") as pool:  # run batches in order for a deterministic test
            pool.return_value.__enter__.return_value.map = map
            result = providers.fetch_weather(cells, self.start, hours=3)
        self.assertEqual(len(result), 100)

    @patch("planner.providers.SESSION.get")
    def test_total_failure_raises(self, get):
        get.return_value = response({"error": True, "reason": "Latitude must be in range"}, status=400)
        with self.assertRaisesMessage(ProviderError, "Open-Meteo error: Latitude must be in range"):
            providers.fetch_weather([(30.0, -100.0)], self.start, hours=3)

    @patch("planner.providers.SESSION.get")
    def test_wrong_location_count_or_shape_fails(self, get):
        for payload in ([open_meteo_location()] * 2, [{"unexpected": 1}]):
            cache.clear()
            get.return_value = response(payload)
            with self.subTest(payload=str(payload)[:30]), self.assertRaises(ProviderError):
                providers.fetch_weather([(30.0, -100.0)], self.start, hours=3)

    @override_settings(OPEN_METEO_API_KEY="paid-key")
    @patch("planner.providers.SESSION.get")
    def test_api_key_uses_paid_endpoint(self, get):
        get.return_value = response([open_meteo_location()])
        providers.fetch_weather([(30.0, -100.0)], self.start, hours=3)
        self.assertEqual(get.call_args.args[0], providers.OPEN_METEO_PAID_URL)
        self.assertEqual(get.call_args.kwargs["params"]["apikey"], "paid-key")


class ReadingTests(SimpleTestCase):
    series = {
        "wind_speed_10m": [10, 20, 30, 40],
        "wind_gusts_10m": [15, 25, 35, 45],
        "rain": [0.0, 0.1, 0.2, None],
        "showers": [0.0, 0.05, 0.1, 0.1],
        "snowfall": [0.0, 0.5, 1.0, 1.5],
    }

    def test_wind_uses_nearest_hour_and_precip_uses_containing_hour(self):
        reading = providers.reading_at(self.series, 1.2 * 3600)  # 1h12m after the window start
        self.assertEqual((reading.wind_mph, reading.gust_mph), (20, 25))  # nearest hour: 1
        self.assertEqual(reading.rain_in_hr, 0.3)  # hour 1-2 bucket, stamped at 2: rain + showers
        self.assertEqual(reading.snow_in_hr, 1.0)

    def test_exact_hour(self):
        reading = providers.reading_at(self.series, 2 * 3600)
        self.assertEqual((reading.wind_mph, reading.rain_in_hr, reading.snow_in_hr), (30, 0.3, 1.0))

    def test_missing_component_makes_rain_unknown(self):
        self.assertIsNone(providers.reading_at(self.series, 2.5 * 3600).rain_in_hr)

    def test_outside_window_is_unknown(self):
        reading = providers.reading_at(self.series, 10 * 3600)
        self.assertEqual(reading, providers.Reading(None, None, None, None))

    def test_half_hours_round_up_consistently(self):
        self.assertEqual(providers.reading_at(self.series, 0.5 * 3600).wind_mph, 20)
        self.assertEqual(providers.reading_at(self.series, 1.5 * 3600).wind_mph, 30)


@override_settings(MAPBOX_TOKEN=TOKEN)
class RouteCacheTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch("planner.providers.SESSION.get")
    def test_same_trip_is_served_from_cache(self, get):
        get.return_value = directions(mapbox_route(-100), mapbox_route(-99.5), mapbox_route(-100.5))
        first = providers.fetch_routes(DALLAS, DENVER)
        second = providers.fetch_routes(DALLAS, DENVER)
        self.assertEqual(get.call_count, 1)
        self.assertEqual([r.summary for r in first], [r.summary for r in second])
        providers.fetch_routes(DALLAS, (39.0, -104.0))
        self.assertEqual(get.call_count, 2)


class RateLimitRetryTests(SimpleTestCase):
    """A 429 with a long Retry-After must fail fast, not sleep inside urllib3."""

    def test_rate_limit_with_retry_after_returns_immediately(self):
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, HTTPServer

        hits = []

        class RateLimited(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(1)
                self.send_response(429)
                self.send_header("Retry-After", "600")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), RateLimited)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        session = requests.Session()
        session.mount("http://", providers.SESSION.get_adapter("https://example.com"))
        started = time.monotonic()
        with patch.object(providers, "SESSION", session), self.assertRaisesMessage(ProviderError, "rate limit"):
            providers._get_json("Open-Meteo", f"http://127.0.0.1:{server.server_port}/", {})
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(hits), 1)


class ParseForecastTests(SimpleTestCase):
    CELLS = [(40.0, -100.0), (40.2, -100.2)]

    def item(self, lat=40.0, lon=-100.0, hours=2, **overrides):
        hourly = {name: [1.5] * (hours + 1) for name in providers.WEATHER_VARIABLES}
        return {"lat": lat, "lon": lon, "hourly": {**hourly, "time": ["ignored"], **overrides}}

    def test_valid_forecasts_are_keyed_by_cell(self):
        found = providers.parse_forecasts([self.item(), self.item(40.2, -100.2, snowfall=[None, 0, 2])], self.CELLS, 2)
        self.assertEqual(set(found), set(self.CELLS))
        self.assertEqual(found[(40.2, -100.2)]["snowfall"], [None, 0, 2])
        self.assertNotIn("time", found[(40.0, -100.0)])

    def test_whole_degrees_sent_as_integers_still_match(self):
        found = providers.parse_forecasts([self.item(lat=40, lon=-100)], self.CELLS, 2)  # JS sends 40.0 as 40
        self.assertEqual(found[(40.0, -100.0)]["rain"], [1.5, 1.5, 1.5])

    def test_cells_we_did_not_ask_for_are_ignored(self):
        found = providers.parse_forecasts([self.item(), self.item(10, 10)], self.CELLS, 2)
        self.assertEqual(list(found), [(40.0, -100.0)])

    def test_no_matching_cell_is_an_error(self):
        with self.assertRaisesMessage(ProviderError, "doesn't match") as ctx:
            providers.parse_forecasts([self.item(10, 10)], self.CELLS, 2)
        self.assertEqual(ctx.exception.status, 400)

    def test_invalid_payloads_are_rejected(self):
        cases = {
            "not a list": {"lat": 40.0},
            "item not an object": ["x"],
            "missing variable": [{"lat": 40.0, "lon": -100.0, "hourly": {"rain": [1, 1, 1]}}],
            "unhashable cell": [{"lat": [40.0], "lon": -100.0, "hourly": {}}],
            "wrong length": [self.item(rain=[1, 1])],
            "not a list of values": [self.item(rain="1,1,1")],
            "negative": [self.item(rain=[0, -1, 0])],
            "implausible": [self.item(wind_speed_10m=[0, 9999, 0])],
            "boolean": [self.item(rain=[0, True, 0])],
            "string number": [self.item(rain=[0, "1", 0])],
            "infinite": [self.item(rain=[0, float("inf"), 0])],
        }
        for name, payload in cases.items():
            with self.subTest(name), self.assertRaisesMessage(ProviderError, "invalid") as ctx:
                providers.parse_forecasts(payload, self.CELLS, 2)
            self.assertEqual(ctx.exception.status, 400)

    def test_weather_params_cover_the_window_inclusive(self):
        params = providers.weather_params(datetime(2026, 12, 10, 14, tzinfo=timezone.utc), 49)
        self.assertEqual((params["start_hour"], params["end_hour"]), ("2026-12-10T14:00", "2026-12-12T15:00"))
        self.assertEqual(params["hourly"], "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall")
