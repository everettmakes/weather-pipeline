# UK Weather Pipeline: project plan

A daily ETL pipeline that pulls UK weather from a free API, builds bronze, silver and gold layers in Python, and feeds a Power BI report that refreshes itself every day.

**Goal:** practise the same pipeline used at work (source → ingestion → medallion → semantic model → report) using only free tools.

---

## 1. Stack (all free)

| Tool | Role | Work equivalent |
|---|---|---|
| Open-Meteo API | Data source | Piano, Recurly, BARB |
| Python `extract.py` | Ingestion | Adverity |
| `data/bronze/` in GitHub | Raw landing zone | Azure Blob, bronze layer |
| Python `silver.py`, `gold.py` | Transformations | Fabric notebooks |
| `uv` (`pyproject.toml` + `uv.lock`) | Environment and dependencies | Fabric environment |
| GitHub Actions (daily) | Scheduler | Fabric pipeline schedule |
| Power BI | Semantic model + report | Power BI |

**Rules**
- Credit the data on the report: "Weather data by Open-Meteo.com" (CC BY 4.0).
- Non-commercial use only, well under 10,000 calls/day (this uses about 5).
- Public repo: the data is public, so there's nothing to hide. Never commit secrets.

**Power BI on a Mac:** Power BI Desktop is Windows-only. Before building anything past step 3, confirm one of these works:
1. The Power BI web service alone: a Web/CSV source, the model, measures and a scheduled refresh, all in the browser.
2. Power BI Desktop in a Windows VM (e.g. Parallels), publishing to the service.
3. Building the model on the work laptop.

---

## 2. Scope

- **Cities (5):** London, Bristol, Manchester, Edinburgh, Cardiff
- **Variables (daily):** max temp, min temp, total rain, sunshine duration
- **Each run fetches:** `past_days=7` (actuals) plus `forecast_days=8` (today plus the next 7 days), with `timezone=Europe/London`
- **Runs:** once a day at 05:00 UTC (GitHub's scheduled runs often start late, so this leaves a buffer before the 08:00 refresh)

**Definitions**
- **Run date:** the UK date on which the run happens.
- **Actuals:** dates before the run date. Today counts as a forecast (lead day 0), never an actual.
- **Days:** the API's `timezone=Europe/London` setting puts each day on UK local time, so a day's totals line up with the UK calendar day in summer as well as winter.

**Why past plus forecast:** a forecast for a given day is revised every day until that day arrives. Storing every run's snapshot means you can measure forecast accuracy later. It's the same problem as BARB revising its overnight figures. A past forecast can't be fetched again later, so every snapshot must be kept.

**Caveat on "actuals":** Open-Meteo's `past_days` values are model output (the model's best estimate of what happened), not weather-station readings. Forecast accuracy here means "forecast vs the model's later estimate". Say this on the report. Stretch goal 1 can swap in the archive endpoint, which runs a few days behind.

---

## 3. Architecture

```
Open-Meteo API
   │  extract.py (daily, GitHub Actions)
   ▼
BRONZE  data/bronze/YYYY-MM-DD/<city>.json      raw, never edited, always committed
   │  silver.py
   ▼
SILVER  data/silver/observations.csv            one row per city per past date (latest value wins)
        data/silver/forecasts.csv               one row per run × city × target date
   │  gold.py
   ▼
GOLD    data/gold/daily_weather.csv             business-ready daily table
        data/gold/forecast_accuracy.csv         error by city and lead time
        data/gold/city_summary.csv              last 7 days vs the 7 before
        data/gold/dim_date.csv                  date table for the model
   │  raw GitHub link
   ▼
POWER BI  semantic model → measures → report (scheduled refresh 08:00 Europe/London)
```

---

## 4. Repo structure

```
weather-pipeline/
├── README.md
├── plan.md
├── pyproject.toml             # dependencies (managed by uv)
├── uv.lock                    # pinned versions, committed
├── .python-version            # 3.13
├── .gitignore                 # .venv/, __pycache__/
├── config/
│   └── cities.json            # name, latitude, longitude
├── src/
│   ├── extract.py             # API → bronze
│   ├── silver.py              # bronze → silver
│   ├── gold.py                # silver → gold
│   └── run.py                 # runs all three in order
├── tests/
│   └── test_quality.py        # data quality checks
├── data/
│   ├── bronze/
│   ├── silver/
│   └── gold/
└── .github/workflows/
    └── daily.yml              # schedule + commit new data
```

---

## 5. Layer definitions

