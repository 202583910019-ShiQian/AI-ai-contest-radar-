import smtplib
from datetime import datetime, timedelta, timezone

import pytest

from contest_radar.classify import apply_rules, keyword_hits, merge_llm, parse_llm_items
from contest_radar.dedupe import find_duplicates
from contest_radar.feedback import LinkBuilder, TITLE_RE, compute_prefs, sign, verify
from contest_radar.models import Contest
from contest_radar.notify import MAX_BYTES, PushError, Pusher, contest_block, markdown_to_html, pack, subject_of
from contest_radar.scoring import excluded, score_contest
from contest_radar.store import Store
from contest_radar.timeutil import parse_iso, parse_local

NOW = datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)


def make(pid="a", **kw):
    base = dict(platform="kaggle", pid=pid, title=f"Contest {pid}", url=f"https://example.com/{pid}",
                deadline=NOW + timedelta(days=30))
    base.update(kw)
    return Contest(**base)


def test_time_parsing():
    assert parse_iso("2099-12-31T23:59:59Z") is None
    assert parse_local("1999-09-09") is None
    assert parse_local("2026-12-01") == datetime(2026, 12, 1, 15, 59, 59, tzinfo=timezone.utc)


def test_keyword_boundaries():
    assert keyword_hits("build a rag system", ["rag"]) == 1
    assert keyword_hits("average storage", ["rag"]) == 0
    assert keyword_hits("news recommendation", ["recommend"]) == 1
    assert keyword_hits("generative", ["ner"]) == 0
    assert keyword_hits("大语言模型挑战赛", ["大模型", "大语言模型"]) == 1


def test_rule_categories(settings):
    c = make(title="金融长文本 Agent 挑战", description="基于大模型的金融文档问答")
    apply_rules(c, settings["categories"])
    assert {"llm", "finance"} <= set(c.categories)


def test_llm_output_parsing_rejects_unknown_values():
    content = '```json\n{"items":[{"id":0,"categories":["llm","bogus"],"gpu":"huge","difficulty":9,' \
              '"summary":"x"},{"id":7,"categories":["cv"]}]}\n```'
    out = parse_llm_items(content, 2, {"llm", "cv"})
    assert out == {0: {"categories": ["llm"], "summary": "x"}}


def test_merge_llm_keeps_title_categories(settings):
    c = make(title="Recommendation challenge", categories=["recsys"])
    merge_llm(c, {"categories": ["tabular"], "gpu": "none"}, settings["categories"])
    assert c.categories == ["recsys", "tabular"] and c.gpu == "none"


def test_scoring_prefers_matching_and_prize(settings):
    good = make("g", categories=["llm"], prize_amount=100000, prize_currency="USD", gpu="none", difficulty=2)
    weak = make("w", categories=["speech"], gpu="heavy", difficulty=5)
    for c in (good, weak):
        score_contest(c, settings, {}, NOW)
    assert good.score > 80 > 40 > weak.score
    assert good.breakdown["matched"] == ["llm"]


def test_learned_prefs_shift_score(settings):
    a = make("a", categories=["cv"], tags=["satellite"])
    score_contest(a, settings, {}, NOW)
    before = a.score
    score_contest(a, settings, {"tag:satellite": -3.0, "cat:cv": -1.0}, NOW)
    assert a.score < before


def test_exclusions(settings):
    assert excluded(make(title="青少年编程挑战赛"), settings)
    assert excluded(make(practice=True), settings)
    assert not excluded(make(), settings)


def test_dedupe_prefers_primary_platform():
    a = make("x1", platform="tianchi", title="AFAC2026 金融智能挑战赛")
    b = make("x2", platform="codalab", title="AFAC2026金融智能挑战赛")
    c = make("x3", platform="zindi", title="Totally different")
    assert find_duplicates([b, a, c]) == {b.cid: a.cid}


