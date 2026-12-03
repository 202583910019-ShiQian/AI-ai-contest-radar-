from __future__ import annotations

from ..models import Contest, to_int
from ..timeutil import parse_local
from .common import clean, safe_url

NAME = "xfyun"
LABEL = "讯飞开放平台"
API = "https://challenge.xfyun.cn/2020/ai-contest/api/contests/contests-list"
SKIP_TYPES = {"children", "school"}
PRACTICE_TYPES = {"train"}
# bonus_basic_problem is given in units of 10k CNY (e.g. "27" = 270,000).
BONUS_UNIT = 10_000


def parse(payload: dict) -> list[Contest]:
    out = []
    for x in payload.get("data") or []:
        flag, title = clean(x.get("contest_flag")), clean(x.get("name_basic_problem"))
        kind = x.get("type_basic_problem") or ""
        if not flag or not title or kind in SKIP_TYPES:
            continue
        try:
            bonus = float(x.get("bonus_basic_problem") or 0) * BONUS_UNIT
        except (TypeError, ValueError):
            bonus = 0
        prelim_end = parse_local(x.get("prelimEnd_basic_problem"))
        final_end = parse_local(x.get("finalEnd_basic_problem"))
        industry = clean(x.get("industry"))
        out.append(Contest(
            platform=NAME, pid=flag, title=title,
            url=safe_url(x.get("external_link"), f"https://challenge.xfyun.cn/topic/info?type={flag}"),
            description=clean(x.get("desc_basic_problem"))[:1500],
            tags=[industry] if industry else [],
            host=clean(x.get("sponsorName_basic_problem")),
            start=parse_local(x.get("registerBegin_basic_problem"), end_of_day=False),
            register_end=parse_local(x.get("registerEnd_basic_problem")),
            # Preliminary-round submission end is the deadline that matters for joining.
            deadline=prelim_end or final_end,
            prize_amount=bonus or None, prize_currency="CNY" if bonus else "",
            teams=to_int(x.get("team_count")),
            practice=kind in PRACTICE_TYPES,
            extra={"type": kind, "final_end": final_end.isoformat() if final_end else None},
        ))
    return out


def fetch(http, opts: dict) -> list[Contest]:
    return parse(http.get_json(API))
