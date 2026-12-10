"""One-time backfill: history -> bronze, in the same layout as the daily runs.

Fetches daily actuals for a date range from Open-Meteo's historical forecast
API (the same model data the daily runs' past_days values come from), then
writes one file per city per *simulated* daily run:

    data/bronze/<run_date>/<city>.json

Each file holds what a real run on <run_date> would have reported for the
7 days before it, in the same JSON shape as a real response. Two differences:

- No forecast days. The historical API keeps no record of what past forecasts
  said, and filling them with actuals would make forecast accuracy look perfect.
  So backfilled files only ever add observations.
- A "_backfill" key records that the file was derived, and from what.

Simulated runs start 7 days after the start date (so the first one covers it)
and end the day after the end date. Existing files are never overwritten, so a
real daily run always keeps its own file.

Usage:
    uv run python src/backfill.py                          # actuals for 1 Jan to 30 Nov 2026
    uv run python src/backfill.py 2025-01-01 2025-12-31    # any other range of actuals
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone

import requests

from extract import (
    BRONZE_DIR,
    DAILY_VARIABLES,
    HEADERS,
    PAST_DAYS,
    ROOT,
    TIMEOUT_SECONDS,
    TIMEZONE,
    load_cities,
    write_bronze,
)

API_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
DEFAULT_START = date(2026, 1, 1)
DEFAULT_END = date(2026, 11, 30)  # the day before the first real run's data begins


def fetch(city: dict, start: date, end: date, session: requests.Session) -> dict:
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
    data = response.json()
    daily = data.get("daily") or {}
    missing = [v for v in ["time", *DAILY_VARIABLES] if v not in daily]
    if missing:
        raise RuntimeError(f"{city['name']}: response missing {missing}")
    expected = (end - start).days + 1
    if len(daily["time"]) != expected:
        raise RuntimeError(f"{city['name']}: expected {expected} days, got {len(daily['time'])}")
    return data


def split_into_runs(response: dict, start: date, end: date, fetched_at: str) -> dict[date, dict]:
    """Cut one long response into what each simulated daily run would have seen."""
    position = {date.fromisoformat(t): i for i, t in enumerate(response["daily"]["time"])}
    header = {k: v for k, v in response.items() if k not in ("daily", "generationtime_ms")}
    runs = {}
    run_date = start + timedelta(days=PAST_DAYS)
    while run_date <= end + timedelta(days=1):
        days = [run_date - timedelta(days=n) for n in range(PAST_DAYS, 0, -1)]
        idx = [position[d] for d in days]
        runs[run_date] = {
            **header,
            "daily": {field: [values[i] for i in idx] for field, values in response["daily"].items()},
            "_backfill": {
                "source": API_URL,
                "fetched_at": fetched_at,
                "note": f"Derived: the {PAST_DAYS} days before {run_date} as a daily run would have reported them. No forecast days.",
            },
        }
        run_date += timedelta(days=1)
    return runs


def backfill(start: date = DEFAULT_START, end: date = DEFAULT_END) -> None:
    if end - start < timedelta(days=PAST_DAYS - 1):
        raise SystemExit(f"the range must cover at least {PAST_DAYS} days")
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    written = skipped = 0
    with requests.Session() as session:
        for city in load_cities():
            runs = split_into_runs(fetch(city, start, end, session), start, end, fetched_at)
            for run_date, body in runs.items():
                path = BRONZE_DIR / run_date.isoformat() / f"{city['slug']}.json"
                if path.exists():
                    skipped += 1
                    continue
                write_bronze(json.dumps(body, separators=(",", ":")).encode(), path)
                written += 1
            print(f"{city['name']}: {len(runs)} simulated runs")
    print(f"wrote {written} files to {BRONZE_DIR.relative_to(ROOT)}, skipped {skipped} that already existed")


if __name__ == "__main__":
    backfill(*[date.fromisoformat(a) for a in sys.argv[1:3]])
