from __future__ import annotations

import re

from bs4 import BeautifulSoup


class SourceSkipped(Exception):
    """Source is intentionally not run (e.g. missing credentials); not counted as a failure."""


_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)
_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "CNY", "￥": "CNY", "₹": "INR"}


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").translate(_ZERO_WIDTH)).strip()


def strip_html(value) -> str:
    s = str(value or "")
    if "<" in s:
        s = BeautifulSoup(s, "html.parser").get_text(" ")
    return clean(s)


def parse_money(text, default_currency: str = "") -> tuple[float | None, str]:
    """'$10 000 USD' -> (10000.0, 'USD'); 'Knowledge' -> (None, '')."""
    t = clean(text)
    m = re.search(r"\d[\d,\s]*(?:\.\d+)?", t)
    if not m:
        return None, ""
    try:
        amount = float(re.sub(r"[,\s]", "", m.group(0)))
    except ValueError:
        return None, ""
    if amount <= 0:
        return None, ""
    code = re.search(r"\b([A-Za-z]{3})\b", t)
    if code:
        currency = code.group(1).upper()
    else:
        currency = next((v for k, v in _SYMBOLS.items() if k in t), default_currency)
    return amount, currency


def safe_url(url: str, fallback: str) -> str:
    url = (url or "").strip()
    return url if url.startswith(("https://", "http://")) else fallback
