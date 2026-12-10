import json
from datetime import timedelta

from django import forms
from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from planner import geo, providers
from planner.planner import INTERVAL_CHOICES, forecast_request, plan_trip

MAX_LOAD_LB = 80_000  # US federal gross weight limit; no legal load can exceed it
PAST_TOLERANCE = timedelta(hours=1)
MAX_DAYS_AHEAD = 7  # departure + 48 h slider + trip must stay inside the forecast horizon


class PlanForm(forms.Form):
    origin_lat = forms.FloatField(min_value=-90, max_value=90)
    origin_lon = forms.FloatField(min_value=-180, max_value=180)
    destination_lat = forms.FloatField(min_value=-90, max_value=90)
    destination_lon = forms.FloatField(min_value=-180, max_value=180)
    departure = forms.DateTimeField()  # ISO 8601; a value without an offset is taken as UTC
    load_lb = forms.IntegerField(min_value=0, max_value=MAX_LOAD_LB)
    interval_miles = forms.TypedChoiceField(choices=[(i, i) for i in INTERVAL_CHOICES], coerce=int)

    def clean_departure(self):
        departure = self.cleaned_data["departure"]
        now = timezone.now()
        if departure < now - PAST_TOLERANCE:
            raise forms.ValidationError("Departure cannot be in the past.")
        if departure > now + timedelta(days=MAX_DAYS_AHEAD):
            raise forms.ValidationError(f"Departure must be within {MAX_DAYS_AHEAD} days; forecasts are unreliable beyond that.")
        return departure

    def clean(self):
        data = super().clean()
        coords = ("origin_lat", "origin_lon", "destination_lat", "destination_lon")
        if all(key in data for key in coords):
            origin = (data["origin_lat"], data["origin_lon"])
            destination = (data["destination_lat"], data["destination_lon"])
            if geo.haversine_miles(origin, destination) < 1:
                raise forms.ValidationError("Origin and destination must be different places.")
        return data


def error(message: str, status: int, fields: dict | None = None) -> JsonResponse:
    body = {"error": message}
    if fields:
        body["fields"] = fields
    return JsonResponse(body, status=status)


@require_GET
def health(request):
    return JsonResponse({"status": "ok"})


def _parse_trip(request) -> tuple[dict | None, dict | None, JsonResponse | None]:
    """(JSON body, validated trip arguments, None), or (None, None, error response)."""
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, None, error("Request body must be JSON.", 400)
    if not isinstance(body, dict):
        return None, None, error("Request body must be a JSON object.", 400)

    form = PlanForm(body)
    if not form.is_valid():
        fields = {name: errors[0] for name, errors in form.errors.items() if name != "__all__"}
        message = form.errors.get("__all__", ["Please correct the highlighted fields."])[0]
        return None, None, error(message, 400, fields)

    data = form.cleaned_data
    trip = {
        "origin": (data["origin_lat"], data["origin_lon"]),
        "destination": (data["destination_lat"], data["destination_lon"]),
        "departure": data["departure"],
        "interval_miles": data["interval_miles"],
    }
    return body, {**trip, "load_lb": data["load_lb"]}, None


@require_POST
def forecasts(request):
    """Step 1 of planning: which forecasts the browser should fetch from Open-Meteo.

    The browser fetches them from its own IP, so each visitor uses their own free Open-Meteo
    quota: cloud hosts share outbound IPs whose free quota other apps exhaust. With a paid
    OPEN_METEO_API_KEY the server fetches instead, and the browser goes straight to /api/plan.
    """
    _, trip, problem = _parse_trip(request)
    if problem:
        return problem
    if settings.OPEN_METEO_API_KEY:
        return JsonResponse({"source": "server"})
    trip.pop("load_lb")
    try:
        return JsonResponse({"source": "browser", **forecast_request(**trip)})
    except providers.ProviderError as exc:
        return error(str(exc), exc.status)


@require_POST
def plan(request):
    """Step 2: score and rank the routes, using the browser's forecasts if it sent any."""
    body, trip, problem = _parse_trip(request)
    if problem:
        return problem
    try:
        result = plan_trip(**trip, forecasts=body.get("forecasts"))
    except providers.ProviderError as exc:
        return error(str(exc), exc.status)
    return JsonResponse(result)


@require_GET
def geocode(request):
    query = request.GET.get("q", "").strip()
    if not 3 <= len(query) <= 200:
        return error("Search text must be 3 to 200 characters.", 400)
    try:
        return JsonResponse({"results": providers.geocode(query)})
    except providers.ProviderError as exc:
        return error(str(exc), exc.status)
