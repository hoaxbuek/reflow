"""Query the League UI with a limited-information handle on Windows."""
import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath


class UnicodeString(ctypes.Structure):
    _fields_ = [("length", wintypes.USHORT), ("capacity", wintypes.USHORT),
                ("data", ctypes.c_void_p)]


def league_command_line(pid: int) -> str:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                                  wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
    query.argtypes = (wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p,
                      wintypes.ULONG, ctypes.POINTER(wintypes.ULONG))
    query.restype = wintypes.LONG
    process_query_limited_information = 0x1000
    handle = kernel.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ""
    try:
        capacity = wintypes.DWORD(32768)
        image = ctypes.create_unicode_buffer(capacity.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(capacity)):
            return ""
        if PureWindowsPath(image.value).name.lower() != "leagueclientux.exe":
            return ""
        # ProcessCommandLineInformation returns a UNICODE_STRING pointing inside
        # the caller's buffer. No remote-memory read or debug privilege is used.
        size = wintypes.ULONG()
        query(handle, 60, None, 0, ctypes.byref(size))
        if not ctypes.sizeof(UnicodeString) <= size.value <= 131072:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if query(handle, 60, buf, len(buf), ctypes.byref(size)) < 0:
            return ""
        line = UnicodeString.from_buffer(buf)
        start = ctypes.addressof(buf)
        if not line.data or not start <= line.data <= start + len(buf) - line.length:
            return ""
        return ctypes.string_at(line.data, line.length).decode("utf-16-le", "replace")
    finally:
        kernel.CloseHandle(handle)
