"""The manager's own records, kept outside the game: what it installed, what each mod is
(name, mod page, cover), when a mod was first seen, and the user's settings.

Everything here can be thrown away without harming a single mod: the next scan rebuilds
the list from the game folders, which stay the only source of truth for what is installed.
"""

import os
import threading
import time

from . import APP_ID, util
from .game import local_appdata

DEFAULT_SETTINGS = {
    "game": "",                 # game folder
    "docs": "",                 # Documents\The Witcher 3 override ('' = find it)
    "view": "grid",             # grid | list
    "sort": "name",
    "online": True,             # look mod pages up on Nexus Mods / mod.io
    "update_check": True,       # look for newer versions of the mods once a day
    "show_adult_images": False,
    "auto_scan": True,
    "launch_command": "",
    "script_merger": "",
    "card_size": "m",
    "onboarded": False,
    "launch_check": True,       # look for problems before the game is started
    "hunt_addons": True,        # the crash finder also tests add-on files next to witcher3.exe
}


def data_dir():
    override = os.environ.get("W3MM_DATA")
    return util.norm(override) if override else os.path.join(local_appdata(), APP_ID)


class Library:
    def __init__(self, folder=None):
        self.folder = folder or data_dir()
        self.lock = threading.RLock()
        os.makedirs(self.folder, exist_ok=True)
        for sub in ("cache", "cache/covers", "backups", "logs", "tmp"):
            os.makedirs(os.path.join(self.folder, sub), exist_ok=True)
        self.path = os.path.join(self.folder, "library.json")
        data = util.read_json(self.path, {})
        if not isinstance(data, dict):
            data = {}
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update({k: v for k, v in (data.get("settings") or {}).items() if k in DEFAULT_SETTINGS})
        self.items = data.get("items") if isinstance(data.get("items"), dict) else {}
        self.packages = data.get("packages") if isinstance(data.get("packages"), dict) else {}
        self.dismissed = set(data.get("dismissed") or [])
        self.baseline_done = bool(data.get("baseline_done"))
        # smaller records: the crash finder's state, the last moment the game worked, crashes seen, the game version
        self.extra = data.get("extra") if isinstance(data.get("extra"), dict) else {}
        self._dirty = False

    # -- paths ---------------------------------------------------------------------

    @property
    def covers_dir(self):
        return os.path.join(self.folder, "cache", "covers")

    @property
    def backups_dir(self):
        return os.path.join(self.folder, "backups")

    @property
    def tmp_dir(self):
        return os.path.join(self.folder, "tmp")

    def cache_path(self, name):
        return os.path.join(self.folder, "cache", name)

    # -- saving --------------------------------------------------------------------

    def save(self):
        with self.lock:
            util.write_json(self.path, {
                "version": 1, "settings": self.settings, "items": self.items, "packages": self.packages,
                "dismissed": sorted(self.dismissed), "baseline_done": self.baseline_done, "extra": self.extra,
            })
            self._dirty = False

    def touch(self):
        self._dirty = True

    def save_if_dirty(self):
        if self._dirty:
            self.save()

    # -- items ---------------------------------------------------------------------

    def item(self, item_id):
        with self.lock:
            record = self.items.get(item_id)
            if record is None:
                record = {"first_seen": time.time(), "seen": False}
                self.items[item_id] = record
                self._dirty = True
            return record

    def peek(self, item_id):
        return self.items.get(item_id) or {}

    def update_item(self, item_id, **changes):
        with self.lock:
            record = self.item(item_id)
            for key, value in changes.items():
                if value is None:
                    record.pop(key, None)
                else:
                    record[key] = value
            self._dirty = True
            return record

    def forget_missing(self, present_ids):
        """Drop records of mods that are gone, but keep them a while so a renamed or
        re-enabled mod gets its name and cover back."""
        with self.lock:
            now = time.time()
            for item_id in list(self.items):
                record = self.items[item_id]
                if item_id in present_ids:
                    if record.pop("gone_since", None) is not None:
                        self._dirty = True
                    continue
                gone = record.setdefault("gone_since", now)
                if gone == now:
                    self._dirty = True
                if now - gone > 60 * 86400:
                    del self.items[item_id]
                    self._dirty = True

    # -- packages (things this manager installed) ------------------------------------

    def new_package_id(self):
        with self.lock:
            n = 1
            while "p%d" % n in self.packages:
                n += 1
            return "p%d" % n

    def package_of(self, kind, name):
        """The package that owns a mod / dlc folder or a menu file, by name."""
        wanted = name.casefold()
        with self.lock:
            for pid, pkg in self.packages.items():
                if any(n.casefold() == wanted for n in pkg.get(kind, [])):
                    return pid
        return None
