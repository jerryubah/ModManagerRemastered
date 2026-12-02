"""Reads what is really installed: the game's Mods and dlc folders, the options-menu files,
the mods the in-game Mods menu (mod.io) installed, and the settings that order them.

The folders are the source of truth. A mod copied in by hand is found exactly like one the
manager installed; the scan then works out what it is from what is inside it.
"""

import hashlib
import os
import re
import time
import xml.etree.ElementTree as ET

from . import bundle, scripts, settings_files, util
from .game import GAME_MENUS, MODIO_GAME_ID, modio_root
from .util import ci_child

ARCHIVE_EXT = (".zip", ".7z", ".rar")
TEXT_EXT = (".txt", ".md", ".settings", ".ini", ".nfo", ".url")
NEXUS_URL = re.compile(r"nexusmods\.com/(?:games/)?witcher3/mods/(\d+)", re.I)
REMASTERED_RELEASE = 1790640000.0     # 2026-09-29 00:00 UTC: Remastered (5.00) came out
# kinds of file that best tell one mod's upload from another's, best first (see pick_sample)
SAMPLE_KINDS = (".ws", ".bundle", ".w3strings", ".xml", ".csv", ".cache", ".store", ".json")
SAMPLE_SIZE = 5


def strip_disabled(name):
    return name[:-9] if name.casefold().endswith(".disabled") else name


# ------------------------------------------------------------------ one mod / dlc folder

def scan_folder(folder):
    """Everything worth knowing about one mod or DLC folder, as plain data that can be cached."""
    data = {
        "has_content": False, "files": 0, "size": 0, "mtime": 0.0,
        "scripts": {},          # path under content\scripts (lower case, backslashes) -> [sha1, mtime, utf16]
        "blobs": 0, "bundles": [], "bundle_files": [], "bundle_errors": [],
        "strings": [], "caches": [], "info": None, "script": None,
        "nexus_ids": [], "readme": "", "bindings": "", "nested": [], "package_like": False,
        "disabled_files": 0, "other_files": 0,
        "sample": [],           # a few [relative path, size] pairs used to check a mod page against these files
    }
    content = ci_child(folder, "content")
    data["has_content"] = os.path.isdir(content)
    info = scripts.ScriptInfo()
    nexus_ids = []
    pool = []
    for rel, path in util.walk_files(folder):
        try:
            st = os.stat(path)
        except OSError:
            continue
        data["files"] += 1
        data["size"] += st.st_size
        data["mtime"] = max(data["mtime"], st.st_mtime)
        low = rel.casefold()
        if low.endswith(".disabled"):
            data["disabled_files"] += 1
            low = low[:-9]
        name = low.rsplit("/", 1)[-1]
        if not name.startswith(".mmr-"):           # not a half-written file of the manager's own
            pool.append((strip_disabled(rel), st.st_size))
        in_content = low.startswith("content/")
        if in_content and low.startswith("content/scripts/") and name.endswith(".ws"):
            try:
                with open(path, "rb") as f:
                    raw = f.read(8 << 20)
            except OSError:
                continue
            text, encoding, _bom = util.decode_bytes(raw)
            key = low[len("content/scripts/"):].replace("/", "\\")
            data["scripts"][key] = [hashlib.sha1(raw).hexdigest()[:20], int(st.st_mtime), encoding.startswith("utf-16")]
            info.merge(scripts.parse(text))
        elif in_content and name.endswith(".rsblob"):
            data["blobs"] += 1
        elif in_content and name.endswith(".bundle"):
            try:
                entries = bundle.read_index(path)
                data["bundles"].append([rel, len(entries)])
                for depot, size, crc in entries:
                    if depot.casefold() != "strings.list":
                        data["bundle_files"].append([depot.casefold(), size, crc])
            except bundle.BundleError as exc:
                data["bundle_errors"].append([rel, str(exc)])
        elif in_content and name.endswith(".w3strings"):
            data["strings"].append(name[:-10])
        elif in_content and name.endswith(".cache"):
            data["caches"].append([name, st.st_size])
        elif low == "content/info.json":
            data["info"] = read_info_json(path)
        elif name.endswith(TEXT_EXT) and st.st_size <= 512 * 1024:
            text = util.read_text(path, 512 * 1024).text
            nexus_ids += NEXUS_URL.findall(text)
            if "readme" in name and not data["readme"]:
                data["readme"] = text[:6000]
            if not data["bindings"] and settings_files.looks_like_bindings(text):
                data["bindings"] = text[:65536]
        else:
            data["other_files"] += 1
    data["script"] = info.to_json()
    seen = []
    for n in nexus_ids:
        if n not in seen:
            seen.append(n)
    data["nexus_ids"] = [int(n) for n in seen[:5]]
    data["sample"] = pick_sample(pool)
    if not data["has_content"]:
        data["nested"], data["package_like"] = find_nested(folder)
    return data


