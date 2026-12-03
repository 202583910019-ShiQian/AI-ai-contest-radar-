from __future__ import annotations

import html
import logging
import os
import re
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr

from .models import Contest
from .scoring import to_cny
from .sources import LABELS
from .timeutil import fmt_local

log = logging.getLogger(__name__)

WECOM_API = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
# WeCom markdown content is limited to 4096 bytes; leave headroom.
MAX_BYTES = 3900
GPU_LABELS = {"none": "无需GPU", "optional": "GPU可选", "required": "需GPU", "heavy": "需大算力"}
SCALE_LABELS = {"small": "数据<1GB", "medium": "数据1-20GB", "large": "数据>20GB"}


class PushError(Exception):
    pass


def money(amount: float, symbol: str) -> str:
    if amount >= 10_000:
        v = amount / 10_000
        return f"{symbol}{v:.0f}万" if v >= 10 else f"{symbol}{v:.1f}万".replace(".0万", "万")
    return f"{symbol}{amount:,.0f}"


def prize_label(c: Contest, fx: dict) -> str:
    if not c.prize_amount:
        return c.prize_text if c.prize_text and len(c.prize_text) <= 12 else ""
    cur = (c.prize_currency or "CNY").upper()
    if cur == "CNY":
        return money(c.prize_amount, "¥")
    cny = to_cny(c.prize_amount, cur, fx)
    base = f"{c.prize_amount:,.0f} {cur}"
    return f"{base}(≈{money(cny, '¥')})" if cny else base


def days_left(dt: datetime, now: datetime) -> str:
    hours = (dt - now).total_seconds() / 3600
    if hours < 48:
        return f"{max(0, int(hours))}小时"
    return f"{int(hours // 24)}天"


def esc(text: str) -> str:
    return text.replace("[", "【").replace("]", "】").replace("\n", " ")


def contest_block(c: Contest, settings, now: datetime, links=None, index: int | None = None) -> str:
    tz = settings.tz
    labels = settings["categories"]
    head = f"{index}. " if index is not None else ""
    lines = [f"**{head}[{esc(c.title)}]({c.url})**"]
    meta = [LABELS.get(c.platform, c.platform)]
    prize = prize_label(c, settings["fx_to_cny"])
    if prize:
        meta.append(f"奖金 {prize}")
    if c.deadline:
        meta.append(f"截止 {fmt_local(c.deadline, tz, with_time=False)}（剩{days_left(c.deadline, now)}）")
    if c.register_end and c.register_end > now and (not c.deadline or c.register_end < c.deadline):
        meta.append(f"报名截止 {fmt_local(c.register_end, tz, with_time=False)}")
    lines.append("> " + " · ".join(meta))
    info = []
    cats = [labels.get(x, {}).get("label", x) for x in c.categories]
    if cats:
        info.append("/".join(cats[:3]))
    if c.gpu in GPU_LABELS:
        info.append(GPU_LABELS[c.gpu])
    if c.difficulty:
        info.append("难度" + "★" * c.difficulty + "☆" * (5 - c.difficulty))
    if c.data_scale in SCALE_LABELS:
        info.append(SCALE_LABELS[c.data_scale])
    if c.teams:
        info.append(f"{c.teams}队")
    info.append(f'<font color="warning">{c.score:.0f}分</font>')
    lines.append("> " + " · ".join(info))
    desc = c.summary or c.description
    if desc:
        lines.append(f'> <font color="comment">{esc(desc[:90])}{"…" if len(desc) > 90 else ""}</font>')
    if links and links.enabled:
        lines.append(f"[👍感兴趣]({links.link(c, 'like')})　[🙈忽略]({links.link(c, 'ignore')})"
                     f"　[✅已报名]({links.link(c, 'joined')})")
    return "\n".join(lines)


def fit(text: str) -> str:
    return text if len(text.encode()) <= MAX_BYTES else text.encode()[:MAX_BYTES].decode(errors="ignore")


def pack(title: str, items: list[tuple[str, list[str]]], footer: str = "") -> list[tuple[str, list[str]]]:
    """Splits (block, cids) items into messages that each fit WeCom's size limit."""
    messages: list[tuple[str, list[str]]] = []
    current, cids = title, []
    for block, ids in items:
        candidate = current + "\n\n" + block
        if len(candidate.encode()) > MAX_BYTES and cids:
            messages.append((current, cids))
            current, cids = title.split("\n", 1)[0] + "（续）\n\n" + block, list(ids)
        else:
            current, cids = candidate, cids + list(ids)
    if footer and len((current + "\n\n" + footer).encode()) <= MAX_BYTES:
        current += "\n\n" + footer
    messages.append((current, cids))
    return [(fit(m), ids) for m, ids in messages]


