from datetime import datetime

import pytest

from plumber_match.plumbers import ISRAEL, load_plumbers
from plumber_match.store import Store, load_customers


class Clock:
    def __init__(self, value: str):
        self.value = datetime.fromisoformat(value).replace(tzinfo=ISRAEL)

    def __call__(self) -> datetime:
        return self.value


@pytest.fixture
def clock() -> Clock:
    return Clock("2026-12-28T10:00")  # יום שני


@pytest.fixture
def plumbers():
    return load_plumbers()


@pytest.fixture
def customers():
    return load_customers()


@pytest.fixture
def store(tmp_path, clock, plumbers):
    store = Store(tmp_path / "app.db", now=clock)
    store.seed_visits(plumbers)
    return store