def pick_sample(pool, limit=SAMPLE_SIZE):
    """A few of a folder's files, as [path inside the folder, size], to look for in mod pages' uploads.

    Files under content are what a mod is; scripts, bundles and string files come first because their
    names and sizes differ most from one mod to the next. Each file name is used once, larger files first.
    """
    content = [p for p in pool if p[0].casefold().startswith("content/")]
    candidates = content or pool

    def order(entry):
        ext = os.path.splitext(entry[0])[1].casefold()
        return (SAMPLE_KINDS.index(ext) if ext in SAMPLE_KINDS else len(SAMPLE_KINDS), -entry[1], entry[0].casefold())

    sample, names = [], set()
    for rel, size in sorted(candidates, key=order):
        name = rel.rsplit("/", 1)[-1].casefold()
        if size <= 0 or name in names:
            continue
        names.add(name)
        sample.append([rel, int(size)])
        if len(sample) == limit:
            break
    return sample


def read_info_json(path):
    """REDkit's descriptor (content\\info.json): the mod's own name, version and dependencies."""
    raw = util.read_text(path, 256 * 1024).text
    try:
        import json
        value = json.loads(raw)
    except ValueError:
        # REDkit files are plain JSON, but be forgiving about trailing commas
        try:
            value = json.loads(re.sub(r",\s*([}\]])", r"\1", raw))
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None
    deps = []
    for dep in value.get("dependencies") or []:
        if isinstance(dep, str) and dep.strip():
            deps.append(dep.strip())
        elif isinstance(dep, dict) and isinstance(dep.get("name"), str) and dep["name"].strip():
            deps.append(dep["name"].strip())

    def text(key):
        v = value.get(key)
        return v.strip() if isinstance(v, str) else ""

    return {
        "name": text("modName") or text("name"), "id": text("name"), "version": text("version"),
        "author": text("author"), "description": text("description"), "game_version": text("gameVersion"),
        "dependencies": deps,
        "loose": value.get("useLooseScripts") if isinstance(value.get("useLooseScripts"), bool) else None,
    }


def find_nested(folder, depth=3):
    """Mod folders hiding inside a folder that is not one itself (a download unpacked one level too deep).

    Returns ([relative paths of folders that hold a 'content' folder], looks like a whole package).
    """
    found = []
    package_like = False
    stack = [("", folder, 0)]
    while stack:
        rel, current, level = stack.pop()
        try:
            children = sorted(os.listdir(current), key=str.casefold)
        except OSError:
            continue
        for child in children:
            path = os.path.join(current, child)
            if not os.path.isdir(path):
                continue
            child_rel = child if not rel else rel + "/" + child
            if os.path.isdir(ci_child(path, "content")):
                found.append(child_rel)
                continue
            if child.casefold() in ("mods", "dlc", "dlcs", "bin"):
                package_like = True
            if level + 1 < depth:
                stack.append((child_rel, path, level + 1))
    return sorted(found, key=str.casefold), package_like


