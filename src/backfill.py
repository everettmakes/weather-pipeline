"""One-time backfill: Open-Meteo historical forecast API -> bronze_backfill.

Fetches daily actuals for a date range before the pipeline started and saves
one raw JSON file per city to data/bronze_backfill/<start>_<end>/<slug>.json.
silver.py reads these alongside the daily bronze, as observations only.

The historical forecast API serves the same model data the daily pipeline's
past_days values come from, so backfilled days match the daily runs.

Usage:
    uv run python src/backfill.py                          # 1 Jan to 30 Nov 2026
    uv run python src/backfill.py 2025-01-01 2025-12-31    # any other range
"""

from __future__ import annotations

import json
import sys
from datetime import date

import requests

from extract import DAILY_VARIABLES, HEADERS, ROOT, TIMEOUT_SECONDS, TIMEZONE, load_cities, write_bronze

API_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
BACKFILL_DIR = ROOT / "data" / "bronze_backfill"
DEFAULT_START = date(2026, 1, 1)
DEFAULT_END = date(2026, 11, 30)  # the day before the first daily run's data begins


def fetch(city: dict, start: date, end: date, session: requests.Session) -> bytes:
    params = {
        "latitude": city["latitude"],
        "longitude": city["longitude"],
        "daily": ",".join(DAILY_VARIABLES),
        "timezone": TIMEZONE,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    response = session.get(API_URL, params=params, headers=HEADERS, timeout=TIMEOUT_SECONDS * 2)
    response.raise_for_status()
    data = json.loads(response.content)
    daily = data.get("daily") or {}
    missing = [v for v in ["time", *DAILY_VARIABLES] if v not in daily]
    if missing:
        raise RuntimeError(f"{city['name']}: response missing {missing}")
    expected = (end - start).days + 1
    if len(daily["time"]) != expected:
        raise RuntimeError(f"{city['name']}: expected {expected} days, got {len(daily['time'])}")
    return response.content


def backfill(start: date = DEFAULT_START, end: date = DEFAULT_END) -> None:
    if end < start:
        raise SystemExit("end date is before start date")
    out_dir = BACKFILL_DIR / f"{start.isoformat()}_{end.isoformat()}"
    with requests.Session() as session:
        for city in load_cities():
            path = out_dir / f"{city['slug']}.json"
            if path.exists():
                print(f"skip   {path.relative_to(ROOT)} (already exists)")
                continue
            write_bronze(fetch(city, start, end, session), path)
            print(f"wrote  {path.relative_to(ROOT)}")


if __name__ == "__main__":
    args = [date.fromisoformat(a) for a in sys.argv[1:3]]
    backfill(*args)
