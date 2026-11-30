"""Windows Overlay Filter (WOF) transparent compression, one file at a time.

This is the same mechanism ``compact.exe /exe`` and CompactOS use: the file keeps its
path and content, reads are decompressed on the fly by Windows, and the space on disk
shrinks. Nothing here changes what a program reads from the file.
"""

from __future__ import annotations

import ctypes
import functools
import os
import stat
from ctypes import wintypes
from enum import Enum
from pathlib import Path

from cryospace import win32


class Algo(Enum):
    XPRESS4K = 0
    LZX = 1
    XPRESS8K = 2
    XPRESS16K = 3


class FileOutcome(Enum):
    COMPRESSED = "compressed"
    NOT_BENEFICIAL = "not_beneficial"  # Windows decided it wouldn't get smaller
    IN_USE = "in_use"
    READ_ONLY = "read_only"
    NOT_SUPPORTED = "not_supported"  # not on NTFS
    ERROR = "error"


WOF_PROVIDER_FILE = 2
FSCTL_DELETE_EXTERNAL_BACKING = 0x00090314
HRESULT_NOT_BENEFICIAL = 0x80070158 - (1 << 32)  # ERROR_COMPRESSION_NOT_BENEFICIAL
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33
ERROR_ACCESS_DENIED = 5
ERROR_OBJECT_NOT_EXTERNALLY_BACKED = 342
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
_CloseHandle = _kernel32.CloseHandle
_GetFileTime = _kernel32.GetFileTime
_SetFileTime = _kernel32.SetFileTime
for _fn in (_GetFileTime, _SetFileTime):
    _fn.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 3
    _fn.restype = wintypes.BOOL
_DeviceIoControl = _kernel32.DeviceIoControl
_DeviceIoControl.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_DeviceIoControl.restype = wintypes.BOOL
_INVALID = wintypes.HANDLE(-1).value


class _CompressionInfo(ctypes.Structure):
    _fields_ = [("Algorithm", wintypes.ULONG), ("Flags", wintypes.ULONG)]


@functools.cache
def _wofutil() -> ctypes.WinDLL:
    dll = ctypes.WinDLL("wofutil", use_last_error=True)
    dll.WofSetFileDataLocation.argtypes = [
        wintypes.HANDLE,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
    ]
    dll.WofSetFileDataLocation.restype = ctypes.c_long
    dll.WofIsExternalFile.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(wintypes.ULONG),
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    ]
    dll.WofIsExternalFile.restype = ctypes.c_long
    return dll


@functools.cache
def _filesystem_of_root(root: str) -> str:
    fn = _kernel32.GetVolumeInformationW
    fn.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    fn.restype = wintypes.BOOL
    name = ctypes.create_unicode_buffer(64)
    ok = fn(root, None, 0, None, None, None, name, len(name))
    return name.value if ok else ""


def _volume_root(path: Path | str) -> str:
    s = str(path)
    if s.startswith("\\\\?\\") and not s.startswith("\\\\?\\UNC\\"):
        s = s[4:]
    return Path(os.path.abspath(s)).anchor


def filesystem(path: Path | str) -> str:
    """File system name of the volume holding ``path`` ("NTFS", "exFAT", ...)."""
    return _filesystem_of_root(_volume_root(path))


def supported(path: Path | str) -> bool:
    return filesystem(path).upper() == "NTFS"


def _open_exclusive(path: Path | str) -> tuple[int | None, int]:
    """Open for read+write with no sharing, so nobody else is using the file."""
    handle = _CreateFileW(
        win32.long_path(path), GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None
    )
    if handle in (None, _INVALID):
        return None, ctypes.get_last_error()
    return int(handle), 0


def _times(handle: int) -> tuple[wintypes.FILETIME, wintypes.FILETIME, wintypes.FILETIME]:
    c, a, w = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    _GetFileTime(handle, ctypes.byref(c), ctypes.byref(a), ctypes.byref(w))
    return c, a, w


def _restore(handle: int, times: tuple[wintypes.FILETIME, ...]) -> None:
    c, a, w = times
    _SetFileTime(handle, ctypes.byref(c), ctypes.byref(a), ctypes.byref(w))


def _open_outcome(error: int) -> FileOutcome:
    if error in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION):
        return FileOutcome.IN_USE
    return FileOutcome.ERROR


def compress_file(path: Path | str, algo: Algo) -> FileOutcome:
    """Compress one file in place. Content, attributes and timestamps are unchanged."""
    if not supported(path):
        return FileOutcome.NOT_SUPPORTED
    try:
        st = os.stat(win32.long_path(path))
    except OSError:
        return FileOutcome.ERROR
    if st.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
        return FileOutcome.READ_ONLY
    handle, error = _open_exclusive(path)
    if handle is None:
        return _open_outcome(error)
    try:
        times = _times(handle)
        info = _CompressionInfo(algo.value, 0)
        hr = _wofutil().WofSetFileDataLocation(
            handle, WOF_PROVIDER_FILE, ctypes.byref(info), ctypes.sizeof(info)
        )
        _restore(handle, times)
    finally:
        _CloseHandle(handle)
    if hr == 0:
        return FileOutcome.COMPRESSED
    if hr == HRESULT_NOT_BENEFICIAL:
        return FileOutcome.NOT_BENEFICIAL
    return FileOutcome.ERROR


def decompress_file(path: Path | str) -> bool:
    """Make a WOF-compressed file a normal file again. True if it is (now) uncompressed."""
    handle, _ = _open_exclusive(path)
    if handle is None:
        return False
    try:
        times = _times(handle)
        returned = wintypes.DWORD()
        ok = _DeviceIoControl(
            handle, FSCTL_DELETE_EXTERNAL_BACKING, None, 0, None, 0, ctypes.byref(returned), None
        )
        error = ctypes.get_last_error()
        _restore(handle, times)
    finally:
        _CloseHandle(handle)
    return bool(ok) or error == ERROR_OBJECT_NOT_EXTERNALLY_BACKED


def file_algo(path: Path | str) -> Algo | None:
    """The WOF algorithm a file is compressed with, or ``None`` if it isn't."""
    is_external = wintypes.BOOL(0)
    provider = wintypes.ULONG(0)
    info = _CompressionInfo()  # WofIsExternalFile returns {Algorithm, Flags}
    length = wintypes.DWORD(ctypes.sizeof(info))
    hr = _wofutil().WofIsExternalFile(
        win32.long_path(path),
        ctypes.byref(is_external),
        ctypes.byref(provider),
        ctypes.byref(info),
        ctypes.byref(length),
    )
    if hr < 0 or not is_external.value or provider.value != WOF_PROVIDER_FILE:
        return None
    try:
        return Algo(info.Algorithm)
    except ValueError:
        return None
