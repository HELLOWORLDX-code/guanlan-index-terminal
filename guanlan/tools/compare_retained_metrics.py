"""Bounded, read-only comparison of retained metrics with the admitted source.

This diagnostic neither promotes legacy rows nor writes database evidence.
Credentials remain inside the existing guarded source adapter.
"""
import datetime
import json
import sqlite3

from basic_metrics_monitor import _load_admission, _issue_permit, tushare_dailybasic_source


def main():
    routes, error = _load_admission()
    if error:
        print(json.dumps({"status": error}))
        return
    with sqlite3.connect("file:E:/观澜指数估值软件/guanlan/data/guanlan_mvp.db?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        for code in ("000300.CSI", "000905.CSI"):
            permit = _issue_permit(code, datetime.datetime.now(), routes)
            if permit is None:
                print(json.dumps({"code": code, "status": "license_unverified"}), flush=True)
                continue
            dates = [row[0] for row in db.execute("SELECT DISTINCT trade_date FROM index_metrics_daily WHERE code=? AND coalesce(receipt_digest,'')='' ORDER BY trade_date", (code,))]
            if not dates:
                continue
            for target in dict.fromkeys((dates[0], dates[len(dates)//2], dates[-1])):
                retained = dict(db.execute("SELECT metric,value FROM index_metrics_daily WHERE code=? AND trade_date=? AND coalesce(receipt_digest,'')=''", (code, target)))
                reply = tushare_dailybasic_source(code, target, permit)
                result = {"code": code, "date": target, "status": reply.error_code or "received", "row_count": len(reply.rows), "retained": retained}
                if len(reply.rows) == 1:
                    row = reply.rows[0]
                    if row.get("ts_code") != routes[code]["provider_code"] or row.get("trade_date") != target:
                        result["status"] = "identity_or_date_mismatch"
                    else:
                        result["source"] = {key: row.get(key) for key in ("pe", "pe_ttm", "pb")}
                print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
