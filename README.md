# UK Weather Pipeline

**A daily data pipeline for five UK cities, from a free weather API to a self-refreshing Power BI report, built with free tools only.**

[![Daily pipeline](https://github.com/everettmakes/weather-pipeline/actions/workflows/daily.yml/badge.svg)](https://github.com/everettmakes/weather-pipeline/actions/workflows/daily.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9)
![Power BI](https://img.shields.io/badge/report-Power%20BI-F2C811?logo=powerbi&logoColor=black)
![Data: CC BY 4.0](https://img.shields.io/badge/data-CC%20BY%204.0-lightgrey)

![UK Weather report in Power BI](docs/report.png)
<p align="center"><sub>The Power BI report: period buttons, multi-city filter, daily max temperatures, 7-day rain and an AI summary of yesterday.</sub></p>

<!-- REPORT LINK: paste the Power BI "Publish to web" link here, then uncomment -->
<!-- **[→ Open the live report](PASTE-LINK-HERE)** -->

---

## What it does

Every morning, without anyone touching it:

1. **Extracts** the last 7 days and the next 7 days of weather for Bristol, Cardiff, Edinburgh, London and Manchester from the [Open-Meteo](https://open-meteo.com/) API.
2. **Lands the raw responses** in a bronze layer that is never edited.
3. **Cleans and models** them into silver (observations and every forecast snapshot) and gold (report-ready tables).
4. **Checks the data** with five quality checks. Bad data never reaches the report.
5. **Writes a short note on yesterday's weather** with Google's Gemini API, checked against the real numbers.
6. **Commits the new data** to this repo, where Power BI picks it up on its daily refresh.

## Architecture

```mermaid
flowchart LR
    API["Open-Meteo API"] -->|extract.py| B[("Bronze<br/>raw JSON")]
    B -->|silver.py| S[("Silver<br/>observations · forecasts")]
    S --> Q{"5 quality<br/>checks"}
    Q -->|pass| G[("Gold<br/>report tables")]
    Q -->|fail| I["GitHub issue"]
    G -->|summary.py + Gemini| AI[("Gold<br/>daily summary")]
    G --> PBI["Power BI report"]
    AI --> PBI
```

| Layer | Files | What it holds |
|---|---|---|
| **Bronze** | `data/bronze/<run date>/<city>.json` | Each run's API response exactly as received. Never edited, always committed, so everything downstream can be rebuilt. |
| **Silver** | `observations.csv` | One row per city per day of actuals. A later run's revised value replaces the earlier one. |
| | `forecasts.csv` | Every forecast ever made: one row per run, city and target day. |
| **Gold** | `daily_weather.csv` | Daily actuals with a 7-day rolling average and a rainy-day flag (1 mm or more). |
| | `city_summary.csv` | Last 7 complete days vs the 7 before, per city. |
| | `forecast_accuracy.csv` | How far off past forecasts were, by city and days ahead. |
| | `dim_date.csv` | Calendar table for the Power BI model. |
| | `daily_summary.csv` | Two or three sentences on yesterday, written by Gemini. |

## Highlights

**Forecast accuracy from saved snapshots.** The API only ever shows the *current* forecast. Because every morning's forecast is kept, the pipeline can later compare what was predicted 1, 2 … 7 days ahead with what actually happened.

**A quality gate, not just quality reports.** Freshness, duplicates, plausible values, completeness and "no future actuals" are checked on every run. If any fails, bronze is still saved (a forecast snapshot can't be fetched again), but silver and gold are not updated, and the run opens a GitHub issue explaining what failed.

**Grounded AI text.** The daily summary is generated from the day's facts only, and any reply that mentions a number not in those facts is rejected in favour of a plain template sentence. Without an API key, the pipeline still runs.

**Backfilled history.** 1 January to 30 November 2026 was loaded once from Open-Meteo's historical API and stored in bronze in the same layout as the daily runs (actuals only, marked with a `_backfill` key), so the report has a full year from day one.

## The Power BI report

- **Model:** the gold CSVs loaded from their raw GitHub links, `daily_weather` related many-to-one to a marked `dim_date` table, and DAX measures for the cards (latest day, warmest and wettest city, average max).
- **Report:** KPI cards, preset period buttons (7D · 14D · 30D · 90D · 1Y), multi-select city filter, daily max temperature by city, rain over the last 7 days, and the AI summary.
- **Theme:** [`powerbi/editorial-dark-theme.json`](powerbi/editorial-dark-theme.json), a charcoal editorial look with a city palette checked for colour-blind separation.
- **Refresh:** scheduled daily, after the pipeline has run.

<details>
<summary>Raw links for Power BI (Get data → Text/CSV → Anonymous)</summary>

| Table | URL |
|---|---|
| daily_weather | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/daily_weather.csv |
| dim_date | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/dim_date.csv |
| city_summary | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/city_summary.csv |
| forecast_accuracy | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/forecast_accuracy.csv |
| daily_summary | https://raw.githubusercontent.com/everettmakes/weather-pipeline/main/data/gold/daily_summary.csv |

</details>

## Run it locally

Needs [uv](https://docs.astral.sh/uv/).

```sh
uv sync                                 # install dependencies
uv run python src/run.py                # extract → silver → checks → gold → summary
uv run python src/run.py transform      # rebuild silver and gold from existing bronze
uv run pytest                           # unit tests + data quality checks
```

The freshness check fails if today's extract hasn't run yet. Set `GEMINI_API_KEY` to get the AI summary locally; without it you get the template sentence.

## Project structure

```
weather-pipeline/
├── .github/workflows/daily.yml   # schedule, commit, open an issue on failure
├── config/cities.json            # the five cities and their coordinates
├── data/
│   ├── bronze/                   # raw API responses, one folder per run
│   ├── silver/                   # cleaned observations and forecasts
│   └── gold/                     # report-ready tables
├── powerbi/                      # report theme
├── src/
│   ├── extract.py                # API → bronze
│   ├── backfill.py               # one-time history load → bronze
│   ├── silver.py                 # bronze → silver
│   ├── quality.py                # the five data quality checks
│   ├── gold.py                   # silver → gold
│   ├── summary.py                # gold → AI daily summary
│   └── run.py                    # runs the stages in order
├── tests/                        # unit tests and quality checks
└── plan.md                       # the original design
```

## Daily schedule

[`daily.yml`](.github/workflows/daily.yml) runs at 05:17 UTC, with a backup at 09:43 UTC, and can be started by hand from the Actions tab. A second run on the same day changes nothing: extract skips files that exist and the summary keeps the one already written.

## Tech stack

| Part | Tool |
|---|---|
| Source | Open-Meteo forecast and historical forecast APIs |
| Language | Python 3.13 · pandas · requests |
| Environment | uv (`pyproject.toml` + `uv.lock`) |
| Orchestration | GitHub Actions |
| Storage | This repo (CSV and JSON) |
| AI summary | Google Gemini API |
| Reporting | Power BI (web): semantic model, DAX, report |

## Data and credit

Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Non-commercial use. "Actuals" are Open-Meteo's model estimates, not weather-station readings, so forecast accuracy here measures how much the forecast changes as the day gets closer.
