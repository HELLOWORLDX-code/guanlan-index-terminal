"""Explain formal-release prerequisites from actual adapter results.

This is a diagnostic, not an admission/signing authority. Complete field counts
alone cannot prove licensing, definition continuity or independent acceptance.
"""
import json
from .engine import number
from .registered_model import resolve_model
from .service import read_rows, resolve


def summarize(rows, model):
    latest = rows[-1] if rows else None
    missing = []
    fields = {}
    if model is None:
        missing.append("model_not_registered")
    else:
        minimum = model["minimumSamples"]
        for metric in model["weights"]:
            available = [r for r in rows if number(r.get(metric), metric) is not None]
            eligible = [r for r in available if r.get("pit_verified") == 1
                        and metric in json.loads(r.get("valid_fields", "[]"))]
            latest_available = bool(latest and number(latest.get(metric), metric) is not None)
            latest_eligible = bool(latest and eligible and eligible[-1]["trade_date"] == latest["trade_date"])
            fields[metric] = {"availableDays": len(available),
                              "definitionEligibleDays": len(eligible),
                              "minimumSamples": minimum,
                              "latestAvailable": latest_available,
                              "latestDefinitionEligible": latest_eligible}
            if not latest_available:
                missing.append("latest_metric_missing:" + metric)
            if len(eligible) < minimum or not latest_eligible:
                missing.append("definition_history_not_ready:" + metric)
        missing.extend("model_component_not_implemented:" + m for m in model["unsupportedComponents"])
        # Context fields need their own reviewed evidence adapter. They cannot
        # be inferred from PE/PB ratios or declared ready because a model names them.
        missing.extend("context_evidence_not_connected:" + m for m in model["contextComponents"])
    if not rows:
        missing.append("price_history_missing")
    return {"stage": "formal_release_preflight", "latestDate": latest["trade_date"] if latest else None,
            "priceDays": len(rows), "modelId": model["id"] if model else None,
            "fields": fields, "blockingReasons": missing,
            "independentReleaseAcceptance": "not_evaluated",
            "admissionGranted": False}


def inspect(connection, code):
    canonical, _ = resolve(connection, code)
    return {"indexCode": canonical,
            **summarize(read_rows(connection, canonical, include_raw=True), resolve_model(canonical))}
