"""Opens the manager's window.

The interface is a web page served by the manager to this PC only. Microsoft Edge, which
every Windows 10 and 11 has, can show such a page as a plain window of its own ("app
mode": no tabs, no address bar). If Edge is missing, Chrome or Brave do the same; if none
is found, the page opens as a tab in the default browser.
"""

import os
import shutil
import subprocess
import webbrowser

from .util import IS_WINDOWS


def _browsers():
    found = []
    if IS_WINDOWS:
        roots = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("LOCALAPPDATA", "")]
        for tail in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                     r"BraveSoftware\Brave-Browser\Application\brave.exe", r"Vivaldi\Application\vivaldi.exe"):
            for root in roots:
                if root:
                    path = os.path.join(root, tail)
                    if os.path.isfile(path) and path not in found:
                        found.append(path)
    else:
        for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser", "brave-browser"):
            path = shutil.which(name)
            if path:
                found.append(path)
    return found


def open_window(url, profile_dir, mode="app"):
    """Show the interface. Returns a description of how, for the log."""
    if mode == "none":
        return "no window (as asked)"
    if mode != "browser":
        for browser in _browsers():
            args = [browser, "--app=" + url, "--user-data-dir=" + profile_dir, "--no-first-run",
                    "--no-default-browser-check", "--disable-sync", "--disable-extensions",
                    "--window-size=1500,940"]
            try:
                subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True)
                return "app window: " + os.path.basename(browser)
            except OSError:
                continue
    try:
        if IS_WINDOWS:
            os.startfile(url)  # noqa
        else:
            webbrowser.open(url)
        return "default browser"
    except OSError as exc:
        return "could not open a window: %s" % exc