def test_feedback_prefs_are_idempotent_and_latest_wins():
    store = Store(":memory:")
    c = make("f", categories=["cv"], tags=["remote sensing"])
    store.save(c)
    store.add_feedback(c.cid, "like", "github", ref="1")
    assert not store.add_feedback(c.cid, "like", "github", ref="1")
    liked = compute_prefs(store, 0.4)
    assert liked["cat:cv"] > 0
    store.add_feedback(c.cid, "ignore", "github", ref="2")
    assert compute_prefs(store, 0.4)["cat:cv"] < 0
    assert store.get(c.cid)["status"] == "ignored"


def test_github_links_round_trip(settings, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/ai-contest-radar")
    links = LinkBuilder(settings)
    c = make("name-that-llm")
    url = links.link(c, "like")
    assert url.startswith("https://github.com/someone/ai-contest-radar/issues/new?title=%5Bradar%3Alike%5D")
    m = TITLE_RE.match(f"[radar:like] {c.cid}")
    assert m.groups() == ("like", c.cid)


def test_web_signature():
    sig = sign("secret", "kaggle:x", "like")
    assert verify("secret", "kaggle:x", "like", sig)
    assert not verify("secret", "kaggle:x", "ignore", sig)
    assert not verify("", "kaggle:x", "like", sig)


def test_pack_respects_wecom_limit(settings):
    blocks = []
    for i in range(40):
        c = make(str(i), title="很长的标题" * 10, description="描述" * 200, categories=["llm"])
        score_contest(c, settings, {}, NOW)
        blocks.append((contest_block(c, settings, NOW, None, i + 1), [c.cid]))
    messages = pack("## title", blocks)
    assert len(messages) > 1
    assert all(len(m.encode()) <= MAX_BYTES for m, _ in messages)
    assert sum(len(ids) for _, ids in messages) == 40


def test_markdown_title_brackets_escaped(settings):
    c = make(title="[Beta] Contest")
    score_contest(c, settings, {}, NOW)
    assert "[【Beta】 Contest](https://example.com/a)" in contest_block(c, settings, NOW)


def test_email_html_renders_links_and_escapes_content(settings):
    c = make(title="<script>x</script> & LLM", description='<font color="warning">fake</font> <img src=x>',
             url="https://example.com/a?x=1&y=2", categories=["llm"])
    score_contest(c, settings, {}, NOW)
    md = "## 🆕 新赛事 1 个\n\n" + contest_block(c, settings, NOW, None, 1)
    out = markdown_to_html(md)
    assert "<h3>🆕 新赛事 1 个</h3>" in out
    assert '<a href="https://example.com/a?x=1&amp;y=2">' in out
    assert "<script>" not in out and "<img" not in out and "&lt;script&gt;" in out
    assert '<span style="color:#d97706">' in out           # our own score tag is rendered
    assert out.count("<span") == 2                         # the description's fake font tag stays escaped
    assert subject_of(md) == "🆕 新赛事 1 个"


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if password != "auth-code":
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def test_email_channel_and_fanout(settings, monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent = []
    assert not Pusher(None, settings).available

    monkeypatch.setenv("RADAR_SMTP_USER", "me@qq.com")
    monkeypatch.setenv("RADAR_SMTP_PASSWORD", "auth-code")
    p = Pusher(None, settings)
    assert p.available and [type(ch).__name__ for ch in p.channels] == ["Email"]
    p.send("## ⏰ 截止提醒 1 个\n\n**1. [A](https://example.com)**")
    msg = FakeSMTP.sent[-1]
    assert msg["To"] == "me@qq.com" and msg["Subject"] == "⏰ 截止提醒 1 个"
    assert '<a href="https://example.com">A</a>' in msg.get_body(("html",)).get_content()

    monkeypatch.setenv("RADAR_MAIL_TO", "a@x.com, b@y.com")
    monkeypatch.setenv("RADAR_SMTP_PASSWORD", "wrong")
    p = Pusher(None, settings)
    with pytest.raises(PushError, match="SMTP"):
        p.send("## t")
