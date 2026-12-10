"""Silver: bronze JSON -> data/silver/observations.csv and data/silver/forecasts.csv.

Rebuilt from all of bronze (and any one-time backfills in data/bronze_backfill/)
on every run, so silver can always be regenerated.

- observations: dates before each run's date. One row per city + date; the
  most recent run wins, because Open-Meteo revises recent days.
- forecasts: the run date (lead day 0) onwards. One row per run + city +
  target date; every snapshot is kept so forecast accuracy can be measured.

Usage:
    uv run python src/silver.py
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CITIES_FILE = ROOT / "config" / "cities.json"
BRONZE_DIR = ROOT / "data" / "bronze"
SILVER_DIR = ROOT / "data" / "silver"

OBSERVATION_COLUMNS = [
    "city",
    "date",
    "temp_max_c",
    "temp_min_c",
    "rain_mm",
    "sunshine_hours",
    "last_updated_run",
]
FORECAST_COLUMNS = ["run_date", "city", "target_date", "lead_days", "temp_max_c", "rain_mm"]


def bronze_files(bronze_dir: Path) -> list[tuple[Path, date, bool]]:
    """Every bronze file with the run date it counts as, and whether it is a backfill.

    Daily runs: data/bronze/<run_date>/<city>.json.
    Backfills:  data/bronze_backfill/<start>_<end>/<city>.json, counted as a run
    on the day after <end>, so every backfilled day is an observation and any
    daily run reporting the same day wins, even one on that same date.
    """
    files = [(p, date.fromisoformat(p.parent.name), False) for p in sorted(bronze_dir.glob("*/*.json"))]
    backfill_dir = bronze_dir.parent / "bronze_backfill"
    for p in sorted(backfill_dir.glob("*/*.json")):
        end = date.fromisoformat(p.parent.name.split("_")[1])
        files.append((p, end + timedelta(days=1), True))
    return files


def read_bronze(bronze_dir: Path = BRONZE_DIR, cities_file: Path = CITIES_FILE) -> pd.DataFrame:
    """Flatten every bronze file into one row per run + city + date."""
    names = {c["slug"]: c["name"] for c in json.loads(cities_file.read_text())}
    frames = []
    for path, run_date, is_backfill in bronze_files(bronze_dir):
        if path.stem not in names:
            raise ValueError(f"{path}: city '{path.stem}' is not in {cities_file.name}")
        daily = json.loads(path.read_bytes())["daily"]
        frames.append(
            pd.DataFrame(
                {
                    "run_date": pd.Timestamp(run_date),
                    "is_backfill": is_backfill,
                    "city": names[path.stem],
                    "date": pd.to_datetime(daily["time"]),
                    "temp_max_c": pd.to_numeric(pd.Series(daily["temperature_2m_max"], dtype="float64")),
                    "temp_min_c": pd.to_numeric(pd.Series(daily["temperature_2m_min"], dtype="float64")),
                    "rain_mm": pd.to_numeric(pd.Series(daily["precipitation_sum"], dtype="float64")),
                    "sunshine_hours": pd.Series(daily["sunshine_duration"], dtype="float64") / 3600,
                }
            )
        )
    if not frames:
        raise RuntimeError(f"no bronze files found in {bronze_dir}")
    return pd.concat(frames, ignore_index=True)


def build_observations(raw: pd.DataFrame) -> pd.DataFrame:
    past = raw[raw["date"] < raw["run_date"]]
    # Latest run wins; on a tie a daily run beats a backfill.
    ordered = past.sort_values(["run_date", "is_backfill"], ascending=[True, False], kind="stable")
    latest = ordered.drop_duplicates(["city", "date"], keep="last")
    obs = latest.rename(columns={"run_date": "last_updated_run"})[OBSERVATION_COLUMNS]
    return obs.sort_values(["city", "date"]).reset_index(drop=True)


def build_forecasts(raw: pd.DataFrame) -> pd.DataFrame:
    fc = raw[raw["date"] >= raw["run_date"]].rename(columns={"date": "target_date"})
    fc = fc.assign(lead_days=(fc["target_date"] - fc["run_date"]).dt.days)[FORECAST_COLUMNS]
    return fc.sort_values(["run_date", "city", "target_date"]).reset_index(drop=True)


def write_csv(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    numeric = df.select_dtypes("number").columns
    df.assign(**{c: df[c].round(2) for c in numeric}).to_csv(path, index=False, date_format="%Y-%m-%d")


def main(bronze_dir: Path = BRONZE_DIR, silver_dir: Path = SILVER_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    raw = read_bronze(bronze_dir)
    obs, fc = build_observations(raw), build_forecasts(raw)
    write_csv(obs, silver_dir / "observations.csv")
    write_csv(fc, silver_dir / "forecasts.csv")
    print(f"silver: {len(obs)} observations, {len(fc)} forecasts")
    return obs, fc


def load_silver(silver_dir: Path = SILVER_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    obs = pd.read_csv(silver_dir / "observations.csv", parse_dates=["date", "last_updated_run"])
    fc = pd.read_csv(silver_dir / "forecasts.csv", parse_dates=["run_date", "target_date"])
    return obs, fc


if __name__ == "__main__":
    main()
