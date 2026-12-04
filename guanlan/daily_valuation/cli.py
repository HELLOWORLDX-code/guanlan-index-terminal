"""Local CLI and optional loopback-only daily history HTTP interface."""
from __future__ import annotations

import argparse
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import parse_qs, unquote, urlparse

# Direct script execution is used by the native desktop; no shell and no server
# dependency is required. Python -I ignores user PYTHONPATH and user site code.
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daily_valuation.service import DEFAULT_DB, history, rebuild
from daily_valuation.store import migrate
from daily_valuation.chart import chart


def read_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only=ON")
    return connection


def query(database: Path, code: str, params: dict, chart_request: bool = False) -> dict:
    if params.get("frequency", "daily") != "daily":
        raise ValueError("only_daily_frequency_supported")
    connection = read_connection(database)
    try:
        if chart_request:
            return chart(connection, code, params)
        return history(connection, code, params.get("startDate"), params.get("endDate"),
                       params.get("percentilePeriod", "10y"), params.get("perspective", "pit"), params.get("range", "all"))
    finally:
        connection.close()


def handler(database: Path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlparse(self.path)
            parts = path.path.strip("/").split("/")
            if self.headers.get("Origin") or self.headers.get("Host", "").split(":")[0] not in {"127.0.0.1", "localhost"}:
                self.send_error(403)
                return
            if len(parts) != 5 or parts[:2] != ["api", "indexes"] or parts[3] != "valuation" or parts[4] not in {"history", "chart"}:
                self.send_error(404)
                return
            try:
                parsed = parse_qs(path.query, keep_blank_values=True)
                if any(len(values) != 1 for values in parsed.values()):
                    raise ValueError("duplicate_query_parameter")
                params = {k: v[0] for k, v in parsed.items()}
                body = json.dumps(query(database, unquote(parts[2]), params, parts[4] == "chart"), ensure_ascii=False, allow_nan=False).encode()
                compressed = "gzip" in self.headers.get("Accept-Encoding", "")
                if compressed:
                    body = gzip.compress(body)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                if compressed:
                    self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (ValueError, OSError, sqlite3.Error):
                self.send_error(400, "daily_query_unavailable")

        def log_message(self, *args):
            pass  # Do not log caller-supplied paths or provider payloads.
    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="观澜真实日频研究查询（不读取令牌）")
    parser.add_argument("command", choices=["history", "chart", "migrate", "rebuild", "serve"])
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--code")
    parser.add_argument("--start-date")
    parser.add_argument("--end-date")
    parser.add_argument("--range", default="all")
    parser.add_argument("--period", default="10y")
    parser.add_argument("--perspective", choices=["pit", "current"], default="pit")
    parser.add_argument("--metric", default="pe_ttm")
    parser.add_argument("--chart-mode", default="percentile")
    parser.add_argument("--include-bands", choices=["true", "false"], default="true")
    parser.add_argument("--include-segments", choices=["true", "false"], default="true")
    parser.add_argument("--compact", choices=["true", "false"], default="false")
    parser.add_argument("--port", type=int, default=8769)
    args = parser.parse_args()
    if args.command in {"history", "chart", "rebuild"} and not args.code:
        parser.error("--code is required")
    if args.command == "serve":
        server = ThreadingHTTPServer(("127.0.0.1", args.port), handler(args.database))
        server.serve_forever()
        return 0
    if args.command in {"history", "chart"}:
        result = query(args.database, args.code, {"startDate": args.start_date, "endDate": args.end_date,
            "range": args.range, "percentilePeriod": args.period, "perspective": args.perspective,
            "calculationMode": "point_in_time" if args.perspective == "pit" else "current",
            "metric": args.metric, "chartMode": args.chart_mode,
            "includeBands": args.include_bands, "includeSegments": args.include_segments,
            "compact": args.compact}, args.command == "chart")
    else:
        connection = sqlite3.connect(args.database.resolve(strict=True))
        try:
            migrate(connection)
            result = rebuild(connection, args.code) if args.command == "rebuild" else {"schemaVersion": 1}
        finally:
            connection.close()
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, sqlite3.Error) as error:
        # No arbitrary exception string from a source or file is exposed.
        print(json.dumps({"error": type(error).__name__, "status": "daily_query_unavailable"}))
        raise SystemExit(1)
