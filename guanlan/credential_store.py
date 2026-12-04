"""Current-user DPAPI storage for the locally provisioned Tushare credential.

The vault contains DPAPI ciphertext only.  A missing or malformed vault returns
``None`` so callers remain fail-closed and cannot reach the external provider.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Final, Optional


ROOT: Final = Path(__file__).resolve().parent
DEFAULT_TUSHARE_VAULT: Final = ROOT / "runtime" / "credentials" / "tushare-token.dpapi.json"
_VAULT_SCHEMA: Final = "guanlan.tushare-token.dpapi.v1"
_MAX_VAULT_BYTES: Final = 64 * 1024
_CRYPTPROTECT_UI_FORBIDDEN: Final = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _crypt_protect(plaintext: bytes) -> bytes:
    if os.name != "nt":
        raise OSError("windows_dpapi_required")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    backing = ctypes.create_string_buffer(plaintext)
    source = _DataBlob(len(plaintext), ctypes.cast(backing, ctypes.POINTER(ctypes.c_byte)))
    protected = _DataBlob()
    if not crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(protected)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(protected.pbData, protected.cbData)
    finally:
        kernel32.LocalFree(protected.pbData)


def _crypt_unprotect(ciphertext: bytes) -> bytes:
    if os.name != "nt":
        raise OSError("windows_dpapi_required")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    backing = ctypes.create_string_buffer(ciphertext)
    source = _DataBlob(len(ciphertext), ctypes.cast(backing, ctypes.POINTER(ctypes.c_byte)))
    plaintext = _DataBlob()
    if not crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(plaintext)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(plaintext.pbData, plaintext.cbData)
    finally:
        kernel32.LocalFree(plaintext.pbData)


def _validate_token(token: str) -> str:
    normalized = token.strip()
    if not normalized or len(normalized) > 512 or any(character.isspace() or ord(character) < 0x20 for character in normalized):
        raise ValueError("invalid_tushare_token")
    return normalized


def store_tushare_token(token: str, vault_path: Path = DEFAULT_TUSHARE_VAULT, *, replace: bool = False) -> None:
    """Encrypt and atomically store a current-user token without silent overwrite."""
    normalized = _validate_token(token)
    vault = Path(vault_path)
    if vault.exists() and not replace:
        raise FileExistsError("credential_already_provisioned")
    if vault.is_symlink() or vault.parent.is_symlink():
        raise OSError("credential_vault_reparse_point")
    encrypted = _crypt_protect(normalized.encode("utf-8"))
    payload = json.dumps({"schema": _VAULT_SCHEMA, "ciphertext": base64.b64encode(encrypted).decode("ascii")}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    vault.parent.mkdir(parents=True, exist_ok=True)
    temporary = vault.with_name(f".{vault.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if vault.exists() and not replace:
            raise FileExistsError("credential_already_provisioned")
        os.replace(temporary, vault)
    finally:
        if temporary.exists():
            temporary.unlink()


def load_tushare_token(vault_path: Path = DEFAULT_TUSHARE_VAULT) -> Optional[str]:
    """Return a decrypted current-user credential with no environment fallback or logging."""
    vault = Path(vault_path)
    try:
        if vault.is_symlink() or vault.parent.is_symlink():
            return None
        document_bytes = vault.read_bytes()
        if not 0 < len(document_bytes) <= _MAX_VAULT_BYTES:
            return None
        document = json.loads(document_bytes.decode("utf-8"))
        if not isinstance(document, dict) or set(document) != {"schema", "ciphertext"} or document.get("schema") != _VAULT_SCHEMA:
            return None
        ciphertext = document.get("ciphertext")
        if not isinstance(ciphertext, str):
            return None
        return _validate_token(_crypt_unprotect(base64.b64decode(ciphertext, validate=True)).decode("utf-8"))
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError, base64.binascii.Error):
        return None
