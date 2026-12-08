"""Extract: Open-Meteo API -> bronze.

Writes one raw JSON file per city to data/bronze/<run_date>/<slug>.json,
exactly as the API returned it. Existing files are never overwritten.

Usage:
    uv run python src/extract.py
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
CITIES_FILE = ROOT / "config" / "cities.json"
BRONZE_DIR = ROOT / "data" / "bronze"

API_URL = "https://api.open-meteo.com/v1/forecast"
TIMEZONE = "Europe/London"
DAILY_VARIABLES = [
    "temperature_2m_max",
    "temperature_2m_min",
    # precipitation_sum, not rain_sum: Open-Meteo's rain_sum leaves out showers.
    "precipitation_sum",
    "sunshine_duration",  # seconds
]
PAST_DAYS = 7  # actuals: the 7 days before the run date
FORECAST_DAYS = 8  # today (lead day 0) plus the next 7 days

MAX_ATTEMPTS = 3
TIMEOUT_SECONDS = 30
HEADERS = {"User-Agent": "weather-pipeline/0.1 (personal ETL project)"}


def load_cities(path: Path = CITIES_FILE) -> list[dict]:
    with path.open() as f:
        return json.load(f)


def uk_today() -> date:
    return datetime.now(ZoneInfo(TIMEZONE)).date()


def fetch_city(city: dict, session: requests.Session) -> bytes:
    """Return the raw response body for one city, retrying on transient errors."""
    params = {
        "latitude": city["latitude"],
        "longitude": city["longitude"],
        "daily": ",".join(DAILY_VARIABLES),
        "timezone": TIMEZONE,
        "past_days": PAST_DAYS,
        "forecast_days": FORECAST_DAYS,
    }
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = session.get(API_URL, params=params, headers=HEADERS, timeout=TIMEOUT_SECONDS)
            if response.status_code >= 500 or response.status_code == 429:
                raise requests.HTTPError(f"HTTP {response.status_code}", response=response)
            response.raise_for_status()  # other 4xx: a bad request, so don't retry
            validate(response.content)
            return response.content
        except requests.HTTPError as e:
            if e.response is not None and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                raise RuntimeError(f"{city['name']}: {e} {e.response.text[:200]}") from e
            last_error = e
        except (requests.ConnectionError, requests.Timeout) as e:
            last_error = e
        if attempt < MAX_ATTEMPTS:
            time.sleep(2**attempt)
    raise RuntimeError(f"{city['name']}: failed after {MAX_ATTEMPTS} attempts: {last_error}")


def validate(body: bytes) -> None:
    """Fail fast if the response isn't the shape later layers expect."""
    data = json.loads(body)
    if data.get("error"):
        raise RuntimeError(f"API error: {data.get('reason')}")
    daily = data.get("daily") or {}
    missing = [v for v in ["time", *DAILY_VARIABLES] if v not in daily]
    if missing:
        raise RuntimeError(f"response missing daily fields: {missing}")
    expected_days = PAST_DAYS + FORECAST_DAYS
    if len(daily["time"]) != expected_days:
        raise RuntimeError(f"expected {expected_days} days, got {len(daily['time'])}")


def write_bronze(body: bytes, path: Path) -> None:
    """Write atomically so a crash never leaves a half-written bronze file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(body)
    tmp.replace(path)


def extract(run_date: date | None = None) -> list[Path]:
    """Fetch every city into bronze. Returns the files written; raises if any city failed."""
    run_date = run_date or uk_today()
    out_dir = BRONZE_DIR / run_date.isoformat()
    written: list[Path] = []
    failures: list[str] = []

    with requests.Session() as session:
        for city in load_cities():
            path = out_dir / f"{city['slug']}.json"
            if path.exists():
                print(f"skip   {path.relative_to(ROOT)} (already exists; bronze is never overwritten)")
                continue
            try:
                body = fetch_city(city, session)
            except RuntimeError as e:
                print(f"FAIL   {e}", file=sys.stderr)
                failures.append(city["name"])
                continue
            write_bronze(body, path)
            written.append(path)
            print(f"wrote  {path.relative_to(ROOT)}")

    if failures:
        raise RuntimeError(f"extract failed for: {', '.join(failures)}")
    return written


if __name__ == "__main__":
    try:
        extract()
    except RuntimeError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
