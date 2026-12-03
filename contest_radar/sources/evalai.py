from __future__ import annotations

from ..models import Contest
from ..timeutil import parse_iso
from .common import clean, strip_html

NAME = "evalai"
LABEL = "EvalAI"
API = "https://eval.ai/api/challenges/challenge/{phase}/approved/public"


def parse(pages: list[dict]) -> list[Contest]:
    seen: dict[str, Contest] = {}
    for page in pages:
        for x in page.get("results") or []:
            cid, title = x.get("id"), clean(x.get("title"))
            if not cid or not title or str(cid) in seen:
                continue
            end = parse_iso(x.get("end_date"))
            desc = clean(x.get("short_description")) or strip_html(x.get("description"))[:600]
            seen[str(cid)] = Contest(
                platform=NAME, pid=str(cid), title=title,
                url=f"https://eval.ai/web/challenges/challenge-page/{cid}/overview",
                description=desc,
                tags=[clean(t) for t in x.get("list_tags") or [] if clean(t)],
                host=clean((x.get("creator") or {}).get("team_name")),
                start=parse_iso(x.get("start_date")),
                deadline=end,
                prize_text="有奖金" if x.get("has_prize") else "",
                # Benchmarks that never close are listed with year 2099+ end dates.
                practice=end is None,
            )
    return list(seen.values())


def fetch(http, opts: dict) -> list[Contest]:
    pages = []
    for phase in ("present", "future"):
        url = API.format(phase=phase)
        for _ in range(int(opts.get("max_pages", 3))):
            data = http.get_json(url)
            pages.append(data)
            url = data.get("next")
            if not url:
                break
    return parse(pages)
