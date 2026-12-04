"""Mechanical candidate evidence freeze; no project imports or production writes."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat

CARD = Path(__file__).absolute().parent
PROJECT = Path(r"E:\观澜指数估值软件\guanlan")
EXPECTED = {
    "candidate/refresh_desktop_catalog_snapshot.py": "29701C397BE670CD71507035F5745C16F721EBDDEF7F556341099E551BAA2922",
    "tests/test_catalog_source_recovery.py": "C265340AB088A0BC0088BD1342B94B55F025785B320DCDCB367961B2AB65581F",
    "qa/test_independent_source_recovery.py": "C96CC8136C158F25F1AF94231E8D032D0AD2E75A347CA09E95F639204C957691",
    "run_offline.py": "82A09D1F8E3205BA421F1CA51833583FEE90A5349230D5983ADA8ACE95C8C61D",
    "original/refresh_desktop_catalog_snapshot.py": "880B451908BAAEA829246E5F9C7E55FF05B016123E8EBEC6A0F12725893D355E",
    "SELFTEST.md": "FB85AB88558F9DB29C1C3D137ED10B4E523935A8B5D287822F8D7A0F7075F365",
    "QA-REPORT.md": "D7183BCFC30D8572A2661B6EE336238F0BD1A869E5D67F5D30E0D8E86839E0D7",
}
RUNS = {
    "guanlan-offline-t37_f5dx": (38, "tests/test_catalog_source_recovery.py", "9F1406BD636A54C98540FC8A4A4DAE1322F199D7EB58663763131E7532FC57BC"),
    "guanlan-offline-7xf7i0uv": (38, "tests/test_catalog_source_recovery.py", "A39507A87F0FB8461382FBA383E6F03966C8FCEECC285B1586A3FF109983052E"),
    "guanlan-offline-3alg5mon": (13, "qa/test_independent_source_recovery.py", "0A6EBC4E4CC9CB2E1726EB04E1B94900A410A938BB2EAD5FE49DBBE9F7D84626"),
    "guanlan-offline-h4ttudhj": (13, "qa/test_independent_source_recovery.py", "D8584477859B93F43063B5FEE83D3F354204F79EE2C276294A089402840D4FE3"),
}
EXTERNALS = {
    PROJECT / "runtime/python/python.exe",
    PROJECT / "tools/refresh_desktop_catalog_snapshot.py",
    PROJECT / "tools/desktop_runtime_history_bridge.py",
    PROJECT / "tools/publish_desktop_runtime_history.py",
    PROJECT / "tools/offline_test_guard.py",
}


def need(condition, code):
    if not condition:
        raise ValueError(code)


def read(path: Path, limit=2 * 1024 * 1024):
    for item in (path, *path.parents):
        info = item.lstat()
        need(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
             "seal_reparse_rejected")
    info = path.stat()
    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 <= info.st_size <= limit, "seal_file_invalid")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    need(len(raw) == info.st_size, "seal_file_changed")
    return raw


def metadata(path: Path):
    raw = read(path)
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest().upper()}


def main():
    need(CARD == Path(r"E:\观澜指数估值软件\开发工作区\交付验收\20261003-目录源双文件恢复"), "seal_root_invalid")
    selected = {CARD / relative for relative in EXPECTED}
    selected.update(CARD / relative for relative in ("TASK.md", "REPORT.md", "DEPLOYMENT-SCOPE.md", "seal_candidate.py",
        "rejected-v1/candidate/refresh_desktop_catalog_snapshot.py", "rejected-v1/tests/test_catalog_source_recovery.py",
        "rejected-v1/qa/test_independent_source_recovery.py", "rejected-v1/SELFTEST.md", "rejected-v1/QA-REPORT.md",
        "rejected-v1/REJECTED.md", "guanlan-offline-9lxyvp2l/result.json", "guanlan-offline-46c3vwu6/result.json",
        "guanlan-offline-8tp3pllk/result.json", "guanlan-offline-e2tp4ieu/result.json",
        "guanlan-offline-e2tp4ieu/independent-unittest.txt"))
    test_inputs = EXTERNALS | {CARD / relative for relative in (
        "candidate/refresh_desktop_catalog_snapshot.py", "tests/test_catalog_source_recovery.py",
        "qa/test_independent_source_recovery.py", "run_offline.py", "TASK.md", "original/refresh_desktop_catalog_snapshot.py")}
    current_inputs = {str(path): metadata(path) for path in test_inputs}
    for relative, digest in EXPECTED.items():
        need(metadata(CARD / relative)["sha256"] == digest, "seal_stopped_generation_drift")
    for name, (count, test_file, digest) in RUNS.items():
        run = CARD / name
        result_path = run / "result.json"
        raw = read(result_path, 128 * 1024)
        need(hashlib.sha256(raw).hexdigest().upper() == digest, "seal_result_drift")
        result = json.loads(raw)
        need(result.get("status") == "PASS" and result.get("testsRun") == count and result.get("testFile") == test_file,
             "seal_result_not_pass")
        need(all(result.get(key) == 0 for key in ("failures", "errors", "skipped", "expectedFailures", "unexpectedSuccesses",
                  "productionDatabaseConnections", "financialSourceCalls")), "seal_nonzero_result")
        need(result.get("guardErrors") == [] and result.get("ownedChildrenExited") is True
             and result.get("inputGenerationUnchanged") is True and result.get("productionApply") is False
             and result.get("guiOpened") is False, "seal_boundary_not_pass")
        need(result.get("before") == current_inputs and result.get("after") == current_inputs,
             "seal_test_input_generation_drift")
        logs = list(run.glob("violations-*.jsonl"))
        need(logs and all(read(path, 128 * 1024) == b"" for path in logs), "seal_guard_log_not_empty")
        selected.add(result_path)
        selected.update(logs)
        if count == 13:
            selected.add(run / "independent-unittest.json")
        else:
            evidence = list(run.glob("fixture-*/original-regression-evidence.json"))
            need(len(evidence) == 1, "seal_original_failure_evidence_missing")
            selected.update(evidence)
    artifacts = [{"path": str(path.relative_to(CARD)), **metadata(path)} for path in sorted(selected)]
    # Read-back all exact evidence before publishing the mechanical manifest.
    need(all(metadata(CARD / entry["path"]) == {key: entry[key] for key in ("bytes", "sha256")}
             for entry in artifacts), "seal_artifact_drift")
    need({str(path): metadata(path) for path in test_inputs} == current_inputs, "seal_external_input_drift")
    document = {"schema": "guanlan.catalog-source-candidate-freeze.v1", "task": "CATALOG-SOURCE-RECOVERY-1003",
        "status": "candidate_auxiliary_technical_pass_not_installed", "productionApply": False,
        "artifacts": artifacts, "verifiedTestInputs": current_inputs,
        "limits": ["not_formal_fin_qa_gov", "not_production_cache_recovery", "not_gui_acceptance", "not_daily_update"]}
    output = CARD / "CANDIDATE-FREEZE.json"
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(document, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    need(json.loads(read(output)) == document, "seal_manifest_readback_failed")
    print(json.dumps({"status": "CANDIDATE_FROZEN", "artifactCount": len(artifacts), **metadata(output)}))


if __name__ == "__main__":
    main()
