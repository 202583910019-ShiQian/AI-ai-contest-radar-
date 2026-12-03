from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULTS = {
    "timezone": "Asia/Shanghai",
    "database": "data/radar.db",
    "sources": {},
    "interests": {},
    "categories": {},
    "exclude_keywords": [],
    "include_practice": False,
    "hardware": {"gpu_vram_gb": 8},
    "fx_to_cny": {"CNY": 1.0, "USD": 7.1},
    "weights": {"match": 0.40, "prize": 0.20, "time": 0.15, "difficulty": 0.10, "hardware": 0.15},
    "notify": {
        "new_min_score": 55,
        "min_match": 0.3,
        "max_new_per_message": 8,
        "remind_before_hours": [72, 24],
        "remind_min_score": 60,
        "digest_hour": 9,
        "digest_top_n": 10,
        "weekly_digest_weekday": 0,
        "send_empty_digest": False,
    },
    "llm": {
        "enabled": True,
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "api_key_env": "DEEPSEEK_API_KEY",
        "batch_size": 8,
        "max_per_run": 40,
        "timeout": 90,
    },
    "feedback": {
        "mode": "github",
        "allowed_users": [],
        "public_base_url": "",
        "learning_rate": 0.4,
    },
    "wecom": {"webhook_env": "WECOM_WEBHOOK_KEY"},
    "email": {
        "smtp_host": "smtp.qq.com",
        "smtp_port": 465,
        "user_env": "RADAR_SMTP_USER",
        "password_env": "RADAR_SMTP_PASSWORD",
        "to_env": "RADAR_MAIL_TO",
    },
    "serve": {"interval_minutes": 30, "host": "0.0.0.0", "port": 8080},
}


def deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Settings:
    raw: dict
    path: Path

    def __getitem__(self, key):
        return self.raw[key]

    def get(self, key, default=None):
        return self.raw.get(key, default)

    @property
    def tz(self) -> str:
        return self.raw["timezone"]

    @property
    def db_path(self) -> Path:
        p = Path(os.environ.get("RADAR_DB") or self.raw["database"])
        return p if p.is_absolute() else self.path.parent / p

    def source_enabled(self, name: str) -> bool:
        return bool((self.raw["sources"].get(name) or {}).get("enabled", True))

    def source_options(self, name: str) -> dict:
        return self.raw["sources"].get(name) or {}


def load_settings(path: str | os.PathLike | None = None) -> Settings:
    p = Path(path or os.environ.get("RADAR_CONFIG") or "config.yaml").resolve()
    with open(p, encoding="utf-8") as f:
        user = yaml.safe_load(f) or {}
    raw = deep_merge(DEFAULTS, user)
    if os.environ.get("RADAR_FEEDBACK_MODE"):
        raw["feedback"]["mode"] = os.environ["RADAR_FEEDBACK_MODE"]
    validate(raw)
    return Settings(raw=raw, path=p)


def validate(raw: dict) -> None:
    cats = raw["categories"]
    if not cats:
        raise ValueError("config: 'categories' must define at least one category")
    for name, spec in cats.items():
        if not isinstance(spec, dict) or not spec.get("keywords"):
            raise ValueError(f"config: category '{name}' needs a non-empty 'keywords' list")
    unknown = set(raw["interests"]) - set(cats)
    if unknown:
        raise ValueError(f"config: interests reference undefined categories: {sorted(unknown)}")
    w = raw["weights"]
    if any(v < 0 for v in w.values()) or sum(w.values()) <= 0:
        raise ValueError("config: weights must be non-negative and not all zero")
    mode = raw["feedback"]["mode"]
    if mode not in ("github", "web", "none"):
        raise ValueError("config: feedback.mode must be github, web or none")
