"""Read-only real-series verification of the CSI300 reciprocal component."""
import json
import math
from daily_valuation.cli import read_connection
from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.chart import chart


def run():
    db = read_connection(DEFAULT_DB)
    try:
        db.execute("BEGIN")
        raw = read_rows(db, "000300.CSI", include_raw=True)
        stored_shape = read_rows(db, "000300.CSI")
        assert all("earnings_yield" not in r for r in stored_shape)
        response = chart(db, "000300.CSI", {"metric": "earnings_yield",
                         "chartMode": "raw", "calculationMode": "current", "percentilePeriod": "all"})
        items = response["items"]
        assert len(raw) == len(items)
        values = []
        for parent, item in zip(raw, items):
            assert parent["trade_date"] == item["tradeDate"]
            if parent["pe_ttm"] is None:
                assert item["earningsYield"] is None
            else:
                assert math.isclose(item["earningsYield"] * parent["pe_ttm"], 100, rel_tol=1e-14)
                assert item["derivedFields"]["earnings_yield"]["independentEvidence"] is False
            if "earnings_yield" in parent["current_valid_fields"] and parent["earnings_yield"] is not None:
                values.append(parent["earnings_yield"])
        assert len(values) >= 1600
        selected = [i for i, r in enumerate(raw) if "earnings_yield" in r["current_valid_fields"]]
        checks = 0
        for i in selected[::max(1, len(selected)//25)]:
            expected = 100 - sum(v <= raw[i]["earnings_yield"] for v in values) * 100 / len(values)
            assert math.isclose(items[i]["percentiles"]["earnings_yield"], expected, abs_tol=1e-10)
            checks += 1
        assert checks >= 20
        assert response["latestObservation"]["earningsYield"] == raw[-1]["earnings_yield"]
        assert items[-1]["effectiveWeights"] == {"pe_ttm": 43/78, "pb": 35/78}
        assert items[-1]["excludedRedundantMetrics"] == {"earnings_yield": "pe_ttm"}
        assert items[-1]["weightCoverage"] == .78
        pit = chart(db, "000300.CSI", {"metric": "earnings_yield", "calculationMode": "point_in_time"})
        # Current DB has no parent PIT evidence: a derived value cannot add it.
        assert not any(r["pit_verified"] for r in raw)
        assert all(r["percentile"] is None for r in pit["items"])
        assert db.total_changes == 0
        return {"indexCode": "000300.CSI", "priceDays": len(raw), "derivedDays": len(values),
                "independentRankChecks": checks, "latestDate": raw[-1]["trade_date"],
                "databaseWrites": db.total_changes, "pitNotPromoted": True,
                "scope": "derived-component verification, not formal release"}
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(run()))
