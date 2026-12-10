import copy
from datetime import date
from pathlib import Path

import pytest

from jobkit import config, ledger
from jobkit.dedup import Dedup

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 2, 1)


def make_settings(tmp_path, **overrides):
    data = copy.deepcopy(config.DEFAULTS)
    for dotted, value in overrides.items():
        section, key = dotted.split("__")
        data[section][key] = value
    return config.Settings(data, "test", Path(tmp_path))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.delenv("JOBKIT_DATA_DIR", raising=False)
    return make_settings(tmp_path)


@pytest.fixture
def dedup(settings):
    return Dedup(ledger.read(FIXTURES / "ledger.csv"), settings, today=TODAY)