class FolderCache:
    """Remembers a folder's scan until its files change (count, total size or newest date)."""

    VERSION = 6

    def __init__(self, path):
        self.path = path
        data = util.read_json(path, {})
        self.entries = data.get("entries", {}) if isinstance(data, dict) and data.get("version") == self.VERSION else {}
        self.used = set()
        self.dirty = False

    def get(self, folder):
        key = os.path.normcase(folder)
        self.used.add(key)
        signature = util.tree_signature(folder)
        entry = self.entries.get(key)
        if entry and entry.get("sig") == signature:
            return entry["data"]
        data = scan_folder(folder)
        self.entries[key] = {"sig": signature, "data": data}
        self.dirty = True
        return data

    def save(self):
        stale = [k for k in self.entries if k not in self.used]
        for key in stale:
            del self.entries[key]
        if self.dirty or stale:
            try:
                util.write_json(self.path, {"version": self.VERSION, "entries": self.entries})
            except OSError:
                pass
            self.dirty = False


# ---------------------------------------------------------------------------- menus

def parse_menu(path):
    """One options-menu XML: its groups, where they sit under Options, and how many settings each has."""
    name = os.path.basename(path)
    result = {"file": strip_disabled(name), "disk_name": name, "path": path,
              "enabled": not name.casefold().endswith(".disabled"), "groups": [], "error": None}
    try:
        result["size"] = os.path.getsize(path)
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        result["error"] = str(exc)
        return result
    except OSError as exc:
        result["error"] = str(exc)
        return result
    for group in root.iter("Group"):
        gid = (group.get("id") or "").strip()
        if not gid:
            continue
        result["groups"].append({
            "id": gid, "display": (group.get("displayName") or "").strip(),
            "vars": [v.get("id") for v in group.iter("Var") if v.get("id")],
        })
    return result


# ---------------------------------------------------------------------------- mod.io

def read_modio(game):
    """The mods the in-game Mods menu installed: where they are, their names and logos."""
    root = modio_root()
    if not root:
        return {"root": None, "mods": []}
    base = os.path.join(root, MODIO_GAME_ID)
    state = util.read_json(os.path.join(base, "metadata", "state.json"), {})
    config = settings_files.read_modio_config(game.modio_config_path())
    mods = []
    for entry in (state.get("Mods") if isinstance(state, dict) else None) or []:
        if not isinstance(entry, dict):
            continue
        try:
            mod_id = int(entry.get("ID"))
        except (TypeError, ValueError):
            continue
        package = entry.get("PathOnDisk") if isinstance(entry.get("PathOnDisk"), str) else ""
        if not package or not os.path.isdir(package):
            guess = os.path.join(base, "mods", str(mod_id))
            package = guess if os.path.isdir(guess) else ""
        profile = entry.get("Profile") if isinstance(entry.get("Profile"), dict) else {}
        logo = profile.get("logo") if isinstance(profile.get("logo"), dict) else {}
        modfile = profile.get("modfile") if isinstance(profile.get("modfile"), dict) else {}
        author = profile.get("submitted_by") if isinstance(profile.get("submitted_by"), dict) else {}
        logo_file = ""
        logo_dir = os.path.join(base, "cache", "mods", str(mod_id), "logos")
        try:
            images = [f for f in os.listdir(logo_dir) if f.casefold().endswith((".png", ".jpg", ".jpeg", ".webp"))]
            if images:
                # prefer the mid-size thumbnail, then the biggest file
                images.sort(key=lambda f: (0 if "640" in f else 1 if "1280" in f else 2,
                                           -os.path.getsize(os.path.join(logo_dir, f))))
                logo_file = os.path.join(logo_dir, images[0])
        except OSError:
            pass
        if config:
            # the game lists the mods it has switched on; one it left out is off
            enabled, priority = config.get(mod_id, (False, None))
            if enabled is None:
                enabled = True
        else:
            enabled, priority = None, None      # no list to go by
        folders = {"mods": [], "dlc": []}
        for sub in ("mods", "dlc"):
            parent = ci_child(package, sub) if package else ""
            if parent and os.path.isdir(parent):
                for name in sorted(os.listdir(parent), key=str.casefold):
                    if os.path.isdir(os.path.join(parent, name)):
                        folders[sub].append(os.path.join(parent, name))

        def s(value):
            return value if isinstance(value, str) else ""

        mods.append({
            "id": mod_id, "name": s(profile.get("name")) or "mod.io mod %d" % mod_id,
            "summary": s(profile.get("summary")), "url": s(profile.get("profile_url")),
            "author": s(author.get("username")), "version": s(modfile.get("version")),
            "logo_url": s(logo.get("thumb_640x360")) or s(logo.get("thumb_1280x720")) or s(logo.get("thumb_320x180")) or s(logo.get("original")),
            "logo_file": logo_file, "path": package, "state": entry.get("State"),
            "enabled": enabled, "priority": priority, "mod_folders": folders["mods"], "dlc_folders": folders["dlc"],
        })
    mods.sort(key=lambda m: (m["priority"] is None, m["priority"] or 0, m["name"].casefold()))
    return {"root": root, "mods": mods}