### Bronze
- One JSON file per city per run, exactly as the API returned it.
- Filename carries the run date: `data/bronze/2026-12-08/bristol.json`.
- **Never edited or deleted.** If a later step breaks, rebuild from here.
- **Always committed**, even when a later step or quality check fails (see section 6).
- **Backfill:** `src/backfill.py` loaded 1 Jan to 30 Nov 2026 once from Open-Meteo's historical forecast API (the same model data as the daily `past_days` values) and wrote it into bronze in the daily layout: one file per city per simulated run from 8 Jan to 1 Dec, each holding the 7 days before that run. Backfilled files have no forecast days (past forecasts can't be recovered, and faking them would make accuracy look perfect) and carry a `_backfill` key saying where they came from.

### Silver
**observations.csv**: dates before the run date only

| Column | Type | Notes |
|---|---|---|
| city | text | |
| date | date | |
| temp_max_c | float | |
| temp_min_c | float | |
| rain_mm | float | from `precipitation_sum` (`rain_sum` leaves out showers) |
| sunshine_hours | float | converted from seconds |
| last_updated_run | date | latest run that reported this date |

- Deduplicate on `city + date`, keeping the most recent run.

**forecasts.csv**: every forecast ever made (lead days 0 to 7)

| Column | Type | Notes |
|---|---|---|
| run_date | date | when the forecast was made |
| city | text | |
| target_date | date | the day being forecast |
| lead_days | int | target_date − run_date (0 = today) |
| temp_max_c, rain_mm | float | forecast values |

### Gold
1. **daily_weather.csv:** city, date, temps, rain, sunshine, 7-day rolling average temp, rainy-day flag (≥ 1 mm)
2. **forecast_accuracy.csv:** city, lead_days (1 to 7), mean absolute error for temp and rain, number of forecasts compared. Only target dates that now have an actual are included.
3. **city_summary.csv:** city, average temp over the last 7 complete days (the 7 days before the run date), the same for the 7 days before that, change, total rain over the last 7 days
4. **dim_date.csv:** date, year, month, month name, ISO week, day of week, weekend flag. One row per day covering every date in observations and forecasts.

---

## 6. Data quality checks (run every time)

1. **Freshness:** the latest observation date is yesterday.
2. **No duplicates:** `city + date` is unique in silver observations.
3. **Plausible values:** temps between −30 and 45 °C, rain ≥ 0.
4. **Completeness:** 5 cities present for every date.
5. **No future actuals:** observations never contain dates on or after the run date.

**On failure:** bronze is still committed, because that day's forecast snapshot can't be fetched again later. Silver and gold are not committed, the GitHub Action is marked as failed, and it opens a GitHub issue naming the failed check.

---

## 7. Power BI report (one page)

- **KPI cards:** yesterday's warmest city, yesterday's wettest city, UK average temp yesterday, all labelled "Yesterday" (there are no actuals for today)
- **Line chart:** 30-day max temp by city, with the 7-day rolling average
- **Bar chart:** rain over the last 7 days by city
- **Forecast accuracy:** error by lead time (1 to 7 days)
- **Slicer:** city
- **Footer:** "Weather data by Open-Meteo.com · refreshed daily · actuals are model estimates"

**Model:** `dim_date` is marked as the date table and has a one-to-many relationship to `daily_weather[date]`.

**Starter DAX measures**
- `Avg Max Temp = AVERAGE(daily_weather[temp_max_c])`
- `Rainy Days = CALCULATE(COUNTROWS(daily_weather), daily_weather[rainy_day] = TRUE())`
- `Temp vs Last Week = [Avg Max Temp] - CALCULATE([Avg Max Temp], DATEADD(dim_date[date], -7, DAY))`

---

## 8. Build steps

| # | Step | Done when |
|---|---|---|
| 1 | **Setup:** git repo, `uv` project (Python 3.13, pandas, requests, pytest), `.gitignore`, `cities.json`. Decide on the Power BI route (section 1). | `uv run python -c "import pandas, requests"` runs, and you know where the model will be built |
| 2 | **Extract:** `extract.py` writes 5 bronze JSON files | Files appear in `data/bronze/<today>/` |
| 3 | **Silver and gold:** `silver.py`, `gold.py`, quality checks | All 4 gold CSVs build and `uv run pytest` passes |
| 4 | **Automate:** `daily.yml` installs uv (`astral-sh/setup-uv`), runs `uv sync` then `uv run python src/run.py`, commits bronze always and silver/gold only when checks pass, opens an issue on failure | A scheduled run commits new files on its own, and a deliberately broken check opens an issue |
| 5 | **Power BI:** Get data → Web → raw gold CSV links → model (with `dim_date`) → report → daily refresh at 08:00 Europe/London | The report updates the next morning with no manual steps |

---

## 9. Stretch goals (later)

1. **Better actuals:** consider the archive (ERA5) endpoint as the source of actuals for forecast accuracy. (History from 1 Jan 2026 is already backfilled; see section 5.)
2. **Join a second source:** Wikipedia page views of UK TV shows against rain, to test whether rainy days drive TV interest.
3. **Portfolio:** a README with the architecture diagram and a screenshot of the report.
