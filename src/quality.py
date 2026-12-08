"""Data quality checks on silver observations (plan section 6).

Each check returns a list of problems; an empty list means it passed.
run.py calls run_checks() to gate gold; tests/test_quality.py runs the same
checks under pytest.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CITIES_FILE = ROOT / "config" / "cities.json"

TEMP_MIN_C, TEMP_MAX_C = -30, 45
VALUE_COLUMNS = ["temp_max_c", "temp_min_c", "rain_mm", "sunshine_hours"]


def expected_cities(cities_file: Path = CITIES_FILE) -> set[str]:
    return {c["name"] for c in json.loads(cities_file.read_text())}


def check_freshness(obs: pd.DataFrame, fc: pd.DataFrame, run_date: date) -> list[str]:
    yesterday = pd.Timestamp(run_date) - pd.Timedelta(days=1)
    latest = obs["date"].max()
    if latest != yesterday:
        return [f"latest observation is {latest.date()}, expected {yesterday.date()} (yesterday)"]
    return []


def check_no_duplicates(obs: pd.DataFrame, fc: pd.DataFrame, run_date: date) -> list[str]:
    problems = []
    dup_obs = obs[obs.duplicated(["city", "date"], keep=False)]
    if not dup_obs.empty:
        problems.append(f"{len(dup_obs)} observation rows share a city + date")
    dup_fc = fc[fc.duplicated(["run_date", "city", "target_date"], keep=False)]
    if not dup_fc.empty:
        problems.append(f"{len(dup_fc)} forecast rows share a run + city + target date")
    return problems


def check_plausible_values(obs: pd.DataFrame, fc: pd.DataFrame, run_date: date) -> list[str]:
    problems = []
    nulls = obs[VALUE_COLUMNS].isna().sum()
    for col, n in nulls[nulls > 0].items():
        problems.append(f"{n} missing values in {col}")
    for col in ["temp_max_c", "temp_min_c"]:
        bad = obs[(obs[col] < TEMP_MIN_C) | (obs[col] > TEMP_MAX_C)]
        if not bad.empty:
            problems.append(f"{len(bad)} rows with {col} outside {TEMP_MIN_C} to {TEMP_MAX_C} °C")
    if (obs["temp_min_c"] > obs["temp_max_c"]).any():
        problems.append("some rows have temp_min_c above temp_max_c")
    if (obs["rain_mm"] < 0).any():
        problems.append("some rows have negative rain_mm")
    if ((obs["sunshine_hours"] < 0) | (obs["sunshine_hours"] > 24)).any():
        problems.append("some rows have sunshine_hours outside 0 to 24")
    return problems


def check_completeness(obs: pd.DataFrame, fc: pd.DataFrame, run_date: date) -> list[str]:
    problems = []
    cities = expected_cities()
    counts = obs.groupby("date")["city"].apply(set)
    for d, present in counts.items():
        if present != cities:
            problems.append(f"{d.date()}: missing {sorted(cities - present)}")
    all_days = pd.date_range(obs["date"].min(), obs["date"].max(), freq="D")
    gaps = all_days.difference(pd.DatetimeIndex(counts.index))
    if len(gaps):
        problems.append(f"no observations at all for {len(gaps)} dates, e.g. {gaps[0].date()}")
    return problems


def check_no_future_actuals(obs: pd.DataFrame, fc: pd.DataFrame, run_date: date) -> list[str]:
    future = obs[obs["date"] >= pd.Timestamp(run_date)]
    if not future.empty:
        return [f"{len(future)} observations dated on or after the run date {run_date}"]
    return []


CHECKS: dict[str, Callable[[pd.DataFrame, pd.DataFrame, date], list[str]]] = {
    "Freshness": check_freshness,
    "No duplicates": check_no_duplicates,
    "Plausible values": check_plausible_values,
    "Completeness": check_completeness,
    "No future actuals": check_no_future_actuals,
}


def run_checks(obs: pd.DataFrame, fc: pd.DataFrame, run_date: date) -> dict[str, list[str]]:
    """Return {check name: problems} for every check that failed."""
    if obs.empty:
        return {"Freshness": ["silver observations are empty"]}
    results = {name: check(obs, fc, run_date) for name, check in CHECKS.items()}
    return {name: problems for name, problems in results.items() if problems}
