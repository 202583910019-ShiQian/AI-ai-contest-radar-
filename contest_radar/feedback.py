from __future__ import annotations

import hashlib
import hmac
import logging
import math
import os
import re
from urllib.parse import quote, urlencode

from .models import Contest
from .scoring import features

log = logging.getLogger(__name__)

ACTIONS = {"like": 1.0, "joined": 1.5, "ignore": -1.0}
ACTION_LABELS = {"like": "感兴趣", "ignore": "忽略", "joined": "已报名"}
TITLE_RE = re.compile(r"^\s*\[radar:(like|ignore|joined)\]\s+(\S+)")
TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}


def compute_prefs(store, learning_rate: float) -> dict[str, float]:
    """Rebuilt from the full history each time so it stays idempotent; the latest action per contest wins."""
    latest: dict[str, str] = {}
    for row in store.feedback_history():
        latest[row["cid"]] = row["action"]
    prefs: dict[str, float] = {}
    for cid, action in latest.items():
        c = store.contest(cid)
        if not c or action not in ACTIONS:
            continue
        feats = features(c)
        delta = ACTIONS[action] * learning_rate / math.sqrt(max(1, len(feats)))
        for f in feats:
            prefs[f] = prefs.get(f, 0.0) + delta
    return {k: round(v, 4) for k, v in prefs.items() if abs(v) > 1e-6}


class LinkBuilder:
    def __init__(self, settings):
        fb = settings["feedback"]
        self.mode = fb["mode"]
        self.repo = fb.get("github_repo") or os.environ.get("GITHUB_REPOSITORY", "")
        self.base = (os.environ.get("RADAR_PUBLIC_URL") or fb.get("public_base_url") or "").rstrip("/")
        self.secret = os.environ.get("RADAR_FEEDBACK_SECRET", "")

    @property
    def enabled(self) -> bool:
        if self.mode == "github":
            return bool(self.repo)
        if self.mode == "web":
            return bool(self.base and self.secret)
        return False

    def link(self, c: Contest, action: str) -> str:
        if self.mode == "github":
            title = f"[radar:{action}] {c.cid}"
            body = (f"{ACTION_LABELS[action]}：{c.title}\n{c.url}\n\n"
                    "直接提交即可，下次运行时 Agent 会记录反馈并自动关闭此 Issue。")
            return f"https://github.com/{self.repo}/issues/new?" + urlencode({"title": title, "body": body},
                                                                            quote_via=quote)
        return f"{self.base}/fb?" + urlencode({"c": c.cid, "a": action, "s": sign(self.secret, c.cid, action)})


def sign(secret: str, cid: str, action: str) -> str:
    return hmac.new(secret.encode(), f"{cid}|{action}".encode(), hashlib.sha256).hexdigest()[:20]


def verify(secret: str, cid: str, action: str, sig: str) -> bool:
    return bool(secret) and hmac.compare_digest(sign(secret, cid, action), sig or "")


def sync_github(http, store, settings) -> int:
    """Turns '[radar:like] platform:id' issues into feedback rows, then closes them."""
    token = os.environ.get("GITHUB_TOKEN")
    repo = settings["feedback"].get("github_repo") or os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return 0
    allowed = {u.lower() for u in settings["feedback"].get("allowed_users") or []}
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    params = {"state": "all", "per_page": 100, "sort": "updated", "direction": "asc"}
    since = store.meta("github_since")
    if since:
        params["since"] = since
    api = f"https://api.github.com/repos/{repo}/issues"
    added, newest, page = 0, since, 1
    while page <= 10:
        issues = http.get_json(api, params={**params, "page": page}, headers=headers)
        if not issues:
            break
        for issue in issues:
            newest = max(newest or "", issue.get("updated_at") or "")
            m = TITLE_RE.match(issue.get("title") or "")
            if "pull_request" in issue or not m:
                continue
            user = (issue.get("user") or {}).get("login", "").lower()
            if issue.get("author_association") not in TRUSTED_ASSOCIATIONS and user not in allowed:
                log.info("ignoring feedback issue #%s from untrusted user %s", issue["number"], user)
                continue
            action, cid = m.groups()
            if store.get(cid) and store.add_feedback(cid, action, "github", ref=str(issue["number"])):
                added += 1
            if issue.get("state") == "open":
                close_issue(http, api, issue["number"], headers, f"已记录：{ACTION_LABELS[action]} `{cid}`")
        if len(issues) < 100:
            break
        page += 1
    if newest:
        store.set_meta("github_since", newest)
    return added


def close_issue(http, api: str, number: int, headers: dict, comment: str) -> None:
    try:
        http.session.post(f"{api}/{number}/comments", json={"body": comment}, headers=headers, timeout=20)
        http.session.patch(f"{api}/{number}", json={"state": "closed", "state_reason": "completed"},
                           headers=headers, timeout=20)
    except Exception as e:  # closing is cosmetic; the feedback is already stored
        log.warning("could not close issue #%s: %s", number, e)
