from datetime import datetime, timezone

from contest_radar.sources import codalab, datafountain, drivendata, evalai, kaggle, tianchi, xfyun, zindi
from contest_radar.sources.common import parse_money

from .conftest import load_json, load_text

UTC = timezone.utc


def by_pid(items):
    return {c.pid: c for c in items}


def test_parse_money():
    assert parse_money("$10 000 USD") == (10000.0, "USD")
    assert parse_money("€25 000 EUR") == (25000.0, "EUR")
    assert parse_money("400,000 Usd") == (400000.0, "USD")
    assert parse_money("Knowledge") == (None, "")
    assert parse_money("$5,000") == (5000.0, "USD")


def test_kaggle():
    items = by_pid(kaggle.parse(load_json("kaggle.json")))
    c = items["name-that-llm"]
    assert c.url == "https://www.kaggle.com/competitions/name-that-llm"
    assert c.prize_amount == 50000 and c.prize_currency == "USD"
    assert c.deadline.year == 2027 and c.deadline.tzinfo is not None
    assert c.register_end is not None and c.register_end <= c.deadline


def test_tianchi_expands_series_and_uses_beijing_time():
    items = by_pid(tianchi.parse([load_json("tianchi.json")]))
    afac = [c for c in items.values() if c.title.startswith("AFAC2026")]
    assert len(afac) == 4
    assert all(c.host == "AFAC2026金融智能创新大赛" for c in afac)
    c = items["532489"]
    # "2026-08-31 11:59:59" Beijing time == 03:59:59 UTC
    assert c.deadline == datetime(2026, 8, 31, 3, 59, 59, tzinfo=UTC)
    assert c.prize_amount == 1_000_000 and c.prize_currency == "CNY"
    assert "金融" in c.tags  # zero-width characters stripped
    assert c.url == "https://tianchi.aliyun.com/competition/entrance/532489"


def test_tianchi_practice_detection():
    items = tianchi.parse([load_json("tianchi.json")])
    post = [c for c in items if "赛后评测" in c.title]
    assert post and all(c.practice for c in post)


def test_datafountain():
    items = by_pid(datafountain.parse([load_json("datafountain.json")]))
    c = items["1165"]
    assert c.url == "https://www.datafountain.cn/competitions/1165"
    assert c.prize_currency == "CNY" and c.prize_amount > 0
    practice = [c for c in items.values() if c.practice]
    assert practice and all(c.deadline is None for c in practice)


def test_xfyun_bonus_is_in_units_of_10k():
    items = by_pid(xfyun.parse(load_json("xfyun.json")))
    c = items["VoiceFixer"]
    assert c.prize_amount == 10000
    assert c.url == "https://challenge.xfyun.cn/topic/info?type=VoiceFixer"
    assert c.register_end is not None and c.deadline is not None


def test_zindi():
    items = zindi.parse(load_json("zindi.json"))
    assert items and all(c.url.startswith("https://zindi.africa/competitions/") for c in items)
    c = by_pid(items)["GenAI-for-Good-Challenge"]
    assert c.prize_amount == 40000 and c.prize_currency == "USD"


def test_evalai_far_future_is_open_benchmark():
    items = by_pid(evalai.parse([load_json("evalai.json")]))
    assert items["2742"].deadline.year == 2027 and not items["2742"].practice
    assert items["2672"].deadline is None and items["2672"].practice


def test_drivendata():
    items = drivendata.parse(load_text("drivendata.html"))
    titles = {c.title for c in items}
    assert "Where the Wild Features Are" in titles
    wild = next(c for c in items if c.title == "Where the Wild Features Are")
    assert wild.prize_amount == 50000 and wild.deadline.date().isoformat() == "2027-02-08"
    assert wild.url.startswith("https://")
    assert any(c.practice for c in items)


def test_codalab():
    items = codalab.parse(load_text("codalab.html"))
    assert len(items) == 6
    assert all(c.url.startswith("https://codalab.lisn.upsaclay.fr/competitions/") for c in items)
    assert items[0].host == "nandana"
