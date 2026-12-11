"""Summary: gold -> data/gold/daily_summary.csv, a short note on yesterday's weather.

Gathers the facts for the latest day with actuals, asks Google's Gemini API to
write 2-3 sentences from them, and checks every number in the reply appears in
the facts. If there is no API key, the call fails, or the check fails, it
writes a plain template sentence instead, so the pipeline never breaks here.

A summary already written by Gemini for the same day is kept, so a second run
on the same day makes no API call and changes nothing.

Settings (environment variables):
    GEMINI_API_KEY   required for the AI text; without it the template is used
    GEMINI_MODEL     optional, default "gemini-flash-latest"

Usage:
    uv run python src/summary.py
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from gold import GOLD_DIR
from silver import write_csv

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-flash-latest"
SUMMARY_FILE = "daily_summary.csv"
MAX_WORDS = 70

SYSTEM_PROMPT = (
    "You write a short note on yesterday's weather for a UK weather dashboard. "
    "Use only the facts provided. Write 2 or 3 sentences, at most 60 words, in British English, "
    "in a calm, plain editorial tone. No emojis, headings, lists, advice or predictions. "
    "Every number you mention must appear exactly as written in the facts."
)


def fmt(x: float) -> str:
    return f"{x:.1f}"


def build_facts(daily: pd.DataFrame, city_summary: pd.DataFrame) -> tuple[pd.Timestamp, str]:
    """Plain-text facts about the latest day with actuals (and its 7-day context)."""
    day = daily["date"].max()
    rows = daily[daily["date"] == day].sort_values("city")
    warm = rows.loc[rows["temp_max_c"].idxmax()]
    cool = rows.loc[rows["temp_max_c"].idxmin()]
    wet = rows.loc[rows["rain_mm"].idxmax()]
    lines = [
        f"Date: {day.strftime('%A')} {day.day} {day.strftime('%B %Y')}",
        "Per city (max temp °C, min temp °C, rain mm, sunshine hours):",
    ]
    for r in rows.itertuples():
        lines.append(f"- {r.city}: max {fmt(r.temp_max_c)}, min {fmt(r.temp_min_c)}, "
                     f"rain {fmt(r.rain_mm)}, sunshine {fmt(r.sunshine_hours)}")
    lines += [
        f"Warmest: {warm.city} ({fmt(warm.temp_max_c)} °C). Coolest: {cool.city} ({fmt(cool.temp_max_c)} °C).",
        f"Wettest: {wet.city} ({fmt(wet.rain_mm)} mm).",
        f"Average max across the cities: {fmt(rows['temp_max_c'].mean())} °C.",
    ]
    if not city_summary.empty and city_summary["change_c"].notna().any():
        change = city_summary["change_c"].mean()
        lines.append(f"Average max over the last 7 days compared with the 7 before: "
                     f"{'up' if change >= 0 else 'down'} {fmt(abs(change))} °C.")
    return day, "\n".join(lines)


def template_summary(daily: pd.DataFrame) -> str:
    day = daily["date"].max()
    rows = daily[daily["date"] == day]
    warm = rows.loc[rows["temp_max_c"].idxmax()]
    wet = rows.loc[rows["rain_mm"].idxmax()]
    return (f"On {day.strftime('%A')} {day.day} {day.strftime('%B')}, {warm.city} was the warmest city "
            f"at {fmt(warm.temp_max_c)} °C and {wet.city} the wettest with {fmt(wet.rain_mm)} mm of rain.")


def numbers_in(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def is_grounded(summary: str, facts: str) -> bool:
    """True if every number in the summary appears in the facts (rounded whole numbers allowed)."""
    allowed = numbers_in(facts)
    allowed |= {str(round(float(n))) for n in allowed}
    return numbers_in(summary) <= allowed


def ask_gemini(facts: str, api_key: str, model: str) -> str:
    response = requests.post(
        API_URL.format(model=model),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json={
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": facts}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 2048},
        },
        timeout=60,
    )
    response.raise_for_status()
    parts = response.json()["candidates"][0]["content"]["parts"]
    text = " ".join(p["text"] for p in parts if "text" in p and not p.get("thought")).strip()
    return " ".join(text.split())  # collapse newlines and double spaces


def main(gold_dir: Path = GOLD_DIR) -> pd.DataFrame:
    daily = pd.read_csv(gold_dir / "daily_weather.csv", parse_dates=["date"])
    city_summary = pd.read_csv(gold_dir / "city_summary.csv")
    day, facts = build_facts(daily, city_summary)
    out = gold_dir / SUMMARY_FILE

    if out.exists():
        existing = pd.read_csv(out)
        if (len(existing) and existing.loc[0, "date"] == day.strftime("%Y-%m-%d")
                and str(existing.loc[0, "source"]).startswith("gemini")):
            print(f"summary: kept existing Gemini summary for {day.date()}")
            return existing

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
    text, source = template_summary(daily), "template"
    if api_key:
        try:
            reply = ask_gemini(facts, api_key, model)
            if not reply:
                print("summary: Gemini returned no text; using the template")
            elif len(reply.split()) > MAX_WORDS:
                print(f"summary: Gemini reply too long ({len(reply.split())} words); using the template")
            elif not is_grounded(reply, facts):
                print(f"summary: Gemini mentioned numbers not in the facts; using the template. Reply: {reply}")
            else:
                text, source = reply, f"gemini:{model}"
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            print(f"summary: Gemini call failed ({type(e).__name__}); using the template")
    else:
        print("summary: no GEMINI_API_KEY set; using the template")

    if out.exists():
        existing = pd.read_csv(out)
        if (len(existing) and existing.loc[0, "date"] == day.strftime("%Y-%m-%d")
                and existing.loc[0, "summary"] == text and existing.loc[0, "source"] == source):
            print(f"summary ({source}): unchanged for {day.date()}")
            return existing

    df = pd.DataFrame([{
        "date": day.strftime("%Y-%m-%d"),
        "summary": text,
        "source": source,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }])
    write_csv(df, out)
    print(f"summary ({source}): {text}")
    return df


if __name__ == "__main__":
    main()
