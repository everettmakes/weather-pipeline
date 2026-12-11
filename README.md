# UK Weather Pipeline

A daily ETL pipeline: Open-Meteo API → bronze / silver / gold in Python → Power BI. It runs every morning on GitHub Actions and commits its own data. See [plan.md](plan.md) for the full design.

```
Open-Meteo API
   │  src/extract.py
   ▼
BRONZE  data/bronze/YYYY-MM-DD/<city>.json   raw API responses, never edited
   │  src/silver.py
   ▼
SILVER  observations.csv, forecasts.csv
   │  src/quality.py (5 checks; gold is only rebuilt if they pass)
   │  src/gold.py
   ▼
GOLD    daily_weather.csv, forecast_accuracy.csv, city_summary.csv, dim_date.csv,
        daily_summary.csv (a short note on yesterday, written by Gemini)
   │  raw GitHub links
   ▼
POWER BI
```

## Run it locally

Needs [uv](https://docs.astral.sh/uv/).

```sh
uv sync                                   # install dependencies
uv run python src/run.py                  # extract -> silver -> checks -> gold
uv run python src/run.py transform        # rebuild silver and gold from existing bronze
uv run pytest                             # unit tests + quality checks
```

The freshness check fails if today's extract hasn't run yet.

History before the first daily run (1 Jan to 30 Nov 2026) was loaded once with `uv run python src/backfill.py`. It sits in `data/bronze/` in the same layout as the daily runs (folders 2026-01-08 to 2026-12-01), with actuals only and a `_backfill` key in each file.

## Daily summary (optional AI step)

`src/summary.py` writes `data/gold/daily_summary.csv`: two or three sentences on yesterday's weather. With a `GEMINI_API_KEY` repository secret it asks Google's Gemini API to write them from the day's numbers, and rejects any reply that mentions a number not in those facts. Without a key, or if the call fails, it writes a plain template sentence instead. Set `GEMINI_MODEL` to change the model (default `gemini-flash-latest`).

## Daily schedule

`.github/workflows/daily.yml` runs at 05:17 UTC with a backup at 09:43 UTC (and on demand from the Actions tab):

1. Extracts today's data into bronze.
2. Builds silver, runs the quality checks, and builds gold if they pass.
3. Commits bronze always, and silver and gold only if the checks passed.
4. On any failure, opens an issue titled "Daily pipeline failed" (or comments on the open one).

## Power BI sources

Get data → Web, one per table:

| Table | URL |
|---|---|
| daily_weather | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/daily_weather.csv |
| forecast_accuracy | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/forecast_accuracy.csv |
| city_summary | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/city_summary.csv |
| dim_date | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/dim_date.csv |

Mark `dim_date` as the date table and relate `dim_date[date]` one-to-many to `daily_weather[date]`. Set the scheduled refresh to 08:00 Europe/London.

## Data

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). Past values are Open-Meteo model estimates, not weather-station readings.
