from datetime import datetime, timedelta, timezone

import pytest

from contest_radar import pipeline
from contest_radar.models import Contest
from contest_radar.pipeline import Options, Radar
from contest_radar.store import Store

T0 = datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc)  # 10:00 Beijing


class FakeSource:
    NAME = "kaggle"
    LABEL = "Kaggle"

    def __init__(self):
        self.items = []

    def fetch(self, http, opts):
        return [Contest(**c.__dict__) for c in self.items]


class Recorder:
    def __init__(self):
        self.messages = []
        self.available = True

    def send(self, text):
        self.messages.append(text)


@pytest.fixture
def env(settings, monkeypatch):
    src = FakeSource()
    monkeypatch.setattr(pipeline, "SOURCES", {"kaggle": src})
    store = Store(":memory:")
    settings.raw["llm"]["enabled"] = False
    sent = Recorder()

    def run(now):
        radar = Radar(settings, Options(), http=object(), store=store, now=now)
        radar.push = sent
        return radar.run()

    return src, store, sent, run


def contest(pid, title, days, **kw):
    return Contest(platform="kaggle", pid=pid, title=title, url=f"https://www.kaggle.com/competitions/{pid}",
                   deadline=T0 + timedelta(days=days), prize_amount=50000, prize_currency="USD", **kw)


def test_first_run_sends_digest_only_then_alerts_new(env):
    src, store, sent, run = env
    src.items = [contest("llm-1", "LLM reasoning challenge", 30)]
    r = run(T0)
    assert r.bootstrap and r.digest == "首次运行" and r.alerts == 0
    assert len(sent.messages) == 1 and "LLM reasoning challenge" in sent.messages[0]

    src.items.append(contest("cv-2", "Image segmentation challenge", 40))
    src.items.append(contest("bio-3", "Protein folding", 40))
    r = run(T0 + timedelta(minutes=30))
    assert not r.bootstrap and r.alerts == 1
    assert "Image segmentation" in sent.messages[-1] and "Protein" not in sent.messages[-1]

    # Nothing new: no further messages.
    n = len(sent.messages)
    r = run(T0 + timedelta(hours=1))
    assert r.alerts == 0 and len(sent.messages) == n


def test_reminders_fire_once_per_threshold(env):
    src, store, sent, run = env
    src.items = [contest("llm-1", "LLM reasoning challenge", 10)]
    reminders = lambda: [m for m in sent.messages if "截止提醒" in m]
    run(T0)
    assert not reminders()
    run(T0 + timedelta(days=7, hours=1))   # < 72h left
    assert len(reminders()) == 1 and "还剩 2天" in reminders()[-1]
    run(T0 + timedelta(days=7, hours=2))
    assert len(reminders()) == 1
    run(T0 + timedelta(days=9, hours=1))   # < 24h left
    assert len(reminders()) == 2 and "小时" in reminders()[-1]


def test_ignored_contest_is_never_pushed(env):
    src, store, sent, run = env
    src.items = [contest("llm-1", "LLM reasoning challenge", 10)]
    run(T0)
    store.add_feedback("kaggle:llm-1", "ignore", "cli", ref="x")
    store.commit()
    run(T0 + timedelta(days=7, hours=1))
    assert not any("LLM reasoning" in m for m in sent.messages[1:])


def test_daily_digest_once_per_day(env):
    src, store, sent, run = env
    src.items = [contest("llm-1", "LLM reasoning challenge", 30)]
    run(T0)
    n = len(sent.messages)
    run(T0 + timedelta(hours=6))
    assert len(sent.messages) == n
    r = run(T0 + timedelta(days=1, hours=1))   # next day 11:00 Beijing
    assert r.digest in ("每日", "每周") and len(sent.messages) == n + 1


def test_failed_source_is_reported_not_fatal(env, monkeypatch):
    src, store, sent, run = env

    def boom(http, opts):
        raise RuntimeError("site down")

    src.fetch = boom
    r = run(T0)
    assert "kaggle" in r.failed and store.meta("fail:kaggle") == "1"
    assert store.meta("bootstrapped") is None


def test_runs_without_webhook_keep_first_digest_pending(env):
    src, store, sent, run = env
    src.items = [contest("llm-1", "LLM reasoning challenge", 30)]
    sent.available = False
    r = run(T0)
    assert r.push_error and store.meta("bootstrapped") is None
    sent.available = True
    r = run(T0 + timedelta(minutes=30))
    assert r.bootstrap and r.digest == "首次运行" and len(sent.messages) == 1
