from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from ..models import Contest, to_int
from ..timeutil import parse_iso
from .common import SourceSkipped, clean, parse_money

NAME = "kaggle"
LABEL = "Kaggle"
API = "https://www.kaggle.com/api/v1"
PRACTICE_CATEGORIES = {"Getting Started"}
BEGINNER_CATEGORIES = {"Getting Started", "Playground"}


def auth_header() -> dict:
    user, key = os.environ.get("KAGGLE_USERNAME"), os.environ.get("KAGGLE_KEY")
    if not (user and key):
        cfg = Path(os.environ.get("KAGGLE_CONFIG_DIR") or Path.home() / ".kaggle") / "kaggle.json"
        if cfg.is_file():
            data = json.loads(cfg.read_text(encoding="utf-8"))
            user, key = data.get("username"), data.get("key")
    if not (user and key):
        raise SourceSkipped("no Kaggle credentials (set KAGGLE_USERNAME and KAGGLE_KEY)")
    token = base64.b64encode(f"{user}:{key}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def parse(items: list[dict]) -> list[Contest]:
    out = []
    for x in items:
        url = x.get("ref") or x.get("url") or ""
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if not slug:
            continue
        amount, currency = parse_money(x.get("reward"))
        category = clean(x.get("category"))
        out.append(Contest(
            platform=NAME, pid=slug, title=clean(x.get("title")),
            url=f"https://www.kaggle.com/competitions/{slug}",
            description=clean(x.get("description")),
            tags=[clean(t.get("name")) for t in x.get("tags") or [] if t.get("name")],
            host=clean(x.get("organizationName") or x.get("hostName")),
            start=parse_iso(x.get("enabledDate")),
            register_end=parse_iso(x.get("mergerDeadline")),
            deadline=parse_iso(x.get("deadline")),
            prize_amount=amount, prize_currency=currency, prize_text=clean(x.get("reward")),
            teams=to_int(x.get("teamCount")),
            practice=category in PRACTICE_CATEGORIES,
            beginner=category in BEGINNER_CATEGORIES,
            extra={"category": category, "code_competition": bool(x.get("isKernelsSubmissionsOnly"))},
        ))
    return out


def fetch(http, opts: dict) -> list[Contest]:
    headers = auth_header()
    items: list[dict] = []
    for page in range(1, int(opts.get("max_pages", 5)) + 1):
        batch = http.get_json(f"{API}/competitions/list", params={"page": page}, headers=headers)
        if not batch:
            break
        items.extend(batch)
    return parse(items)


def enrich(http, contest: Contest) -> None:
    data = http.get_json(f"{API}/competitions/data/list/{contest.pid}", headers=auth_header())
    files = data.get("files") or []
    if files:
        contest.data_bytes = sum(int(f.get("totalBytes") or 0) for f in files)
