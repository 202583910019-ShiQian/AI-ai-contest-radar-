from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import load_settings
from .net import Http
from .pipeline import Options, Radar, run_once
from .sources import LABELS, SOURCES, SourceSkipped
from .store import Store
from .timeutil import fmt_local, now_utc


def cmd_run(settings, args) -> int:
    opts = Options(dry_run=args.dry_run, llm=not args.no_llm, only_sources=args.source,
                   force_digest=args.digest)
    report = run_once(settings, opts)
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=1))
    if report.push_error and not args.dry_run:
        return 2
    return 1 if report.failed and not report.fetched else 0


def cmd_sources(settings, args) -> int:
    http = Http()
    ok = True
    for name, mod in SOURCES.items():
        if args.source and name not in args.source:
            continue
        try:
            items = mod.fetch(http, settings.source_options(name))
            print(f"{LABELS[name]:<14} OK   {len(items):>4} 条  例：{items[0].title[:40] if items else '-'}")
        except SourceSkipped as e:
            print(f"{LABELS[name]:<14} SKIP {e}")
        except Exception as e:
            ok = False
            print(f"{LABELS[name]:<14} FAIL {type(e).__name__}: {str(e)[:120]}")
    return 0 if ok else 1


def cmd_list(settings, args) -> int:
    store = Store(settings.db_path)
    radar = Radar(settings, Options(dry_run=True), store=store)
    rows = radar.score_active()
    tz = settings.tz
    shown = 0
    for c, row in rows:
        if not args.all and not radar.eligible(c, row):
            continue
        dl = fmt_local(c.deadline, tz, with_time=False) if c.deadline else "长期"
        cats = ",".join(c.categories) or "-"
        print(f"{c.score:5.1f}  {dl}  {c.platform:<12} {cats:<18} {c.title[:50]}  [{row['status']}]")
        shown += 1
        if shown >= args.limit:
            break
    store.close()
    return 0


def cmd_feedback(settings, args) -> int:
    store = Store(settings.db_path)
    try:
        if not store.get(args.cid):
            print(f"unknown contest id: {args.cid}", file=sys.stderr)
            return 1
        store.add_feedback(args.cid, args.action, "cli", ref=f"{args.cid}|{args.action}|{now_utc().isoformat()}")
        store.commit()
        print(f"recorded {args.action} for {args.cid}")
        return 0
    finally:
        store.close()


def cmd_serve(settings, args) -> int:
    from .server import serve
    serve(settings, Options(llm=not args.no_llm))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="contest-radar", description="AI 竞赛雷达：收集、打分并推送到企业微信")
    p.add_argument("-c", "--config", help="配置文件路径（默认 config.yaml 或 $RADAR_CONFIG）")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="抓取一次并推送")
    r.add_argument("--dry-run", action="store_true", help="只打印消息，不推送也不写数据库")
    r.add_argument("--no-llm", action="store_true", help="本次不调用大模型")
    r.add_argument("--digest", action="store_true", help="强制发送摘要")
    r.add_argument("--source", action="append", choices=list(SOURCES), help="只运行指定数据源，可重复")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("sources", help="检查各数据源是否可用")
    s.add_argument("--source", action="append", choices=list(SOURCES))
    s.set_defaults(func=cmd_sources)

    ls = sub.add_parser("list", help="按得分列出数据库中进行中的赛事")
    ls.add_argument("-n", "--limit", type=int, default=30)
    ls.add_argument("--all", action="store_true", help="包含已忽略/已排除的赛事")
    ls.set_defaults(func=cmd_list)

    fb = sub.add_parser("feedback", help="手动记录反馈")
    fb.add_argument("action", choices=["like", "ignore", "joined"])
    fb.add_argument("cid", help="赛事 ID，例如 kaggle:name-that-llm")
    fb.set_defaults(func=cmd_feedback)

    sv = sub.add_parser("serve", help="常驻运行：定时抓取 + 反馈链接 HTTP 服务（Docker 模式）")
    sv.add_argument("--no-llm", action="store_true")
    sv.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    settings = load_settings(args.config)
    return args.func(settings, args)


if __name__ == "__main__":
    sys.exit(main())
