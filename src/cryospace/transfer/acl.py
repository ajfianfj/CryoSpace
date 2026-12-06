"""Permissions for moved folders.

A copy on another drive would inherit that drive's permissions: a private Documents folder
could become readable by everyone, a program folder writable by anyone. So after copying, the
moved folder gets the permissions the original had, as its own (no longer inherited), and any
file or folder inside that had permissions of its own gets those too.

Permissions are handled as SDDL text (``D:P(A;OICI;FA;;;BA)…``): Windows converts to and from
it, and "inherited" is just the ``ID`` flag of an entry.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from ctypes import wintypes
from pathlib import Path

DACL = 0x00000004
OWNER = 0x00000001
PROTECTED = 0x80000000
UNPROTECTED = 0x20000000
SE_FILE_OBJECT = 1
ADMINS, SYSTEM = "S-1-5-32-544", "S-1-5-18"

# Everyone signed in may change things: what a data drive's root usually allows.
USER_ROOT = "D:(A;OICI;0x1301bf;;;AU)"
# Only administrators and Windows may change things; everyone else may read and run.
ADMIN_ROOT = "D:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)"

_ACE = re.compile(r"\(([^)]*)\)")


class AclError(OSError):
    pass


if sys.platform == "win32":
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _adv.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _adv.SetNamedSecurityInfoW.restype = wintypes.DWORD
    _adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(wintypes.ULONG),
    ]
    _adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _adv.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    _adv.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    _adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    _adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    _k32.LocalFree.argtypes = [ctypes.c_void_p]
    _k32.LocalFree.restype = ctypes.c_void_p


def _name(path: Path | str) -> str:
    full = os.path.abspath(str(path))
    return "\\\\?\\" + full if len(full) > 240 and not full.startswith("\\\\") else full


def _descriptor(path: Path | str, info: int) -> tuple[ctypes.c_void_p, ctypes.c_void_p]:
    """(security descriptor, owner SID); the caller frees the descriptor."""
    owner, sd = ctypes.c_void_p(), ctypes.c_void_p()
    error = _adv.GetNamedSecurityInfoW(
        _name(path), SE_FILE_OBJECT, info, ctypes.byref(owner), None, None, None, ctypes.byref(sd)
    )
    if error:
        raise AclError(error, f"can't read the permissions of {path}")
    return sd, owner


def dacl(path: Path | str) -> str:
    """The permissions of ``path`` as SDDL text, e.g. ``D:AI(A;ID;FA;;;BA)``."""
    sd, _owner = _descriptor(path, DACL)
    try:
        text = wintypes.LPWSTR()
        if not _adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd, 1, DACL, ctypes.byref(text), None
        ):
            raise AclError(ctypes.get_last_error(), f"can't read the permissions of {path}")
        try:
            return text.value or ""
        finally:
            _k32.LocalFree(text)
    finally:
        _k32.LocalFree(sd)


def owner(path: Path | str) -> str:
    """The owner's SID as text."""
    sd, sid = _descriptor(path, OWNER)
    try:
        text = wintypes.LPWSTR()
        if not _adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise AclError(ctypes.get_last_error(), f"can't read the owner of {path}")
        try:
            return text.value or ""
        finally:
            _k32.LocalFree(text)
    finally:
        _k32.LocalFree(sd)


def set_dacl(path: Path | str, sddl: str) -> None:
    """Give ``path`` these permissions. ``P`` in the text means "inherit nothing from the
    parent"; without it the parent's inheritable entries are added. Windows passes the result
    on to everything inside that inherits."""
    sd = ctypes.c_void_p()
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(sd), None
    ):
        raise AclError(ctypes.get_last_error(), f"bad permissions text: {sddl}")
    try:
        present, defaulted, acl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not _adv.GetSecurityDescriptorDacl(
            sd, ctypes.byref(present), ctypes.byref(acl), ctypes.byref(defaulted)
        ):
            raise AclError(ctypes.get_last_error(), f"bad permissions text: {sddl}")
        info = DACL | (PROTECTED if is_protected(sddl) else UNPROTECTED)
        error = _adv.SetNamedSecurityInfoW(_name(path), SE_FILE_OBJECT, info, None, None, acl, None)
        if error:
            raise AclError(error, f"can't set the permissions of {path}")
    finally:
        _k32.LocalFree(sd)


# --- working with the text -------------------------------------------------------------------


def _flags(sddl: str) -> str:
    return sddl[2:].split("(", 1)[0] if sddl.startswith("D:") else ""


def is_protected(sddl: str) -> bool:
    return "P" in _flags(sddl)


def _entries(sddl: str) -> list[list[str]]:
    return [m.group(1).split(";") for m in _ACE.finditer(sddl)]


def _text(entries: list[list[str]], protected: bool) -> str:
    return "D:" + ("P" if protected else "") + "".join(f"({';'.join(e)})" for e in entries)


def as_own(sddl: str) -> str:
    """The same permissions with nothing inherited: every entry becomes the folder's own."""
    entries = [[e[0], e[1].replace("ID", ""), *e[2:]] for e in _entries(sddl)]
    return _text(entries, protected=True)


def own_entries(sddl: str) -> str | None:
    """What a file or folder inside adds to what it inherits; None if it adds nothing."""
    protected = is_protected(sddl)
    if protected:
        return as_own(sddl)
    explicit = [e for e in _entries(sddl) if "ID" not in e[1]]
    return _text(explicit, protected=False) if explicit else None


def copy_permissions(src: Path | str, dst: Path | str) -> None:
    """Make ``dst`` (a fresh copy of ``src``) carry the permissions ``src`` has."""
    from cryospace.transfer.mover import _walk

    set_dacl(dst, as_own(dacl(src)))
    for rel, _entry in _walk(src):
        extra = own_entries(dacl(os.path.join(str(src), rel)))
        if extra is not None:
            set_dacl(os.path.join(str(dst), rel), extra)
