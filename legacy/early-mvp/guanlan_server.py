"""Guanlan local MVP, standard-library only."""
import html
import json
import os
import sqlite3
import threading
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

ROOT = Path(__file__).resolve().parent
# The rebuilt MVP uses its own writable runtime database.  The old database
# is retained as a read-only recovery artifact and is never modified in place.
DB = ROOT / "data" / "guanlan_runtime.db"
CONFIG = ROOT / "config.json"

ALL = "\u5168\u90e8\u6307\u6570"
MONITORING = "\u76d1\u6d4b\u4e2d"
INDEXES = [
    ("000300.CSI", "\u6caa\u6df1300", "\u5bbd\u57fa\u6307\u6570", "PE\u5386\u53f2\u5206\u4f4d\uff1bPB\u3001\u76c8\u5229\u6536\u76ca\u7387\u8f85\u52a9"),
    ("000905.CSI", "\u4e2d\u8bc1500", "\u5bbd\u57fa\u6307\u6570", "PE\u5386\u53f2\u5206\u4f4d\uff1bPB\u3001\u76c8\u5229\u6536\u76ca\u7387\u8f85\u52a9"),
    ("000922.CSI", "\u4e2d\u8bc1\u7ea2\u5229", "\u7ea2\u5229\u4ef7\u503c", "\u80a1\u606f\u7387TTM\u5386\u53f2\u5206\u4f4d\uff1bPE\u8f85\u52a9"),
    ("H30269.CSI", "\u7ea2\u5229\u4f4e\u6ce2", "\u7ea2\u5229\u4ef7\u503c", "\u80a1\u606f\u7387TTM\uff1b\u4f4e\u6ce2\u4e0e\u5206\u7ea2\u7a33\u5b9a\u6027"),
    ("399971.SZ", "\u4e2d\u8bc1\u4f20\u5a92", "\u884c\u4e1a\u6307\u6570", "PS/\u8425\u6536\u589e\u957f\uff1b\u6b63\u76c8\u5229\u65f6PE\u8f85\u52a9"),
]

