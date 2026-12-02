"""Windows' own file and folder pickers, and the desktop shortcut.

A page in a browser window cannot learn the real path of a file the user picks, so the pickers
are shown by winui.py, run as a separate short-lived process with the bundled Python. It calls
the standard Windows dialogs directly through Python's ctypes; nothing else is started. Everything here is
optional: the interface always also accepts a typed or pasted path, and files dropped onto it.
"""

import json
import os
import subprocess
import sys
import tempfile

from . import APP_NAME
from .util import IS_WINDOWS

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "winui.py")
FILTERS = {
    "archive": "Mod downloads (*.zip;*.7z;*.rar)|*.zip;*.7z;*.rar|All files (*.*)|*.*",
    "exe": "witcher3.exe|witcher3.exe|Programs (*.exe)|*.exe",
    "program": "Programs (*.exe)|*.exe|All files (*.*)|*.*",
    "image": "Pictures (*.png;*.jpg;*.jpeg;*.webp;*.gif)|*.png;*.jpg;*.jpeg;*.webp;*.gif",
}
NO_WINDOW = 0x08000000


def _python():
    """The Python that runs the manager, as its window-less pythonw.exe when there is one."""
    here = os.path.dirname(sys.executable)
    pythonw = os.path.join(here, "pythonw.exe")
    return pythonw if os.path.isfile(pythonw) else sys.executable


def _helper(request, timeout=900):
    """Run winui.py with one request. Returns (paths or None, error text)."""
    if not os.path.isfile(HELPER):
        return None, "missing winui.py"
    folder = tempfile.mkdtemp(prefix="mmr-")
    ask, answer = os.path.join(folder, "request.json"), os.path.join(folder, "answer.json")
    try:
        with open(ask, "w", encoding="utf-8") as f:
            json.dump(request, f)
        try:
            proc = subprocess.run([_python(), "-I", HELPER, ask, answer], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout,
                                  creationflags=NO_WINDOW if IS_WINDOWS else 0)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, str(exc)
        try:
            with open(answer, encoding="utf-8") as f:
                result = json.load(f)
        except (OSError, ValueError):
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            return None, (tail[-1] if tail else "the picker closed without an answer (code %s)" % proc.returncode)
        if not result.get("ok"):
            return None, result.get("error") or "the picker failed"
        return [p for p in result.get("paths") or [] if p], ""
    finally:
        for name in (ask, answer):
            try:
                os.remove(name)
            except OSError:
                pass
        try:
            os.rmdir(folder)
        except OSError:
            pass


def pick(kind, title="", start=""):
    """Show a picker. Returns {'supported': bool, 'paths': [...], 'error': str}."""
    if not IS_WINDOWS:
        return {"supported": False, "paths": []}
    request = {"title": title or APP_NAME, "start": start or ""}
    if kind == "folder":
        request["do"] = "pick-folder"
    else:
        request.update({"do": "pick-files", "filter": FILTERS.get(kind, FILTERS["archive"]), "multi": kind == "archive"})
    paths, error = _helper(request)
    if paths is None:
        return {"supported": False, "paths": [], "error": error}
    return {"supported": True, "paths": [p for p in paths if os.path.exists(p)], "error": error}


def create_shortcut(app_dir):
    """Put a shortcut to the manager on the desktop. Returns its path."""
    if not IS_WINDOWS:
        raise RuntimeError("Shortcuts can only be made on Windows.")
    root = os.path.dirname(app_dir)
    pythonw = os.path.join(root, "runtime", "pythonw.exe")
    if not os.path.isfile(pythonw):
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.isfile(pythonw):
            pythonw = sys.executable
    paths, error = _helper({
        "do": "shortcut", "name": APP_NAME, "target": pythonw, "args": '"%s"' % os.path.join(app_dir, "main.py"),
        "dir": root, "icon": os.path.join(app_dir, "ui", "icon.ico"), "description": APP_NAME,
    }, timeout=60)
    if not paths:
        raise RuntimeError(error or "Windows did not create the shortcut.")
    return paths[-1]
