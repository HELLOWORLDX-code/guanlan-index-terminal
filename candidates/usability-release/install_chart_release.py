"""Exact UI/chart deployment candidate. Preview by default; never a scheduler.

Only main() knows the production layout. Tests construct an isolated Installer.
An authorization tag is an operator acknowledgement, NOT release approval.
No project modules, credentials, provider calls, GUI or financial writes.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

PACKAGE = "guanlan-usability-recovery-20261003-v1"
MANIFEST_SHA = "3D417EECA1D3890D289675A6CDAFF727CE551C9BB9D9BC1C85FF1B89220F24D7"
AUTHORIZATION = PACKAGE + ":" + MANIFEST_SHA
ROOT = Path(r"E:\观澜指数估值软件")
STAGE = ROOT / "开发工作区/交付验收/20261003-可用性修复发布"
MANIFEST = STAGE / "deployment-targets.json"
MAX_FILE = 4 * 1024 * 1024
MAX_RECORD = 64 * 1024
SOURCE_FREEZE = ROOT / "开发工作区/交付验收/20261003-目录恢复与研究入口/INPUT-FREEZE.json"
SOURCE_FREEZE_SHA = "9FA4897FC0B8453AC4078B55D39D959D7DCF225027603FD064A4FCE777191193"
NATIVE = ROOT / "商业版终端/desktop/GuanlanDesktop"
SOURCE_ROOT = ROOT / "开发工作区/交付验收/20261003-目录恢复与研究入口/native"
BIN_REL = "bin/x64/Release/net10.0-windows10.0.26100.0/win-x64"
PACKAGE_LOCATION = NATIVE / BIN_REL / "AppX"
ABSENT_APPX_PATHS = tuple(PACKAGE_LOCATION / name for name in ("App.xbf", "MainPage.xbf", "MainWindow.xbf"))
PACKAGE_FULL_NAME = "EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9_1.0.0.0_x64__zc8fxv884wdx6"
SOURCE_REL = (
    "App.xaml", "Controls/ChartComparisonAvailability.cs", "Controls/ChartEmptyState.cs",
    "Controls/ChartTooltipPlacement.cs",
    "Controls/DailyResearchChart.Capabilities.cs", "Controls/DailyResearchChart.cs",
    "Controls/DailyResearchChart.IdentityRestriction.cs", "Controls/DailyResearchChart.LatestMetrics.cs",
    "Controls/DailyResearchChart.Professional.cs", "Controls/DailyResearchChart.Snapshot.cs",
    "Controls/DailyResearchChart.Tooltip.cs", "Controls/MetricStripLayout.cs",
    "MainPage.IdentityRestriction.cs", "MainPage.xaml", "MainPage.xaml.cs",
    "Models/LocalCatalogSnapshotResult.cs",
    "Services/ChartPresentationContract.cs", "Services/LocalCatalogSnapshotReader.cs",
    "Services/ResearchChartResponse.cs",
    "Services/ResearchMetricCapabilities.cs",
    "Controls/DailyResearchChart.Overlay.cs", "Controls/ChartMetricAgreement.cs",
    "Controls/DailyResearchChart.Keyboard.cs", "Controls/DailyResearchChart.HoverSurface.cs",
    "Services/CatalogResearchSelection.cs",
)
NEW_SOURCE_REL = frozenset((
    "Controls/ChartComparisonAvailability.cs", "Controls/DailyResearchChart.Capabilities.cs",
    "Services/ChartPresentationContract.cs", "Services/ResearchMetricCapabilities.cs",
    "Controls/DailyResearchChart.Overlay.cs", "Controls/ChartMetricAgreement.cs",
    "Controls/DailyResearchChart.Keyboard.cs", "Controls/DailyResearchChart.HoverSurface.cs",
    "Services/CatalogResearchSelection.cs",
))
NEW_INDICES = frozenset(i for i, path in enumerate(SOURCE_REL) if path in NEW_SOURCE_REL)
assert len(SOURCE_REL) == 25 and NEW_INDICES == frozenset((1, 4, 16, 19, 20, 21, 22, 23, 24))
ARTIFACT_PAIRS = (
    ("GuanlanDesktop.dll", "GuanlanDesktop.dll"),
    ("GuanlanDesktop.dll", "AppX/GuanlanDesktop.dll"),
    ("GuanlanDesktop.pdb", "GuanlanDesktop.pdb"),
    ("GuanlanDesktop.pdb", "AppX/GuanlanDesktop.pdb"),
    ("App.xbf", "App.xbf"), ("MainPage.xbf", "MainPage.xbf"), ("resources.pri", "resources.pri"),
    ("resources.pri", "AppX/resources.pri"),
)
EXPECTED_PAIRS = tuple((SOURCE_ROOT / p, NATIVE / p) for p in SOURCE_REL) + tuple(
    (SOURCE_ROOT / BIN_REL / source, NATIVE / BIN_REL / target)
    for source, target in ARTIFACT_PAIRS)
PROTECTED_PATHS = tuple(NATIVE / BIN_REL / prefix / name
    for name in ("GuanlanDesktop.exe", "GuanlanDesktop.deps.json",
                 "GuanlanDesktop.runtimeconfig.json", "AppxManifest.xml")
    for prefix in ("", "AppX"))


class Blocked(RuntimeError):
    """Only fixed codes are allowed outside this module."""


def digest(raw):
    return hashlib.sha256(raw).hexdigest().upper()


def canonical(path):
    raw = os.fspath(path)
    if not raw or "\x00" in raw or raw.startswith(("\\\\", "//")):
        raise Blocked("path_not_local")
    if ":" in os.path.splitdrive(raw)[1]:
        raise Blocked("path_stream_rejected")
    return Path(os.path.abspath(raw))


def check_path(path, root, *, missing=False, directory=False):
    path, root = canonical(path), canonical(root)
    if path != root and root not in path.parents:
        raise Blocked("path_outside_root")
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            if item == path and missing:
                continue
            raise Blocked("path_missing") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise Blocked("path_reparse")
        if item == path:
            if directory and not stat.S_ISDIR(info.st_mode):
                raise Blocked("path_not_directory")
            if not directory and not stat.S_ISREG(info.st_mode):
                raise Blocked("path_not_file")
            if not directory and info.st_nlink != 1:
                raise Blocked("path_hardlink")
        elif not stat.S_ISDIR(info.st_mode):
            raise Blocked("parent_not_directory")
    return path


def read_bytes(path, root, *, maximum=MAX_FILE):
    path = check_path(path, root)
    # PRI/binary resources exceed 2 MB. JSON manifests and transaction records
    # keep a separate small bound instead of inheriting the resource limit.
    bound = MAX_RECORD if path.name.endswith((".json", ".json.pending")) else MAX_FILE
    maximum = min(maximum, bound)
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise Blocked("file_too_large")
    check_path(path, root)
    return raw


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Blocked("duplicate_json_key")
        result[key] = value
    return result


def decode(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
    except (ValueError, UnicodeError):
        raise Blocked("record_invalid") from None


def encoded(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def match(path, root, sha, size):
    raw = read_bytes(path, root)
    if len(raw) != size or digest(raw) != sha:
        raise Blocked("generation_changed")
    return raw


def exists(path):
    # lexists distinguishes an absent leaf from a broken link.
    return os.path.lexists(path)


@contextmanager
def deployment_lock(stage):
    """OS byte-range lock; automatically released on process exit. Never unlink."""
    import msvcrt
    path = check_path(stage / "usability-recovery-v1.lock", stage, missing=True)
    if not exists(path):
        try:
            with path.open("xb") as stream:
                stream.write(b"\0")
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
    check_path(path, stage)
    with path.open("r+b", buffering=0) as stream:
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Blocked("installer_busy") from None
        try:
            if stream.read(2) != b"\0":
                raise Blocked("lock_file_invalid")
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


class Installer:
    def __init__(self, root, stage, records, manifest_sha, *, idle, fault=None, candidate_check=None):
        self.root = canonical(root)
        self.stage = canonical(stage)
        self.records = tuple(records)
        self.manifest_sha = manifest_sha
        self.idle = idle
        self.fault = fault or (lambda event, index=None: None)
        self.candidate_check = candidate_check or (lambda: None)
        self.transaction = self.stage / "transaction-usability-recovery-v1"

    def _record(self, index):
        row = self.records[index]
        return {
            "index": index,
            "existed": row["targetExists"],
            "oldSha256": row["oldSha256"],
            "oldBytes": row["oldBytes"],
            "newSha256": row["newSha256"],
            "newBytes": row["newBytes"],
        }

    def _intent(self):
        return {"schema": "guanlan.usability-recovery.intent.v1", "package": PACKAGE,
                "manifestSha256": self.manifest_sha,
                "files": [self._record(i) for i in range(len(self.records))]}

    def _receipt(self):
        return {"schema": "guanlan.usability-recovery.receipt.v1", "package": PACKAGE,
                "manifestSha256": self.manifest_sha, "status": "installed",
                "files": [self._record(i) for i in range(len(self.records))],
                "financialWrites": 0, "sourceCalls": 0, "tasksChanged": False,
                "naturalDailyUpdateVerified": False, "formalValuationEnabled": False}

    def _old_state(self, index):
        row = self.records[index]
        path = Path(row["target"])
        if row["targetExists"]:
            return match(path, self.root, row["oldSha256"], row["oldBytes"])
        check_path(path, self.root, missing=True)
        if exists(path):
            raise Blocked("new_target_already_exists")
        return None

    def preview(self):
        check_path(self.root, self.root, directory=True)
        check_path(self.stage, self.root, directory=True)
        for index, row in enumerate(self.records):
            match(Path(row["source"]), self.root, row["newSha256"], row["newBytes"])
            self._old_state(index)
        return {"status": "preview", "package": PACKAGE, "targetCount": len(self.records),
                "existingTargetCount": sum(r["targetExists"] for r in self.records),
                "manifestSha256": self.manifest_sha, "writes": 0,
                "idleChecked": False, "databaseRead": False, "releaseApproval": False}

    def _create_bytes(self, path, raw):
        check_path(path, self.root, missing=True)
        with path.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if read_bytes(path, self.root) != raw:
            raise Blocked("durable_write_mismatch")

    def _atomic_record(self, name, record, *, replace=False):
        target = self.transaction / name
        temporary = self.transaction / (name + ".pending")
        raw = encoded(record)
        if exists(temporary):
            # A prior interrupted write is evidence, not disposable scratch.
            raise Blocked("pending_record_requires_review")
        self._create_bytes(temporary, raw)
        check_path(target, self.root, missing=True)
        if exists(target) and not replace:
            raise Blocked("record_already_exists")
        os.replace(temporary, target)
        if read_bytes(target, self.root) != raw:
            raise Blocked("record_readback_failed")

    def _load_intent(self):
        check_path(self.transaction, self.root, directory=True)
        raw = read_bytes(self.transaction / "intent.json", self.root)
        if raw != encoded(self._intent()):
            raise Blocked("intent_invalid")
        return raw

    def prepare(self):
        self.candidate_check()
        self.preview()
        self.idle()
        check_path(self.transaction, self.root, missing=True, directory=True)
        if exists(self.transaction):
            raise Blocked("transaction_exists_use_reviewed_rollback")
        self.transaction.mkdir()
        check_path(self.transaction, self.root, directory=True)
        for index, row in enumerate(self.records):
            original = self._old_state(index)
            if original is not None:
                self._create_bytes(self.transaction / f"backup-{index:02d}.bin", original)
                match(self.transaction / f"backup-{index:02d}.bin", self.root,
                      row["oldSha256"], row["oldBytes"])
            self.fault("prepare_backup", index)
        # No production target has changed. All originals/absence checks and
        # all twenty-four backup hashes are verified again before publishing intent.
        for index, row in enumerate(self.records):
            self._old_state(index)
            if row["targetExists"]:
                match(self.transaction / f"backup-{index:02d}.bin", self.root,
                      row["oldSha256"], row["oldBytes"])
        self.candidate_check()
        self._atomic_record("intent.json", self._intent())
        self._load_intent()
        self.fault("intent_written")

    def _replace_target(self, index, raw, expected_sha, expected_size, *, restore=False):
        row = self.records[index]
        target = Path(row["target"])
        pending = self.transaction / (f"restore-{index:02d}.pending" if restore else f"commit-{index:02d}.pending")
        if exists(pending):
            if not restore:
                raise Blocked("pending_target_requires_review")
            # An interrupted rollback may reuse only this exact original
            # byte generation. Unknown pending content is never overwritten.
            match(pending, self.root, digest(raw), len(raw))
        else:
            self._create_bytes(pending, raw)
        check_path(target, self.root, missing=expected_sha is None)
        if expected_sha is None:
            if exists(target):
                raise Blocked("concurrent_target_change")
        else:
            match(target, self.root, expected_sha, expected_size)
        check_path(self.transaction, self.root, directory=True)
        if expected_sha is None:
            # The production CLI is Windows-only. Windows rename fails if
            # another writer creates the absent leaf after the last check.
            # Do not use replace for the originally absent source file.
            os.rename(pending, target)
        else:
            os.replace(pending, target)
        if read_bytes(target, self.root) != raw:
            raise Blocked("target_readback_failed")

    def apply(self):
        # Preparation failures never guess a rollback from incomplete backups.
        self.prepare()
        try:
            for index, row in enumerate(self.records):
                self.idle()
                self.candidate_check()
                self._load_intent()
                self.fault("before_commit", index)
                raw = match(Path(row["source"]), self.root, row["newSha256"], row["newBytes"])
                self._old_state(index)
                self._replace_target(index, raw, row["oldSha256"], row["oldBytes"])
                self.fault("after_commit", index)
            self.idle()
            for row in self.records:
                match(Path(row["target"]), self.root, row["newSha256"], row["newBytes"])
            self.fault("before_receipt")
            self.candidate_check()
            self._atomic_record("install-receipt.json", self._receipt())
            self.fault("receipt_written")
            if read_bytes(self.transaction / "install-receipt.json", self.root) != encoded(self._receipt()):
                raise Blocked("receipt_readback_failed")
        except Exception:
            outcome = self.rollback()
            raise Blocked("install_failed_rolled_back" if outcome["status"] == "rolled_back"
                          else "install_failed_recovery_required") from None
        return self._receipt()

    def _revoke_receipt(self):
        receipt = self.transaction / "install-receipt.json"
        archived = self.transaction / "uncommitted-receipt.json"
        if exists(archived) and read_bytes(archived, self.root) != encoded(self._receipt()):
            raise Blocked("unknown_revoked_receipt_preserved")
        if exists(receipt):
            if read_bytes(receipt, self.root) != encoded(self._receipt()):
                raise Blocked("unknown_success_receipt_preserved")
            check_path(archived, self.root, missing=True)
            if exists(archived):
                raise Blocked("receipt_archive_already_exists")
            os.replace(receipt, archived)
            if exists(receipt) or read_bytes(archived, self.root) != encoded(self._receipt()):
                raise Blocked("receipt_revoke_failed")
            self.fault("receipt_revoked")

    def _archive_new_target(self, index):
        """Archive only this generation; one known location at a time.

        A rename interruption is recoverable. Two copies, unknown content or
        links are preserved for review. Never delete the new source bytes.
        """
        row = self.records[index]
        target = Path(row["target"])
        archived = self.transaction / f"added-{index:02d}-{row['newSha256']}.bin"
        check_path(archived, self.root, missing=True)
        if exists(archived):
            match(archived, self.root, row["newSha256"], row["newBytes"])
            if exists(target):
                raise Blocked("added_archive_and_target_conflict")
            return "already_archived"
        if not exists(target):
            return "already_absent"
        match(target, self.root, row["newSha256"], row["newBytes"])
        self.fault("before_archive_added", index)
        check_path(target, self.root)
        check_path(archived, self.root, missing=True)
        if exists(archived):
            raise Blocked("added_archive_concurrent_change")
        match(target, self.root, row["newSha256"], row["newBytes"])
        # Windows rename fails if destination exists; no archive overwrite.
        os.rename(target, archived)
        self.fault("added_archived", index)
        match(archived, self.root, row["newSha256"], row["newBytes"])
        if exists(target):
            raise Blocked("added_target_reappeared")
        return "archived_new_target"

    def rollback(self):
        self._load_intent()
        self.idle()
        # Canonical success is removed before any target is restored. On
        # failure here do not roll back files underneath a success receipt.
        self._revoke_receipt()
        self._archive_interrupted_recovery()
        recovery = self.transaction / "recovery.json"
        if exists(recovery):
            self._validate_recovery(read_bytes(recovery, self.root))
        result = {"schema": "guanlan.usability-recovery.recovery.v1", "package": PACKAGE,
                  "manifestSha256": self.manifest_sha, "status": "recovering", "results": []}
        self._atomic_record("recovery.json", result, replace=exists(recovery))
        errors = 0
        for index in reversed(range(len(self.records))):
            row = self.records[index]
            target = Path(row["target"])
            try:
                self.idle()
                self._load_intent()
                self.fault("before_restore", index)
                check_path(target, self.root, missing=True)
                if row["targetExists"]:
                    original = match(self.transaction / f"backup-{index:02d}.bin", self.root,
                                     row["oldSha256"], row["oldBytes"])
                    if not exists(target):
                        raise Blocked("missing_existing_target_preserved")
                    current = read_bytes(target, self.root)
                    if len(current) == row["oldBytes"] and digest(current) == row["oldSha256"]:
                        state = "already_original"
                    elif len(current) == row["newBytes"] and digest(current) == row["newSha256"]:
                        self._replace_target(index, original, row["newSha256"], row["newBytes"], restore=True)
                        state = "restored_original"
                    else:
                        raise Blocked("unknown_target_preserved")
                else:
                    state = self._archive_new_target(index)
                self.fault("after_restore", index)
            except Exception:
                state = "preserved_requires_review"
                errors += 1
            result["results"].append({"index": index, "state": state})
        result["status"] = "manual_recovery_required" if errors else "rolled_back"
        # If this final record fails, the durable initial "recovering" record
        # remains. No success claim is emitted; a reviewed rollback may retry.
        self._atomic_record("recovery.json", result, replace=True)
        return result

    def _validate_recovery(self, raw):
        document = decode(raw)
        if (not isinstance(document, dict) or set(document) != {
                "schema", "package", "manifestSha256", "status", "results"}
                or document["schema"] != "guanlan.usability-recovery.recovery.v1"
                or document["package"] != PACKAGE or document["manifestSha256"] != self.manifest_sha
                or document["status"] not in {"recovering", "rolled_back", "manual_recovery_required"}
                or type(document["results"]) is not list or raw != encoded(document)):
            raise Blocked("recovery_record_invalid")
        rows = document["results"]
        if document["status"] == "recovering":
            if rows:
                raise Blocked("recovery_record_invalid")
            return document
        if len(rows) != len(self.records):
            raise Blocked("recovery_record_invalid")
        errors = 0
        for row, index in zip(rows, reversed(range(len(self.records)))):
            states = ({"already_original", "restored_original"} if self.records[index]["targetExists"]
                      else {"already_absent", "archived_new_target", "already_archived"})
            states.add("preserved_requires_review")
            if (type(row) is not dict or set(row) != {"index", "state"}
                    or type(row["index"]) is not int or row["index"] != index
                    or row["state"] not in states):
                raise Blocked("recovery_record_invalid")
            errors += row["state"] == "preserved_requires_review"
        if (document["status"] == "manual_recovery_required") != bool(errors):
            raise Blocked("recovery_record_invalid")
        return document

    def _archive_interrupted_recovery(self):
        pending = self.transaction / "recovery.json.pending"
        if not exists(pending):
            return
        raw = read_bytes(pending, self.root)
        self._validate_recovery(raw)
        # This record is not promoted to success. Archive its exact bytes,
        # then independently inspect every original/new target below.
        archived = self.transaction / ("interrupted-recovery-" + digest(raw) + ".json")
        check_path(archived, self.root, missing=True)
        if exists(archived):
            if read_bytes(archived, self.root) != raw:
                raise Blocked("interrupted_recovery_archive_changed")
            match(pending, self.root, digest(raw), len(raw))
            pending.unlink()
        else:
            os.replace(pending, archived)
        if exists(pending) or read_bytes(archived, self.root) != raw:
            raise Blocked("interrupted_recovery_archive_failed")


def production_bundle(*, check_source_freeze=True):
    raw = read_bytes(MANIFEST, ROOT)
    if digest(raw) != MANIFEST_SHA:
        raise Blocked("manifest_changed")
    document = decode(raw)
    if (not isinstance(document, dict)
            or set(document) != {"schema", "targetCount", "existingTargetCount", "newTargetCount",
                                 "sourceCount", "runtimeTargetCount", "packageFullName", "packageLocation",
                                 "sourceFreezeSha256", "files", "protectedFiles"}
            or document.get("schema") != "guanlan.usability-recovery-targets.readonly.v1"
            or document.get("targetCount") != 33
            or document.get("existingTargetCount") != 24
            or document.get("newTargetCount") != 9
            or document.get("sourceCount") != 25
            or document.get("runtimeTargetCount") != 8
            or document.get("packageFullName") != PACKAGE_FULL_NAME
            or canonical(document.get("packageLocation", "")) != canonical(PACKAGE_LOCATION)
            or document.get("sourceFreezeSha256") != SOURCE_FREEZE_SHA):
        raise Blocked("manifest_scope_changed")
    if check_source_freeze and digest(read_bytes(SOURCE_FREEZE, ROOT)) != SOURCE_FREEZE_SHA:
        raise Blocked("source_freeze_changed")
    rows, protected = document.get("files"), document.get("protectedFiles")
    if (type(rows) is not list or len(rows) != 33 or len(EXPECTED_PAIRS) != 33
            or type(protected) is not list or len(protected) != 8):
        raise Blocked("manifest_scope_changed")
    def valid_hash(value):
        return type(value) is str and len(value) == 64 and all(c in "0123456789ABCDEF" for c in value)
    for index, (row, (source, target)) in enumerate(zip(rows, EXPECTED_PAIRS)):
        if (type(row) is not dict or set(row) != {
                "kind", "source", "target", "targetExists", "oldSha256", "newSha256", "oldBytes", "newBytes"}
                or canonical(row["source"]) != canonical(source)
                or canonical(row["target"]) != canonical(target)
                or row["kind"] != ("source" if index < 25 else "artifact")
                or type(row["targetExists"]) is not bool or row["targetExists"] != (index not in NEW_INDICES)
                or type(row["newBytes"]) is not int or not 0 < row["newBytes"] <= MAX_FILE
                or not valid_hash(row["newSha256"])):
            raise Blocked("manifest_target_changed")
        if row["targetExists"]:
            if (type(row["oldBytes"]) is not int or not 0 < row["oldBytes"] <= MAX_FILE
                    or not valid_hash(row["oldSha256"])):
                raise Blocked("manifest_target_changed")
        elif row["oldBytes"] is not None or row["oldSha256"] is not None:
            raise Blocked("manifest_target_changed")
    for row, expected in zip(protected, PROTECTED_PATHS):
        if (type(row) is not dict or set(row) != {"path", "sha256", "bytes"}
                or canonical(row["path"]) != canonical(expected)
                or type(row["bytes"]) is not int or not 0 < row["bytes"] <= MAX_FILE
                or not valid_hash(row["sha256"])):
            raise Blocked("protected_scope_changed")
    return rows, protected


def verify_protected(protected):
    for row in protected:
        match(Path(row["path"]), ROOT, row["sha256"], row["bytes"])
    for path in ABSENT_APPX_PATHS:
        check_path(path, ROOT, missing=True)
        if exists(path):
            raise Blocked("appx_standalone_xbf_layout_changed")


def production_records():
    return production_bundle()[0]


def windows_idle_probe():
    """Read-only current-user inspection; inaccessible or unknown writers BLOCK.

    Does not elevate, stop, wait for, disable, trigger, or modify any process/task.
    Console window creation is explicitly disabled.
    """
    if os.name != "nt" or canonical(sys.executable) != canonical(ROOT / "guanlan/runtime/python/python.exe"):
        raise Blocked("production_runtime_mismatch")
    # Only this exact running installer and its hidden inspection child are
    # excluded. A shell launching this script can remain a blocker until it
    # exits normally; arbitrary ancestor chains are NOT waived.
    script = r"""
