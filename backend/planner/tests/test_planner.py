import json
import math
from datetime import datetime, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from planner import geo, planner
from planner.providers import ProviderError, RouteOption

MILE_DEG = 180 / (math.pi * geo.EARTH_RADIUS_MILES)
DEPARTURE = datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)


def route_option(lon: float, miles: int = 100, mph: float = 60, via: bool = False) -> RouteOption:
    """A route due north along `lon` from latitude 40, one vertex per 5 miles."""
    count = miles // 5
    points = [(40 + i * 5 * MILE_DEG, lon) for i in range(count + 1)]
    track = geo.build_track(points, [5 / mph * 3600] * count, [5 * geo.METERS_PER_MILE] * count)
    return RouteOption(track, miles, miles / mph * 3600, f"Road {lon}", via)


def weather_by(wind=lambda cell, hour: 5.0, rain=0.0, snow=0.0):
    """A fake fetch_weather where wind can depend on the cell and the hour."""
    def fake(cells, start, hours):
        return {
            cell: {
                "wind_speed_10m": [wind(cell, h) for h in range(hours + 1)],
                "wind_gusts_10m": [wind(cell, h) + 10 for h in range(hours + 1)],
                "rain": [rain] * (hours + 1),
                "showers": [0.0] * (hours + 1),
                "snowfall": [snow] * (hours + 1),
            }
            for cell in cells
        }
    return fake


def run_plan(routes, weather, load_lb=20_000, interval=25, departure=DEPARTURE):
    with patch("planner.planner.providers.fetch_routes", return_value=routes), \
         patch("planner.planner.providers.fetch_weather", side_effect=weather) as fetch_weather:
        result = planner.plan_trip((40, -100), (41.4, -100), departure, load_lb, interval)
    return result, fetch_weather


def summary_route(route_id, **summary):
    defaults = {"no_travel_miles": 0, "severe_miles": 0, "high_miles": 0, "average_risk": 0.5, "duration_hours": 10}
    return {"id": route_id, "name": f"Route {route_id}", "summary": {**defaults, **summary}}


class RankingTests(SimpleTestCase):
    def ranked_ids(self, *routes):
        return [r["id"] for r in planner.rank_routes(list(routes))]

    def test_no_travel_miles_come_first(self):
        self.assertEqual(self.ranked_ids(
            summary_route("A", no_travel_miles=10, severe_miles=0),
            summary_route("B", no_travel_miles=0, severe_miles=50),
        ), ["B", "A"])

    def test_severe_miles_beat_everything_below(self):
        self.assertEqual(self.ranked_ids(
            summary_route("A", severe_miles=5, high_miles=0, average_risk=0.1, duration_hours=5),
            summary_route("B", severe_miles=0, high_miles=90, average_risk=2.5, duration_hours=20),
        ), ["B", "A"])

    def test_high_miles_break_severe_ties(self):
        self.assertEqual(self.ranked_ids(
            summary_route("A", severe_miles=10, high_miles=30),
            summary_route("B", severe_miles=10, high_miles=20),
        ), ["B", "A"])

    def test_average_risk_breaks_high_ties(self):
        self.assertEqual(self.ranked_ids(
            summary_route("A", average_risk=0.8, duration_hours=5),
            summary_route("B", average_risk=0.4, duration_hours=9),
        ), ["B", "A"])

    def test_travel_time_is_the_last_criterion(self):
        self.assertEqual(self.ranked_ids(
            summary_route("A", duration_hours=12),
            summary_route("B", duration_hours=11),
            summary_route("C", duration_hours=13),
        ), ["B", "A", "C"])

    def test_full_ties_keep_provider_order(self):
        self.assertEqual(self.ranked_ids(summary_route("A"), summary_route("B"), summary_route("C")), ["A", "B", "C"])

    def test_float_noise_does_not_decide(self):
        # 0.04 mi of Severe difference is below the 0.1 mi comparison precision, so time decides.
        self.assertEqual(self.ranked_ids(
            summary_route("A", severe_miles=10.04, duration_hours=12),
            summary_route("B", severe_miles=10.01, duration_hours=11),
        ), ["B", "A"])

    def test_unknown_average_ranks_after_known(self):
        self.assertEqual(self.ranked_ids(
            summary_route("A", average_risk=None, duration_hours=1),
            summary_route("B", average_risk=3.9, duration_hours=20),
        ), ["B", "A"])


