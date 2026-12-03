from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields
from datetime import datetime

from .timeutil import parse_iso, to_iso

DATE_FIELDS = ("start", "register_end", "deadline")


@dataclass
class Contest:
    platform: str
    pid: str
    title: str
    url: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    host: str = ""
    start: datetime | None = None
    register_end: datetime | None = None
    deadline: datetime | None = None
    prize_amount: float | None = None
    prize_currency: str = ""
    prize_text: str = ""
    teams: int | None = None
    practice: bool = False
    beginner: bool = False
    extra: dict = field(default_factory=dict)
    # Filled in by enrichment and scoring.
    categories: list[str] = field(default_factory=list)
    gpu: str = "unknown"
    difficulty: int | None = None
    data_scale: str = "unknown"
    data_bytes: int | None = None
    summary: str = ""
    score: float = 0.0
    breakdown: dict = field(default_factory=dict)

    @property
    def end(self) -> datetime | None:
        """Last date the contest can still be joined; register_end is a fallback when no deadline is listed."""
        return self.deadline or self.register_end

    @property
    def cid(self) -> str:
        return f"{self.platform}:{self.pid}"

    def content_hash(self) -> str:
        key = [self.title, self.description[:1500], sorted(self.tags), to_iso(self.deadline),
               to_iso(self.register_end), self.prize_amount, self.prize_currency]
        return hashlib.sha1(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self)}
        for k in DATE_FIELDS:
            d[k] = to_iso(d[k])
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Contest":
        names = {f.name for f in fields(cls)}
        data = {k: v for k, v in d.items() if k in names}
        for k in DATE_FIELDS:
            data[k] = parse_iso(data.get(k))
        return cls(**data)


def to_int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None
