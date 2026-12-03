from __future__ import annotations

from ..models import Contest, to_int
from ..timeutil import now_utc, parse_local
from .common import clean, safe_url

NAME = "tianchi"
LABEL = "天池"
API = "https://tianchi.aliyun.com/v3/proxy/competition/api/race/page"
CURRENCY = {0: "CNY", 1: "USD"}
PRACTICE_MARKERS = ("赛后", "学习赛", "教学", "打榜赛", "新人实战", "入门")


def entry_url(race_id) -> str:
    return f"https://tianchi.aliyun.com/competition/entrance/{race_id}"


def to_contest(x: dict, series: str = "") -> Contest | None:
    race_id = x.get("raceId")
    name = clean(x.get("name"))
    if not race_id or not name:
        return None
    bonus = x.get("bonus")
    try:
        amount = float(bonus) if bonus not in (None, "") else None
    except (TypeError, ValueError):
        amount = None
    amount = amount if amount and amount > 0 else None
    currency = CURRENCY.get(to_int(x.get("currency")), "CNY") if amount else ""
    text = f"{name} {series}"
    return Contest(
        platform=NAME, pid=str(race_id), title=name,
        url=safe_url(x.get("referUrl"), entry_url(race_id)),
        description=clean(x.get("introduction"))[:1500],
        tags=[clean(t.get("tagNameCn")) for t in x.get("tagsList") or [] if clean(t.get("tagNameCn"))],
        host=series,
        start=parse_local(x.get("raceStartTime"), end_of_day=False),
        deadline=parse_local(x.get("raceEndTime")),
        prize_amount=amount, prize_currency=currency,
        teams=to_int(x.get("teamCount")),
        practice=any(m in text for m in PRACTICE_MARKERS),
        extra={"highlight": clean(x.get("highlight")), "status": x.get("raceListStatus")},
    )


def parse(pages: list[dict]) -> list[Contest]:
    """Series entries are expanded into their tracks so every track is one contest."""
    seen: dict[str, Contest] = {}
    for page in pages:
        for x in (page.get("data") or {}).get("list") or []:
            if x.get("isSeries"):
                series = clean(x.get("name"))
                for track in x.get("trackList") or []:
                    c = to_contest(track, series)
                    if c and c.pid not in seen:
                        seen[c.pid] = c
            else:
                c = to_contest(x)
                if c and c.pid not in seen:
                    seen[c.pid] = c
    return list(seen.values())


def fetch(http, opts: dict) -> list[Contest]:
    pages = []
    now = now_utc()
    for page in range(1, int(opts.get("max_pages", 4)) + 1):
        data = http.get_json(API, params={"pageNum": page, "pageSize": 50})
        pages.append(data)
        items = (data.get("data") or {}).get("list") or []
        # The list is roughly newest-first; stop once a page has nothing still running.
        if not items or not any((c.deadline or now) >= now for c in parse([data])):
            break
    return parse(pages)