class ExplanationTests(SimpleTestCase):
    def test_names_the_deciding_criterion_for_each_route(self):
        ranked = planner.rank_routes([
            summary_route("A", severe_miles=25),
            summary_route("B", severe_miles=0, high_miles=12.5, average_risk=0.4, duration_hours=11.94),
            summary_route("C", severe_miles=0, high_miles=12.5, average_risk=0.62),
        ])
        self.assertEqual(planner.explain(ranked), [
            "Beats Route C: ties on No Travel miles, Severe miles and High miles, but has lower average risk (0.40 vs 0.62).",
            "Beats Route A: ties on No Travel miles, but has fewer Severe miles (0 mi vs 25 mi).",
        ])

    def test_first_criterion_has_no_tie_clause(self):
        ranked = planner.rank_routes([summary_route("A", no_travel_miles=5), summary_route("B")])
        self.assertEqual(planner.explain(ranked), ["Beats Route A: has fewer No Travel miles (0 mi vs 5 mi)."])

    def test_full_tie_is_explained(self):
        ranked = planner.rank_routes([summary_route("A"), summary_route("B")])
        self.assertEqual(planner.explain(ranked), ["Ties Route B on every criterion; listed first by the routing service."])

    def test_unknown_values_are_formatted(self):
        ranked = planner.rank_routes([summary_route("A", average_risk=None), summary_route("B", duration_hours=11.25)])
        self.assertEqual(planner.explain(ranked)[0], (
            "Beats Route A: ties on No Travel miles, Severe miles and High miles, but has lower average risk (0.50 vs unknown)."
        ))


class PlanTripTests(SimpleTestCase):
    def test_calm_weather_recommends_the_fastest_route(self):
        routes = [route_option(-100, mph=50), route_option(-99.5, mph=60), route_option(-100.5, mph=55, via=True)]
        result, _ = run_plan(routes, weather_by())
        self.assertEqual(result["recommendation"]["route_id"], "B")
        self.assertEqual([r["rank"] for r in result["routes"]], [3, 1, 2])
        summary = result["routes"][1]["summary"]
        self.assertEqual(summary["distribution"], {"Low": 100, "Moderate": 0, "High": 0, "Severe": 0, "No Travel": 0, "Unknown": 0})
        self.assertEqual((summary["average_risk"], summary["duration_hours"]), (0, 1.67))
        self.assertIn("Route C is a detour", result["warnings"][0])

    def test_checkpoints_follow_the_interval_with_etas(self):
        result, _ = run_plan([route_option(-100, mph=60)], weather_by(), interval=25)
        checkpoints = result["routes"][0]["checkpoints"]
        self.assertEqual([c["mile"] for c in checkpoints], [0, 25, 50, 75, 100])
        self.assertEqual([c["eta"] for c in checkpoints], [
            "2026-12-10T14:00:00+00:00", "2026-12-10T14:25:00+00:00", "2026-12-10T14:50:00+00:00",
            "2026-12-10T15:15:00+00:00", "2026-12-10T15:40:00+00:00",
        ])
        self.assertEqual(result["routes"][0]["arrival"], "2026-12-10T15:40:00+00:00")

    def test_weather_is_read_at_each_checkpoint_eta(self):
        # Calm until 15:00, then 50 mph. At 60 mph the truck passes mile 25 at 14:25 (nearest hour 14:00)
        # and mile 50 at 14:50 (nearest hour 15:00), so only checkpoints from mile 50 on see the wind.
        storm_after_first_hour = weather_by(wind=lambda cell, hour: 50.0 if hour >= 1 else 5.0)
        result, _ = run_plan([route_option(-100, mph=60)], storm_after_first_hour, load_lb=0)
        risks = [c["risk"] for c in result["routes"][0]["checkpoints"]]
        self.assertEqual(risks, ["Low", "Low", "Severe", "Severe", "Severe"])
        self.assertEqual(result["routes"][0]["summary"]["severe_miles"], 62.5)  # 12.5 + 25 + 12.5

    def test_departure_mid_hour_shifts_the_lookup(self):
        # Departing 14:40: mile 0 is read at 14:40, so its nearest hour is already 15:00.
        storm_after_first_hour = weather_by(wind=lambda cell, hour: 50.0 if hour >= 1 else 5.0)
        departure = DEPARTURE.replace(minute=40)
        result, fetch_weather = run_plan([route_option(-100, mph=60)], storm_after_first_hour, load_lb=0, departure=departure)
        self.assertEqual(result["routes"][0]["checkpoints"][0]["risk"], "Severe")
        _, start, hours = fetch_weather.call_args.args
        self.assertEqual(start, DEPARTURE)  # window starts at the departure hour
        self.assertEqual(hours, 49)  # 48 h slider + the partial first hour

    def test_load_weight_changes_the_recommendation(self):
        # Route A has 40 mph wind (High; Severe above 40,000 lb). Route B is calm but slower.
        windy_a = weather_by(wind=lambda cell, hour: 40.0 if cell[1] > -99.75 else 5.0)
        routes = [route_option(-99.5, mph=60), route_option(-100, mph=40)]
        light, _ = run_plan(routes, windy_a, load_lb=40_000)
        heavy, _ = run_plan(routes, windy_a, load_lb=40_001)
        self.assertEqual(light["recommendation"]["route_id"], "B")  # fewer High miles
        self.assertEqual(light["routes"][0]["summary"]["high_miles"], 100)
        self.assertEqual(heavy["routes"][0]["summary"]["severe_miles"], 100)
        self.assertIn("Load 40,001 lb > 40,000 lb with wind 35–44 mph → Severe", heavy["routes"][0]["checkpoints"][0]["reasons"])

    def test_missing_weather_is_unknown_and_excluded_from_average(self):
        def partial(cells, start, hours):
            data = weather_by(wind=lambda cell, hour: 30.0)(cells, start, hours)
            return {cell: series for cell, series in data.items() if cell[0] < 40.75}  # cells up to mile ~50 only
        result, _ = run_plan([route_option(-100)], partial, interval=25)
        route = result["routes"][0]
        self.assertEqual([c["risk"] for c in route["checkpoints"]], ["Moderate", "Moderate", "Moderate", "Unknown", "Unknown"])
        self.assertEqual(route["summary"]["unknown_miles"], 37.5)
        self.assertEqual(route["summary"]["average_risk"], 1.0)  # Unknown miles don't dilute the average
        self.assertTrue(any("Weather is unavailable for 37.5 mi of Route A" in w for w in result["warnings"]))

    def test_all_routes_no_travel_warns(self):
        result, _ = run_plan([route_option(-100), route_option(-99.5)], weather_by(wind=lambda cell, hour: 60.0))
        self.assertIn("Every route crosses No Travel conditions. Consider delaying departure.", result["warnings"])
        self.assertTrue(any("Only 2 distinct route(s)" in w for w in result["warnings"]))

    def test_heatmap_and_hourly_positions_cover_48_hours(self):
        rising = weather_by(wind=lambda cell, hour: 20.0 + hour)  # Low until hour 5, Moderate from 25 mph
        result, _ = run_plan([route_option(-100, mph=50)], rising, load_lb=0)
        point = result["heatmap"]["points"][0]
        self.assertEqual(result["heatmap"]["hours"], 48)
        self.assertEqual(len(point["risk"]), 49)
        self.assertEqual(point["risk"][:6], [0, 0, 0, 0, 0, 1])
        positions = result["routes"][0]["hourly_positions"]
        self.assertEqual(len(positions), 49)
        self.assertEqual(positions[0], [-100.0, 40.0])  # GeoJSON order: [lon, lat]
        self.assertEqual(positions[48], result["routes"][0]["geometry"]["coordinates"][-1])

    def test_heatmap_skips_cells_without_weather(self):
        result, _ = run_plan([route_option(-100)], lambda cells, start, hours: {})
        self.assertEqual(result["heatmap"]["points"], [])
        self.assertIsNone(result["routes"][0]["summary"]["average_risk"])

    def test_provider_errors_propagate(self):
        with patch("planner.planner.providers.fetch_routes", side_effect=ProviderError("down")):
            with self.assertRaisesMessage(ProviderError, "down"):
                planner.plan_trip((40, -100), (41, -100), DEPARTURE, 0, 25)


