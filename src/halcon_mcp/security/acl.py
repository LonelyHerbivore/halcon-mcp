"""Windows ACL 探针（M0 最小实现）。

设计意图（见 docs/installer-security.md）：
- 程序 / 运行时 / 配置 / 索引：普通用户只读，不可修改。
- users 根目录：允许各用户创建自己的 SID 子目录，但不能浏览或修改他人的。
- 私有运行目录：仅其所有者可读写。

本模块只做**只读评估与试验性写入**，绝不修改系统现有目录的 ACL。
真实双账户验证尚未进行，不得据此宣称多用户安全已通过。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass
from pathlib import Path

# ---- 常用 SID ----
SID_EVERYONE = "S-1-1-0"
SID_AUTHENTICATED_USERS = "S-1-5-11"
SID_BUILTIN_USERS = "S-1-5-32-545"
SID_CREATOR_OWNER = "S-1-3-0"

# ---- 访问权限位（winnt.h） ----
FILE_GENERIC_READ = 0x00120089
FILE_GENERIC_WRITE = 0x00120116
FILE_GENERIC_EXECUTE = 0x001200A0
FILE_ALL_ACCESS = 0x001F01FF

_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class TRUSTEE_W(ctypes.Structure):
    _fields_ = [
        ("pMultipleTrustee", ctypes.c_void_p),
        ("MultipleTrusteeOperation", wt.DWORD),
        ("TrusteeForm", wt.DWORD),
        ("TrusteeType", wt.DWORD),
        ("ptstrName", wt.LPWSTR),
    ]


class ACL(ctypes.Structure):
    _fields_ = [
        ("AclRevision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("AclSize", wt.WORD),
        ("AceCount", wt.WORD),
        ("Sbz2", wt.WORD),
    ]


TRUSTEE_IS_SID = 0
TRUSTEE_IS_UNKNOWN = 0
SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x00000004
NO_INHERITANCE = 0

_advapi32.GetNamedSecurityInfoW.argtypes = [
    wt.LPWSTR,
    ctypes.c_int,
    wt.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.POINTER(ACL)),
    ctypes.POINTER(ctypes.POINTER(ACL)),
    ctypes.POINTER(ctypes.c_void_p),
]
_advapi32.GetNamedSecurityInfoW.restype = wt.DWORD
_advapi32.GetEffectiveRightsFromAclW.argtypes = [
    ctypes.POINTER(ACL),
    ctypes.POINTER(TRUSTEE_W),
    ctypes.POINTER(wt.DWORD),
]
_advapi32.GetEffectiveRightsFromAclW.restype = wt.DWORD
_advapi32.ConvertStringSidToSidW.argtypes = [wt.LPWSTR, ctypes.POINTER(ctypes.c_void_p)]
_advapi32.ConvertStringSidToSidW.restype = wt.BOOL
_advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
_advapi32.ConvertSidToStringSidW.restype = wt.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.GetCurrentProcess.restype = wt.HANDLE
_advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
_advapi32.OpenProcessToken.restype = wt.BOOL
_advapi32.GetTokenInformation.argtypes = [
    wt.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
]
_advapi32.GetTokenInformation.restype = wt.BOOL
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL

TOKEN_QUERY = 0x0008
TokenUser = 1


def _raise_last_error(action: str) -> None:
    err = ctypes.get_last_error()
    raise OSError(err, f"{action} failed: {ctypes.FormatError(err)}")


def sid_to_string(sid_ptr: ctypes.c_void_p) -> str:
    out = wt.LPWSTR()
    if not _advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(out)):
        _raise_last_error("ConvertSidToStringSidW")
    try:
        return out.value or ""
    finally:
        _kernel32.LocalFree(ctypes.cast(out, ctypes.c_void_p))


def current_user_sid() -> str:
    """返回当前进程令牌的用户 SID（不依赖 SYSTEM 账户或目录名）。"""
    token = wt.HANDLE()
    if not _advapi32.OpenProcessToken(
        _kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
    ):
        _raise_last_error("OpenProcessToken")
    try:
        size = wt.DWORD(0)
        _advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not _advapi32.GetTokenInformation(
            token, TokenUser, buf, size.value, ctypes.byref(size)
        ):
            _raise_last_error("GetTokenInformation")
        user_sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        return sid_to_string(user_sid_ptr)
    finally:
        _kernel32.CloseHandle(token)


@dataclass(frozen=True)
class EffectiveRights:
    """`GetEffectiveRightsFromAclW` 的评估结果。"""

    sid: str
    mask: int
    can_read: bool
    can_write: bool
    can_execute: bool

    @property
    def can_full_control(self) -> bool:
        return (self.mask & FILE_ALL_ACCESS) == FILE_ALL_ACCESS


def effective_rights(path: Path, sid: str) -> EffectiveRights:
    """用 Windows API 评估 `sid` 在 `path` 的 DACL 上的有效权限。

    注意：该 API 不考虑令牌的启用组、受限 SID 与 Mandatory Integrity Level，
    因此只是**近似**评估，不能替代真实双账户登录测试。
    """
    psid = ctypes.c_void_p()
    if not _advapi32.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
        _raise_last_error(f"ConvertStringSidToSidW({sid})")

    dacl = ctypes.POINTER(ACL)()
    sd = ctypes.c_void_p()
    try:
        rc = _advapi32.GetNamedSecurityInfoW(
            str(path),
            SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION,
            None,
            None,
            ctypes.byref(dacl),
            None,
            ctypes.byref(sd),
        )
        if rc != 0 or not dacl:
            raise OSError(rc, f"GetNamedSecurityInfoW({path}) failed")

        trustee = TRUSTEE_W(None, NO_INHERITANCE, TRUSTEE_IS_SID, TRUSTEE_IS_UNKNOWN, None)
        trustee.ptstrName = ctypes.cast(psid, wt.LPWSTR)
        mask = wt.DWORD(0)
        rc = _advapi32.GetEffectiveRightsFromAclW(dacl, ctypes.byref(trustee), ctypes.byref(mask))
        if rc != 0:
            raise OSError(rc, f"GetEffectiveRightsFromAclW({path}, {sid}) failed")
    finally:
        if sd:
            _kernel32.LocalFree(sd)
        if psid:
            _kernel32.LocalFree(psid)

    value = mask.value
    return EffectiveRights(
        sid=sid,
        mask=value,
        can_read=(value & FILE_GENERIC_READ) == FILE_GENERIC_READ,
        can_write=(value & FILE_GENERIC_WRITE) == FILE_GENERIC_WRITE,
        can_execute=(value & FILE_GENERIC_EXECUTE) == FILE_GENERIC_EXECUTE,
    )
