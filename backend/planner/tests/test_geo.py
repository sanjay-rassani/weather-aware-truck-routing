import math

from django.test import SimpleTestCase

from planner import geo

MILE_DEG = 180 / (math.pi * geo.EARTH_RADIUS_MILES)  # degrees of latitude per mile


def straight_track(miles: float, mph: float | list[float] = 60, step: float = 5) -> geo.Track:
    """A route due north from (40, -100) with vertices every `step` miles.

    `mph` may be a list giving the speed of each segment.
    """
    count = round(miles / step)
    points = [(40 + i * step * MILE_DEG, -100.0) for i in range(count + 1)]
    speeds = mph if isinstance(mph, list) else [mph] * count
    return geo.build_track(points, [step / s * 3600 for s in speeds], [step * geo.METERS_PER_MILE] * count)


class DistanceTests(SimpleTestCase):
    def test_haversine_one_degree_latitude(self):
        self.assertAlmostEqual(geo.haversine_miles((40, -100), (41, -100)), 69.09, places=2)

    def test_track_uses_router_distances_when_given(self):
        track = straight_track(100)
        self.assertAlmostEqual(track.total_miles, 100, places=6)
        self.assertAlmostEqual(track.total_seconds, 6000, places=6)

    def test_track_falls_back_to_haversine(self):
        track = geo.build_track([(40, -100), (41, -100)], [3600])
        self.assertAlmostEqual(track.total_miles, 69.09, places=2)

    def test_build_track_rejects_mismatched_input(self):
        with self.assertRaises(ValueError):
            geo.build_track([(40, -100)], [])
        with self.assertRaises(ValueError):
            geo.build_track([(40, -100), (41, -100)], [1, 2])
        with self.assertRaises(ValueError):
            geo.build_track([(40, -100), (41, -100)], [1], [1, 2])


class CheckpointTests(SimpleTestCase):
    def test_spacing_for_each_interval(self):
        track = straight_track(100)
        for interval, expected in [(10, [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]), (25, [0, 25, 50, 75, 100]), (50, [0, 50, 100])]:
            with self.subTest(interval=interval):
                marks = [c.mile for c in geo.checkpoints(track, interval)]
                self.assertEqual([round(m, 6) for m in marks], expected)

    def test_destination_is_added_when_not_on_interval(self):
        marks = [c.mile for c in geo.checkpoints(straight_track(105), 25)]
        self.assertEqual([round(m, 6) for m in marks], [0, 25, 50, 75, 100, 105])

    def test_route_shorter_than_interval(self):
        marks = [c.mile for c in geo.checkpoints(straight_track(10, step=2), 25)]
        self.assertEqual([round(m, 6) for m in marks], [0, 10])

    def test_covered_miles_split_at_midpoints_and_sum_to_total(self):
        cps = geo.checkpoints(straight_track(105), 25)
        self.assertEqual([round(c.covered_miles, 6) for c in cps], [12.5, 25, 25, 25, 15, 2.5])
        self.assertAlmostEqual(sum(c.covered_miles for c in cps), 105, places=6)

    def test_eta_at_constant_speed(self):
        cps = geo.checkpoints(straight_track(100, mph=60), 25)
        self.assertEqual([round(c.elapsed_seconds) for c in cps], [0, 1500, 3000, 4500, 6000])

    def test_eta_follows_segment_speeds(self):
        # 50 miles at 50 mph (1 h), then 50 miles at 25 mph (2 h)
        track = straight_track(100, mph=[50] * 10 + [25] * 10)
        cps = {round(c.mile): c for c in geo.checkpoints(track, 25)}
        self.assertAlmostEqual(cps[25].elapsed_seconds, 1800, places=6)
        self.assertAlmostEqual(cps[75].elapsed_seconds, 7200, places=6)
        self.assertAlmostEqual(cps[100].elapsed_seconds, 10800, places=6)

    def test_eta_interpolates_inside_a_segment(self):
        track = straight_track(100, mph=60, step=20)
        _, elapsed = track.at_mile(33)
        self.assertAlmostEqual(elapsed, 33 * 60, places=6)

    def test_checkpoint_position_matches_mile(self):
        cp = geo.checkpoints(straight_track(100), 50)[1]
        self.assertAlmostEqual(geo.haversine_miles((40, -100), cp.point), 50, places=3)

    def test_rejects_non_positive_interval(self):
        with self.assertRaises(ValueError):
            geo.checkpoints(straight_track(100), 0)


class HourlyPositionTests(SimpleTestCase):
    def test_positions_advance_then_stay_at_destination(self):
        track = straight_track(120, mph=60)  # 2 hours
        positions = geo.hourly_positions(track, 48)
        self.assertEqual(len(positions), 49)
        self.assertAlmostEqual(geo.haversine_miles(track.points[0], positions[1]), 60, places=3)
        self.assertEqual(positions[2], track.points[-1])
        self.assertEqual(positions[48], track.points[-1])


class CorridorTests(SimpleTestCase):
    def test_points_on_route_and_both_sides(self):
        track = straight_track(100)
        points = geo.corridor_points(track, spacing_miles=50, offset_miles=20)
        self.assertEqual(len(points), 9)  # 3 stations x (centre, east, west)
        centre, east, west = points[3:6]
        self.assertAlmostEqual(geo.haversine_miles(centre, east), 20, places=3)
        self.assertAlmostEqual(geo.haversine_miles(centre, west), 20, places=3)
        self.assertGreater(east[1], centre[1])  # heading north: +90 degrees is east
        self.assertLess(west[1], centre[1])


class SnapTests(SimpleTestCase):
    def test_snap_to_grid(self):
        self.assertEqual(geo.snap((40.04, -99.96), 0.1), (40.0, -100.0))
        self.assertEqual(geo.snap((40.06, -99.94), 0.1), (40.1, -99.9))

    def test_nearby_points_share_a_cell(self):
        self.assertEqual(geo.snap((32.7767, -96.797), 0.1), geo.snap((32.7801, -96.8049), 0.1))


class OverlapTests(SimpleTestCase):
    def test_identical_routes_fully_overlap(self):
        track = straight_track(100)
        self.assertEqual(geo.overlap_fraction(track, track), 1.0)

    def test_distant_parallel_route_does_not_overlap(self):
        a = straight_track(100)
        b = geo.Track([(lat, lon + 0.5) for lat, lon in a.points], a.miles, a.seconds)  # ~26 miles east
        self.assertEqual(geo.overlap_fraction(b, a), 0.0)

    def test_partial_overlap(self):
        a = straight_track(100)
        half = len(a.points) // 2
        shifted = a.points[:half] + [(lat, lon + 0.5) for lat, lon in a.points[half:]]
        b = geo.build_track(shifted, [300] * (len(shifted) - 1))
        self.assertTrue(0.3 < geo.overlap_fraction(b, a) < 0.7)
