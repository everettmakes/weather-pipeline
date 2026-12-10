"""Unit tests for the silver and gold logic, using small made-up bronze files."""

import json
from datetime import date, timedelta

import pandas as pd
import pytest

import gold
import silver
from quality import run_checks

CITIES = [{"name": "Bristol", "slug": "bristol", "latitude": 51.45, "longitude": -2.59}]


def write_run(bronze_dir, run_date: date, temps: list[float], past_days=2, forecast_days=3):
    """Write a fake bronze file; temps[i] is the max temp for the i-th day in the response."""
    days = [run_date + timedelta(days=i) for i in range(-past_days, forecast_days)]
    assert len(temps) == len(days)
    body = {
        "daily": {
            "time": [d.isoformat() for d in days],
            "temperature_2m_max": temps,
            "temperature_2m_min": [t - 5 for t in temps],
            "precipitation_sum": [1.0] * len(days),
            "sunshine_duration": [7200.0] * len(days),
        }
    }
    path = bronze_dir / run_date.isoformat() / "bristol.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(body))


@pytest.fixture
def raw(tmp_path):
    cities = tmp_path / "cities.json"
    cities.write_text(json.dumps(CITIES))
    bronze = tmp_path / "bronze"
    # Run 1 on 10 Jan: actuals 8-9 Jan, forecasts 10-12 Jan.
    write_run(bronze, date(2026, 1, 10), [5, 6, 7, 8, 9])
    # Run 2 on 11 Jan: actuals 9-10 Jan (9 Jan revised to 6.5), forecasts 11-13 Jan.
    write_run(bronze, date(2026, 1, 11), [6.5, 7.5, 9, 10, 11])
    return silver.read_bronze(bronze, cities)


def test_observations_keep_latest_run(raw):
    obs = silver.build_observations(raw)
    assert list(obs["date"].dt.day) == [8, 9, 10]
    jan9 = obs[obs["date"] == "2026-01-09"].iloc[0]
    assert jan9["temp_max_c"] == 6.5
    assert jan9["last_updated_run"] == pd.Timestamp("2026-01-11")
    assert jan9["sunshine_hours"] == 2.0


def test_forecasts_keep_every_snapshot(raw):
    fc = silver.build_forecasts(raw)
    assert len(fc) == 6
    assert set(fc["lead_days"]) == {0, 1, 2}
    # Today is a forecast (lead day 0), never an actual.
    assert (fc["target_date"] >= fc["run_date"]).all()


def test_forecast_accuracy_matches_actuals(raw):
    obs, fc = silver.build_observations(raw), silver.build_forecasts(raw)
    acc = gold.build_forecast_accuracy(obs, fc)
    # Actuals only reach 10 Jan, and every lead 1+ forecast targets 11 Jan or later,
    # so nothing can be scored yet: the table is empty but keeps its columns.
    assert acc.empty
    assert list(acc.columns) == gold.ACCURACY_COLUMNS


def test_forecast_accuracy_error(tmp_path):
    cities = tmp_path / "cities.json"
    cities.write_text(json.dumps(CITIES))
    bronze = tmp_path / "bronze"
    write_run(bronze, date(2026, 1, 10), [5, 6, 7, 8, 9])  # forecasts 11 Jan = 8
    write_run(bronze, date(2026, 1, 13), [10, 11, 12, 13, 14])  # actual 11 Jan = 10
    raw = silver.read_bronze(bronze, cities)
    acc = gold.build_forecast_accuracy(silver.build_observations(raw), silver.build_forecasts(raw))
    row = acc[acc["lead_days"] == 1].iloc[0]
    assert row["temp_max_mae_c"] == 2.0
    assert row["temp_max_bias_c"] == -2.0  # forecast was too cold
    assert row["forecasts_compared"] == 1


def test_backfill_splits_into_daily_runs_with_no_forecasts():
    import backfill

    start, end = date(2026, 1, 1), date(2026, 1, 10)
    days = [start + timedelta(days=i) for i in range(10)]
    response = {
        "latitude": 51.45,
        "generationtime_ms": 1.0,
        "daily": {
            "time": [d.isoformat() for d in days],
            "temperature_2m_max": [float(d.day) for d in days],
            "temperature_2m_min": [0.0] * 10,
            "precipitation_sum": [0.0] * 10,
            "sunshine_duration": [0.0] * 10,
        },
    }
    runs = backfill.split_into_runs(response, start, end, "2026-12-10T00:00:00+00:00")
    # First simulated run is 8 Jan (covering 1-7 Jan); last is 11 Jan (covering 4-10 Jan).
    assert list(runs) == [date(2026, 1, 8), date(2026, 1, 9), date(2026, 1, 10), date(2026, 1, 11)]
    first = runs[date(2026, 1, 8)]
    assert first["daily"]["time"] == [f"2026-01-0{d}" for d in range(1, 8)]
    assert first["daily"]["temperature_2m_max"] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    assert first["latitude"] == 51.45 and "generationtime_ms" not in first
    assert "_backfill" in first
    # Every day is before its run date: backfilled files never add forecasts.
    for run_date, body in runs.items():
        assert all(date.fromisoformat(t) < run_date for t in body["daily"]["time"])


def test_rolling_average_needs_full_week():
    dates = pd.date_range("2026-01-01", periods=8)
    obs = pd.DataFrame(
        {
            "city": "Bristol",
            "date": dates,
            "temp_max_c": [1, 2, 3, 4, 5, 6, 7, 8],
            "temp_min_c": 0.0,
            "rain_mm": [0, 1, 0, 0, 0, 0, 0, 2],
            "sunshine_hours": 1.0,
            "last_updated_run": dates[-1],
        }
    )
    daily = gold.build_daily_weather(obs)
    assert daily["temp_max_7d_avg_c"].isna().sum() == 6
    assert daily["temp_max_7d_avg_c"].iloc[6] == 4.0
    assert daily["temp_max_7d_avg_c"].iloc[7] == 5.0
    assert list(daily["rainy_day"]) == [False, True, False, False, False, False, False, True]


def test_checks_catch_bad_data(raw):
    obs, fc = silver.build_observations(raw), silver.build_forecasts(raw)
    obs.loc[0, "temp_max_c"] = 60
    failures = run_checks(obs, fc, date(2026, 1, 11))
    assert "Plausible values" in failures
    # Completeness compares against the real config's 5 cities, so 1 city fails it.
    assert "Completeness" in failures
    assert "Freshness" not in failures
