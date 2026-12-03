from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "Mozilla/5.0 (compatible; ai-contest-radar/0.1; +https://github.com/topics/ai-competitions)"


class Http:
    def __init__(self, timeout: float = 25):
        self.timeout = timeout
        self.session = requests.Session()
        # Only GETs are retried automatically; POSTs (push, LLM) must not be duplicated.
        retry = Retry(total=3, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=("GET",))
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers["User-Agent"] = USER_AGENT

    def get(self, url: str, **kw) -> requests.Response:
        kw.setdefault("timeout", self.timeout)
        r = self.session.get(url, **kw)
        r.raise_for_status()
        return r

    def get_json(self, url: str, **kw):
        return self.get(url, **kw).json()

    def get_text(self, url: str, **kw) -> str:
        r = self.get(url, **kw)
        r.encoding = r.encoding or "utf-8"
        return r.text

    def post_json(self, url: str, payload: dict, headers: dict | None = None, timeout: float | None = None):
        r = self.session.post(url, json=payload, headers=headers, timeout=timeout or self.timeout)
        r.raise_for_status()
        return r.json()
