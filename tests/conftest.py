import json
from pathlib import Path

import pytest

from contest_radar.config import load_settings

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_json(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def load_text(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def settings(monkeypatch):
    for var in ("RADAR_DB", "GITHUB_REPOSITORY", "GITHUB_TOKEN", "RADAR_PUBLIC_URL", "RADAR_FEEDBACK_SECRET",
                "RADAR_FEEDBACK_MODE"):
        monkeypatch.delenv(var, raising=False)
    return load_settings(ROOT / "config.yaml")