def init_db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB) as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(index_catalog)")]
        if cols and "code" not in cols:
            c.execute("ALTER TABLE index_catalog RENAME TO index_catalog_legacy_rebuild")
        cols = [r[1] for r in c.execute("PRAGMA table_info(index_daily)")]
        if cols and "code" not in cols:
            c.execute("ALTER TABLE index_daily RENAME TO index_daily_legacy_rebuild")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS index_catalog(code TEXT PRIMARY KEY,name TEXT NOT NULL,category TEXT NOT NULL,model TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'monitoring');
        CREATE TABLE IF NOT EXISTS index_daily(code TEXT NOT NULL,trade_date TEXT NOT NULL,close REAL,pct_chg REAL,source TEXT NOT NULL,fetched_at TEXT NOT NULL,PRIMARY KEY(code,trade_date));
        CREATE TABLE IF NOT EXISTS update_runs(id INTEGER PRIMARY KEY AUTOINCREMENT,started_at TEXT NOT NULL,ended_at TEXT,status TEXT NOT NULL,success_count INTEGER NOT NULL,fail_count INTEGER NOT NULL,message TEXT);
        """)
        for row in INDEXES:
            c.execute("INSERT OR IGNORE INTO index_catalog(code,name,category,model) VALUES(?,?,?,?)", row)

def token():
    if os.environ.get("TUSHARE_TOKEN"):
        return os.environ["TUSHARE_TOKEN"]
    if CONFIG.exists():
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8")).get("tushare_token", "")
        except (OSError, ValueError):
            return ""
    return ""

def fetch_daily(code):
    key = token()
    if not key:
        return [], "Tushare\u4ee4\u724c\u672a\u914d\u7f6e"
    payload = json.dumps({"api_name":"index_daily","token":key,"params":{"ts_code":code},"fields":"ts_code,trade_date,close,pct_chg"}).encode()
    request = urllib.request.Request("https://api.tushare.pro", payload, {"Content-Type":"application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        obj = json.loads(response.read().decode("utf-8"))
    if obj.get("code") != 0:
        return [], str(obj.get("msg") or obj.get("code"))
    data = obj.get("data", {})
    return [dict(zip(data.get("fields", []), r)) for r in data.get("items", [])], ""

def update_data():
    started = datetime.now().isoformat(timespec="seconds")
    success = failed = 0
    failures = []
    for code, *_ in INDEXES:
        try:
            rows, reason = fetch_daily(code)
            if reason:
                failed += 1; failures.append(code + ": " + reason); continue
            with sqlite3.connect(DB) as c:
                for row in rows:
                    c.execute("INSERT OR REPLACE INTO index_daily VALUES(?,?,?,?,?,?)", (code, row.get("trade_date"), row.get("close"), row.get("pct_chg"), "Tushare", datetime.now().isoformat(timespec="seconds")))
            success += 1
        except Exception as exc:
            failed += 1; failures.append(code + ": " + str(exc))
    with sqlite3.connect(DB) as c:
        c.execute("INSERT INTO update_runs(started_at,ended_at,status,success_count,fail_count,message) VALUES(?,?,?,?,?,?)", (started, datetime.now().isoformat(timespec="seconds"), "success" if failed == 0 else "partial", success, failed, "; ".join(failures)))

def page(cards, detail):
    return """<!doctype html><meta charset='utf-8'><title>\u89c2\u6f9c\uff5c\u6307\u6570\u4f30\u503c\u7ec8\u7aef</title><style>body{margin:0;background:#071525;color:#d9e5f2;font:15px 'Microsoft YaHei',sans-serif}header{padding:22px 30px;border-bottom:1px solid #27445f;display:flex;justify-content:space-between}h1{color:#f5c45c;margin:0}button{background:#c89c43;border:0;padding:10px 18px;border-radius:6px;font-weight:bold}main{display:flex;gap:22px;padding:24px;max-width:1250px;margin:auto}.side{width:180px}.side a{display:block;color:#d9e5f2;text-decoration:none;padding:13px;border-radius:6px}.side a:hover{background:#183853}.content{flex:1}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:14px}.card{background:#10273d;border:1px solid #274b69;border-radius:10px;padding:18px}.name{font-size:20px;font-weight:bold;color:#f5c45c}.muted{color:#91a7ba}.state{display:inline-block;margin-top:12px;padding:4px 8px;border-radius:12px;background:#31536b}.detail{margin-top:18px;background:#0c2034;border-radius:10px;padding:18px;line-height:1.8}.notice{color:#66d1c4}</style><header><h1>\u89c2\u6f9c \u00b7 \u6307\u6570\u4f30\u503c\u7ec8\u7aef</h1><div>\u672c\u5730\u6570\u636e\u5e93 \u00b7 \u4e2d\u6587\u4f18\u5148</div></header><main><nav class='side'><b>\u6307\u6570\u5206\u7c7b</b><a href='/?cat=\u5168\u90e8\u6307\u6570'>\u5168\u90e8\u6307\u6570</a><a href='/?cat=\u5bbd\u57fa\u6307\u6570'>\u5bbd\u57fa\u6307\u6570</a><a href='/?cat=\u7ea2\u5229\u4ef7\u503c'>\u7ea2\u5229\u4ef7\u503c</a><a href='/?cat=\u884c\u4e1a\u6307\u6570'>\u884c\u4e1a\u6307\u6570</a></nav><section class='content'><form method='post' action='/update'><button>\u66f4\u65b0\u6570\u636e</button></form><p class='notice'>\u672a\u901a\u8fc7\u6765\u6e90\u3001\u5386\u53f2\u53e3\u5f84\u548c\u6a21\u578b\u9a8c\u8bc1\u7684\u6307\u6570\uff0c\u4ec5\u663e\u793a\u201c\u76d1\u6d4b\u4e2d\u201d\uff0c\u4e0d\u751f\u6210\u4f2a\u9020\u4f30\u503c\u3002</p><div class='grid'>""" + cards + "</div>" + detail + "</section></main>"

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def handle_error(self, request, client_address):
        import traceback
        traceback.print_exc()
    def do_POST(self):
        if self.path == "/update":
            update_data(); self.send_response(303); self.send_header("Location", "/"); self.end_headers(); return
        self.send_error(404)
    def do_GET(self):
        try:
            self._do_GET()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            try:
                body = ("观澜页面生成失败：" + repr(exc)).encode("utf-8", "replace")
                self.send_response(500)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                traceback.print_exc()

    def _do_GET(self):
        print("GET", self.path, flush=True)
        query = parse_qs(urlparse(self.path).query)
        category = query.get("cat", [ALL])[0]
        code = query.get("code", [""])[0]
        with sqlite3.connect(DB) as c:
            rows = c.execute("SELECT * FROM index_catalog" + (" WHERE category=?" if category != ALL else ""), (category,) if category != ALL else ()).fetchall()
        cards = ""
        for row in rows:
            with sqlite3.connect(DB) as c:
                latest = c.execute("SELECT close,trade_date FROM index_daily WHERE code=? ORDER BY trade_date DESC LIMIT 1", (row[0],)).fetchone()
            point = f"{latest[0]:.2f}" if latest and latest[0] is not None else "\u6682\u65e0"
            date = latest[1] if latest else "\u6682\u65e0\u6570\u636e"
            state = "\u5df2\u66f4\u65b0" if latest else "\u76d1\u6d4b\u4e2d / \u5f85\u6570\u636e"
            cards += "<div class='card'><div class='name'>%s</div><div class='muted'>%s · %s</div><p>\u6700\u65b0\u70b9\u4f4d\uff1a%s<br>\u6570\u636e\u65e5\u671f\uff1a%s</p><span class='state'>%s</span><p class='muted'>\u6a21\u578b\uff1a%s</p><a href='/?cat=%s&code=%s'>\u67e5\u770b\u8be6\u60c5</a></div>" % (html.escape(row[1]), row[0], html.escape(row[2]), point, date, state, html.escape(row[3]), quote(category), row[0])
        detail = ""
        if code:
            with sqlite3.connect(DB) as c:
                row = c.execute("SELECT * FROM index_catalog WHERE code=?", (code,)).fetchone()
            if row:
                detail = "<div class='detail'><h2>%s</h2><div>\u4ee3\u7801\uff1a%s　\u5206\u7c7b\uff1a%s</div><div>\u4f30\u503c\u6a21\u578b\uff1a%s</div><div>\u72b6\u6001\uff1a%s\uff08\u6765\u6e90\u4e0e\u5386\u53f2\u53e3\u5f84\u672a\u5b8c\u6210\u524d\uff0c\u4e0d\u663e\u793a\u6b63\u5f0f\u4f30\u503c\u5206\u6570\uff09</div></div>" % (html.escape(row[1]), row[0], html.escape(row[2]), html.escape(row[3]), row[4])
        output = page(cards, detail).encode("utf-8")
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(output))); self.end_headers(); self.wfile.write(output)

if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    threading.Timer(.5, lambda: webbrowser.open("http://127.0.0.1:8765")).start()
    server.serve_forever()
