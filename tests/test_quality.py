"""Data quality checks on the real silver data (plan section 6).

Run after the pipeline: `uv run python src/run.py && uv run pytest`.
Freshness fails if today's extract hasn't run, which is the point of it.
"""

import pytest

from extract import uk_today
from quality import CHECKS
from silver import SILVER_DIR, load_silver


@pytest.fixture(scope="module")
def silver_data():
    if not (SILVER_DIR / "observations.csv").exists():
        pytest.fail("no silver data: run `uv run python src/run.py` first")
    return load_silver()


@pytest.mark.parametrize("name", CHECKS)
def test_quality_check(name, silver_data):
    obs, fc = silver_data
    problems = CHECKS[name](obs, fc, uk_today())
    assert not problems, "\n".join(problems)
