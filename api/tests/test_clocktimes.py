"""Clock times of a session's indexes (the PPK2's clock runs a few ppm off the PC's), and the average current."""

from datetime import datetime, timedelta, timezone

import pytest

from api.clocktimes import wall_at, wall_of
from api.main import summarize

T0 = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
S0 = T0.timestamp()


def session(points, **more):
    return {"started_at": T0, "sample_period_s": 1e-5, "clock_points": points, **more}


def test_without_points_it_is_start_plus_index():
    """A session of before, or one that has just begun."""
    for s in (session([]), session(None)):
        assert wall_of(s, 12.5) == T0 + timedelta(seconds=12.5)


def test_between_points_on_the_line_outside_them_10_us_a_step():
    day = 86_400 * 100_000
    s = session([[0, S0], [day, S0 + 86_400 - 0.466]])  # the PPK2 is 5.4 ppm fast
    assert wall_at(s, day // 2) == pytest.approx(S0 + 43_200 - 0.233, abs=1e-4)
    assert wall_at(s, 0) == pytest.approx(S0, abs=1e-6) and wall_at(s, -100) == pytest.approx(S0 - 1e-3, abs=1e-6)
    assert wall_at(s, day + 500_000) == pytest.approx(S0 + 86_405 - 0.466, abs=1e-6)
    assert abs((wall_of(s, 86_400) - T0).total_seconds() - (86_400 - 0.466)) < 1e-5


def test_a_clock_that_was_set():
    s = session([[0, S0], [1_000_000, S0 + 10], [1_000_001, S0 + 3610.00001], [2_000_000, S0 + 3620]])
    assert wall_of(s, 5) == T0 + timedelta(seconds=5)
    assert abs((wall_of(s, 15) - T0).total_seconds() - 3615) < 1e-4


def test_the_average_divides_by_the_time_with_current():
    """10 minutes, of which the PPK2 measured 4: the gap doesn't make the average too low."""
    s = summarize({"n_samples": 60_000_000, "sample_period_s": 1e-5, "charge_c": 0.48, "measured_s": 240.0})
    assert s["duration_s"] == 600 and s["avg_current_a"] == 0.002
    assert summarize({"n_samples": 60_000_000, "sample_period_s": 1e-5, "charge_c": 0.0, "measured_s": 0.0})["avg_current_a"] is None
