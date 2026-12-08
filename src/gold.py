"""Gold: silver -> business-ready tables for Power BI.

- daily_weather.csv      one row per city per day, with a 7-day rolling average and rainy-day flag
- forecast_accuracy.csv  error by city and lead day (1 to 7), once actuals exist for the target date
- city_summary.csv       last 7 complete days vs the 7 days before
- dim_date.csv           date table for the semantic model

Usage:
    uv run python src/gold.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from silver import SILVER_DIR, load_silver, write_csv

ROOT = Path(__file__).resolve().parent.parent
GOLD_DIR = ROOT / "data" / "gold"

RAINY_DAY_MM = 1.0
ROLLING_DAYS = 7

DAILY_COLUMNS = [
    "city",
    "date",
    "temp_max_c",
    "temp_min_c",
    "rain_mm",
    "sunshine_hours",
    "temp_max_7d_avg_c",
    "rainy_day",
]
ACCURACY_COLUMNS = [
    "city",
    "lead_days",
    "temp_max_mae_c",
    "temp_max_bias_c",
    "rain_mae_mm",
    "forecasts_compared",
]


def build_daily_weather(obs: pd.DataFrame) -> pd.DataFrame:
    parts = []
    for _, g in obs.groupby("city"):
        g = g.sort_values("date").copy()
        # Time-based window, so a missing day shrinks the window instead of shifting it.
        # Blank until a full 7 days exist, so early values aren't averages of 2 or 3 days.
        g["temp_max_7d_avg_c"] = (
            g.set_index("date")["temp_max_c"]
            .rolling(f"{ROLLING_DAYS}D", min_periods=ROLLING_DAYS)
            .mean()
            .to_numpy()
        )
        parts.append(g)
    daily = pd.concat(parts, ignore_index=True)
    daily["rainy_day"] = daily["rain_mm"] >= RAINY_DAY_MM
    return daily[DAILY_COLUMNS].sort_values(["city", "date"]).reset_index(drop=True)


def build_forecast_accuracy(obs: pd.DataFrame, fc: pd.DataFrame) -> pd.DataFrame:
    matched = fc[fc["lead_days"].between(1, 7)].merge(
        obs[["city", "date", "temp_max_c", "rain_mm"]],
        left_on=["city", "target_date"],
        right_on=["city", "date"],
        suffixes=("_fc", "_actual"),
    )
    if matched.empty:
        return pd.DataFrame(columns=ACCURACY_COLUMNS)
    temp_err = matched["temp_max_c_fc"] - matched["temp_max_c_actual"]
    matched = matched.assign(
        temp_abs_err=temp_err.abs(),
        temp_err=temp_err,
        rain_abs_err=(matched["rain_mm_fc"] - matched["rain_mm_actual"]).abs(),
    )
    acc = matched.groupby(["city", "lead_days"], as_index=False).agg(
        temp_max_mae_c=("temp_abs_err", "mean"),
        temp_max_bias_c=("temp_err", "mean"),  # positive = forecast too warm
        rain_mae_mm=("rain_abs_err", "mean"),
        forecasts_compared=("temp_abs_err", "size"),
    )
    return acc[ACCURACY_COLUMNS].sort_values(["city", "lead_days"]).reset_index(drop=True)


def build_city_summary(obs: pd.DataFrame, run_date: pd.Timestamp) -> pd.DataFrame:
    last_start = run_date - pd.Timedelta(days=ROLLING_DAYS)
    prev_start = last_start - pd.Timedelta(days=ROLLING_DAYS)
    last = obs[(obs["date"] >= last_start) & (obs["date"] < run_date)].groupby("city")
    prev = obs[(obs["date"] >= prev_start) & (obs["date"] < last_start)].groupby("city")

    summary = pd.DataFrame(index=pd.Index(sorted(obs["city"].unique()), name="city"))
    summary["period_start"] = last_start
    summary["period_end"] = run_date - pd.Timedelta(days=1)
    summary["avg_max_temp_last_7d_c"] = last["temp_max_c"].mean()
    summary["avg_max_temp_prev_7d_c"] = prev["temp_max_c"].mean()
    summary["change_c"] = summary["avg_max_temp_last_7d_c"] - summary["avg_max_temp_prev_7d_c"]
    summary["rain_last_7d_mm"] = last["rain_mm"].sum()
    summary["rainy_days_last_7d"] = last["rain_mm"].apply(lambda s: int((s >= RAINY_DAY_MM).sum()))
    return summary.reset_index()


def build_dim_date(obs: pd.DataFrame, fc: pd.DataFrame) -> pd.DataFrame:
    all_dates = pd.concat([obs["date"], fc["target_date"]])
    dates = pd.date_range(all_dates.min(), all_dates.max(), freq="D")
    iso = dates.isocalendar()
    return pd.DataFrame(
        {
            "date": dates,
            "year": dates.year,
            "month": dates.month,
            "month_name": dates.month_name(),
            "iso_year": iso["year"].to_numpy(),
            "iso_week": iso["week"].to_numpy(),
            "weekday_num": dates.dayofweek + 1,  # 1 = Monday
            "weekday_name": dates.day_name(),
            "is_weekend": dates.dayofweek >= 5,
        }
    )


def main(silver_dir: Path = SILVER_DIR, gold_dir: Path = GOLD_DIR) -> None:
    obs, fc = load_silver(silver_dir)
    run_date = fc["run_date"].max()  # the latest run in silver
    outputs = {
        "daily_weather.csv": build_daily_weather(obs),
        "forecast_accuracy.csv": build_forecast_accuracy(obs, fc),
        "city_summary.csv": build_city_summary(obs, run_date),
        "dim_date.csv": build_dim_date(obs, fc),
    }
    for name, df in outputs.items():
        write_csv(df, gold_dir / name)
    print("gold: " + ", ".join(f"{name} ({len(df)} rows)" for name, df in outputs.items()))


if __name__ == "__main__":
    main()