# ----------------------------------------------------------------------------- scan

class ModFolder:
    """One folder the game would load as a mod: in Mods, or inside a mod.io package."""

    def __init__(self, disk_name, path, data, modio_id=None):
        self.disk_name = disk_name
        self.tilde = disk_name.startswith("~")
        self.name = disk_name.lstrip("~")
        self.path = path
        self.data = data
        self.modio_id = modio_id
        self.settings_enabled = True
        self.priority = None
        self.valid_name = self.name.casefold().startswith("mod")
        self.enabled = False
        self.order = None       # place in the load order among enabled mods, 1 = wins
        self.position = None    # place in the list of all local mods (enabled or not)
        self.item = None
        self._script = None

    @property
    def script(self):
        if self._script is None:
            self._script = scripts.ScriptInfo.from_json(self.data.get("script") or {})
        return self._script

    @property
    def scripts_used(self):
        """False when the game ignores the loose scripts: a compiled blob takes their place."""
        if not self.data["scripts"]:
            return False
        info = self.data.get("info") or {}
        return not (self.data["blobs"] and info.get("loose") is not True)

    @property
    def merged(self):
        return "merged" in self.name.casefold()


class DlcFolder:
    def __init__(self, name, path, data, modio_id=None):
        self.name = name
        self.path = path
        self.data = data
        self.modio_id = modio_id
        files = data["files"]
        self.enabled = not (files and data["disabled_files"] == files)
        self.partial = bool(data["disabled_files"]) and data["disabled_files"] != files
        self.item = None


class Item:
    """One mod as the user thinks of it: its mod folders, DLC folders, menu files and extras."""

    def __init__(self, item_id, kind):
        self.id = item_id
        self.kind = kind          # local | modio
        self.mods = []
        self.dlcs = []
        self.menus = []
        self.package = None       # id of the install record, when the manager installed it
        self.modio = None

    @property
    def primary(self):
        return self.mods[0] if self.mods else None

    @property
    def folder_name(self):
        if self.mods:
            return self.mods[0].name
        if self.dlcs:
            return self.dlcs[0].name
        return self.id


class Scan:
    """The result of one scan, as objects. state.py turns it into what the UI shows."""

    def __init__(self, game):
        self.game = game
        self.time = time.time()
        self.items = []
        self.mod_folders = []       # every ModFolder, local and mod.io
        self.dlc_folders = []
        self.menus = []             # mod menus (not the game's own)
        self.game_groups = set()    # group ids the game's own menus define (lower case)
        self.menu_dir_exists = False
        self.unassigned_menus = []
        self.strays = []            # things in Mods that are not mod folders
        self.switches = {}
        self.settings = None
        self.modio = {"root": None, "mods": []}
        self.input_actions = None   # None when input.settings is missing
        self.signature = None

    def item_by_id(self, item_id):
        for item in self.items:
            if item.id == item_id:
                return item
        return None

    def local_folders(self):
        return [m for m in self.mod_folders if m.modio_id is None]


