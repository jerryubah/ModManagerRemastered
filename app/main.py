r"""Mod Manager Remastered - start here.

    pythonw main.py                 normal start: opens the window
    python  main.py --browser       show the interface as a tab in the default browser instead
    python  main.py --game "D:\Games\The Witcher 3"
    python  main.py --check         print what was found and leave (no window, changes nothing)
"""

import argparse
import json
import os
import sys
import time
import traceback
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)      # the bundled Python starts isolated and would not find w3mm otherwise



def report_crash():
    """pythonw has no console: leave the reason where it can be found, and say so."""
    where = ""
    try:
        import tempfile
        where = os.path.join(tempfile.gettempdir(), "ModManagerRemastered-crash.log")
        with open(where, "a", encoding="utf-8") as f:
            f.write("%s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), traceback.format_exc()))
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            last = traceback.format_exc().strip().splitlines()[-1][:300]
            ctypes.windll.user32.MessageBoxW(None, "Mod Manager Remastered could not start.\n\n%s\n\nDetails: %s" % (last, where),
                                             "Mod Manager Remastered", 0x10)
        except Exception:
            pass


try:
    from w3mm import APP_NAME, VERSION, util                   # noqa: E402
    from w3mm.core import App                                  # noqa: E402
    from w3mm.library import Library                           # noqa: E402
    from w3mm.server import Server                             # noqa: E402
    from w3mm.window import open_window                        # noqa: E402
except Exception:
    report_crash()
    raise


def make_logger(library):
    path = os.path.join(library.folder, "logs", "manager.log")
    try:
        if os.path.isfile(path) and os.path.getsize(path) > (2 << 20):
            os.replace(path, path + ".old")
    except OSError:
        pass

    def log(*parts):
        line = "%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(str(p) for p in parts))
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass
        if sys.stdout is not None and getattr(sys.stdout, "isatty", lambda: False)():
            try:
                sys.stdout.write(line)
            except Exception:
                pass
    return log


def already_running(library):
    """The address of a manager that is already open for this user, or None."""
    info = util.read_json(os.path.join(library.folder, "instance.json"))
    if not isinstance(info, dict) or not info.get("port") or not info.get("token"):
        return None
    url = "http://127.0.0.1:%d/api/state?t=%s" % (int(info["port"]), info["token"])
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Host": "127.0.0.1:%d" % int(info["port"])}), timeout=2) as r:
            data = json.loads(r.read(1 << 20).decode("utf-8", "replace"))
        if isinstance(data, dict) and (data.get("app") or {}).get("name") == APP_NAME:
            return "http://127.0.0.1:%d/?t=%s" % (int(info["port"]), info["token"])
    except Exception:
        return None
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--game", help="the game folder (or witcher3.exe)")
    parser.add_argument("--browser", action="store_true", help="open in the default browser instead of an app window")
    parser.add_argument("--no-window", action="store_true", help="start without opening any window")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--stay", action="store_true", help="keep running after the window is closed")
    parser.add_argument("--check", action="store_true", help="print what was found, then leave")
    args = parser.parse_args(argv)
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:      # pythonw has no console; give stray prints somewhere harmless to go
            setattr(sys, name, open(os.devnull, "w"))
        try:
            getattr(sys, name).reconfigure(errors="replace")    # a console that cannot show a mod's name must not stop us
        except Exception:
            pass

    library = Library()
    log = make_logger(library)
    log("%s %s starting (Python %s, %s)" % (APP_NAME, VERSION, sys.version.split()[0], sys.platform))
    profile = os.path.join(library.folder, "window")
    mode = "none" if args.no_window else "browser" if args.browser else "app"

    if not args.check:
        existing = already_running(library)
        if existing:
            log("already running: showing that window")
            open_window(existing, profile, mode)
            return 0

    app = App(library, APP_DIR, log)
    try:
        app.start(args.game)
    except Exception:
        log("start failed:\n" + traceback.format_exc())

    if args.check:
        state = app.snapshot()
        game = state.get("game")
        print("%s %s" % (APP_NAME, VERSION))
        if not game:
            print("Game: not found. Candidates: %s" % (state.get("candidates") or "none"))
            return 1
        print("Game:      %s  (%s, %s)" % (game["root"], game["edition"], game["store"]))
        print("Version:   %s%s" % (game.get("label") or "unknown", "  (witcher3.exe %s)" % game["version"] if game.get("version") else ""))
        print("Documents: %s" % game["docs"])
        print("Mods: %d   enabled: %d   problems: %d   warnings: %d" % (
            state["summary"]["total"], state["summary"]["enabled"], state["summary"]["errors"], state["summary"]["warnings"]))
        for item in state["items"]:
            print("  [%s] %-40s %s" % ("x" if item["enabled"] is True else " ", item["name"][:40], item["folder"]))
        for finding in state["findings"]:
            print("  %-7s %s" % (finding["severity"], finding["title"]))
        latest = (state.get("crash") or {}).get("latest")
        if latest:
            print("Last crash: %s  %s%s" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(latest.get("time") or 0)),
                                           latest.get("module") or "?", "+" + latest["offset"] if latest.get("offset") else ""))
            for fact in (state.get("crash") or {}).get("facts") or []:
                print("  - " + fact)
        return 0

    server = Server(app, os.path.join(APP_DIR, "ui"), port=args.port, log=log, auto_exit=not args.stay)
    server.serve()
    try:
        util.write_json(os.path.join(library.folder, "instance.json"),
                        {"port": server.port, "token": server.token, "pid": os.getpid(), "started": time.time()})
    except OSError:
        pass
    log("listening on 127.0.0.1:%d; window: %s" % (server.port, open_window(server.url, profile, mode)))
    if mode == "none":
        print(server.url, flush=True)
    try:
        while not server.done.wait(1.0):
            pass
    except KeyboardInterrupt:
        pass
    server.shutdown()
    app.stop()
    try:
        os.remove(os.path.join(library.folder, "instance.json"))
    except OSError:
        pass
    log("closed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        report_crash()
        raise
