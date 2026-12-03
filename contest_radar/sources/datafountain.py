from __future__ import annotations

from ..models import Contest, to_int
from ..timeutil import FAR_YEAR, now_utc, parse_iso
from .common import clean

NAME = "datafountain"
LABEL = "DataFountain"
API = "https://www.datafountain.cn/api/competitions"


def parse(pages: list[dict]) -> list[Contest]:
    out = []
    for page in pages:
        for x in (page.get("cmpt") or {}).get("competitions") or []:
            cid, title = x.get("id"), clean(x.get("title"))
            if not cid or not title:
                continue
            end_raw = str(x.get("endTime") or "")
            race = x.get("race") or {}
            reward = to_int(x.get("reward"))
            tags = [clean(t.get("nameCn")) for t in x.get("tags") or []]
            tags += [clean(t.get("nameCn")) for t in x.get("industries") or []]
            out.append(Contest(
                platform=NAME, pid=str(cid), title=title,
                url=f"https://www.datafountain.cn/competitions/{cid}",
                description=clean(x.get("subTitle")),
                tags=[t for t in tags if t and t != "其他"],
                host=clean(race.get("title")) if race.get("title") != title else "",
                start=parse_iso(x.get("startTime")),
                deadline=parse_iso(end_raw),
                prize_amount=float(reward) if reward and reward > 0 else None,
                prize_currency="CNY" if reward and reward > 0 else "",
                teams=to_int(x.get("teams")),
                # Long-lived post-contest practice boards use a far-future end date.
                practice=end_raw[:4].isdigit() and int(end_raw[:4]) >= FAR_YEAR,
                extra={"state": x.get("state"), "type": clean(x.get("typeLabel")),
                       "open_signup": bool(x.get("isOpenSignup"))},
            ))
    return out


def fetch(http, opts: dict) -> list[Contest]:
    pages = []
    now = now_utc()
    for page in range(1, int(opts.get("max_pages", 3)) + 1):
        # per_page above ~20 makes this API return a server error.
        data = http.get_json(API, params={"page": page, "per_page": 20})
        pages.append(data)
        batch = parse([data])
        if not batch or all(c.deadline and c.deadline < now for c in batch):
            break
    return parse(pages)
