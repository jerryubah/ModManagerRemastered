r"""Windows' own file picker, folder picker and desktop shortcut, for Mod Manager Remastered.

The manager runs this file as a separate, short-lived process (the bundled pythonw.exe), so a
dialog that fails cannot take the manager down with it:

    pythonw.exe winui.py <request.json> <answer.json>

request.json   {"do": "pick-files" | "pick-folder" | "shortcut", ...}, written by dialogs.py
answer.json    {"ok": true, "paths": [...]} or {"ok": false, "error": "..."}, written here

It uses only Python's standard library (ctypes) and the dialogs every Windows has:
GetOpenFileNameW (comdlg32), SHBrowseForFolderW (shell32) and the ShellLink object (the same one
Explorer uses for "Create shortcut"). It reads nothing but the request, writes nothing but the
answer and, for "shortcut", one .lnk file on the user's desktop. No network, no registry.
"""

import ctypes
import json
import os
import sys
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
comdlg32 = ctypes.WinDLL("comdlg32")
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOWNOACTIVATE = 4

OFN_ALLOWMULTISELECT = 0x00000200
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_EXPLORER = 0x00080000
OFN_NOCHANGEDIR = 0x00000008
OFN_HIDEREADONLY = 0x00000004
OFN_DONTADDTORECENT = 0x02000000

BIF_RETURNONLYFSDIRS = 0x0001
BIF_EDITBOX = 0x0010
BIF_NEWDIALOGSTYLE = 0x0040
BIF_NONEWFOLDERBUTTON = 0x0200
BFFM_INITIALIZED = 1
BFFM_SETSELECTIONW = 0x0400 + 103

CSIDL_DESKTOPDIRECTORY = 0x0010
CLSCTX_INPROC_SERVER = 1
BUFFER = 65536                      # characters: room for a few hundred picked files

user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
                ("lpstrFilter", wintypes.LPCWSTR), ("lpstrCustomFilter", wintypes.LPWSTR),
                ("nMaxCustFilter", wintypes.DWORD), ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR),
                ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR), ("nMaxFileTitle", wintypes.DWORD),
                ("lpstrInitialDir", wintypes.LPCWSTR), ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
                ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD), ("lpstrDefExt", wintypes.LPCWSTR),
                ("lCustData", wintypes.LPARAM), ("lpfnHook", wintypes.LPVOID), ("lpTemplateName", wintypes.LPCWSTR),
                ("pvReserved", wintypes.LPVOID), ("dwReserved", wintypes.DWORD), ("FlagsEx", wintypes.DWORD)]


BFFCALLBACK = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.UINT, wintypes.LPARAM, wintypes.LPARAM)


class BROWSEINFOW(ctypes.Structure):
    _fields_ = [("hwndOwner", wintypes.HWND), ("pidlRoot", wintypes.LPVOID), ("pszDisplayName", wintypes.LPWSTR),
                ("lpszTitle", wintypes.LPCWSTR), ("ulFlags", wintypes.UINT), ("lpfn", BFFCALLBACK),
                ("lParam", wintypes.LPARAM), ("iImage", ctypes.c_int)]


comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
comdlg32.GetOpenFileNameW.restype = wintypes.BOOL
comdlg32.CommDlgExtendedError.restype = wintypes.DWORD
shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
shell32.SHBrowseForFolderW.restype = wintypes.LPVOID
shell32.SHGetPathFromIDListW.argtypes = [wintypes.LPVOID, wintypes.LPWSTR]
shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
shell32.SHGetFolderPathW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR]
shell32.SHGetFolderPathW.restype = ctypes.c_long
ole32.CoInitialize.argtypes = [wintypes.LPVOID]
ole32.CoInitialize.restype = ctypes.c_long
ole32.CoUninitialize.argtypes = []
ole32.CoTaskMemFree.argtypes = [wintypes.LPVOID]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        parts = text.strip("{}").split("-")
        self.Data1, self.Data2, self.Data3 = int(parts[0], 16), int(parts[1], 16), int(parts[2], 16)
        tail = bytes.fromhex(parts[3] + parts[4])
        for i, b in enumerate(tail):
            self.Data4[i] = b


ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(GUID),
                                   ctypes.POINTER(wintypes.LPVOID)]
ole32.CoCreateInstance.restype = ctypes.c_long

CLSID_ShellLink = "{00021401-0000-0000-C000-000000000046}"
IID_IShellLinkW = "{000214F9-0000-0000-C000-000000000046}"
IID_IPersistFile = "{0000010B-0000-0000-C000-000000000046}"


def _owner():
    """An invisible window that stays on top, so the dialog opens in front of the manager's window
    instead of behind it. The dialog belongs to it and is closed with it."""
    width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW, "STATIC", "Mod Manager Remastered", WS_POPUP,
                                  width // 2, height // 3, 0, 0, None, None, None, None)
    if hwnd:
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        user32.SetForegroundWindow(hwnd)
    return hwnd


def _filter(spec):
    """'Name|*.a;*.b|Name 2|*.c' (the form dialogs.py uses) -> the NUL-separated list Windows wants."""
    parts = [p for p in (spec or "All files (*.*)|*.*").split("|")]
    if len(parts) % 2:
        parts.append("*.*")
    return "\0".join(parts) + "\0\0"


