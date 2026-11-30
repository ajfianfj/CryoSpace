"""Thin ctypes wrappers around the Windows APIs CryoSpace needs.

Everything Windows-specific lives here so the rest of the package can be tested with
temporary folders and fakes.
"""

from __future__ import annotations

import ctypes
import functools
import sys
from ctypes import wintypes
from pathlib import Path

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("CryoSpace only runs on Windows")

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_GetCompressedFileSizeW = _kernel32.GetCompressedFileSizeW
_GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_GetCompressedFileSizeW.restype = wintypes.DWORD

_GetDiskFreeSpaceW = _kernel32.GetDiskFreeSpaceW
_GetDiskFreeSpaceW.argtypes = [wintypes.LPCWSTR] + [ctypes.POINTER(wintypes.DWORD)] * 4
_GetDiskFreeSpaceW.restype = wintypes.BOOL

_INVALID_FILE_SIZE = 0xFFFFFFFF
_DEFAULT_CLUSTER = 4096


def long_path(path: Path | str) -> str:
    """``\\\\?\\`` prefix so paths longer than 260 characters work."""
    s = str(Path(path).absolute())
    if s.startswith("\\\\?\\"):
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


@functools.cache
def _cluster_size_for_root(root: str) -> int:
    spc, bps, free, total = (wintypes.DWORD() for _ in range(4))
    ok = _GetDiskFreeSpaceW(
        root, ctypes.byref(spc), ctypes.byref(bps), ctypes.byref(free), ctypes.byref(total)
    )
    return spc.value * bps.value if ok and spc.value and bps.value else _DEFAULT_CLUSTER


def cluster_size(path: Path | str) -> int:
    """Allocation unit size of the volume holding ``path`` (4096 if unknown)."""
    anchor = Path(path).absolute().anchor
    return _cluster_size_for_root(anchor)


def round_to_cluster(size: int, cluster: int) -> int:
    return -(-size // cluster) * cluster


def allocated_size(path: Path | str) -> int | None:
    """Bytes the file really occupies on disk (after NTFS/WOF compression or sparseness),
    rounded up to whole clusters. ``None`` if Windows can't tell us."""
    high = wintypes.DWORD(0)
    ctypes.set_last_error(0)
    low = _GetCompressedFileSizeW(long_path(path), ctypes.byref(high))
    if low == _INVALID_FILE_SIZE and ctypes.get_last_error() != 0:
        return None
    return round_to_cluster((high.value << 32) | low, cluster_size(path))


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def total_ram() -> int:
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0
    return int(status.ullTotalPhys)


def wof_is_external(path: Path | str) -> bool | None:
    """Whether the file is backed by WOF (Windows transparent compression / CompactOS).

    ``None`` when the API is unavailable or the call fails.
    """
    try:
        fn = ctypes.WinDLL("wofutil").WofIsExternalFile
    except (OSError, AttributeError):
        return None
    fn.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(wintypes.ULONG),
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    ]
    fn.restype = ctypes.c_long  # HRESULT
    external = wintypes.BOOL(0)
    provider = wintypes.ULONG(0)
    hr = fn(str(path), ctypes.byref(external), ctypes.byref(provider), None, None)
    if hr < 0:
        return None
    return bool(external.value)


class _FileTime(ctypes.Structure):
    _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]


def _filetime(ts: float) -> _FileTime:
    value = int((ts + 11644473600) * 10_000_000)  # 100 ns ticks since 1601-01-01
    return _FileTime(value & 0xFFFFFFFF, value >> 32)


_CreateFileW = _kernel32.CreateFileW
_CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_CreateFileW.restype = wintypes.HANDLE
_SetFileTime = _kernel32.SetFileTime
_SetFileTime.argtypes = [wintypes.HANDLE] + [ctypes.c_void_p] * 3
_SetFileTime.restype = wintypes.BOOL
_CloseHandle = _kernel32.CloseHandle
_INVALID_HANDLE = wintypes.HANDLE(-1).value


def set_times(path: Path | str, created: float | None, modified: float | None) -> None:
    """Set a file's creation and/or modification time (POSIX timestamps)."""
    file_write_attributes, open_existing, backup_semantics = 0x100, 3, 0x02000000
    handle = _CreateFileW(
        long_path(path), file_write_attributes, 7, None, open_existing, backup_semantics, None
    )
    if handle in (None, _INVALID_HANDLE):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        c = _filetime(created) if created is not None else None
        m = _filetime(modified) if modified is not None else None
        ok = _SetFileTime(
            handle,
            ctypes.byref(c) if c else None,
            None,
            ctypes.byref(m) if m else None,
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _CloseHandle(handle)
