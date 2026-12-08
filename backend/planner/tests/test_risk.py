from django.test import SimpleTestCase

from planner.risk import RAIN_IN_HR, SNOW_IN_HR, WIND_MPH, RiskLevel, assess, wind_level

L, M, H, S, N = RiskLevel.LOW, RiskLevel.MODERATE, RiskLevel.HIGH, RiskLevel.SEVERE, RiskLevel.NO_TRAVEL


class BandTests(SimpleTestCase):
    def check(self, bands, cases):
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(bands.level(value), expected)

    def test_wind_boundaries(self):
        self.check(WIND_MPH, [
            (0, L), (24.99, L), (25, M), (34, M), (34.99, M), (35, H), (44.99, H),
            (45, S), (54, S), (54.99, S), (55, N), (80, N),
        ])

    def test_rain_boundaries(self):
        self.check(RAIN_IN_HR, [
            (0, L), (0.099, L), (0.10, M), (0.249, M), (0.25, H), (0.499, H),
            (0.50, S), (1.00, S), (1.0001, N), (2.5, N),
        ])

    def test_snow_boundaries(self):
        self.check(SNOW_IN_HR, [
            (0, L), (0.49, L), (0.5, M), (0.99, M), (1.0, H), (1.99, H),
            (2.0, S), (3.0, S), (3.01, N),
        ])


class LoadRuleTests(SimpleTestCase):
    def test_load_rules(self):
        cases = [
            # wind, load, expected
            (34.99, 80_000, M),  # below 35: no load rule applies
            (35, 40_000, H),  # exactly 40,000 is not "> 40,000"
            (35, 40_001, S),
            (44.99, 40_001, S),
            (44, 35_000, H),  # 30k-40k only matters at 45-54 mph
            (45, 30_000, S),  # exactly 30,000 is not "> 30,000"
            (45, 30_001, N),
            (54.99, 30_001, N),
            (54.99, 0, S),
            (55, 0, N),  # >= 55 is No Travel for any load
        ]
        for wind, load, expected in cases:
            with self.subTest(wind=wind, load=load):
                self.assertEqual(wind_level(wind, load)[0], expected)

    def test_load_rule_reason_is_reported(self):
        _, reason = wind_level(40, 42_000)
        self.assertEqual(reason, "Load 42,000 lb > 40,000 lb with wind 35–44 mph → Severe")
        self.assertIsNone(wind_level(40, 10_000)[1])


class AssessTests(SimpleTestCase):
    def test_calm_weather_is_low(self):
        result = assess(10, 0, 0, load_lb=45_000)
        self.assertEqual(result.level, L)
        self.assertEqual(result.reasons, ["Wind 10 mph → Low", "Rain 0 in/hr → Low", "Snow 0 in/hr → Low"])

    def test_overall_is_worst_condition(self):
        result = assess(wind_mph=26, rain_in_hr=0.6, snow_in_hr=1.2, load_lb=0)
        self.assertEqual(result.level, S)
        self.assertEqual(result.reasons[-1], "Overall Severe, set by rain")

    def test_ties_name_every_driver(self):
        result = assess(wind_mph=36, rain_in_hr=0.3, snow_in_hr=0, load_lb=0)
        self.assertEqual(result.reasons[-1], "Overall High, set by wind and rain")

    def test_load_raises_wind_above_precipitation(self):
        result = assess(wind_mph=46, rain_in_hr=0.6, snow_in_hr=0, load_lb=35_000)
        self.assertEqual(result.level, N)
        self.assertIn("Wind 46 mph → Severe", result.reasons)
        self.assertIn("Load 35,000 lb > 30,000 lb with wind 45–54 mph → No Travel", result.reasons)
        self.assertEqual(result.reasons[-1], "Overall No Travel, set by wind")

    def test_missing_reading_is_unknown(self):
        result = assess(wind_mph=60, rain_in_hr=None, snow_in_hr=0, load_lb=0)
        self.assertIsNone(result.level)
        self.assertEqual(result.label, "Unknown")
        self.assertEqual(result.reasons[-1], "Missing rain data → Unknown")
        self.assertIn("Wind 60 mph → No Travel", result.reasons)

    def test_all_missing_is_unknown(self):
        result = assess(None, None, None, load_lb=0)
        self.assertIsNone(result.level)
        self.assertEqual(result.reasons, ["Missing wind, rain, snow data → Unknown"])

    def test_boundary_values_are_not_displayed_rounded(self):
        result = assess(wind_mph=34.99, rain_in_hr=0.2499, snow_in_hr=0, load_lb=0)
        self.assertIn("Wind 34.99 mph → Moderate", result.reasons)
        self.assertIn("Rain 0.2499 in/hr → Moderate", result.reasons)

    def test_labels_and_scores(self):
        self.assertEqual([lvl.label for lvl in RiskLevel], ["Low", "Moderate", "High", "Severe", "No Travel"])
        self.assertEqual([int(lvl) for lvl in RiskLevel], [0, 1, 2, 3, 4])
