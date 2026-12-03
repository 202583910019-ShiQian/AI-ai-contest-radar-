from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models import Contest, to_int
from ..timeutil import UTC, parse_en_date
from .common import clean

NAME = "drivendata"
LABEL = "DrivenData"
PAGE = "https://www.drivendata.org/competitions/"
DIFFICULTY = {"beginner": 2, "intermediate": 3, "advanced": 4, "expert": 5}


def deadline_from_attr(value: str) -> datetime | None:
    m = re.search(r"(\d{8})$", value or "")
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d").replace(hour=23, minute=59, second=59, tzinfo=UTC)
    except ValueError:
        return None


def parse(html: str) -> list[Contest]:
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for card in soup.select("div.panel-container"):
        if "active-comp" not in (card.get("class") or []):
            continue
        link = card.select_one("h3 a[href]")
        if not link:
            continue
        href = link["href"]
        url = href if href.startswith("http") else "https://www.drivendata.org" + href
        pid = url.rstrip("/").split("://", 1)[-1]
        if pid in seen:
            continue
        seen.add(pid)
        end_el = card.select_one(".end-date")
        deadline = parse_en_date(re.sub(r"^\s*Until\s+", "", end_el.get_text())) if end_el else None
        prize = float(card.get("data-total_prize_purse") or 0)
        levels = [v for k, v in DIFFICULTY.items() if card.has_attr(f"data-difficulty_{k}")]
        desc = card.select_one(".row-description p")
        logo = card.select_one(".panel-logo img")
        out.append(Contest(
            platform=NAME, pid=pid, title=clean(link.get_text()), url=url,
            description=clean(desc.get_text()) if desc else "",
            tags=[clean(a.get_text()).lstrip("#") for a in card.select('a[href*="?type="]')],
            host=clean((logo.get("alt") or "").replace("Hosted by", "")) if logo else "",
            deadline=deadline or deadline_from_attr(card.get("data-deadline")),
            prize_amount=prize or None, prize_currency="USD" if prize else "",
            teams=to_int(card.get("data-joined")),
            practice=card.has_attr("data-reward_practice"),
            beginner=card.has_attr("data-difficulty_beginner"),
            difficulty=max(levels) if levels else None,
        ))
    return out


def fetch(http, opts: dict) -> list[Contest]:
    return parse(http.get_text(PAGE))
