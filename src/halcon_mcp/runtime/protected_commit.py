"""Windows 本地事务文件发布：版本核对与替换共享同一文件系统事务。"""
from __future__ import annotations

import ctypes
import hashlib
import os
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.convert_process import OfficialProcessError
from halcon_mcp.security.paths import validate_child_path


def check_interrupt(deadline: float, signal: Any = None) -> None:
    if signal is not None and signal.is_set():
        raise OfficialProcessError("cancelled")
    if time.monotonic() >= deadline:
        raise OfficialProcessError("timeout")


def publish(candidate: Path, target: Path, expected_sha256: str, candidate_sha256: str,
            *, deadline: float, signal: Any = None) -> dict[str, Any]:
    """事务内交接原件、核对两份内容，再一次性提交；平台不支持时保守拒绝。"""
    if os.name != "nt":
        raise OfficialProcessError("capability_unavailable")
    import msvcrt

    check_interrupt(deadline, signal)
    for path in (candidate, target):
        validate_child_path((Path(path.anchor),), path)
    ktm = ctypes.WinDLL("KtmW32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ktm.CreateTransaction.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPWSTR]
    ktm.CreateTransaction.restype = wintypes.HANDLE
    for name in ("CommitTransaction", "RollbackTransaction"):
        getattr(ktm, name).argtypes = [wintypes.HANDLE]
        getattr(ktm, name).restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.MoveFileTransactedW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE]
    kernel.MoveFileTransactedW.restype = wintypes.BOOL
    kernel.CreateFileTransactedW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                            wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p]
    kernel.CreateFileTransactedW.restype = wintypes.HANDLE
    transaction = ktm.CreateTransaction(None, None, 0, 0, 0,
                                         max(1, int((deadline - time.monotonic()) * 1000)), None)
    if transaction == wintypes.HANDLE(-1).value:
        raise OfficialProcessError("capability_unavailable")
    committed = False
    backup = candidate.parent / (candidate.name + ".original-protected")

    def checked(value: Any) -> None:
        if not value:
            code = ctypes.get_last_error()
            if code in (50, 6700, 6704, 6805):
                raise OfficialProcessError("capability_unavailable")
            if code in (6800, 6801):
                raise OfficialProcessError("file_changed")
            raise ctypes.WinError(code)

    def digest(path: Path) -> str:
        handle = kernel.CreateFileTransactedW(str(path), 0x80000000, 7, None, 3, 0,
                                              None, transaction, None, None)
        if handle == wintypes.HANDLE(-1).value:
            checked(False)
        try:
            fd = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(handle)
            raise
        with os.fdopen(fd, "rb") as stream:
            if stream.seek(0, os.SEEK_END) > 4 * 1024 * 1024:
                raise OfficialProcessError("file_changed")
            stream.seek(0)
            return hashlib.file_digest(stream, "sha256").hexdigest()

    try:
        checked(kernel.MoveFileTransactedW(str(target), str(backup), None, None, 0, transaction))
        if digest(backup) != expected_sha256 or digest(candidate) != candidate_sha256:
            raise OfficialProcessError("file_changed")
        checked(kernel.MoveFileTransactedW(str(candidate), str(target), None, None, 0, transaction))
        check_interrupt(deadline, signal)
        checked(ktm.CommitTransaction(transaction))
        committed = True
        return {"method": "windows_file_transaction", "version_checked_in_transaction": True}
    finally:
        if not committed:
            ktm.RollbackTransaction(transaction)
        kernel.CloseHandle(transaction)
