"""Accidental-I/O guard for TRUSTED CPython tests, NOT a malicious-code sandbox.

Use an isolated interpreter (-I -B). Install before importing project/tests.
Only this run's unique temporary directory is writable. Child Python commands
are explicitly bootstrapped again; Python audit hooks do not inherit by magic.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sqlite3
import stat
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, unquote, urlsplit
import uuid


SCHEMA = "guanlan.trusted-offline-guard.v1"
SELF = Path(__file__).resolve()
ORIGINAL_POPEN = subprocess.Popen
ORIGINAL_SQLITE_CONNECT = sqlite3.connect
ORIGINAL_SQLITE_CONNECTION = sqlite3.Connection
ORIGINAL_WINDLL = getattr(ctypes, "WinDLL", None)
NATIVE_MOVE = None
NATIVE_MEMORY = {}
if os.name == "nt":
    kernel = ORIGINAL_WINDLL("kernel32", use_last_error=True)
    crypt = ORIGINAL_WINDLL("crypt32", use_last_error=True)
    NATIVE_MOVE = kernel.MoveFileExW
    NATIVE_MOVE.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
    NATIVE_MOVE.restype = ctypes.c_int
    NATIVE_MEMORY = {"CryptProtectData": crypt.CryptProtectData,
                     "CryptUnprotectData": crypt.CryptUnprotectData, "LocalFree": kernel.LocalFree}


class GuardViolation(PermissionError):
    """Fixed error code only; never includes SQL, command text, or env values."""


def canonical(path):
    value = os.fsdecode(os.fspath(path))
    if not value or "\x00" in value or value.startswith(("\\\\", "//")):
        raise GuardViolation("guard_nonlocal_or_device_path")
    drive, tail = os.path.splitdrive(value)
    if ":" in tail:
        raise GuardViolation("guard_alternate_stream_path")
    result = Path(os.path.abspath(value))
    for ancestor in (result, *result.parents):
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise GuardViolation("guard_reparse_path")
    return result


def inside(path, root):
    try:
        return os.path.commonpath((os.path.normcase(str(path)), os.path.normcase(str(root)))) == os.path.normcase(str(root))
    except ValueError:
        return False


def safe_environment(temp_root, supplied=None):
    # Do not copy all caller values or preserve data-source credentials/proxies.
    source = os.environ if supplied is None else supplied
    result = {key: source[key] for key in ("SystemRoot", "SYSTEMROOT", "WINDIR") if key in source}
    system_root = result.get("SystemRoot", result.get("SYSTEMROOT", result.get("WINDIR", "C:\\Windows")))
    result.update(PATH=str(Path(sys.executable).parent) + os.pathsep + str(Path(system_root) / "System32"),
                  TEMP=str(temp_root / "tmp"), TMP=str(temp_root / "tmp"),
                  APPDATA=str(temp_root / "profile" / "Roaming"),
                  LOCALAPPDATA=str(temp_root / "profile" / "Local"), USERPROFILE=str(temp_root / "profile"),
                  PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", NO_PROXY="*")
    return result


class Guard:
    def __init__(self, project_root, temp_root, read_only_databases=(), denied_read_roots=()):
        self.project_root = canonical(project_root)
        self.temp_root = canonical(temp_root)
        if not self.temp_root.name.startswith("guanlan-offline-") or inside(self.temp_root, self.project_root):
            raise GuardViolation("guard_invalid_temp_root")
        self.read_only_databases = {os.path.normcase(str(canonical(path))) for path in read_only_databases}
        self.local = threading.local()
        self.children = []
        self.denials = 0
        self.log_fd = os.open(self.temp_root / ("violations-" + str(os.getpid()) + ".jsonl"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.denied_roots = [self.project_root / "runtime" / "credentials", *(Path(path) for path in denied_read_roots)]
        for key in ("APPDATA", "LOCALAPPDATA", "USERPROFILE"):
            base = os.environ.get(key)
            if base:
                for suffix in ("Microsoft/Credentials", "Microsoft/Vault", ".ssh", ".aws", ".azure"):
                    self.denied_roots.append(Path(base) / suffix)
        self.script_hash = hashlib.sha256(SELF.read_bytes()).hexdigest()

    def deny(self, code, event, path=None):
        self.denials += 1
        if self.denials <= 1000:
            record = {"code": code, "event": event}
            if path is not None:
                record["path"] = str(path)[:600]
            os.write(self.log_fd, (json.dumps(record, ensure_ascii=True) + "\n").encode("ascii"))
        raise GuardViolation(code)

    def path(self, value, *, write=False, event="path", dir_fd=None):
        if isinstance(value, int):
            # Existing stdio/pipe/file descriptors are part of the trusted
            # launcher boundary. New path opens remain audited. No fd imports.
            if event == "open":
                return None
            self.deny("guard_unresolved_descriptor_mutation", event)
        if dir_fd not in (None, -1):
            self.deny("guard_relative_descriptor_path", event)
        if os.fsdecode(os.fspath(value)).lower() in {os.devnull.lower(), "nul"}:
            if event == "open":
                return None
            self.deny("guard_device_mutation", event)
        try:
            path = canonical(value)
        except (GuardViolation, ValueError, TypeError, OSError):
            self.deny("guard_invalid_or_reparse_path", event)
        if write and path.exists() and path.is_file() and path.stat().st_nlink > 1:
            self.deny("guard_hardlink_write", event, path)
        if inside(path, self.temp_root):
            return path
        if write:
            self.deny("guard_write_outside_run_temp", event, path)
        lower = path.name.lower()
        if (any(inside(path, root) for root in self.denied_roots)
                or ".dpapi." in lower or lower in {".env", ".netrc", "_netrc", "credentials", "credentials.json", "secrets.json"}
                or lower.startswith(".env.") or lower.endswith((".pfx", ".p12", ".key", ".pem"))
                or (path.suffix.lower() not in {".py", ".pyc", ".pyd"}
                    and re.search(r"token|credential|secret|password|passwd|api[_-]?key", lower))):
            self.deny("guard_credential_read", event, path)
        return path

    def database(self, database, *, uri=None):
        if database == ":memory:":
            return False
        if not isinstance(database, (str, bytes, os.PathLike)):
            self.deny("guard_database_path_invalid", "sqlite3.connect")
        name = os.fsdecode(os.fspath(database))
        if not name or "\x00" in name:
            self.deny("guard_database_path_invalid", "sqlite3.connect")
        mode = None
        if name.startswith("file:"):
            parsed = urlsplit(name)
            if parsed.netloc:
                self.deny("guard_database_nonlocal_uri", "sqlite3.connect")
            options = parse_qs(parsed.query, keep_blank_values=True)
            if any(len(values) != 1 for values in options.values()) or set(options) - {"mode", "cache", "immutable"}:
                self.deny("guard_database_uri_options", "sqlite3.connect")
            mode = options.get("mode", [None])[0]
            name = unquote(parsed.path)
            if os.name == "nt" and re.match(r"^/[A-Za-z]:/", name):
                name = name[1:]
            if uri is False:
                self.deny("guard_database_uri_flag_required", "sqlite3.connect")
        path = self.path(name, event="sqlite3.connect")
        if path is not None and inside(path, self.temp_root):
            self.path(path, write=True, event="sqlite3.connect")
            return False
        if (path is None or mode != "ro" or uri is False
                or os.path.normcase(str(path)) not in self.read_only_databases):
            self.deny("guard_database_external_write_or_unlisted", "sqlite3.connect", path)
        return True

    def entry_path(self, value, *, event, dir_fd=None):
        # unlink/rename modify this local directory entry, not its referent.
        # Check every parent, but do not follow a leaf link used by a fixture.
        if dir_fd not in (None, -1) or isinstance(value, int):
            self.deny("guard_relative_descriptor_path", event)
        raw = os.fsdecode(os.fspath(value))
        if not raw or "\x00" in raw or raw.startswith(("\\\\", "//")) or ":" in os.path.splitdrive(raw)[1]:
            self.deny("guard_entry_path_invalid", event)
        lexical = Path(os.path.abspath(raw))
        try:
            parent = canonical(lexical.parent)
        except (GuardViolation, OSError, ValueError):
            self.deny("guard_entry_parent_reparse", event)
        result = parent / lexical.name
        if not inside(result, self.temp_root) or result == self.temp_root:
            self.deny("guard_write_outside_run_temp", event, result)
        return result

    def authorize_sql(self, action, first, second, database, trigger):
        if action == sqlite3.SQLITE_ATTACH:
            # ATTACH/VACUUM INTO can otherwise write outside the initial DB.
            try:
                if first is None:
                    self.deny("guard_sqlite_unresolved_attach", "sqlite3.attach")
                if first != ":memory:":
                    self.path(first, write=True, event="sqlite3.attach")
            except GuardViolation:
                return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_PRAGMA and first.lower() in {"temp_store_directory", "data_store_directory"}:
            try:
                self.deny("guard_sqlite_directory_pragma", "sqlite3.pragma")
            except GuardViolation:
                return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and str(second or first).lower() == "load_extension":
            try:
                self.deny("guard_native_extension", "sqlite3.function")
            except GuardViolation:
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def audit(self, event, args):
        if event == "guanlan.offline.guard.probe":
            self.local.probe = True
        elif event == "open":
            mode, flags = args[1], args[2]
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            self.path(args[0], write=writing, event=event)
        elif event in {"os.remove", "os.rmdir"}:
            self.entry_path(args[0], event=event, dir_fd=args[1])
        elif event in {"os.mkdir", "os.chmod", "os.chown", "os.utime"}:
            positions = {"os.mkdir": 2, "os.remove": 1, "os.rmdir": 1, "os.chmod": 2, "os.chown": 3, "os.utime": 3}
            index = positions[event]
            self.path(args[0], write=True, event=event, dir_fd=args[index] if len(args) > index else None)
        elif event == "os.rename":
            self.entry_path(args[0], event=event, dir_fd=args[2])
            self.entry_path(args[1], event=event, dir_fd=args[3])
        elif event in {"os.truncate", "os.chflags", "os.setxattr", "os.removexattr"}:
            self.path(args[0], write=True, event=event)
        elif event in {"shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.copytree"}:
            self.path(args[0], event=event)
            self.path(args[1], write=True, event=event)
        elif event == "shutil.rmtree":
            self.entry_path(args[0], event=event, dir_fd=args[1])
        elif event in {"os.listdir", "os.scandir", "os.chdir"}:
            if args and args[0] is not None and not isinstance(args[0], int):
                self.path(args[0], event=event)
        elif event in {"os.link", "os.symlink"}:
            if event == "os.link":
                source = self.path(args[0], write=True, event=event, dir_fd=args[2])
                target = self.entry_path(args[1], event=event, dir_fd=args[3])
            else:
                target = self.entry_path(args[1], event=event, dir_fd=args[2])
                source_value = Path(args[0]) if Path(args[0]).is_absolute() else target.parent / args[0]
                source = self.path(source_value, event=event)
            if source is None or not inside(source, self.temp_root) or target.exists():
                self.deny("guard_link_scope", event)
        elif event == "_winapi.CreateJunction":
            self.deny("guard_native_junction", event)
        elif event == "sqlite3.connect":
            if not getattr(self.local, "initializing_guarded_connection", False):
                self.deny("guard_unwrapped_sqlite_connection", event)
            self.database(args[0])
        elif event in {"sqlite3.enable_load_extension", "sqlite3.load_extension", "mmap.__new__"}:
            self.deny("guard_native_extension_or_mmap", event)
        elif event.startswith(("socket.", "http.client.", "urllib.", "ftplib.", "smtplib.", "imaplib.", "poplib.")):
            self.deny("guard_network", event)
        elif event.startswith("winreg."):
            self.deny("guard_registry", event)
        elif event.startswith("ctypes.") and event in {"ctypes.dlopen", "ctypes.dlsym", "ctypes.dlsym/handle", "ctypes.call_function", "ctypes.PyObj_FromPtr"}:
            self.deny("guard_native_call", event)
        elif event in {"subprocess.Popen", "_winapi.CreateProcess", "_posixsubprocess.fork_exec"}:
            if not getattr(self.local, "launching_guarded_child", False):
                self.deny("guard_unwrapped_process", event)
        elif event in {"_winapi.CreatePipe", "_winapi.CreateNamedPipe"}:
            if not getattr(self.local, "launching_guarded_child", False):
                self.deny("guard_unwrapped_pipe", event)
        elif event == "_winapi.CreateFile":
            if (getattr(self.local, "launching_guarded_child", False)
                    and str(args[0]).lower().startswith("\\\\.\\pipe\\")):
                return
            writing = bool(args[1] & (0x40000000 | 0x10000000 | 0x2 | 0x4 | 0x10000 | 0x40000 | 0x80000)) or args[3] != 3
            self.path(args[0], write=writing, event=event)
        elif event in {"os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty", "os.startfile", "os.startfile/2", "webbrowser.open", "_winapi.OpenProcess"}:
            self.deny("guard_external_process", event)
        elif event == "os.kill":
            if args[0] not in {child.pid for child in self.children}:
                self.deny("guard_unowned_process", event)
        elif event == "_winapi.TerminateProcess":
            if int(args[0]) not in {int(child._handle) for child in self.children if hasattr(child, "_handle")}:
                self.deny("guard_unowned_process", event)

    def install(self):
        sys.addaudithook(self.audit)
        sys.audit("guanlan.offline.guard.probe")
        if not getattr(self.local, "probe", False):
            raise GuardViolation("guard_not_installed")
        env = safe_environment(self.temp_root)
        os.environ.clear()
        os.environ.update(env)
        tempfile.tempdir = str(self.temp_root / "tmp")
        guard = self

        class GuardedConnection(ORIGINAL_SQLITE_CONNECTION):
            def __init__(self, database, *args, **kwargs):
                uri = kwargs.get("uri", args[6] if len(args) > 6 else False)
                readonly = guard.database(database, uri=uri)
                guard.local.initializing_guarded_connection = True
                try:
                    super().__init__(database, *args, **kwargs)
                finally:
                    guard.local.initializing_guarded_connection = False
                self._guard_external_readonly = readonly
                self._guard_custom_authorizer = None
                ORIGINAL_SQLITE_CONNECTION.set_authorizer(self, self._guard_authorize)
                if readonly:
                    self.execute("PRAGMA query_only=ON")

            def _guard_authorize(self, *arguments):
                if self._guard_external_readonly:
                    action, first, second = arguments[:3]
                    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                               sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}
                    if action == sqlite3.SQLITE_PRAGMA:
                        pragma = str(first).lower()
                        read_pragmas = {"table_info", "table_xinfo", "index_info", "index_xinfo", "index_list", "foreign_key_list",
                                        "database_list", "schema_version", "user_version", "page_count", "freelist_count", "encoding",
                                        "compile_options", "integrity_check", "quick_check"}
                        permitted = ((pragma == "query_only" and (second is None or str(second).lower() in {"1", "on"}))
                                     or (pragma in read_pragmas and (second is None or pragma in {"table_info", "table_xinfo", "index_info", "index_xinfo", "index_list", "foreign_key_list"})))
                    else:
                        permitted = action in allowed
                    if not permitted:
                        try:
                            guard.deny("guard_readonly_database_mutation", "sqlite3.authorizer")
                        except GuardViolation:
                            return sqlite3.SQLITE_DENY
                decision = guard.authorize_sql(*arguments)
                if decision != sqlite3.SQLITE_OK or self._guard_custom_authorizer is None:
                    return decision
                return self._guard_custom_authorizer(*arguments)

            def set_authorizer(self, callback):
                # Tests may add/remove their own authorizer, never this guard.
                self._guard_custom_authorizer = callback
                ORIGINAL_SQLITE_CONNECTION.set_authorizer(self, self._guard_authorize)

        def connect(database, *args, **kwargs):
            guard.database(database, uri=kwargs.get("uri", args[6] if len(args) > 6 else False))
            if len(args) > 4:
                factory = args[4]
            else:
                factory = kwargs.setdefault("factory", GuardedConnection)
            if not isinstance(factory, type) or not issubclass(factory, GuardedConnection):
                guard.deny("guard_sqlite_factory", "sqlite3.connect")
            return ORIGINAL_SQLITE_CONNECT(database, *args, **kwargs)

        sqlite3.connect = connect
        sqlite3.Connection = GuardedConnection
        import _sqlite3
        _sqlite3.connect = connect
        _sqlite3.Connection = GuardedConnection

        class MoveFile:
            def __call__(self, source, target, flags):
                guard.path(source, write=True, event="native.MoveFileExW")
                guard.path(target, write=True, event="native.MoveFileExW")
                if type(flags) is not int or flags != 0x9 or NATIVE_MOVE is None:
                    guard.deny("guard_native_move_flags", "native.MoveFileExW")
                return NATIVE_MOVE(source, target, flags)

        class MemoryFunction:
            def __init__(self, name):
                object.__setattr__(self, "name", name)

            def __setattr__(self, key, value):
                if key not in {"argtypes", "restype"}:
                    guard.deny("guard_native_function_attribute", "native.memory")
                setattr(NATIVE_MEMORY[self.name], key, value)

            def __call__(self, *arguments):
                if self.name == "LocalFree":
                    valid = len(arguments) == 1
                else:
                    valid = (len(arguments) == 7 and arguments[1:5] == (None, None, None, None)
                             and arguments[5] == 1)
                if not valid or self.name not in NATIVE_MEMORY:
                    guard.deny("guard_native_memory_arguments", "native.memory")
                return NATIVE_MEMORY[self.name](*arguments)

        class NativeLibrary:
            def __init__(self, members):
                self.members = members

            def __getattr__(self, name):
                if name not in self.members:
                    guard.deny("guard_native_symbol", "native.symbol")
                return self.members[name]

        kernel_proxy = NativeLibrary({"MoveFileExW": MoveFile(), "LocalFree": MemoryFunction("LocalFree")})
        crypt_proxy = NativeLibrary({name: MemoryFunction(name) for name in ("CryptProtectData", "CryptUnprotectData")})

        def windll(name, *args, **kwargs):
            if os.fspath(name).lower() in {"kernel32", "kernel32.dll"}:
                return kernel_proxy
            if os.fspath(name).lower() in {"crypt32", "crypt32.dll"}:
                return crypt_proxy
            guard.deny("guard_native_library", "ctypes.WinDLL")

        if ORIGINAL_WINDLL is not None:
            ctypes.WinDLL = windll

        class GuardedPopen(ORIGINAL_POPEN):
            def __init__(self, args, *positional, **kwargs):
                if positional or kwargs.get("shell") or kwargs.get("executable") is not None or kwargs.get("pass_fds"):
                    guard.deny("guard_process_options", "subprocess.Popen")
                if not isinstance(args, (list, tuple)) or not args:
                    guard.deny("guard_process_argv", "subprocess.Popen")
                if canonical(args[0]) != canonical(sys.executable):
                    guard.deny("guard_nonpython_process", "subprocess.Popen")
                original = [os.fsdecode(os.fspath(arg)) for arg in args[1:]]
                while original and original[0] in {"-I", "-E", "-B", "-s", "-S", "-u"}:
                    original.pop(0)
                if not original or (original[0].startswith("-") and original[0] not in {"-c", "-m"}):
                    guard.deny("guard_python_command", "subprocess.Popen")
                if original[0] in {"-c", "-m"} and len(original) < 2:
                    guard.deny("guard_python_command", "subprocess.Popen")
                if original[0] == "-m" and original[1] != "unittest":
                    guard.deny("guard_python_module", "subprocess.Popen")
                cwd = canonical(kwargs.get("cwd") or Path.cwd())
                if not inside(cwd, guard.temp_root):
                    guard.deny("guard_child_cwd_outside_temp", "subprocess.Popen", cwd)
                if original[0] not in {"-c", "-m"}:
                    original[0] = str(guard.path(original[0], event="python_script"))
                nonce = uuid.uuid4().hex
                launch = guard.temp_root / ("child-" + nonce + ".json")
                payload = {"schema": SCHEMA, "runnerSha256": guard.script_hash,
                           "projectRoot": str(guard.project_root), "tempRoot": str(guard.temp_root),
                           "readOnlyDatabases": sorted(guard.read_only_databases), "argv": original,
                           "deniedReadRoots": sorted(set(str(path) for path in guard.denied_roots)),
                           "nonce": nonce}
                launch.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
                kwargs["cwd"] = str(cwd)
                kwargs["env"] = safe_environment(guard.temp_root, kwargs.get("env"))
                kwargs["close_fds"] = True
                if os.name == "nt":
                    flags = kwargs.get("creationflags", 0)
                    if type(flags) is not int or flags & (0x8 | 0x10 | 0x1000000):
                        guard.deny("guard_conflicting_process_flags", "subprocess.Popen")
                    kwargs["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
                guard.local.launching_guarded_child = True
                try:
                    super().__init__([sys.executable, "-I", "-B", "-S", str(SELF), "--child", str(launch)], **kwargs)
                finally:
                    guard.local.launching_guarded_child = False
                self.guard_nonce = nonce
                guard.children.append(self)

        subprocess.Popen = GuardedPopen

    def finish(self):
        errors = []
        for child in self.children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
                errors.append("guard_child_still_running")
            if not (self.temp_root / ("started-" + child.guard_nonce + ".json")).is_file():
                errors.append("guard_child_bootstrap_missing")
        # A parent test can ignore this child's exit code. Persist cleanup/
        # bootstrap failures in the shared fixed-code log as well as returning
        # them, so the outermost runner cannot turn them into a false PASS.
        for code in sorted(set(errors)):
            try:
                self.deny(code, "guard.finish")
            except GuardViolation:
                pass
        if any(path.stat().st_size for path in self.temp_root.glob("violations-*.jsonl")):
            errors.append("guard_denied_io_recorded")
        return sorted(set(errors))


def child_main(path):
    launch = canonical(path)
    if not re.fullmatch(r"child-[a-f0-9]{32}\.json", launch.name):
        raise GuardViolation("guard_child_envelope_path")
    document = json.loads(launch.read_text(encoding="utf-8"))
    if document.get("schema") != SCHEMA or document.get("runnerSha256") != hashlib.sha256(SELF.read_bytes()).hexdigest():
        raise GuardViolation("guard_child_envelope_identity")
    if canonical(document["tempRoot"]) != launch.parent or document["nonce"] != launch.stem[6:]:
        raise GuardViolation("guard_child_envelope_scope")
    guard = Guard(document["projectRoot"], document["tempRoot"], document["readOnlyDatabases"], document["deniedReadRoots"])
    guard.install()
    (guard.temp_root / ("started-" + document["nonce"] + ".json")).write_text(json.dumps({"schema": SCHEMA, "runnerSha256": guard.script_hash}), encoding="utf-8")
    arguments = document["argv"]
    # Match isolated Python script semantics: do not add project/test paths.
    code = 0
    try:
        if arguments[0] == "-c":
            sys.argv = ["-c", *arguments[2:]]
            exec(compile(arguments[1], "<guarded-child-command>", "exec"), {"__name__": "__main__"})
        elif arguments[0] == "-m":
            sys.argv = [arguments[1], *arguments[2:]]
            runpy.run_module(arguments[1], run_name="__main__", alter_sys=True)
        else:
            sys.argv = arguments
            runpy.run_path(arguments[0], run_name="__main__")
    except SystemExit as outcome:
        code = outcome.code if isinstance(outcome.code, int) else (0 if outcome.code is None else 1)
    finally:
        if guard.finish():
            code = 1
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description="Trusted offline tests with accidental-I/O guard; not an adversarial sandbox.")
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--test-directory", type=Path)
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--temp-parent", type=Path)
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if options.child:
        return child_main(options.child)
    if options.project_root is None:
        parser.error("--project-root is required")
    project = canonical(options.project_root)
    tests = canonical(options.test_directory or project / "tests")
    if not project.is_dir() or not tests.is_dir() or not re.fullmatch(r"test_[A-Za-z0-9_*?.-]+\.py", options.pattern):
        raise GuardViolation("guard_test_selection_invalid")
    parent = canonical(options.temp_parent or tempfile.gettempdir())
    if inside(parent, project) or not parent.is_dir():
        raise GuardViolation("guard_temp_parent_invalid")
    run_root = Path(tempfile.mkdtemp(prefix="guanlan-offline-", dir=parent))
    for subdirectory in ("tmp", "work", "profile/Local", "profile/Roaming"):
        (run_root / subdirectory).mkdir(parents=True, exist_ok=True)
    guard = Guard(project, run_root, [project / "data" / "guanlan_mvp.db"])
    guard.install()
    os.chdir(run_root / "work")
    sys.path.insert(0, str(project))
    sys.path.insert(0, str(tests))
    suite = unittest.defaultTestLoader.discover(str(tests), pattern=options.pattern)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    errors = guard.finish()
    if result.testsRun == 0:
        errors.append("guard_no_tests_collected")
    passed = result.wasSuccessful() and not errors
    summary = {"schema": SCHEMA, "status": "PASS" if passed else "BLOCK", "testsRun": result.testsRun,
               "failures": len(result.failures), "errors": len(result.errors), "guardErrors": errors,
               "runTempDirectory": str(run_root), "runnerSha256": guard.script_hash,
               "boundary": "trusted_test_accidental_io_not_malicious_code_sandbox"}
    (run_root / "result.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True))
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except GuardViolation:
        print(json.dumps({"schema": SCHEMA, "status": "BLOCK", "guardErrors": ["guard_bootstrap_or_uncaught_violation"]}))
        raise SystemExit(1)
