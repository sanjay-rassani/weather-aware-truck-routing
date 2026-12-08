"""Route geometry: distances, checkpoints with ETAs, corridor points, grid snapping, overlap.

Coordinates are (lat, lon) tuples internally. Mapbox's [lon, lat] order is converted at the edge.
"""

import math
from bisect import bisect_right
from dataclasses import dataclass

EARTH_RADIUS_MILES = 3958.8
METERS_PER_MILE = 1609.344

LatLon = tuple[float, float]


def haversine_miles(a: LatLon, b: LatLon) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))


def bearing_degrees(a: LatLon, b: LatLon) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return math.degrees(math.atan2(y, x)) % 360


def destination_point(origin: LatLon, bearing_deg: float, miles: float) -> LatLon:
    lat1, lon1 = map(math.radians, origin)
    brg, d = math.radians(bearing_deg), miles / EARTH_RADIUS_MILES
    lat2 = math.asin(math.sin(lat1) * math.cos(d) + math.cos(lat1) * math.sin(d) * math.cos(brg))
    lon2 = lon1 + math.atan2(math.sin(brg) * math.sin(d) * math.cos(lat1), math.cos(d) - math.sin(lat1) * math.sin(lat2))
    return math.degrees(lat2), (math.degrees(lon2) + 540) % 360 - 180


@dataclass(frozen=True)
class Track:
    """A route polyline with cumulative miles and cumulative driving seconds at every vertex."""

    points: list[LatLon]
    miles: list[float]
    seconds: list[float]

    @property
    def total_miles(self) -> float:
        return self.miles[-1]

    @property
    def total_seconds(self) -> float:
        return self.seconds[-1]

    def at_mile(self, mile: float) -> tuple[LatLon, float]:
        """Position and elapsed seconds at a distance along the route (clamped to the ends)."""
        return self._interpolate(self.miles, min(max(mile, 0.0), self.total_miles))

    def at_seconds(self, elapsed: float) -> LatLon:
        """Position after driving for `elapsed` seconds (clamped to the ends)."""
        point, _ = self._interpolate(self.seconds, min(max(elapsed, 0.0), self.total_seconds))
        return point

    def _interpolate(self, cumulative: list[float], value: float) -> tuple[LatLon, float]:
        i = min(bisect_right(cumulative, value), len(cumulative) - 1)
        lo, hi = max(i - 1, 0), i
        span = cumulative[hi] - cumulative[lo]
        t = (value - cumulative[lo]) / span if span > 0 else 0.0
        (lat1, lon1), (lat2, lon2) = self.points[lo], self.points[hi]
        point = (lat1 + (lat2 - lat1) * t, lon1 + (lon2 - lon1) * t)
        seconds = self.seconds[lo] + (self.seconds[hi] - self.seconds[lo]) * t
        return point, seconds


def build_track(points: list[LatLon], segment_seconds: list[float], segment_meters: list[float] | None = None) -> Track:
    """Build a Track from vertices and per-segment durations (and distances, if the router gives them)."""
    if len(points) < 2 or len(segment_seconds) != len(points) - 1:
        raise ValueError("need at least 2 points and one duration per segment")
    if segment_meters is not None and len(segment_meters) != len(segment_seconds):
        raise ValueError("need one distance per segment")

    miles, seconds = [0.0], [0.0]
    for i, duration in enumerate(segment_seconds):
        step = segment_meters[i] / METERS_PER_MILE if segment_meters else haversine_miles(points[i], points[i + 1])
        miles.append(miles[-1] + step)
        seconds.append(seconds[-1] + duration)
    return Track(points, miles, seconds)


@dataclass(frozen=True)
class Checkpoint:
    mile: float
    point: LatLon
    elapsed_seconds: float
    covered_miles: float  # stretch of road this checkpoint's weather represents


def checkpoints(track: Track, interval_miles: float) -> list[Checkpoint]:
    """Checkpoints at the origin, every `interval_miles`, and the destination.

    Each checkpoint represents half the gap to its neighbours on both sides, so the
    covered miles of all checkpoints add up to the route length exactly.
    """
    if interval_miles <= 0:
        raise ValueError("interval must be positive")
    total = track.total_miles
    marks = [i * interval_miles for i in range(int(total // interval_miles) + 1)]
    if total - marks[-1] > 0.01:
        marks.append(total)

    result = []
    for i, mile in enumerate(marks):
        start = (marks[i - 1] + mile) / 2 if i > 0 else 0.0
        end = (mile + marks[i + 1]) / 2 if i < len(marks) - 1 else mile
        point, elapsed = track.at_mile(mile)
        result.append(Checkpoint(mile, point, elapsed, end - start))
    return result


def hourly_positions(track: Track, hours: int) -> list[LatLon]:
    """Truck position at each whole hour after departure (stays at the destination after arrival)."""
    return [track.at_seconds(h * 3600) for h in range(hours + 1)]


def resample(track: Track, step_miles: float) -> list[LatLon]:
    """Points every `step_miles` along the track, including both ends."""
    count = max(int(track.total_miles // step_miles), 1)
    return [track.at_mile(i * track.total_miles / count)[0] for i in range(count + 1)]


def corridor_points(track: Track, spacing_miles: float, offset_miles: float) -> list[LatLon]:
    """Points on the route every `spacing_miles`, plus one on each side at `offset_miles`."""
    stations = resample(track, spacing_miles)
    result = []
    for i, point in enumerate(stations):
        ahead = stations[min(i + 1, len(stations) - 1)]
        behind = stations[max(i - 1, 0)]
        heading = bearing_degrees(behind, ahead)
        result += [point, destination_point(point, heading + 90, offset_miles), destination_point(point, heading - 90, offset_miles)]
    return result


def snap(point: LatLon, grid_deg: float) -> LatLon:
    """Snap to the centre-aligned grid used to deduplicate weather lookups."""
    lat, lon = point
    return round(round(lat / grid_deg) * grid_deg, 4), round(round(lon / grid_deg) * grid_deg, 4)


def overlap_fraction(candidate: Track, existing: Track, tolerance_miles: float = 0.5) -> float:
    """Share of `candidate` (sampled every ~mile) lying within `tolerance_miles` of `existing`.

    Uses a lookup grid of densely resampled points instead of an all-pairs distance search.
    """
    cell = tolerance_miles / 69.0  # degrees of latitude per cell; one cell ~ tolerance
    occupied = {_cell(p, cell) for p in resample(existing, tolerance_miles / 2)}
    samples = resample(candidate, 1.0)
    near = sum(1 for p in samples if _near_occupied(p, cell, occupied))
    return near / len(samples)


def _cell(point: LatLon, size: float) -> tuple[int, int]:
    return math.floor(point[0] / size), math.floor(point[1] / size)


def _near_occupied(point: LatLon, size: float, occupied: set[tuple[int, int]]) -> bool:
    row, col = _cell(point, size)
    return any((row + dr, col + dc) in occupied for dr in (-1, 0, 1) for dc in (-1, 0, 1))
