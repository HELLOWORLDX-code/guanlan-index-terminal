"""One fixed code target; default read-only. Never renews or repairs a cache.

Rollback is only before source transaction activity. Forward-only activity is
latched in the install journal; downgrade needs a separately reviewed migration.
The isolated Installer constructor is a test seam, not a production root option.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import uuid

ROOT = Path(r"E:\观澜指数估值软件")
STAGE = ROOT / "开发工作区/交付验收/20261004-目录工具最小发布"
SOURCE_CARD = ROOT / "开发工作区/交付验收/20261003-目录源双文件恢复"
SOURCE_FREEZE_SHA = "3CFE9F5864AD58C1FDAD09DCA678F77920D9F76D14B141C71ADDD8CC71FE8434"
CANDIDATE = SOURCE_CARD / "candidate/refresh_desktop_catalog_snapshot.py"
OLD = (13653, "880B451908BAAEA829246E5F9C7E55FF05B016123E8EBEC6A0F12725893D355E")
NEW = (31364, "29701C397BE670CD71507035F5745C16F721EBDDEF7F556341099E551BAA2922")
PACKAGE = "guanlan-catalog-tool-20261004-v1"
AUTHORIZATION = PACKAGE + ":" + NEW[1]
# This candidate has no cross-process maintained-window admission. An operator
# tag plus idle observations cannot grant it. All production write CLI modes
# fail before locks, probes, backups or target writes; fixture APIs are offline.
PRODUCTION_WRITES_ADMITTED = False
BASELINE = ((68501, "50A0C15A2876A29D6290E70CD1C2F91D63338C43B785645436F42A91F4EBD01E"),
            (265, "D8DD60D7B3ED6F217B51720E79E3BFD88605F88D83CFEF457DBCD7C063077BED"),
            (137, "8D29920FFC17D1819D662CB2DA1CBBACB4EF56476C8E6C668ADAFFC2732096AE"))
LIMIT = 256 * 1024


class Blocked(RuntimeError):
    pass


def sha(raw):
    return hashlib.sha256(raw).hexdigest().upper()


def canonical(path):
    raw = os.fspath(path)
    if not raw or "\0" in raw or raw.startswith(("\\\\", "//")) or ":" in os.path.splitdrive(raw)[1]:
        raise Blocked("path_invalid")
    return Path(os.path.abspath(raw))


def safe(path, root, *, missing=False, directory=False):
    path, root = canonical(path), canonical(root)
    if path != root and root not in path.parents:
        raise Blocked("path_outside_scope")
    for current in (path, *path.parents):
        try:
            info = current.lstat()
        except FileNotFoundError:
            if current == path and missing:
                continue
            raise Blocked("path_missing") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise Blocked("path_reparse")
        if current == path:
            if directory and not stat.S_ISDIR(info.st_mode):
                raise Blocked("path_type")
            if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise Blocked("path_type")
        elif not stat.S_ISDIR(info.st_mode):
            raise Blocked("path_parent_type")
    return path


def read(path, root, limit=LIMIT):
    safe(path, root)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            raise Blocked("file_bounds")
        raw = stream.read(limit + 1)
    safe(path, root)
    if len(raw) != info.st_size or len(raw) > limit:
        raise Blocked("file_changed")
    return raw


def matched(path, root, identity):
    raw = read(path, root, max(LIMIT, identity[0]))
    if (len(raw), sha(raw)) != tuple(identity):
        raise Blocked("file_generation_changed")
    return raw


def encode(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def decode(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise Blocked("journal_duplicate_key")
            result[key] = value
        return result
    try:
        value = json.loads(raw.decode("ascii"), object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(Blocked("journal_constant")))
    except (ValueError, UnicodeError, RecursionError):
        raise Blocked("journal_invalid") from None
    if not isinstance(value, dict) or encode(value) != raw:
        raise Blocked("journal_noncanonical")
    return value


def exists(path):
    return os.path.lexists(path)


def publish(path, raw, root, *, immutable, expected=None):
    """Complete same-directory temp, fsync, then known replace or NT no-replace."""
    if os.name != "nt":
        raise Blocked("windows_required")
    safe(path, root, missing=True)
    if immutable and exists(path):
        if read(path, root) == raw:
            return
        raise Blocked("immutable_conflict")
    if not immutable and (expected is None or read(path, root) != expected):
        raise Blocked("mutable_generation_changed")
    descriptor, name = tempfile.mkstemp(prefix=".catalog-install-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if read(temporary, root) != raw:
            raise Blocked("temporary_readback_failed")
        safe(path, root, missing=True)
        if immutable:
            try:
                os.rename(temporary, path)
            except FileExistsError:
                if read(path, root) != raw:
                    raise Blocked("immutable_conflict") from None
        else:
            if read(path, root) != expected:
                raise Blocked("mutable_generation_changed")
            os.replace(temporary, path)
        if read(path, root) != raw:
            raise Blocked("publish_readback_failed")
    finally:
        if exists(temporary):
            temporary.unlink()


@contextmanager
def install_lock(stage):
    if os.name != "nt":
        raise Blocked("windows_required")
    import msvcrt
    safe(stage, stage, directory=True)
    path = stage / "catalog-tool-install.lock"
    safe(path, stage, missing=True)
    if not exists(path):
        try:
            with path.open("xb") as stream:
                stream.write(b"\0")
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
    safe(path, stage)
    with path.open("r+b", buffering=0) as stream:
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Blocked("installer_busy") from None
        try:
            if stream.read(2) != b"\0":
                raise Blocked("install_lock_invalid")
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


class Installer:
    def __init__(self, root, stage, candidate, old, new, baseline, *, idle, candidate_check, fault=None):
        self.root, self.stage, self.candidate = canonical(root), canonical(stage), canonical(candidate)
        self.old, self.new, self.baseline = tuple(old), tuple(new), tuple(tuple(x) for x in baseline)
        self.target = self.root / "guanlan/tools/refresh_desktop_catalog_snapshot.py"
        self.configuration = self.root / "商业版终端/desktop/GuanlanDesktop/Configuration"
        self.source_paths = (self.configuration / "catalog_snapshot/catalog.snapshot.json",
                             self.configuration / "catalog_snapshot/snapshot-manifest.json",
                             self.configuration / "local-snapshot-trust-anchor.json")
        self.source_intent = self.configuration / ".catalog-source-refresh.intent.json"
        self.source_lock = self.configuration / ".catalog-source-refresh.lock"
        self.transaction = self.stage / "transaction-catalog-tool-v1"
        self.backup = self.transaction / "old-tool.py.backup"
        self.journal = self.transaction / "install-intent.json"
        self.receipt = self.transaction / "install-receipt.json"
        self.idle, self.candidate_check = idle, candidate_check
        self.fault = fault or (lambda event: None)

    def _shape(self, generation, state, closed=False, reason="none"):
        return {"schema": "guanlan.catalog-tool-install.v1", "package": PACKAGE,
                "generation": generation, "state": state, "rollbackClosed": closed, "closeReason": reason,
                "targetPath": str(self.target), "old": list(self.old), "new": list(self.new),
                "baseline": [list(x) for x in self.baseline]}

    def _load(self):
        raw = read(self.journal, self.root, 64 * 1024)
        value = decode(raw)
        generation, state = value.get("generation"), value.get("state")
        closed, reason = value.get("rollbackClosed"), value.get("closeReason")
        if (type(generation) is not str or not re.fullmatch(r"[a-f0-9]{32}", generation)
                or state not in {"prepared", "installed", "rolled_back"} or type(closed) is not bool
                or reason not in {"none", "source_activity_observed", "explicit_source_execution"}
                or closed != (reason != "none")
                or value != self._shape(generation, state, closed, reason)):
            raise Blocked("install_journal_scope_changed")
        matched(self.backup, self.root, self.old)
        return value, raw

    def _set(self, document, **changes):
        previous, raw = self._load()
        if previous != document:
            raise Blocked("install_journal_changed")
        desired = dict(document, **changes)
        if previous["rollbackClosed"] and not desired["rollbackClosed"]:
            raise Blocked("rollback_window_cannot_reopen")
        publish(self.journal, encode(desired), self.root, immutable=False, expected=raw)
        if self._load()[0] != desired:
            raise Blocked("journal_readback_failed")
        return desired

    def _source_unchanged(self):
        if exists(self.source_intent) or exists(self.source_lock):
            raise Blocked("source_activity_blocks_downgrade")
        for path, identity in zip(self.source_paths, self.baseline):
            matched(path, self.root, identity)

    def _before_downgrade(self, document):
        if document["rollbackClosed"]:
            raise Blocked("rollback_window_closed")
        try:
            self._source_unchanged()
        except (Blocked, OSError):
            self._set(document, rollbackClosed=True, closeReason="source_activity_observed")
            raise Blocked("source_activity_blocks_downgrade") from None

    def _known_target(self):
        raw = read(self.target, self.root)
        identity = (len(raw), sha(raw))
        if identity not in {self.old, self.new}:
            raise Blocked("target_unknown_generation")
        return raw, identity

    def preview(self):
        self.candidate_check()
        matched(self.candidate, self.root, self.new)
        matched(self.target, self.root, self.old)
        self._source_unchanged()
        if exists(self.journal):
            raise Blocked("install_transaction_already_exists")
        return {"status": "preview", "targetCount": 1, "idleChecked": False,
                "databaseRead": False, "installationComplete": False, "sourceCacheWritten": False}

    def prepare(self):
        self.idle()
        self.preview()
        safe(self.transaction, self.root, missing=True, directory=True)
        if not exists(self.transaction):
            self.transaction.mkdir()
        old = matched(self.target, self.root, self.old)
        self.fault("before_backup")
        publish(self.backup, old, self.root, immutable=True)
        matched(self.backup, self.root, self.old)
        self.fault("before_intent")
        document = self._shape(uuid.uuid4().hex, "prepared")
        publish(self.journal, encode(document), self.root, immutable=True)
        if self._load()[0] != document:
            raise Blocked("journal_readback_failed")
        self.fault("after_intent")
        return document

    def _receipt_bytes(self, document):
        value = {"schema": "guanlan.catalog-tool-install-receipt.v1", "package": PACKAGE,
                 "generation": document["generation"], "targetCount": 1, "new": list(self.new),
                 "sourceCacheWritten": False, "financialDataWritten": False}
        return encode(value)

    def _install_receipt(self, document):
        publish(self.receipt, self._receipt_bytes(document), self.root, immutable=True)

    def _revoke_receipt(self, document):
        archive = self.transaction / "install-receipt.revoked.json"
        expected = self._receipt_bytes(document)
        if exists(archive) and read(archive, self.root) != expected:
            raise Blocked("revoked_receipt_conflict")
        if not exists(self.receipt):
            return
        if read(self.receipt, self.root) != expected:
            raise Blocked("install_receipt_unknown")
        safe(archive, self.root, missing=True)
        if exists(archive):
            # Two directory entries are not an idempotent single rename. Never
            # unlink canonical evidence after a check (it might now be unknown).
            raise Blocked("revoked_receipt_pair_present")
        if not exists(archive):
            try:
                os.rename(self.receipt, archive)
            except FileExistsError:
                if read(archive, self.root) != expected:
                    raise Blocked("revoked_receipt_conflict") from None
        if exists(self.receipt):
            raise Blocked("revoked_receipt_pair_present")
        if read(archive, self.root) != expected:
            raise Blocked("revoked_receipt_readback_failed")

    def apply(self):
        document = self.prepare()
        try:
            self.idle()
            self.candidate_check()
            self._before_downgrade(document)
            new = matched(self.candidate, self.root, self.new)
            old = matched(self.target, self.root, self.old)
            self.fault("before_target")
            publish(self.target, new, self.root, immutable=False, expected=old)
            self.fault("after_target")
            self.idle()
            matched(self.target, self.root, self.new)
            self._before_downgrade(document)
            self.fault("before_receipt")
            self._install_receipt(document)
            self.fault("after_receipt")
            self._before_downgrade(document)
            document = self._set(document, state="installed")
            self.fault("after_commit")
            matched(self.target, self.root, self.new)
            self._before_downgrade(document)
            return {"status": "installed", "targetCount": 1, "installationComplete": True,
                    "sourceCacheWritten": False, "financialDataWritten": False}
        except Exception:
            # Never downgrade when source activity might have begun. Preserve the
            # prepared journal and new code if compensation is blocked.
            try:
                self.rollback()
            except (Blocked, OSError):
                pass
            raise Blocked("install_failed_recovery_required") from None

    def rollback(self):
        document, _ = self._load()
        self.idle()
        raw, identity = self._known_target()
        self._before_downgrade(document)
        old = matched(self.backup, self.root, self.old)
        self._revoke_receipt(document)
        self.fault("after_receipt_revoke")
        self.fault("before_rollback")
        # Last source/idle observation is immediately before replacing new code.
        self.idle()
        self._before_downgrade(document)
        if identity == self.new:
            publish(self.target, old, self.root, immutable=False, expected=raw)
        self.fault("after_rollback")
        matched(self.target, self.root, self.old)
        document = self._set(document, state="rolled_back")
        return {"status": "rolled_back", "targetCount": 1, "installationComplete": False,
                "sourceCacheWritten": False, "financialDataWritten": False}

    def recover(self):
        # Recovery deliberately does not renew, import or execute the tool.
        return self.rollback()

    def close_rollback_window(self):
        document, _ = self._load()
        self.idle()
        matched(self.target, self.root, self.new)
        if document["state"] != "installed":
            raise Blocked("installation_not_committed")
        if not document["rollbackClosed"]:
            self._set(document, rollbackClosed=True, closeReason="explicit_source_execution")
        return {"status": "forward_only", "sourceExecuted": False, "sourceCacheWritten": False}


def verify_candidate():
    matched(SOURCE_CARD / "CANDIDATE-FREEZE.json", ROOT, (21577, SOURCE_FREEZE_SHA))
    matched(CANDIDATE, ROOT, NEW)


def production_idle():
    # Reuse only the exact already-reviewed read-only probe, not its installer,
    # manifest or production main. Rewrite its fixed self-script identity; all
    # probe I/O remains hidden and read-only. Cannot be used in guarded tests.
    legacy = ROOT / "开发工作区/交付验收/20261003-可用性修复发布/install_chart_release.py"
    raw = read(legacy, ROOT)
    if sha(raw) != "8232B2444BB83A975689E88F9CAA9850C2303D7C6B34D98223E406DAB97BDCCC":
        raise Blocked("idle_probe_generation_changed")
    text = raw.decode("utf-8")
    start, end = text.index("def windows_idle_probe():"), text.index("\ndef match_frozen_input", text.index("def windows_idle_probe():"))
    body = text[start:end]
    original = r"E:\观澜指数估值软件\开发工作区\交付验收\20261003-可用性修复发布\install_chart_release.py"
    if body.count(original) != 1:
        raise Blocked("idle_probe_identity_invalid")
    body = body.replace(original, str(STAGE / "install_catalog_tool.py").replace("/", "\\"))
    import sqlite3
    import subprocess
    scope = {"ROOT": ROOT, "canonical": canonical, "Blocked": Blocked, "decode": lambda x: json.loads(x),
             "check_path": lambda p, r: safe(p, r), "exists": exists, "sys": sys, "os": os,
             "Path": Path, "sqlite3": sqlite3, "subprocess": subprocess}
    exec(compile(body, "<pinned-readonly-idle-probe>", "exec"), scope)
    try:
        scope["windows_idle_probe"]()
    except Exception:
        raise Blocked("production_idle_unverified") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group()
    for action in ("apply", "rollback", "recover", "close-rollback-window"):
        choices.add_argument("--" + action, action="store_true")
    parser.add_argument("--authorize")
    options = parser.parse_args(argv)
    writing = any((options.apply, options.rollback, options.recover, options.close_rollback_window))
    if writing and options.authorize != AUTHORIZATION:
        raise Blocked("explicit_generation_authorization_required")
    if writing and not PRODUCTION_WRITES_ADMITTED:
        raise Blocked("release_maintenance_admission_pending")
    if canonical(__file__) != canonical(STAGE / "install_catalog_tool.py"):
        raise Blocked("installer_location_mismatch")
    if canonical(sys.executable) != canonical(ROOT / "guanlan/runtime/python/python.exe"):
        raise Blocked("production_runtime_mismatch")
    installer = Installer(ROOT, STAGE, CANDIDATE, OLD, NEW, BASELINE,
                          idle=production_idle, candidate_check=verify_candidate)
    if not writing:
        return installer.preview()
    # Tag is an operator acknowledgement, never a grant of authority/sign-off.
    production_idle()
    with install_lock(STAGE):
        if options.apply:
            return installer.apply()
        if options.close_rollback_window:
            return installer.close_rollback_window()
        return installer.recover() if options.recover else installer.rollback()


if __name__ == "__main__":
    try:
        result = main()
    except Exception as error:
        result = {"status": "BLOCK", "code": str(error) if type(error) is Blocked else "install_operation_failed",
                  "installationComplete": False}
    print(json.dumps(result, ensure_ascii=True))
    raise SystemExit(1 if result["status"] == "BLOCK" else 0)
