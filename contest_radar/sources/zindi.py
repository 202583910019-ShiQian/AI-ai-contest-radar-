from __future__ import annotations

from ..models import Contest, to_int
from ..timeutil import parse_iso
from .common import clean, parse_money

NAME = "zindi"
LABEL = "Zindi"
API = "https://api.zindi.africa/v1/competitions"
DIFFICULTY = {"beginner": 2, "intermediate": 3, "advanced": 4, "expert": 5}


def parse(payload: dict) -> list[Contest]:
    out = []
    for x in payload.get("data") or []:
        if not x.get("open") or x.get("kind") not in (None, "competition"):
            continue
        slug, title = x.get("id"), clean(x.get("title"))
        if not slug or not title:
            continue
        amount, currency = parse_money(x.get("reward"))
        out.append(Contest(
            platform=NAME, pid=str(slug), title=title,
            url=f"https://zindi.africa/competitions/{slug}",
            description=clean(x.get("subtitle")),
            host=clean(x.get("organization")),
            start=parse_iso(x.get("start_time")),
            register_end=parse_iso(x.get("entries_close_at")),
            deadline=parse_iso(x.get("end_time")),
            prize_amount=amount if x.get("reward_type") == "prize" else None,
            prize_currency=currency if x.get("reward_type") == "prize" else "",
            prize_text=clean(x.get("reward")),
            teams=to_int(x.get("participations_count")),
            beginner=bool(x.get("is_beginner_friendly")),
            practice=x.get("reward_type") in ("knowledge", "points"),
        ))
    return out


def fetch(http, opts: dict) -> list[Contest]:
    return parse(http.get_json(API, params={"page": 0, "per_page": 50}))


def enrich(http, contest: Contest) -> None:
    x = (http.get_json(f"{API}/{contest.pid}") or {}).get("data") or {}
    contest.description = clean(x.get("subtitle")) or contest.description
    contest.tags = sorted({clean(t) for t in (x.get("skills") or []) + (x.get("industry") or []) if t})
    levels = [DIFFICULTY[d.lower()] for d in x.get("difficulty") or [] if d.lower() in DIFFICULTY]
    if levels:
        contest.difficulty = max(levels)
    sizes = [int(f.get("filesize") or 0) for f in x.get("datafiles") or [] if not f.get("zip_of_everything")]
    if sizes:
        contest.data_bytes = sum(sizes)