def pick_files(request):
    owner = _owner()
    try:
        buf = ctypes.create_unicode_buffer(BUFFER)
        spec = ctypes.create_unicode_buffer(_filter(request.get("filter")))
        start = request.get("start") or ""
        ofn = OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
        ofn.hwndOwner = owner
        ofn.lpstrFilter = ctypes.cast(spec, wintypes.LPCWSTR)
        ofn.nFilterIndex = 1
        ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
        ofn.nMaxFile = BUFFER
        ofn.lpstrInitialDir = start if start and os.path.isdir(start) else None
        ofn.lpstrTitle = request.get("title") or None
        ofn.Flags = (OFN_EXPLORER | OFN_PATHMUSTEXIST | OFN_FILEMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY |
                     OFN_DONTADDTORECENT | (OFN_ALLOWMULTISELECT if request.get("multi") else 0))
        if not comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
            code = comdlg32.CommDlgExtendedError()
            if code:
                raise OSError("the file dialog failed (code 0x%X)" % code)
            return []                                   # the user pressed Cancel
        raw = ctypes.wstring_at(ctypes.addressof(buf), BUFFER)
        items = raw.split("\0\0", 1)[0].split("\0")
        if len(items) == 1:
            return [items[0]]
        return [os.path.join(items[0], name) for name in items[1:] if name]
    finally:
        if owner:
            user32.DestroyWindow(owner)


def pick_folder(request):
    owner = _owner()
    start = request.get("start") or ""

    def on_event(hwnd, message, lparam, data):
        if message == BFFM_INITIALIZED and start and os.path.isdir(start):
            user32.SendMessageW(hwnd, BFFM_SETSELECTIONW, 1, ctypes.cast(ctypes.c_wchar_p(start), ctypes.c_void_p).value)
        return 0

    callback = BFFCALLBACK(on_event)
    keep = ctypes.c_wchar_p(start)                      # alive while the dialog may read it
    ole32.CoInitialize(None)
    try:
        name = ctypes.create_unicode_buffer(260)
        info = BROWSEINFOW()
        info.hwndOwner = owner
        info.pszDisplayName = ctypes.cast(name, wintypes.LPWSTR)
        info.lpszTitle = request.get("title") or None
        info.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX | BIF_NONEWFOLDERBUTTON
        info.lpfn = callback
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return []
        try:
            path = ctypes.create_unicode_buffer(32768)
            if not shell32.SHGetPathFromIDListW(pidl, path):
                raise OSError("Windows did not return a folder path")
            return [path.value]
        finally:
            ole32.CoTaskMemFree(pidl)
    finally:
        del keep
        ole32.CoUninitialize()
        if owner:
            user32.DestroyWindow(owner)


def _method(pointer, index, restype, *argtypes):
    """Method number `index` of a COM interface pointer (its place in the interface's table of functions)."""
    table = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(wintypes.LPVOID))[0], ctypes.POINTER(wintypes.LPVOID))
    prototype = ctypes.WINFUNCTYPE(restype, wintypes.LPVOID, *argtypes)
    function = prototype(table[index])
    return lambda *args: function(pointer, *args)


def _check(result, what):
    if result < 0:
        raise OSError("%s failed (0x%08X)" % (what, result & 0xFFFFFFFF))


def shortcut(request):
    """A .lnk on the desktop, made by the ShellLink object: target, arguments, folder, icon, description."""
    folder = ctypes.create_unicode_buffer(260)
    _check(shell32.SHGetFolderPathW(None, CSIDL_DESKTOPDIRECTORY, None, 0, folder), "finding the desktop")
    path = os.path.join(folder.value, (request.get("name") or "Mod Manager Remastered") + ".lnk")
    ole32.CoInitialize(None)
    try:
        link = wintypes.LPVOID()
        _check(ole32.CoCreateInstance(ctypes.byref(GUID(CLSID_ShellLink)), None, CLSCTX_INPROC_SERVER,
                                      ctypes.byref(GUID(IID_IShellLinkW)), ctypes.byref(link)), "creating the shortcut")
        try:
            hr = ctypes.c_long
            _check(_method(link, 20, hr, wintypes.LPCWSTR)(request["target"]), "setting its target")
            _check(_method(link, 11, hr, wintypes.LPCWSTR)(request.get("args") or ""), "setting its arguments")
            _check(_method(link, 9, hr, wintypes.LPCWSTR)(request.get("dir") or ""), "setting its folder")
            _check(_method(link, 7, hr, wintypes.LPCWSTR)(request.get("description") or ""), "setting its description")
            icon = request.get("icon") or ""
            if icon and os.path.isfile(icon):
                _check(_method(link, 17, hr, wintypes.LPCWSTR, ctypes.c_int)(icon, 0), "setting its icon")
            store = wintypes.LPVOID()
            _check(_method(link, 0, hr, ctypes.POINTER(GUID), ctypes.POINTER(wintypes.LPVOID))(
                ctypes.byref(GUID(IID_IPersistFile)), ctypes.byref(store)), "preparing to save it")
            try:
                _check(_method(store, 6, hr, wintypes.LPCWSTR, wintypes.BOOL)(path, True), "saving it")
            finally:
                _method(store, 2, wintypes.ULONG)()
        finally:
            _method(link, 2, wintypes.ULONG)()
    finally:
        ole32.CoUninitialize()
    if not os.path.isfile(path):
        raise OSError("Windows did not create the shortcut")
    return [path]


ACTIONS = {"pick-files": pick_files, "pick-folder": pick_folder, "shortcut": shortcut}


def main(argv):
    if len(argv) != 3:
        return 2
    answer = {"ok": False, "paths": [], "error": ""}
    try:
        with open(argv[1], encoding="utf-8") as f:
            request = json.load(f)
        action = ACTIONS.get(request.get("do"))
        if action is None:
            raise ValueError("unknown request %r" % request.get("do"))
        answer = {"ok": True, "paths": action(request), "error": ""}
    except Exception as exc:                            # reported to the manager, which shows it
        answer["error"] = "%s: %s" % (type(exc).__name__, exc)
    with open(argv[2], "w", encoding="utf-8") as f:
        json.dump(answer, f)
    return 0 if answer["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