$ErrorActionPreference='Stop'
$root='E:\观澜指数估值软件'
$selfId=SELF_ID
$expectedExe='E:\观澜指数估值软件\guanlan\runtime\python\python.exe'
$expectedScript='E:\观澜指数估值软件\开发工作区\交付验收\20261003-可用性修复发布\install_chart_release.py'
$rows=@(Get-CimInstance Win32_Process)
$self=@($rows|Where-Object {$_.ProcessId -eq $selfId})
if($self.Count -ne 1 -or $self[0].ExecutablePath -ne $expectedExe -or -not $self[0].CommandLine.Contains($expectedScript)){throw 'installer_identity_unverified'}
foreach($p in $rows){
 if($p.ProcessId -eq $selfId -or $p.ProcessId -eq $PID){continue}
 if($p.Name -eq 'GuanlanDesktop.exe'){throw 'application_active'}
 if(($p.ExecutablePath -and $p.ExecutablePath.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)) -or ($p.CommandLine -and $p.CommandLine.IndexOf($root,[StringComparison]::OrdinalIgnoreCase) -ge 0)){throw 'project_process_active'}
 if($p.Name -match '^(pythonw?|powershell|pwsh|cmd|wscript|cscript|dotnet|MSBuild)\.exe$'){
  if(-not $p.ExecutablePath -or -not $p.CommandLine){throw 'writer_uninspectable'}
 }
}
$package=@(Get-AppxPackage -Name 'EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9')
$packageLocation='E:\观澜指数估值软件\商业版终端\desktop\GuanlanDesktop\bin\x64\Release\net10.0-windows10.0.26100.0\win-x64\AppX'
if($package.Count -ne 1 -or $package[0].PackageFullName -ne 'EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9_1.0.0.0_x64__zc8fxv884wdx6' -or $package[0].InstallLocation -ne $packageLocation -or -not $package[0].IsDevelopmentMode -or [int]$package[0].SignatureKind -ne 0 -or [int]$package[0].Status -ne 0){throw 'registered_package_unverified'}
if((Test-Path -LiteralPath ($packageLocation+'\AppxSignature.p7x')) -or (Test-Path -LiteralPath ($packageLocation+'\AppxBlockMap.xml'))){throw 'signed_or_blockmapped_package'}
$tasks=@(Get-ScheduledTask|Where-Object {
 if($_.TaskName -like '观澜*'){return $true}
 foreach($a in @($_.Actions)){
  foreach($value in @($a.Execute,$a.Arguments,$a.WorkingDirectory)){
   if($value -and ([string]$value).IndexOf($root,[StringComparison]::OrdinalIgnoreCase) -ge 0){return $true}
  }
 }
 return $false
})
$names=@('观澜-分阶段监测扩展-v1','观澜-收盘后指数监测更新-v1','观澜-每日交易日历同步-v1','观澜-沪深300成分名单日更-v1','观澜-沪深300权重检查-v1','观澜-首批五监测验收审计-v1')
if($tasks.Count -lt 6){throw 'tasks_unavailable'}
foreach($name in $names){if(@($tasks|Where-Object {$_.TaskName -eq $name}).Count -ne 1){throw 'expected_task_missing'}}
$now=Get-Date
foreach($task in $tasks){
 if([string]$task.State -notin @('Ready','Disabled')){throw 'task_not_idle'}
 $info=$task|Get-ScheduledTaskInfo
 if([string]$task.State -eq 'Ready'){
  if($info.NextRunTime -isnot [DateTime] -or $info.NextRunTime -le $now.AddMinutes(10)){throw 'task_due_or_schedule_unknown'}
 }
}
@{status='idle';taskCount=$tasks.Count}|ConvertTo-Json -Compress
""".replace("SELF_ID", str(os.getpid()))
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=30, creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        if result.returncode != 0 or len(result.stdout) > 2048:
            raise Blocked("writer_or_task_idle_unverified")
        verdict = decode(result.stdout.strip())
        if verdict.get("status") != "idle" or verdict.get("taskCount", 0) < 6:
            raise Blocked("writer_or_task_idle_unverified")
        database = check_path(ROOT / "guanlan/data/guanlan_mvp.db", ROOT)
        for suffix in ("-wal", "-shm", "-journal"):
            if exists(Path(str(database) + suffix)):
                raise Blocked("database_sidefile_present")
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            connection.execute("PRAGMA query_only=ON")
            if connection.execute("SELECT COUNT(*) FROM daily_update_locks").fetchone()[0] != 0:
                raise Blocked("database_lease_present")
        finally:
            connection.close()
        for suffix in ("-wal", "-shm", "-journal"):
            if exists(Path(str(database) + suffix)):
                raise Blocked("database_sidefile_present")
    except Blocked:
        raise
    except Exception:
        raise Blocked("idle_inspection_unavailable") from None


def match_frozen_input(path, sha, size):
    """Large, already hash/size-pinned build inputs have a separate bound.

    Does not loosen the 64 KiB limit for manifests, intents or recovery JSON.
    """
    if type(size) is not int or not 0 < size <= MAX_FILE:
        raise Blocked("frozen_input_size_invalid")
    path = check_path(path, SOURCE_ROOT)
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    check_path(path, SOURCE_ROOT)
    if len(raw) != size or digest(raw) != sha:
        raise Blocked("generation_changed")
    return raw


def verify_candidate():
    """Revalidate the complete build generation, not just the copied files."""
    raw = match(SOURCE_FREEZE, ROOT, SOURCE_FREEZE_SHA, 28818)
    freeze = decode(raw)
    if (freeze.get("task") != "USABILITY-1003"
            or len(freeze.get("inputs", [])) != 182
            or len(freeze.get("outputs", [])) != 5
            or freeze.get("productionInstalled") is not False):
        raise Blocked("candidate_freeze_invalid")
    for row in freeze["inputs"] + freeze["outputs"]:
        path = SOURCE_ROOT / row["path"]
        check_path(path, SOURCE_ROOT)
        match_frozen_input(path, row["sha256"], row["bytes"])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fixed UI/chart release candidate; default read-only preview.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--rollback", action="store_true")
    parser.add_argument("--authorize")
    options = parser.parse_args(argv)
    if (options.apply or options.rollback) and options.authorize != AUTHORIZATION:
        raise Blocked("explicit_generation_authorization_required")
    if canonical(__file__) != canonical(STAGE / "install_chart_release.py"):
        raise Blocked("installer_location_mismatch")
    records, protected = production_bundle(check_source_freeze=not options.rollback)
    if not options.rollback:
        verify_candidate()
    def guarded_idle():
        windows_idle_probe()
        verify_protected(protected)
    installer = Installer(ROOT, STAGE, records, MANIFEST_SHA, idle=guarded_idle,
                          candidate_check=verify_candidate)
    verify_protected(protected)
    if not options.apply and not options.rollback:
        verdict = installer.preview()
        verdict["protectedFileCount"] = len(protected)
        verdict["registeredPackageChecked"] = False
        return verdict
    # Actual release approval and same-generation independent sign-off are
    # human gates. This label is not a licence or permission escalation.
    windows_idle_probe()
    with deployment_lock(STAGE):
        return installer.rollback() if options.rollback else installer.apply()


if __name__ == "__main__":
    try:
        output = main()
    except Exception as error:
        # Never print source commands, paths, provider content or raw errors.
        code = str(error) if type(error) is Blocked else "release_operation_failed"
        print(json.dumps({"status": "BLOCK", "code": code, "installationComplete": False,
                          "recoveryMayBeRequired": True}))
        raise SystemExit(1)
    # An output failure after a durable success receipt must not roll back.
    print(json.dumps(output, ensure_ascii=True))
