"""#58 实测的 Windows Job 转换进程边界；输出丢弃，回执只含退出状态。"""
from __future__ import annotations

import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, cast


class OfficialProcessError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _JobLimits(ctypes.Structure):
    _fields_ = [("user_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
                ("max_working_set", ctypes.c_size_t), ("active_limit", wintypes.DWORD),
                ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", _JobLimits), ("io_counters", ctypes.c_ulonglong * 6),
                ("memory_limits", ctypes.c_size_t * 4)]


class _Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_longlong * 4), ("page_faults", wintypes.DWORD),
                ("total", wintypes.DWORD), ("active", wintypes.DWORD),
                ("terminated", wintypes.DWORD)]


class _ThreadEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                ("tid", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("base_priority", wintypes.LONG), ("delta_priority", wintypes.LONG),
                ("flags", wintypes.DWORD)]


def _checked(value: Any) -> Any:
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def _kernel() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, result in (
        ("CreateJobObjectW", [ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
        ("SetInformationJobObject", [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
        ("QueryInformationJobObject", [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p], wintypes.BOOL),
        ("AssignProcessToJobObject", [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
        ("TerminateJobObject", [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
        ("CreateToolhelp32Snapshot", [wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE),
        ("Thread32First", [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)], wintypes.BOOL),
        ("Thread32Next", [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)], wintypes.BOOL),
        ("OpenThread", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
        ("GetProcessIdOfThread", [wintypes.HANDLE], wintypes.DWORD),
        ("ResumeThread", [wintypes.HANDLE], wintypes.DWORD),
        ("CloseHandle", [wintypes.HANDLE], wintypes.BOOL),
    ):
        getattr(kernel, name).argtypes = args
        getattr(kernel, name).restype = result
    return kernel


def _resume(kernel: Any, proc: subprocess.Popen[bytes]) -> None:
    snapshot = kernel.CreateToolhelp32Snapshot(4, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    threads = []
    try:
        entry = _ThreadEntry()
        entry.size = ctypes.sizeof(entry)
        present = kernel.Thread32First(snapshot, ctypes.byref(entry))
        while present:
            if entry.pid == proc.pid:
                threads.append(entry.tid)
            present = kernel.Thread32Next(snapshot, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(snapshot)
    if len(threads) != 1:
        raise OfficialProcessError("process_identity_unverified")
    thread = _checked(kernel.OpenThread(0x802, False, threads[0]))
    try:
        if kernel.GetProcessIdOfThread(thread) != proc.pid or kernel.ResumeThread(thread) != 1:
            raise OfficialProcessError("process_identity_unverified")
    finally:
        kernel.CloseHandle(thread)


def run_official(args: list[str], *, cwd: Path, env: dict[str, str],
                 deadline: float, cancel_event: Any = None) -> dict[str, Any]:
    """先挂起归属 Job，再启动；退出、超时、取消均回收全部后代。"""
    if os.name != "nt":
        raise OfficialProcessError("capability_unavailable")
    kernel = _kernel()
    job = _checked(kernel.CreateJobObjectW(None, None))
    proc: subprocess.Popen[bytes] | None = None
    assigned = False
    try:
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000
        _checked(kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        proc = subprocess.Popen(args, creationflags=0x4, cwd=cwd, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        _checked(kernel.AssignProcessToJobObject(job, int(cast(Any, proc)._handle)))
        assigned = True
        _resume(kernel, proc)
        info = _Accounting()
        while True:
            _checked(kernel.QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None))
            if not info.active:
                break
            if cancel_event is not None and cancel_event.is_set():
                raise OfficialProcessError("cancelled")
            if time.monotonic() >= deadline:
                raise OfficialProcessError("timeout")
            time.sleep(0.025)
        proc.wait(timeout=5)
        return {"returncode": proc.returncode, "pid": proc.pid,
                "process_tree": {"method": "windows_job", "active_after": int(info.active),
                                 "total_processes": int(info.total)}}
    finally:
        try:
            if assigned:
                _checked(kernel.TerminateJobObject(job, 1))
            elif proc is not None and proc.poll() is None:
                proc.kill()
            if proc is not None:
                proc.wait(timeout=10)
        finally:
            kernel.CloseHandle(job)
