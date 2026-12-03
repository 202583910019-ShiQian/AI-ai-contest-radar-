from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..models import Contest, to_int
from ..timeutil import parse_en_date
from .common import clean

NAME = "codalab"
LABEL = "CodaLab"
BASE = "https://codalab.lisn.upsaclay.fr"
PAGE = BASE + "/competitions/"
DATE = r"[A-Z][a-z]{2} \d{1,2}, \d{4}"


def parse(html: str) -> list[Contest]:
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for a in soup.select('a[href^="/competitions/"]'):
        tile = a.select_one("div.competition-tile")
        m = re.match(r"/competitions/(\d+)", a.get("href", ""))
        if not tile or not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        title = tile.select_one("h3")
        organizer = tile.select_one("p.organizer")
        paras = [p for p in tile.select("p") if "organizer" not in (p.get("class") or [])]
        panel = clean(tile.select_one(".right-panel").get_text(" ")) if tile.select_one(".right-panel") else ""
        dates = re.findall(DATE, panel)
        start = parse_en_date(dates[0], end_of_day=False) if dates else None
        end = parse_en_date(dates[1]) if len(dates) > 1 else None
        if end and start and end < start:
            end = None
        participants = re.search(r"(\d+)\s+participants", panel)
        out.append(Contest(
            platform=NAME, pid=m.group(1), title=clean(title.get_text()) if title else "",
            url=f"{BASE}/competitions/{m.group(1)}",
            description=clean(paras[0].get_text()) if paras else "",
            host=clean(organizer.get_text()).removeprefix("Organized by ").strip() if organizer else "",
            start=start, deadline=end,
            teams=to_int(participants.group(1)) if participants else None,
            # "No end date" boards are open benchmarks rather than time-boxed contests.
            practice=end is None,
        ))
    return [c for c in out if c.title]


def fetch(http, opts: dict) -> list[Contest]:
    return parse(http.get_text(PAGE, params={"is_active": "on", "ordering": "-start"}))
