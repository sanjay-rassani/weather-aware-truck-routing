import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from planner.providers import ProviderError


def valid_body(**overrides):
    body = {
        "origin_lat": 32.78, "origin_lon": -96.80,
        "destination_lat": 39.74, "destination_lon": -104.99,
        "departure": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
        "load_lb": 42_000,
        "interval_miles": 25,
    }
    return {**body, **overrides}


class HealthTests(SimpleTestCase):
    def test_health_returns_ok(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_health_rejects_post(self):
        self.assertEqual(self.client.post("/api/health").status_code, 405)


@patch("planner.views.plan_trip", return_value={"routes": []})
class PlanViewTests(SimpleTestCase):
    def post(self, body):
        data = body if isinstance(body, str) else json.dumps(body)
        return self.client.post("/api/plan", data, content_type="application/json")

    def test_valid_request_calls_planner(self, plan_trip):
        departure = (datetime.now(timezone.utc) + timedelta(days=1)).replace(microsecond=0)
        response = self.post(valid_body(departure=departure.astimezone(timezone(timedelta(hours=-6))).isoformat()))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"routes": []})
        kwargs = plan_trip.call_args.kwargs
        self.assertEqual(kwargs["origin"], (32.78, -96.80))
        self.assertEqual(kwargs["destination"], (39.74, -104.99))
        self.assertEqual(kwargs["departure"], departure)  # offset preserved: same instant
        self.assertEqual((kwargs["load_lb"], kwargs["interval_miles"]), (42_000, 25))

    def test_each_interval_is_accepted(self, plan_trip):
        for interval in (10, 25, 50):
            with self.subTest(interval=interval):
                self.assertEqual(self.post(valid_body(interval_miles=interval)).status_code, 200)

    def test_invalid_fields(self, plan_trip):
        now = datetime.now(timezone.utc)
        cases = {
            "interval_miles": [30, "abc", None],
            "load_lb": [-1, 80_001, "heavy", 1.5],
            "origin_lat": [91, "north"],
            "destination_lon": [-181],
            "departure": [(now - timedelta(hours=2)).isoformat(), (now + timedelta(days=8)).isoformat(), "tomorrow"],
        }
        for field, values in cases.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.post(valid_body(**{field: value}))
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json()["fields"])
        plan_trip.assert_not_called()

    def test_boundary_loads_are_accepted(self, plan_trip):
        for load in (0, 80_000):
            with self.subTest(load=load):
                self.assertEqual(self.post(valid_body(load_lb=load)).status_code, 200)

    def test_recent_departure_is_tolerated(self, plan_trip):
        departure = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        self.assertEqual(self.post(valid_body(departure=departure)).status_code, 200)

    def test_missing_fields(self, plan_trip):
        response = self.post({})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()["fields"]), set(valid_body()))

    def test_same_origin_and_destination(self, plan_trip):
        response = self.post(valid_body(destination_lat=32.7801, destination_lon=-96.8001))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Origin and destination must be different places.")

    def test_malformed_body(self, plan_trip):
        for body in ("not json", "[1, 2]", "\"text\""):
            with self.subTest(body=body):
                self.assertEqual(self.post(body).status_code, 400)

    def test_provider_errors_map_to_their_status(self, plan_trip):
        for status in (422, 502):
            plan_trip.side_effect = ProviderError("Service problem", status=status)
            with self.subTest(status=status):
                response = self.post(valid_body())
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), {"error": "Service problem"})

    def test_get_is_not_allowed(self, plan_trip):
        self.assertEqual(self.client.get("/api/plan").status_code, 405)


class GeocodeViewTests(SimpleTestCase):
    @patch("planner.views.providers.geocode", return_value=[{"label": "Denver, Colorado", "lat": 39.74, "lon": -104.99}])
    def test_returns_results(self, geocode):
        response = self.client.get("/api/geocode", {"q": "  denv "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"][0]["label"], "Denver, Colorado")
        geocode.assert_called_once_with("denv")

    @patch("planner.views.providers.geocode")
    def test_query_length_is_validated(self, geocode):
        for query in ("", "de", "x" * 201):
            with self.subTest(length=len(query)):
                self.assertEqual(self.client.get("/api/geocode", {"q": query}).status_code, 400)
        geocode.assert_not_called()

    @patch("planner.views.providers.geocode", side_effect=ProviderError("Mapbox Geocoding is unreachable."))
    def test_provider_error_is_a_502(self, geocode):
        response = self.client.get("/api/geocode", {"q": "denver"})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json(), {"error": "Mapbox Geocoding is unreachable."})


@patch("planner.views.forecast_request", return_value={"url": "u", "params": {}, "cells": [[40.0, -100.0]], "batch_size": 100})
class ForecastViewTests(SimpleTestCase):
    def post(self, body):
        return self.client.post("/api/forecasts", json.dumps(body), content_type="application/json")

    def test_returns_what_the_browser_should_fetch(self, forecast_request):
        response = self.post(valid_body())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["source"], "browser")
        self.assertEqual(response.json()["cells"], [[40.0, -100.0]])
        kwargs = forecast_request.call_args.kwargs
        self.assertEqual((kwargs["origin"], kwargs["interval_miles"]), ((32.78, -96.80), 25))
        self.assertNotIn("load_lb", kwargs)

    def test_paid_key_means_the_server_fetches(self, forecast_request):
        with self.settings(OPEN_METEO_API_KEY="paid"):
            response = self.post(valid_body())
        self.assertEqual(response.json(), {"source": "server"})
        forecast_request.assert_not_called()

    def test_validates_like_plan(self, forecast_request):
        response = self.post(valid_body(load_lb=-1))
        self.assertEqual(response.status_code, 400)
        self.assertIn("load_lb", response.json()["fields"])
        self.assertEqual(self.client.post("/api/forecasts", "{", content_type="application/json").status_code, 400)

    def test_provider_error_maps_to_its_status(self, forecast_request):
        forecast_request.side_effect = ProviderError("No drivable route found.", status=422)
        response = self.post(valid_body())
        self.assertEqual((response.status_code, response.json()["error"]), (422, "No drivable route found."))


@patch("planner.views.plan_trip", return_value={"routes": []})
class PlanWithForecastsTests(SimpleTestCase):
    def test_forecasts_are_passed_through(self, plan_trip):
        forecasts = [{"lat": 40.0, "lon": -100.0, "hourly": {}}]
        response = self.client.post("/api/plan", json.dumps(valid_body(forecasts=forecasts)), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(plan_trip.call_args.kwargs["forecasts"], forecasts)

    def test_without_forecasts_the_server_fetches(self, plan_trip):
        self.client.post("/api/plan", json.dumps(valid_body()), content_type="application/json")
        self.assertIsNone(plan_trip.call_args.kwargs["forecasts"])
