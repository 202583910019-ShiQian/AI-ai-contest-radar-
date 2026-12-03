from __future__ import annotations

import re
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from .models import Contest

# Primary platforms win when the same contest is listed in several places.
PLATFORM_RANK = ["kaggle", "tianchi", "datafountain", "xfyun", "zindi", "drivendata", "evalai", "codalab"]


def norm_title(t: str) -> str:
    t = t.lower()
    t = re.sub(r"[\s\-_:：·•|,，.。!！?？()（）\[\]【】“”\"'‘’《》<>@#]+", "", t)
    return re.sub(r"(challenge|competition|挑战赛|大赛|竞赛|比赛)$", "", t)


def norm_url(u: str) -> str:
    p = urlsplit(u)
    return (p.netloc.lower().removeprefix("www.") + p.path.rstrip("/")).lower()


def same_contest(a: Contest, b: Contest) -> bool:
    if a.platform == b.platform:
        return False
    if norm_url(a.url) == norm_url(b.url):
        return True
    ta, tb = norm_title(a.title), norm_title(b.title)
    if len(ta) < 6 or len(tb) < 6:
        return False
    if a.deadline and b.deadline and abs((a.deadline - b.deadline).days) > 3:
        return False
    return ta == tb or SequenceMatcher(None, ta, tb).ratio() >= 0.9


def rank(c: Contest) -> int:
    return PLATFORM_RANK.index(c.platform) if c.platform in PLATFORM_RANK else len(PLATFORM_RANK)


def find_duplicates(contests: list[Contest]) -> dict[str, str]:
    """Maps duplicate cid -> canonical cid."""
    ordered = sorted(contests, key=rank)
    canon: list[Contest] = []
    dup: dict[str, str] = {}
    for c in ordered:
        match = next((k for k in canon if same_contest(c, k)), None)
        if match:
            dup[c.cid] = match.cid
        else:
            canon.append(c)
    return dup
