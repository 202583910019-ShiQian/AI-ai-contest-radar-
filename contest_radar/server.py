from __future__ import annotations

import html
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .feedback import ACTION_LABELS, verify
from .pipeline import Options, run_once
from .store import Store

log = logging.getLogger(__name__)
LOCK = threading.Lock()


def page(title: str, body: str, status: int = 200) -> tuple[int, str]:
    return status, (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                    f"<title>{html.escape(title)}</title><body style='font-family:sans-serif;padding:2em'>"
                    f"<h3>{html.escape(title)}</h3><p>{body}</p></body>")


def make_handler(settings):
    secret = os.environ.get("RADAR_FEEDBACK_SECRET", "")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/healthz":
                return self.reply(200, "ok", "text/plain")
            if url.path != "/fb":
                return self.reply(*page("Not found", "", 404))
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            cid, action, sig = q.get("c", ""), q.get("a", ""), q.get("s", "")
            if action not in ACTION_LABELS or not verify(secret, cid, action, sig):
                return self.reply(*page("链接无效", "签名校验失败。", 403))
            with LOCK:
                store = Store(settings.db_path)
                try:
                    c = store.contest(cid)
                    if not c:
                        return self.reply(*page("未找到", "这个赛事不在数据库中。", 404))
                    store.add_feedback(cid, action, "web", ref=f"{cid}|{action}|{int(time.time() // 60)}")
                    store.commit()
                finally:
                    store.close()
            title = f"已记录：{ACTION_LABELS[action]}"
            return self.reply(*page(title, f'<a href="{html.escape(c.url)}">{html.escape(c.title)}</a>'))

        def reply(self, status: int, body: str, ctype: str = "text/html; charset=utf-8"):
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            log.info("%s %s", self.address_string(), fmt % args)

    return Handler


def scheduler(settings, opts: Options, stop: threading.Event) -> None:
    interval = max(5, int(settings["serve"]["interval_minutes"])) * 60
    while not stop.is_set():
        with LOCK:
            try:
                report = run_once(settings, opts)
                log.info("run finished: %s", report.as_dict())
            except Exception:
                log.exception("run failed")
        stop.wait(interval)


def serve(settings, opts: Options) -> None:
    if settings["feedback"]["mode"] == "web" and not os.environ.get("RADAR_FEEDBACK_SECRET"):
        raise SystemExit("feedback.mode=web needs RADAR_FEEDBACK_SECRET")
    stop = threading.Event()
    threading.Thread(target=scheduler, args=(settings, opts, stop), daemon=True).start()
    cfg = settings["serve"]
    httpd = ThreadingHTTPServer((cfg["host"], int(cfg["port"])), make_handler(settings))
    log.info("feedback server on %s:%s, polling every %s min", cfg["host"], cfg["port"], cfg["interval_minutes"])
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
