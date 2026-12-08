"""Weather risk classification for a single checkpoint, per the assessment's rules.

Boundary convention (see PLAN.md): every band includes its lower bound, e.g. wind
25–34 means 25 <= wind < 35. The No Travel band follows the table literally:
wind >= 55 (inclusive), rain > 1.00 and snow > 3.0 (exclusive).
"""

from dataclasses import dataclass
from enum import IntEnum


class RiskLevel(IntEnum):
    """Ordered risk levels. The integer value is the ordinal score used for average risk."""

    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title()


@dataclass(frozen=True)
class Bands:
    """Lower bounds of Moderate, High and Severe, plus the No Travel threshold."""

    moderate: float
    high: float
    severe: float
    no_travel: float
    no_travel_inclusive: bool

    def level(self, value: float) -> RiskLevel:
        if value > self.no_travel or (self.no_travel_inclusive and value == self.no_travel):
            return RiskLevel.NO_TRAVEL
        if value >= self.severe:
            return RiskLevel.SEVERE
        if value >= self.high:
            return RiskLevel.HIGH
        if value >= self.moderate:
            return RiskLevel.MODERATE
        return RiskLevel.LOW


WIND_MPH = Bands(moderate=25, high=35, severe=45, no_travel=55, no_travel_inclusive=True)
RAIN_IN_HR = Bands(moderate=0.10, high=0.25, severe=0.50, no_travel=1.00, no_travel_inclusive=False)
SNOW_IN_HR = Bands(moderate=0.5, high=1.0, severe=2.0, no_travel=3.0, no_travel_inclusive=False)

NO_TRAVEL_LOAD_LB = 30_000  # wind 45–54 mph with load above this -> No Travel
SEVERE_LOAD_LB = 40_000  # wind 35–44 mph with load above this -> Severe


@dataclass(frozen=True)
class Assessment:
    level: RiskLevel | None  # None means Unknown (weather data missing)
    reasons: list[str]

    @property
    def label(self) -> str:
        return self.level.label if self.level is not None else "Unknown"


def wind_level(wind_mph: float, load_lb: float) -> tuple[RiskLevel, str | None]:
    """Wind band, raised by the load rules. Returns the level and the load reason, if any.

    Wind >= 55 is already No Travel for any load, so only the two lower rules need code.
    """
    level = WIND_MPH.level(wind_mph)
    if level == RiskLevel.SEVERE and load_lb > NO_TRAVEL_LOAD_LB:
        return RiskLevel.NO_TRAVEL, f"Load {load_lb:,.0f} lb > {NO_TRAVEL_LOAD_LB:,} lb with wind 45–54 mph → No Travel"
    if level == RiskLevel.HIGH and load_lb > SEVERE_LOAD_LB:
        return RiskLevel.SEVERE, f"Load {load_lb:,.0f} lb > {SEVERE_LOAD_LB:,} lb with wind 35–44 mph → Severe"
    return level, None


def assess(
    wind_mph: float | None,
    rain_in_hr: float | None,
    snow_in_hr: float | None,
    load_lb: float,
) -> Assessment:
    """Classify one checkpoint as the worst of wind (load-adjusted), rain and snow.

    If any reading is missing the result is Unknown: we cannot claim a checkpoint is
    safe without all three. Available readings are still listed in the reasons.
    """
    reasons: list[str] = []
    levels: dict[str, RiskLevel] = {}

    if wind_mph is not None:
        base = WIND_MPH.level(wind_mph)
        reasons.append(f"Wind {_fmt(wind_mph)} mph → {base.label}")
        levels["wind"], load_reason = wind_level(wind_mph, load_lb)
        if load_reason:
            reasons.append(load_reason)
    if rain_in_hr is not None:
        levels["rain"] = RAIN_IN_HR.level(rain_in_hr)
        reasons.append(f"Rain {_fmt(rain_in_hr)} in/hr → {levels['rain'].label}")
    if snow_in_hr is not None:
        levels["snow"] = SNOW_IN_HR.level(snow_in_hr)
        reasons.append(f"Snow {_fmt(snow_in_hr)} in/hr → {levels['snow'].label}")

    missing = [name for name, value in (("wind", wind_mph), ("rain", rain_in_hr), ("snow", snow_in_hr)) if value is None]
    if missing:
        reasons.append(f"Missing {', '.join(missing)} data → Unknown")
        return Assessment(None, reasons)

    overall = max(levels.values())
    drivers = [name for name, level in levels.items() if level == overall]
    if overall > RiskLevel.LOW:
        reasons.append(f"Overall {overall.label}, set by {' and '.join(drivers)}")
    return Assessment(overall, reasons)


def _fmt(value: float) -> str:
    """Compact number (6 significant digits) so values near a boundary aren't shown rounded across it."""
    return f"{value:g}"