class WeCom:
    def __init__(self, http, settings):
        self.http = http
        env = settings["wecom"]["webhook_env"]
        self.key = os.environ.get(env, "").strip()
        if self.key.startswith("http"):
            self.key = self.key.split("key=", 1)[-1]
        self.sent = 0

    @property
    def available(self) -> bool:
        return bool(self.key)

    def send(self, markdown: str) -> None:
        payload = {"msgtype": "markdown", "markdown": {"content": markdown}}
        for attempt in range(2):
            r = self.http.session.post(WECOM_API, params={"key": self.key}, json=payload, timeout=20)
            r.raise_for_status()
            resp = r.json()
            code = resp.get("errcode")
            if code == 0:
                self.sent += 1
                # Robot limit is 20 messages/minute.
                time.sleep(3.1)
                return
            if code == 45009 and attempt == 0:
                time.sleep(61)
                continue
            raise PushError(f"WeCom errcode={code} errmsg={resp.get('errmsg')}")


FONT_COLORS = {"warning": "#d97706", "comment": "#888888", "info": "#16a34a"}
# Matched against already-escaped text, so contest titles/descriptions can never inject markup.
ESC_FONT_RE = re.compile(r'&lt;font color="(warning|comment|info)"&gt;(.*?)&lt;/font&gt;')
LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def inline_html(text: str) -> str:
    out = html.escape(text, quote=False)
    out = ESC_FONT_RE.sub(lambda m: f'<span style="color:{FONT_COLORS[m.group(1)]}">{m.group(2)}</span>', out)
    out = LINK_RE.sub(lambda m: f'<a href="{html.escape(html.unescape(m.group(2)))}">{m.group(1)}</a>', out)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)


def markdown_to_html(md: str) -> str:
    rows = []
    for line in md.split("\n"):
        if line.startswith("## "):
            rows.append(f"<h3>{inline_html(line[3:])}</h3>")
        elif line.startswith("> "):
            rows.append(f'<div style="margin-left:1em;color:#444">{inline_html(line[2:])}</div>')
        elif line.strip():
            rows.append(f"<div>{inline_html(line)}</div>")
        else:
            rows.append('<div style="height:.8em"></div>')
    return ('<div style="font-family:sans-serif;font-size:14px;line-height:1.6">'
            + "\n".join(rows) + "</div>")


def subject_of(md: str) -> str:
    first = md.split("\n", 1)[0].lstrip("# ").strip()
    return first or "AI 赛事雷达"


class Email:
    """SMTP over SSL; defaults fit QQ Mail (smtp.qq.com:465, password = 授权码)."""

    def __init__(self, settings):
        cfg = settings["email"]
        self.host = cfg["smtp_host"]
        self.port = int(cfg["smtp_port"])
        self.user = os.environ.get(cfg["user_env"], "").strip()
        self.password = os.environ.get(cfg["password_env"], "").strip()
        to = os.environ.get(cfg["to_env"], "").strip() or self.user
        self.to = [x.strip() for x in to.split(",") if x.strip()]
        self.sent = 0

    @property
    def available(self) -> bool:
        return bool(self.user and self.password and self.to)

    def send(self, markdown: str) -> None:
        msg = EmailMessage()
        msg["Subject"] = subject_of(markdown)
        msg["From"] = formataddr(("AI 赛事雷达", self.user))
        msg["To"] = ", ".join(self.to)
        msg.set_content(markdown)
        msg.add_alternative(markdown_to_html(markdown), subtype="html")
        try:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=30) as smtp:
                smtp.login(self.user, self.password)
                smtp.send_message(msg)
        except (smtplib.SMTPException, OSError) as e:
            raise PushError(f"SMTP {type(e).__name__}: {e}") from e
        self.sent += 1


class Pusher:
    """Fans a message out to every configured channel; fails only if all of them fail."""

    def __init__(self, http, settings, dry_run: bool = False):
        self.dry_run = dry_run
        self.channels = [ch for ch in (WeCom(http, settings), Email(settings)) if ch.available]
        self.sent = 0

    @property
    def available(self) -> bool:
        return self.dry_run or bool(self.channels)

    def send(self, markdown: str) -> None:
        if self.dry_run:
            print("\n" + "=" * 60 + "\n" + markdown)
            self.sent += 1
            return
        if not self.channels:
            raise PushError("no push channel configured (set WECOM_WEBHOOK_KEY or RADAR_SMTP_USER/RADAR_SMTP_PASSWORD)")
        errors = []
        for ch in self.channels:
            try:
                ch.send(markdown)
            except Exception as e:
                errors.append(f"{type(ch).__name__}: {e}")
                log.error("push via %s failed: %s", type(ch).__name__, e)
        if len(errors) == len(self.channels):
            raise PushError("; ".join(errors))
        self.sent += 1