def quick_signature(game):
    """A cheap fingerprint of everything a scan looks at, to notice changes without scanning."""
    parts = []

    def listing(folder, deep=0):
        try:
            with os.scandir(folder) as it:
                for entry in sorted(it, key=lambda e: e.name.casefold()):
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    parts.append("%s|%d|%d" % (entry.path, st.st_mtime_ns, st.st_size if entry.is_file() else 0))
                    if deep and entry.is_dir():
                        listing(entry.path, deep - 1)
        except OSError:
            parts.append("missing:" + folder)

    listing(game.mods_dir, 1)       # the mod folders and what is directly inside each
    listing(game.dlc_dir, 1)
    listing(game.menu_dir)
    for path in (game.mods_settings_path(), game.user_settings_path(), game.input_settings_path(), game.modio_config_path()):
        try:
            st = os.stat(path)
            parts.append("%s|%d|%d" % (path, st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append("missing:" + path)
    root = modio_root()
    if root:
        listing(os.path.join(root, MODIO_GAME_ID, "metadata"))
        listing(os.path.join(root, MODIO_GAME_ID, "mods"), 1)
    return hashlib.sha1("\n".join(parts).encode("utf-8", "replace")).hexdigest()


def scan(game, library, cache=None):
    """Read the game's folders and group what is there into mods."""
    result = Scan(game)
    cache = cache or FolderCache(library.cache_path("folders.json"))
    settings = settings_files.ModsSettings(game.mods_settings_path())
    result.settings = settings
    result.switches = settings_files.read_mod_switches(game.user_settings_path())
    if os.path.isfile(game.input_settings_path()):
        result.input_actions = settings_files.bound_actions(game.input_settings_path())

    # ---- Mods -------------------------------------------------------------------
    local = []
    try:
        names = sorted(os.listdir(game.mods_dir), key=str.casefold)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(game.mods_dir, name)
        if not os.path.isdir(path):
            if name.casefold().endswith(ARCHIVE_EXT):
                result.strays.append({"kind": "archive", "name": name, "path": path})
            continue
        if name.startswith(".") or name.casefold() in ("_modmanagertrash",):
            continue
        data = cache.get(path)
        if not data["has_content"]:
            result.strays.append({"kind": "wrapper" if data["nested"] else "empty", "name": name, "path": path,
                                  "nested": data["nested"], "package_like": data["package_like"],
                                  "files": data["files"], "size": data["size"]})
            continue
        folder = ModFolder(name, path, data)
        folder.settings_enabled, folder.priority = settings.get(folder.name)
        folder.enabled = folder.valid_name and not folder.tilde and folder.settings_enabled
        local.append(folder)

    # ---- dlc --------------------------------------------------------------------
    dlcs = []
    try:
        names = sorted(os.listdir(game.dlc_dir), key=str.casefold)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(game.dlc_dir, name)
        if not os.path.isdir(path) or game.is_official_dlc(name) or name.startswith("."):
            continue
        data = cache.get(path)
        if not data["has_content"] and not data["files"]:
            continue
        dlcs.append(DlcFolder(name, path, data))

    # ---- menus ------------------------------------------------------------------
    menus = []
    result.menu_dir_exists = os.path.isdir(game.menu_dir)
    if result.menu_dir_exists:
        for name in sorted(os.listdir(game.menu_dir), key=str.casefold):
            base = strip_disabled(name)
            if not base.casefold().endswith(".xml"):
                continue
            path = os.path.join(game.menu_dir, name)
            if not os.path.isfile(path):
                continue
            menu = parse_menu(path)
            if base.casefold() in GAME_MENUS:
                result.game_groups |= {g["id"].casefold() for g in menu["groups"]}
                continue
            menus.append(menu)

    # ---- mod.io -----------------------------------------------------------------
    result.modio = read_modio(game)
    modio_items = []
    for mod in result.modio["mods"]:
        item = Item("io:%d" % mod["id"], "modio")
        item.modio = mod
        on = mod["enabled"] is not False
        for path in mod["mod_folders"]:
            folder = ModFolder(os.path.basename(path), path, cache.get(path), modio_id=mod["id"])
            folder.priority = mod["priority"]
            folder.enabled = on
            folder.item = item
            item.mods.append(folder)
        for path in mod["dlc_folders"]:
            dlc = DlcFolder(os.path.basename(path), path, cache.get(path), modio_id=mod["id"])
            dlc.enabled = on
            dlc.item = item
            item.dlcs.append(dlc)
        modio_items.append(item)

    # ---- group local things into mods -------------------------------------------
    items = []
    by_package = {}
    free_mods, free_dlcs, free_menus = [], [], []
    for folder in local:
        pid = library.package_of("mods", folder.name)
        (by_package.setdefault(pid, {"mods": [], "dlcs": [], "menus": []})["mods"] if pid else free_mods).append(folder)
    for dlc in dlcs:
        pid = library.package_of("dlcs", dlc.name)
        (by_package.setdefault(pid, {"mods": [], "dlcs": [], "menus": []})["dlcs"] if pid else free_dlcs).append(dlc)
    for menu in menus:
        pid = library.package_of("menus", menu["file"])
        (by_package.setdefault(pid, {"mods": [], "dlcs": [], "menus": []})["menus"] if pid else free_menus).append(menu)

    for pid, parts in by_package.items():
        if not parts["mods"] and not parts["dlcs"]:
            free_menus += parts["menus"]      # only its menu file is left: treat that as a loose file
            continue
        item = Item("p:" + pid, "local")
        item.package = pid
        item.mods, item.dlcs, item.menus = parts["mods"], parts["dlcs"], parts["menus"]
        items.append(item)
    used_ids = set()
    for folder in free_mods:
        item_id = "m:" + folder.name.casefold()
        n = 2
        while item_id in used_ids:          # modX next to ~modX: two folders, two entries
            item_id = "m:%s#%d" % (folder.name.casefold(), n)
            n += 1
        used_ids.add(item_id)
        item = Item(item_id, "local")
        item.mods.append(folder)
        items.append(item)

    # a DLC folder joins the mod it is named after; otherwise it is a mod of its own
    def affinity(a, b):
        ka, kb = util.norm_key(util.strip_mod_prefix(a)), util.norm_key(util.strip_mod_prefix(b))
        if not ka or not kb:
            return 0
        if ka == kb:
            return 3
        if min(len(ka), len(kb)) >= 5 and (ka.startswith(kb) or kb.startswith(ka)):
            return 2
        if min(len(ka), len(kb)) >= 6 and (ka in kb or kb in ka):
            return 1
        return 0

    for dlc in free_dlcs:
        best, score = None, 0
        for item in items:
            for folder in item.mods:
                s = affinity(dlc.name, folder.name)
                if s > score:
                    best, score = item, s
        if best is None:
            best = Item("d:" + dlc.name.casefold(), "local")
            items.append(best)
        best.dlcs.append(dlc)

    # a menu file joins the mod whose scripts read its settings, else the one it is named after
    for menu in free_menus:
        groups = {g["id"].casefold() for g in menu["groups"]}
        best, score = None, 0
        for item in items:
            for folder in item.mods:
                reads = {g.casefold() for g, _v in folder.script.menu_reads}
                s = 0
                if groups and reads & groups:
                    s = 5
                else:
                    s = affinity(os.path.splitext(menu["file"])[0], folder.name)
                    if not s and groups:
                        # no scripts to look at (a compiled mod): a group named after the mod is a good sign
                        s = max(affinity(g, folder.name) for g in groups) and 1
                if s > score:
                    best, score = item, s
        if best is None:
            result.unassigned_menus.append(menu)
        else:
            best.menus.append(menu)

    for item in items:
        for folder in item.mods:
            folder.item = item
        for dlc in item.dlcs:
            dlc.item = item
        item.mods.sort(key=lambda f: f.name.upper())

    # ---- load order ---------------------------------------------------------------
    # mod.io first, then local mods: lowest priority number first, unlisted mods after, by name
    modio_folders = [f for it in modio_items for f in it.mods]
    ordered_local = sorted(local, key=lambda f: (f.priority is None, f.priority or 0, f.name.upper()))
    for i, folder in enumerate(ordered_local):
        folder.position = i + 1
    rank = 0
    for folder in sorted(modio_folders, key=lambda f: (f.priority is None, f.priority or 0, f.name.upper())) + ordered_local:
        if folder.enabled:
            rank += 1
            folder.order = rank

    result.items = modio_items + items
    result.mod_folders = modio_folders + ordered_local
    result.dlc_folders = [d for it in modio_items for d in it.dlcs] + dlcs
    result.menus = menus
    cache.save()
    return result