class BrowserForecastTests(SimpleTestCase):
    """The browser fetches forecasts (from its own IP) and sends them to plan_trip."""

    routes = [route_option(-100, mph=50), route_option(-99.5, mph=60)]

    def request(self):
        with patch("planner.planner.providers.fetch_routes", return_value=self.routes):
            return planner.forecast_request((40, -100), (41.4, -100), DEPARTURE, 25)

    def browser_forecasts(self, request, weather):
        """What api.js sends: one item per requested cell, after a JSON round trip."""
        cells = [tuple(cell) for cell in request["cells"]]
        series = weather(cells, None, planner.FORECAST_HOURS + 1)
        items = [{"lat": lat, "lon": lon, "hourly": series[(lat, lon)]} for lat, lon in cells]
        return json.loads(json.dumps(items))

    def test_request_lists_unique_cells_and_the_open_meteo_query(self):
        request = self.request()
        self.assertEqual(request["url"], "https://api.open-meteo.com/v1/forecast")
        self.assertEqual(request["batch_size"], 100)
        self.assertEqual(request["params"]["start_hour"], "2026-12-10T14:00")
        self.assertEqual(request["params"]["end_hour"], "2026-12-12T15:00")  # 48 h slider + 1
        self.assertEqual(request["params"]["wind_speed_unit"], "mph")
        cells = [tuple(cell) for cell in request["cells"]]
        self.assertEqual(len(cells), len(set(cells)))
        self.assertIn(geo.snap((40, -100), planner.CHECKPOINT_GRID_DEG), cells)

    def test_browser_forecasts_give_the_same_plan_as_server_forecasts(self):
        weather = weather_by(wind=lambda cell, hour: 30.0 if cell[1] > -99.8 else 5.0)
        server, _ = run_plan(self.routes, weather)
        forecasts = self.browser_forecasts(self.request(), weather)
        with patch("planner.planner.providers.fetch_routes", return_value=self.routes), \
             patch("planner.planner.providers.fetch_weather") as fetch_weather:
            browser = planner.plan_trip((40, -100), (41.4, -100), DEPARTURE, 20_000, 25, forecasts=forecasts)
        fetch_weather.assert_not_called()
        self.assertEqual(browser, server)
        self.assertEqual(browser["recommendation"]["route_id"], "A")  # B is windier
