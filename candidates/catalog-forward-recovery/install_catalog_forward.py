"""Fixed one-code-target forward recovery; production writes remain unadmitted.

Never executes the source tool, modifies caches or downgrades new to old.
The constructor is an isolated test seam, not an arbitrary production CLI root.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid

ROOT = Path(r"E:\观澜指数估值软件")
STAGE = ROOT / "开发工作区/交付验收/20261004-目录工具前进恢复"
PRIMITIVES = ROOT / "开发工作区/交付验收/20261004-目录工具最小发布/install_catalog_tool.py"
PRIMITIVES_PIN = (20366, "755E94E4BE2E45461180766CE7B50A8788009FF1F2AF6367C0B6525E9155115E")
SOURCE_CARD = ROOT / "开发工作区/交付验收/20261003-目录源双文件恢复"
CANDIDATE = SOURCE_CARD / "candidate/refresh_desktop_catalog_snapshot.py"
OLD = (13653, "880B451908BAAEA829246E5F9C7E55FF05B016123E8EBEC6A0F12725893D355E")
NEW = (31364, "29701C397BE670CD71507035F5745C16F721EBDDEF7F556341099E551BAA2922")
BASELINE = ((68501, "50A0C15A2876A29D6290E70CD1C2F91D63338C43B785645436F42A91F4EBD01E"),
            (265, "D8DD60D7B3ED6F217B51720E79E3BFD88605F88D83CFEF457DBCD7C063077BED"),
            (137, "8D29920FFC17D1819D662CB2DA1CBBACB4EF56476C8E6C668ADAFFC2732096AE"))
PACKAGE = "guanlan-catalog-tool-forward-20261004-v2"
AUTHORIZATION = PACKAGE + ":" + NEW[1]


def _primitives():
    # Load only an exact sealed local module. Its main/Installer is never used.
    for path in (PRIMITIVES, *PRIMITIVES.parents):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise RuntimeError("trusted_primitive_reparse")
        if path == PRIMITIVES and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise RuntimeError("trusted_primitive_type")
        if path != PRIMITIVES and not stat.S_ISDIR(info.st_mode):
            raise RuntimeError("trusted_primitive_parent_type")
    with PRIMITIVES.open("rb") as stream:
        raw = stream.read(PRIMITIVES_PIN[0] + 1)
    if (len(raw), hashlib.sha256(raw).hexdigest().upper()) != PRIMITIVES_PIN:
        raise RuntimeError("trusted_primitive_changed")
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("catalog_pinned_primitives", loader=None))
    exec(compile(raw, str(PRIMITIVES), "exec"), module.__dict__)
    return module


_LIB = _primitives()
Blocked = _LIB.Blocked
canonical, safe, read, matched = _LIB.canonical, _LIB.safe, _LIB.read, _LIB.matched
encode, decode, exists, publish, install_lock = _LIB.encode, _LIB.decode, _LIB.exists, _LIB.publish, _LIB.install_lock


class ForwardInstaller:
    def __init__(self, root, stage, candidate, old, new, baseline, *, idle, candidate_check, fault=None):
        self.root, self.stage, self.candidate = canonical(root), canonical(stage), canonical(candidate)
        self.old, self.new = tuple(old), tuple(new)
        self.baseline = tuple(tuple(item) for item in baseline)
        self.target = self.root / "guanlan/tools/refresh_desktop_catalog_snapshot.py"
        config = self.root / "商业版终端/desktop/GuanlanDesktop/Configuration"
        self.source_paths = (config / "catalog_snapshot/catalog.snapshot.json",
                             config / "catalog_snapshot/snapshot-manifest.json", config / "local-snapshot-trust-anchor.json")
        self.source_markers = (config / ".catalog-source-refresh.lock", config / ".catalog-source-refresh.intent.json")
        self.transaction = self.stage / "transaction-catalog-forward-v2"
        self.backup = self.transaction / "old-tool.py.backup"
        self.payload = self.transaction / "new-tool.py.payload"
        self.journal = self.transaction / "install-intent.json"
        self.receipt = self.transaction / "install-receipt.json"
        self.idle, self.candidate_check = idle, candidate_check
        self.fault = fault or (lambda event: None)

    def _shape(self, generation, state):
        return {"schema": "guanlan.catalog-tool-forward.v2", "package": PACKAGE,
                "generation": generation, "state": state, "recovery": "forward_only",
                "targetPath": str(self.target), "old": list(self.old), "new": list(self.new),
                "baseline": [list(item) for item in self.baseline]}

    def _load(self):
        raw = read(self.journal, self.root, 64 * 1024)
        value = decode(raw)
        generation, state = value.get("generation"), value.get("state")
        if (type(generation) is not str or not re.fullmatch(r"[a-f0-9]{32}", generation)
                or state not in {"prepared", "installed"} or value != self._shape(generation, state)):
            raise Blocked("forward_journal_scope_changed")
        return value, raw

    def _source_unchanged(self):
        if any(exists(path) for path in self.source_markers):
            raise Blocked("source_activity_before_upgrade")
        for path, identity in zip(self.source_paths, self.baseline):
            matched(path, self.root, identity)

    def _known_target(self):
        raw = read(self.target, self.root)
        identity = (len(raw), _LIB.sha(raw))
        if identity not in {self.old, self.new}:
            raise Blocked("target_unknown_generation")
        return raw, identity

    def _receipt_bytes(self, document):
        return encode({"schema": "guanlan.catalog-tool-forward-receipt.v2", "package": PACKAGE,
                       "generation": document["generation"], "targetCount": 1, "new": list(self.new),
                       "recovery": "forward_only", "writeScope": "installer_only",
                       "sourceCacheWritten": False, "financialDataWritten": False})

    def _receipt_preflight(self, document):
        if exists(self.receipt) and read(self.receipt, self.root) != self._receipt_bytes(document):
            raise Blocked("forward_receipt_unknown")

    def preview(self):
        self.candidate_check()
        matched(self.candidate, self.root, self.new)
        matched(self.target, self.root, self.old)
        self._source_unchanged()
        if exists(self.journal) or exists(self.receipt):
            raise Blocked("forward_transaction_already_exists")
        return {"status": "preview", "targetCount": 1, "recovery": "forward_only",
                "idleChecked": False, "installationComplete": False, "databaseRead": False,
                "sourceCacheWritten": False, "financialDataWritten": False}

    def prepare(self):
        self.idle()
        self.preview()
        old = matched(self.target, self.root, self.old)
        new = matched(self.candidate, self.root, self.new)
        safe(self.transaction, self.root, missing=True, directory=True)
        if not exists(self.transaction):
            self.transaction.mkdir()
        self.fault("before_backup")
        publish(self.backup, old, self.root, immutable=True)
        matched(self.backup, self.root, self.old)
        self.fault("after_backup")
        publish(self.payload, new, self.root, immutable=True)
        matched(self.payload, self.root, self.new)
        self.fault("after_payload")
        self.idle()
        self._source_unchanged()
        matched(self.target, self.root, self.old)
        self.fault("before_intent")
        document = self._shape(uuid.uuid4().hex, "prepared")
        publish(self.journal, encode(document), self.root, immutable=True)
        if self._load()[0] != document:
            raise Blocked("forward_intent_readback_failed")
        self.fault("after_intent")
        return document

    def _advance(self):
        document, original = self._load()
        self.idle()
        raw, identity = self._known_target()
        self._receipt_preflight(document)
        if document["state"] == "installed" and identity != self.new:
            raise Blocked("committed_target_regressed")
        if identity == self.old:
            if exists(self.receipt):
                raise Blocked("receipted_target_regressed")
            matched(self.backup, self.root, self.old)
            new = matched(self.payload, self.root, self.new)
            self._source_unchanged()
            self.idle()
            self._source_unchanged()
            if self._load() != (document, original):
                raise Blocked("forward_intent_changed")
            self.fault("before_target")
            publish(self.target, new, self.root, immutable=False, expected=raw)
            self.fault("after_target")
        # Known-new recovery never reads the candidate, backup, payload or source
        # baseline. It also never executes source code or deletes evidence.
        matched(self.target, self.root, self.new)
        self.fault("before_receipt")
        publish(self.receipt, self._receipt_bytes(document), self.root, immutable=True)
        self.fault("after_receipt")
        matched(self.target, self.root, self.new)
        current, current_raw = self._load()
        if current != document:
            raise Blocked("forward_intent_changed")
        if document["state"] != "installed":
            self.fault("before_commit")
            publish(self.journal, encode(self._shape(document["generation"], "installed")), self.root,
                    immutable=False, expected=current_raw)
            self.fault("after_commit")
        committed, _ = self._load()
        if committed != self._shape(document["generation"], "installed"):
            raise Blocked("forward_commit_readback_failed")
        matched(self.target, self.root, self.new)
        if read(self.receipt, self.root) != self._receipt_bytes(committed):
            raise Blocked("forward_receipt_readback_failed")
        return {"status": "installed", "targetCount": 1, "installationComplete": True,
                "recovery": "forward_only", "sourceCacheWritten": False, "financialDataWritten": False}

    def apply(self):
        self.prepare()
        return self._advance()

    def recover(self):
        return self._advance()


def verify_candidate():
    matched(SOURCE_CARD / "CANDIDATE-FREEZE.json", ROOT,
            (21577, "3CFE9F5864AD58C1FDAD09DCA678F77920D9F76D14B141C71ADDD8CC71FE8434"))
    matched(CANDIDATE, ROOT, NEW)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true")
    actions.add_argument("--recover", action="store_true")
    parser.add_argument("--authorize")
    options = parser.parse_args(argv)
    if options.apply or options.recover:
        if options.authorize != AUTHORIZATION:
            raise Blocked("explicit_generation_authorization_required")
        # No boolean toggle: production admission requires a new approved card.
        raise Blocked("release_authorization_and_governance_pending")
    if canonical(__file__) != canonical(STAGE / "install_catalog_forward.py"):
        raise Blocked("installer_location_mismatch")
    if canonical(sys.executable) != canonical(ROOT / "guanlan/runtime/python/python.exe"):
        raise Blocked("production_runtime_mismatch")
    tool = ForwardInstaller(ROOT, STAGE, CANDIDATE, OLD, NEW, BASELINE,
                            idle=lambda: (_ for _ in ()).throw(Blocked("production_idle_unadmitted")),
                            candidate_check=verify_candidate)
    return tool.preview()


if __name__ == "__main__":
    try:
        result = main()
    except Exception as error:
        result = {"status": "BLOCK", "code": str(error) if type(error) is Blocked else "forward_operation_failed",
                  "installationComplete": False}
    print(json.dumps(result, ensure_ascii=True))
    raise SystemExit(1 if result["status"] == "BLOCK" else 0)
