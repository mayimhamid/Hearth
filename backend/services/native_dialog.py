"""Native Windows file and folder dialogs.

The chosen paths stay inside the backend. The page only receives an opaque selection ID, so it can
never name an arbitrary path to send.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes
from pathlib import Path

from backend.errors import ConflictError, HubError

log = logging.getLogger(__name__)

_BUFFER_CHARS = 65536
_OFN_FLAGS = 0x00080000 | 0x00000200 | 0x00001000 | 0x00000800 | 0x00000008 | 0x00000004
# EXPLORER | ALLOWMULTISELECT | FILEMUSTEXIST | PATHMUSTEXIST | NOCHANGEDIR | HIDEREADONLY
_BIF_FLAGS = 0x0001 | 0x0040 | 0x0010  # RETURNONLYFSDIRS | NEWDIALOGSTYLE | EDITBOX

_open_lock = threading.Lock()


class _OpenFileName(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", ctypes.c_void_p),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", wintypes.LPARAM),
        ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", ctypes.c_void_p),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


class _BrowseInfo(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", wintypes.HWND),
        ("pidlRoot", ctypes.c_void_p),
        ("pszDisplayName", wintypes.LPWSTR),
        ("lpszTitle", wintypes.LPCWSTR),
        ("ulFlags", wintypes.UINT),
        ("lpfn", ctypes.c_void_p),
        ("lParam", wintypes.LPARAM),
        ("iImage", ctypes.c_int),
    ]


def parse_multi_select(raw: str) -> list[Path]:
    """Split the NUL-separated result: either one full path, or a folder followed by names."""
    parts = raw.split("\0\0", 1)[0].split("\0")
    parts = [part for part in parts if part]
    if len(parts) <= 1:
        return [Path(part) for part in parts]
    folder = Path(parts[0])
    return [folder / name for name in parts[1:]]


def _foreground_window() -> int | None:
    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    return user32.GetForegroundWindow()


def _pick_files() -> list[Path]:
    dialog = ctypes.WinDLL("comdlg32")
    buffer = ctypes.create_unicode_buffer(_BUFFER_CHARS)
    options = _OpenFileName(
        lStructSize=ctypes.sizeof(_OpenFileName),
        hwndOwner=_foreground_window(),
        lpstrFilter="All files\0*.*\0",
        lpstrFile=ctypes.addressof(buffer),
        nMaxFile=_BUFFER_CHARS,
        lpstrTitle="Choose files to send",
        Flags=_OFN_FLAGS,
    )
    if dialog.GetOpenFileNameW(ctypes.byref(options)):
        return parse_multi_select(buffer[:_BUFFER_CHARS])
    error = dialog.CommDlgExtendedError()
    if error == 0x3003:  # FNERR_BUFFERTOOSMALL
        raise HubError("Too many files were chosen at once. Send the folder instead.", code="too_many_files")
    if error:
        raise HubError(f"Windows could not open the file dialog (error {error:#x}).", code="dialog_failed")
    return []


def _pick_folder(title: str) -> list[Path]:
    ole32, shell32 = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = (ctypes.c_void_p, wintypes.LPWSTR)
    ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
    initialised = ole32.CoInitializeEx(None, 0x2) >= 0  # Apartment threaded, required by the dialog.
    try:
        name = ctypes.create_unicode_buffer(260)
        info = _BrowseInfo(
            hwndOwner=_foreground_window(),
            pszDisplayName=ctypes.cast(name, wintypes.LPWSTR),
            lpszTitle=title,
            ulFlags=_BIF_FLAGS,
        )
        item = shell32.SHBrowseForFolderW(ctypes.byref(info))
        if not item:
            return []
        try:
            path = ctypes.create_unicode_buffer(32768)
            return [Path(path.value)] if shell32.SHGetPathFromIDListW(item, path) and path.value else []
        finally:
            ole32.CoTaskMemFree(item)
    finally:
        if initialised:
            ole32.CoUninitialize()


def choose_paths(kind: str, title: str = "Choose a folder to send") -> list[Path]:
    """Blocking. Show a dialog and return the choice, or an empty list when it was cancelled."""
    if sys.platform != "win32":
        raise HubError("File dialogs are only available on Windows.", code="unsupported", status_code=501)
    if not _open_lock.acquire(blocking=False):
        raise ConflictError("A file dialog is already open.", code="dialog_open")
    try:
        return _pick_files() if kind == "files" else _pick_folder(title)
    finally:
        _open_lock.release()
