from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .classify import LLMClassifier, apply_rules, merge_llm
from .dedupe import find_duplicates
from .feedback import LinkBuilder, compute_prefs, sync_github
from .models import Contest
from .net import Http
from .notify import Pusher, contest_block, days_left, pack
from .scoring import excluded, score_contest
from .sources import LABELS, SOURCES, SourceSkipped
from .store import Store
from .timeutil import fmt_local, now_utc, parse_iso, to_iso

log = logging.getLogger(__name__)

MAX_SOURCE_ENRICH = 30
# Contests whose LLM classification keeps failing are announced on rules alone after this delay.
LLM_GRACE = timedelta(hours=6)
SOURCE_FAIL_ALERT = 6


@dataclass
class Options:
    dry_run: bool = False
    llm: bool = True
    only_sources: list[str] | None = None
    force_digest: bool = False


@dataclass
class Report:
    fetched: dict = field(default_factory=dict)
    failed: dict = field(default_factory=dict)
    skipped: dict = field(default_factory=dict)
    new: int = 0
    llm_classified: int = 0
    llm_error: str = ""
    feedback_synced: int = 0
    alerts: int = 0
    reminders: int = 0
    digest: str = ""
    push_error: str = ""
    bootstrap: bool = False

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class Radar:
    def __init__(self, settings, opts: Options | None = None, http: Http | None = None,
                 store: Store | None = None, now: datetime | None = None):
        self.s = settings
        self.opts = opts or Options()
        self.http = http or Http()
        self.store = store or Store(settings.db_path)
        self.now = now or now_utc()
        self.report = Report()
        self.links = LinkBuilder(settings)
        self.push = Pusher(self.http, settings, dry_run=self.opts.dry_run)

    # ---- collection -----------------------------------------------------
    def collect(self) -> list[Contest]:
        out: list[Contest] = []
        for name, mod in SOURCES.items():
            if self.opts.only_sources and name not in self.opts.only_sources:
                continue
            if not self.s.source_enabled(name):
                continue
            try:
                items = mod.fetch(self.http, self.s.source_options(name))
            except SourceSkipped as e:
                self.report.skipped[name] = str(e)
                continue
            except Exception as e:
                log.warning("source %s failed: %s", name, e)
                self.report.failed[name] = f"{type(e).__name__}: {e}"[:200]
                fails = int(self.store.meta(f"fail:{name}", "0")) + 1
                self.store.set_meta(f"fail:{name}", str(fails))
                continue
            self.store.set_meta(f"fail:{name}", "0")
            self.report.fetched[name] = len(items)
            out.extend(c for c in items if c.title and c.url)
        return out

    def enrich(self, contests: list[Contest]) -> None:
        cats = self.s["categories"]
        llm = LLMClassifier(self.http, self.s["llm"], cats)
        use_llm = self.opts.llm and llm.available
        pending: list[Contest] = []
        source_calls = 0
        for c in contests:
            prev = self.store.stored_enrichment(c.cid) if not self.store.needs_enrich(c) else None
            if prev:
                for k, v in prev.items():
                    if v is not None:
                        setattr(c, k, v)
                continue
            mod = SOURCES.get(c.platform)
            if hasattr(mod, "enrich") and source_calls < MAX_SOURCE_ENRICH and self.is_candidate(c):
                source_calls += 1
                try:
                    mod.enrich(self.http, c)
                except Exception as e:
                    log.info("detail fetch failed for %s: %s", c.cid, e)
            apply_rules(c, cats)
            if self.is_candidate(c):
                pending.append(c)
        done: set[str] = set()
        if use_llm and pending:
            cap = int(self.s["llm"]["max_per_run"]) * (5 if self.report.bootstrap else 1)
            batch_size = max(1, int(self.s["llm"]["batch_size"]))
            todo = pending[:cap]
            for i in range(0, len(todo), batch_size):
                batch = todo[i:i + batch_size]
                try:
                    results = llm.classify(batch)
                except Exception as e:
                    self.report.llm_error = f"{type(e).__name__}: {e}"[:200]
                    log.warning("LLM classification failed: %s", e)
                    break
                for j, res in results.items():
                    merge_llm(batch[j], res, cats)
                    done.add(batch[j].cid)
            self.report.llm_classified = len(done)
        pending_ids = {c.cid for c in pending}
        for c in contests:
            # Without an LLM, rule results are final; with one, unclassified candidates retry next run.
            final = (not use_llm) or c.cid in done or c.cid not in pending_ids
            self.store.save(c, enriched=final, now=self.now)

    def is_candidate(self, c: Contest) -> bool:
        return not excluded(c, self.s) and (c.end is None or c.end > self.now)

    # ---- scoring --------------------------------------------------------
    def score_active(self) -> list[tuple[Contest, object]]:
        everything = self.store.active(self.now, include_duplicates=True)
        dups = find_duplicates([c for c, _ in everything])
        for c, row in everything:
            if row["duplicate_of"] != dups.get(c.cid):
                self.store.set_duplicate(c.cid, dups.get(c.cid))
        prefs = self.store.prefs()
        out = []
        for c, row in everything:
            if c.cid in dups:
                continue
            score_contest(c, self.s, prefs, self.now)
            out.append((c, row))
        out.sort(key=lambda x: -x[0].score)
        return out

    def eligible(self, c: Contest, row) -> bool:
        return row["status"] != "ignored" and not excluded(c, self.s)

    # ---- notifications --------------------------------------------------
    def send(self, title: str, items: list[tuple[str, str]], footer: str = "") -> list[list[str]]:
        """Sends packed messages; returns the cids of each message that went out."""
        sent: list[list[str]] = []
        for text, cids in pack(title, items, footer):
            try:
                self.push.send(text)
            except Exception as e:
                self.report.push_error = str(e)[:200]
                log.error("push failed: %s", e)
                break
            sent.append(cids)
        return sent

    def new_alerts(self, scored) -> None:
        cfg = self.s["notify"]
        ready, seen = [], []
        for c, row in scored:
            if row["notified_new"]:
                continue
            first_seen = parse_iso(row["first_seen"])
            waiting_llm = row["enrich_hash"] is None and first_seen and self.now - first_seen < LLM_GRACE
            if waiting_llm and self.opts.llm and self.s["llm"]["enabled"]:
                continue
            seen.append(c.cid)
            if (self.eligible(c, row) and c.score >= cfg["new_min_score"]
                    and c.breakdown.get("match", 0) >= cfg["min_match"]):
                ready.append(c)
        if self.report.bootstrap:
            self.store.mark_notified(seen, self.now)
            for c in ready:
                self.mark_crossed_reminders(c)
            return
        ready = ready[: int(cfg["max_new_per_message"]) * 3]
        quiet = set(seen) - {c.cid for c in ready}
        self.store.mark_notified(list(quiet), self.now)
        if not ready:
            return
        items = [(contest_block(c, self.s, self.now, self.links, i + 1), [c.cid]) for i, c in enumerate(ready)]
        title = f"## 🆕 新赛事 {len(ready)} 个"
        for cids in self.send(title, items):
            self.store.mark_notified(cids, self.now)
            for cid in cids:
                self.mark_crossed_reminders(next(c for c in ready if c.cid == cid))
            self.report.alerts += len(cids)

    def reminder_target(self, c: Contest, row) -> tuple[datetime | None, str]:
        if row["status"] != "joined" and c.register_end and c.register_end > self.now:
            return c.register_end, "报名截止"
        return c.deadline, "截止"

    def mark_crossed_reminders(self, c: Contest, row=None) -> None:
        target, _ = self.reminder_target(c, row or {"status": "new"})
        if not target:
            return
        left = (target - self.now).total_seconds() / 3600
        for h in self.s["notify"]["remind_before_hours"]:
            if left <= h:
                self.store.mark_reminder(c.cid, int(h), target, self.now)

    def reminders(self, scored) -> None:
        cfg = self.s["notify"]
        hours = sorted(int(h) for h in cfg["remind_before_hours"])
        due: list[tuple[Contest, datetime, str, int]] = []
        for c, row in scored:
            important = row["status"] in ("liked", "joined") or (
                c.score >= cfg["remind_min_score"] and c.breakdown.get("match", 0) >= cfg["min_match"])
            if not important or not self.eligible(c, row):
                continue
            target, label = self.reminder_target(c, row)
            if not target or target <= self.now:
                continue
            left = (target - self.now).total_seconds() / 3600
            crossed = [h for h in hours if left <= h]
            if crossed and not self.store.reminder_sent(c.cid, crossed[0], target):
                due.append((c, target, label, crossed[0]))
        if self.report.bootstrap:
            for c, target, _, _ in due:
                self.mark_crossed_reminders(c)
            return
        if not due:
            return
        due.sort(key=lambda x: x[1])
        items = []
        for c, target, label, _ in due:
            head = f'<font color="warning">⏰ {label}还剩 {days_left(target, self.now)}</font>' \
                   f'（{fmt_local(target, self.s.tz)}）'
            items.append((head + "\n" + contest_block(c, self.s, self.now, self.links), [c.cid]))
        status = {c.cid: row for c, row in scored}
        for cids in self.send(f"## ⏰ 截止提醒 {len(due)} 个", items):
            for cid in cids:
                c = next(x[0] for x in due if x[0].cid == cid)
                self.mark_crossed_reminders(c, status[cid])
            self.report.reminders += len(cids)

    def digest(self, scored) -> None:
        cfg = self.s["notify"]
        local = self.now.astimezone(ZoneInfo(self.s.tz))
        today = local.date().isoformat()
        due = local.hour >= int(cfg["digest_hour"]) and self.store.meta("last_digest") != today
        if not (due or self.opts.force_digest or self.report.bootstrap):
            return
        weekly = local.weekday() == int(cfg["weekly_digest_weekday"])
        n = int(cfg["digest_top_n"]) * (2 if weekly else 1)
        pool = [(c, row) for c, row in scored if self.eligible(c, row) and c.breakdown.get("match", 0) > 0]
        top = [c for c, _ in pool][:n]
        if not top and not cfg["send_empty_digest"]:
            self.store.set_meta("last_digest", today)
            return
        kind = "首次运行" if self.report.bootstrap else ("每周" if weekly else "每日")
        title = f"## 📋 AI 赛事{kind}摘要 · {local.strftime('%m-%d')}\n" \
                f"> 进行中且匹配方向的赛事 {len(pool)} 个，展示前 {len(top)} 个"
        items = [(contest_block(c, self.s, self.now, self.links, i + 1), [c.cid]) for i, c in enumerate(top)]
        footer = self.health_footer(weekly)
        sent = self.send(title, items, footer)
        if sent or not items:
            self.store.set_meta("last_digest", today)
            self.report.digest = kind

    def health_footer(self, weekly: bool) -> str:
        notes = []
        broken = [LABELS.get(n, n) for n in SOURCES
                  if int(self.store.meta(f"fail:{n}", "0")) >= SOURCE_FAIL_ALERT]
        if broken:
            notes.append("连续抓取失败：" + "、".join(broken))
        if self.report.skipped:
            notes.append("未启用：" + "、".join(LABELS.get(n, n) for n in self.report.skipped))
        if weekly and self.report.fetched:
            notes.append("本次抓取：" + "，".join(f"{LABELS.get(k, k)} {v}" for k, v in self.report.fetched.items()))
        return "\n".join(f'<font color="comment">{x}</font>' for x in notes)

    # ---- entry ----------------------------------------------------------
    def run(self) -> Report:
        self.report.bootstrap = self.store.meta("bootstrapped") is None
        if self.s["feedback"]["mode"] == "github" and not self.opts.dry_run:
            try:
                self.report.feedback_synced = sync_github(self.http, self.store, self.s)
            except Exception as e:
                log.warning("GitHub feedback sync failed: %s", e)
        self.store.set_prefs(compute_prefs(self.store, float(self.s["feedback"]["learning_rate"])))
        contests = self.collect()
        known = self.store.known_ids()
        self.report.new = sum(1 for c in contests if c.cid not in known)
        self.enrich(contests)
        scored = self.score_active()
        if self.push.available:
            self.new_alerts(scored)
            self.reminders(scored)
            self.digest(scored)
        else:
            self.report.push_error = "no push channel configured; nothing was pushed"
        if self.report.fetched and self.push.available:
            self.store.set_meta("bootstrapped", to_iso(self.now))
        self.store.log_run(self.report.as_dict(), self.now)
        if self.opts.dry_run:
            self.store.db.rollback()
        else:
            self.store.commit()
        return self.report


def run_once(settings, opts: Options | None = None) -> Report:
    radar = Radar(settings, opts)
    try:
        return radar.run()
    finally:
        radar.store.close()
