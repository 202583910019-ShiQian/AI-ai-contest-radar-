from __future__ import annotations

import math
import re
from datetime import datetime

from .classify import text_of
from .models import Contest

GPU_FIT = {"none": 1.0, "optional": 0.9, "required": 0.6, "heavy": 0.2, "unknown": 0.7}
GPU_FIT_HIGH_VRAM = {"none": 1.0, "optional": 1.0, "required": 0.9, "heavy": 0.5, "unknown": 0.8}
DIFFICULTY_FIT = {1: 1.0, 2: 0.9, 3: 0.75, 4: 0.5, 5: 0.3}


def to_cny(amount: float | None, currency: str, fx: dict) -> float | None:
    if not amount:
        return None
    rate = fx.get((currency or "CNY").upper())
    return amount * rate if rate else None


def prize_score(c: Contest, fx: dict) -> float:
    cny = to_cny(c.prize_amount, c.prize_currency, fx)
    if cny is None:
        return 0.25 if c.prize_text else 0.0
    # Log scale: ~1万 -> 0.33, ~10万 -> 0.67, >=100万 -> 1.0
    return max(0.0, min(1.0, (math.log10(cny) - 3) / 3))


def time_score(c: Contest, now: datetime) -> float:
    if c.end is None:
        return 0.5
    days = (c.end - now).total_seconds() / 86400
    if days < 0:
        return 0.0
    if days < 3:
        return 0.2
    if days < 7:
        return 0.5
    if days < 14:
        return 0.8
    if days <= 120:
        return 1.0
    return 0.7


def hardware_score(c: Contest, vram_gb: float) -> float:
    table = GPU_FIT_HIGH_VRAM if vram_gb >= 24 else GPU_FIT
    fit = table.get(c.gpu, 0.7)
    if c.data_scale == "large":
        fit *= 0.7
    return fit


def difficulty_score(c: Contest) -> float:
    if c.difficulty in DIFFICULTY_FIT:
        return DIFFICULTY_FIT[c.difficulty]
    return 0.85 if c.beginner else 0.7


def features(c: Contest) -> list[str]:
    feats = [f"cat:{x}" for x in c.categories] + [f"platform:{c.platform}"]
    feats += [f"tag:{t.lower()}" for t in c.tags[:8] if t]
    if c.host:
        feats.append(f"host:{c.host.lower()[:40]}")
    return feats


def match_score(c: Contest, interests: dict, prefs: dict) -> tuple[float, list[str]]:
    if not interests:
        base = 0.5
    else:
        top = max(interests.values()) or 1
        hits = sorted((interests.get(x, 0) / top for x in c.categories), reverse=True)
        # Best category counts fully; extra matching categories add a small bonus.
        base = (hits[0] + 0.15 * sum(hits[1:3])) if hits else 0.0
    learned = sum(prefs.get(f, 0.0) for f in features(c))
    score = max(0.0, min(1.0, base + 0.25 * math.tanh(learned)))
    return score, [x for x in c.categories if x in interests]


def score_contest(c: Contest, settings, prefs: dict, now: datetime) -> None:
    w = settings["weights"]
    m, matched = match_score(c, settings["interests"], prefs)
    parts = {
        "match": m,
        "prize": prize_score(c, settings["fx_to_cny"]),
        "time": time_score(c, now),
        "difficulty": difficulty_score(c),
        "hardware": hardware_score(c, settings["hardware"].get("gpu_vram_gb", 8)),
    }
    total = sum(w.values())
    score = 100 * sum(parts[k] * w.get(k, 0) for k in parts) / total
    if m == 0:
        score *= 0.5
    c.score = round(score, 1)
    c.breakdown = {k: round(v, 2) for k, v in parts.items()}
    c.breakdown["matched"] = matched


def excluded(c: Contest, settings) -> bool:
    if c.practice and not settings["include_practice"]:
        return True
    text = text_of(c)
    return any(re.search(re.escape(k.lower()), text) for k in settings["exclude_keywords"])
