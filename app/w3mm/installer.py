"""Everything that changes the game's folders: install, update, enable / disable, remove
(with undo), load order, and the one-click fixes.

Rules every operation keeps:
  * it only touches Mods\\<folder>, dlc\\<folder> (never CD PROJEKT's own), mod menu files, files it
    installed under bin\\, and the three settings files in Documents\\The Witcher 3;
  * nothing is deleted: what is removed or replaced goes to the manager's own trash folder inside the
    game folder, from where it can be put back;
  * settings files are backed up before they are written.
"""

import hashlib
import json
import os
import re
import shutil
import time
import uuid
import zipfile

from . import settings_files, util
from .game import GAME_MENUS
from .scanner import ARCHIVE_EXT, NEXUS_URL, find_nested, strip_disabled
from .util import IS_WINDOWS, ci_child, ci_path

WORK_FOLDER = "_ModManager"       # inside the game folder: trash\ and tmp\
OPTIONAL_HINT = re.compile(r"(?i)\b(optional|options?|alternat\w*|variant\w*|choose|pick\s?one|compat\w*|patch(es)?|add-?ons?|extras?|uninstall\w*|old)\b")
SKIP_DIRS = {"__macosx", ".git", ".svn", ".vs", "$recycle.bin"}
NEVER_INSTALL = (".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".lnk", ".scr", ".com")


class OpError(Exception):
    """An operation that could not be done, with a message meant for the user."""


# ------------------------------------------------------------------------- extraction

def bundled_7zip(app_dir):
    """The 7z.exe shipped with the manager (in the tools folder next to the app folder), or None."""
    if not app_dir:
        return None
    for base in (os.path.dirname(os.path.abspath(app_dir)), app_dir):
        path = os.path.join(base, "tools", "7zip", "7z.exe")
        if os.path.isfile(path):
            return path
    return None


def find_extractors(app_dir=None):
    """Programs that can unpack .7z and .rar, best first: [(kind, path)]."""
    found = []
    bundled = bundled_7zip(app_dir) if IS_WINDOWS else None
    if bundled:
        found.append(("7z", bundled))
    candidates = []
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.environ.get("ProgramW6432", "")):
            if base:
                candidates.append(("7z", os.path.join(base, "7-Zip", "7z.exe")))
                candidates.append(("7z", os.path.join(base, "NanaZip", "NanaZipC.exe")))
                candidates.append(("unrar", os.path.join(base, "WinRAR", "UnRAR.exe")))
        candidates.append(("tar", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")))
    for kind, name in (("7z", "7z"), ("7z", "7zz"), ("7z", "7za"), ("tar", "bsdtar"), ("unrar", "unrar")):
        path = shutil.which(name)
        if path:
            candidates.append((kind, path))
    for kind, path in candidates:
        if os.path.isfile(path) and (kind, path) not in found:
            found.append((kind, path))
    return found


def _extract_zip(archive, dest):
    """Unpack a .zip with the standard library, keeping file dates and refusing paths that leave `dest`."""
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = info.filename
            if not (info.flag_bits & 0x800):
                # old zips store names in the DOS code page; Python assumed cp437
                try:
                    name = name.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            parts = [p for p in re.split(r"[\\/]+", name) if p not in ("", ".")]
            if not parts or any(p == ".." or not util.safe_name(p) for p in parts) or re.match(r"^[A-Za-z]:", name):
                continue
            target = os.path.join(dest, *parts)
            if info.is_dir() or name.endswith(("/", "\\")):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            try:
                stamp = time.mktime(info.date_time + (0, 0, -1))
                os.utime(target, (stamp, stamp))
            except (OverflowError, ValueError, OSError):
                pass


def extract(archive, dest, app_dir=None, timeout=3600):
    """Unpack an archive into `dest` with whatever this PC has. Raises OpError with what went wrong."""
    os.makedirs(dest, exist_ok=True)
    ext = os.path.splitext(archive)[1].casefold()
    errors = []
    tools = find_extractors(app_dir)
    if ext == ".zip":
        try:
            _extract_zip(archive, dest)
            return "zip"
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError) as exc:
            errors.append("built-in zip: %s" % exc)     # e.g. Deflate64 or a password: let 7-Zip try
    for kind, tool in tools:
        if kind == "7z":
            args = [tool, "x", archive, "-o" + dest, "-y", "-aoa", "-bso0", "-bsp0", "-p"]
        elif kind == "tar":
            args = [tool, "-xf", archive, "-C", dest]
        elif ext == ".rar":
            args = [tool, "x", "-y", "-o+", "-p-", archive, dest + os.sep]
        else:
            continue
        code, _out, err = util.run_hidden(args, timeout=timeout)
        if code == 0:
            return kind
        message = (err or "").strip().splitlines()
        errors.append("%s: %s" % (os.path.basename(tool), message[-1] if message else "exit code %d" % code))
        # start clean for the next tool
        for entry in os.listdir(dest):
            util.remove_tree(os.path.join(dest, entry))
    if not tools and ext != ".zip":
        raise OpError("No program that can unpack %s files was found. Install 7-Zip (free, 7-zip.org) and try again."
                      % ext)
    wrong_password = any("password" in e.casefold() or "encrypted" in e.casefold() for e in errors)
    raise OpError("The archive could not be unpacked%s. %s" % (
        " (it is password protected)" if wrong_password else "", " / ".join(errors)[:600]))


def parse_nexus_filename(filename):
    """('Mod Name', mod id, version) from a download's file name.

    A Nexus download ('Name-1234-2-5-1-1790000000.zip') gives all three. Any other name gives its stem with
    a trailing version split off ('Name 2.5.1.zip', 'Name-v1.0.zip' -> 'Name', None, '2.5.1'), else (stem, None, '').
    """
    stem = os.path.splitext(re.split(r"[\\/]", filename)[-1])[0]
    stem = re.sub(r"\s*\(\d+\)$", "", stem)
    m = re.match(r"^(?P<name>.+?)-(?P<id>\d{1,6})-(?P<ver>[0-9A-Za-z][0-9A-Za-z.\-]*?)-(?P<ts>\d{9,11})$", stem)
    if m:
        return m.group("name").strip(" -_"), int(m.group("id")), m.group("ver").replace("-", ".")
    m = re.match(r"^(?P<name>.*?[^\s_\-])[\s_\-]+[vV]?(?P<ver>\d+(?:\.\d+)+[a-z]?)$", stem)
    if m:
        return m.group("name"), None, m.group("ver")
    return stem, None, ""


def file_md5(path, progress=None):
    digest = hashlib.md5()
    done = 0
    total = max(1, os.path.getsize(path))
    with open(path, "rb") as f:
        while True:
            block = f.read(4 << 20)
            if not block:
                break
            digest.update(block)
            done += len(block)
            if progress:
                progress(done / total)
    return digest.hexdigest()


def sanitize_folder(name):
    """A safe folder name from any text."""
    name = re.sub(r"[^\w\-]+", "_", name, flags=re.ASCII).strip("_")
    return name or "Mod"


def mod_name_for(name):
    name = sanitize_folder(name)
    return name if name.casefold().startswith("mod") else "mod" + name[:1].upper() + name[1:]


# --------------------------------------------------------------------------- planning

def analyze_tree(root, game, label=""):
    """What a download (already unpacked into `root`) would install. Returns a plan dict."""
    components = []
    notes = []
    bindings = []
    priorities = []
    readme = ""
    nexus_ids = []
    bin_files = []

    def add(kind, name, rel, **extra):
        comp = {"key": "c%d" % len(components), "kind": kind, "name": name, "rel": rel, "selected": True, "optional": False}
        comp.update(extra)
        components.append(comp)
        return comp

    def walk(current, rel, inside_bin):
        nonlocal readme
        try:
            entries = sorted(os.listdir(current), key=str.casefold)
        except OSError:
            return
        base = os.path.basename(current)
        parent = os.path.basename(os.path.dirname(current))
        has_content = any(e.casefold() == "content" and os.path.isdir(os.path.join(current, e)) for e in entries)
        if has_content and rel:
            clean = base.lstrip("~")
            low = clean.casefold()
            if parent.casefold() in ("dlc", "dlcs") or (low.startswith("dlc") and not low.startswith("mod")):
                if game.is_official_dlc(clean):
                    notes.append("%s is one of the game's own DLC folders and was left out." % clean)
                else:
                    count, size, _ = util.tree_stats(current)
                    add("dlc", clean, rel, files=count, size=size)
            else:
                count, size, _ = util.tree_stats(current)
                target = clean if low.startswith("mod") else mod_name_for(clean)
                comp = add("mod", target, rel, files=count, size=size)
                if target != clean:
                    comp["renamed_from"] = clean
            return
        in_menu_dir = rel.replace("\\", "/").casefold().endswith("bin/config/r4game/user_config_matrix/pc")
        for entry in entries:
            path = os.path.join(current, entry)
            child_rel = entry if not rel else rel + "/" + entry
            low = entry.casefold()
            if os.path.isdir(path):
                if low in SKIP_DIRS:
                    continue
                walk(path, child_rel, inside_bin or low == "bin")
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if low.endswith(".xml") and (in_menu_dir or _is_menu_xml(path)):
                if low in GAME_MENUS:
                    notes.append("%s would replace one of the game's own menu files and was left out. "
                                 "If the mod needs it, follow its instructions by hand." % entry)
                else:
                    add("menu", entry, child_rel, files=1, size=size)
            elif inside_bin and not in_menu_dir:
                parts = child_rel.replace("\\", "/").split("/")
                idx = max(i for i, p in enumerate(parts) if p.casefold() == "bin")
                target = "/".join(["bin"] + parts[idx + 1:])
                if low.endswith(NEVER_INSTALL) or low == "steam_api64.dll":
                    notes.append("%s is a program and was left out." % target)
                else:
                    bin_files.append({"rel": child_rel, "target": target, "size": size})
            elif low.endswith((".txt", ".md", ".settings", ".ini")) and size <= 512 * 1024:
                text = util.read_text(path, 512 * 1024).text
                nexus_ids.extend(int(n) for n in NEXUS_URL.findall(text))
                if low == "mods.settings" or low.endswith(".mods.settings"):
                    frag = settings_files.ModsSettings(path)
                    for name in frag.names():
                        _en, prio = frag.get(name)
                        if prio is not None:
                            priorities.append([name, prio])
                elif settings_files.looks_like_bindings(text):
                    bindings.append(text)
                if "readme" in low and not readme:
                    readme = text[:6000]

    walk(root, "", False)

    if not any(c["kind"] in ("mod", "dlc") for c in components):
        # no <name>\content anywhere: maybe the download IS the content of one mod
        try:
            top = os.listdir(root)
        except OSError:
            top = []
        low_top = {e.casefold() for e in top}
        guess = mod_name_for(label or os.path.basename(root))
        if "content" in low_top and os.path.isdir(ci_child(root, "content")):
            count, size, _ = util.tree_stats(root)
            add("mod", guess, "", files=count, size=size, renamed_from="(the download itself)")
        elif any(e.endswith((".bundle", ".rsblob", ".w3strings")) for e in low_top) or "scripts" in low_top:
            count, size, _ = util.tree_stats(root)
            add("mod", guess, "", files=count, size=size, wrap_content=True, renamed_from="(loose content files)")
    if bin_files:
        add("bin", "Files for the game's bin folder", "", files=len(bin_files), size=sum(b["size"] for b in bin_files),
            entries=bin_files, optional=False)

    # A part is optional when a folder above it says so ("Optional", "Compatibility patches"...). Folders
    # that every part shares say nothing about one part, so they are not looked at.
    parents = [c["rel"].split("/")[:-1] for c in components if c["kind"] in ("mod", "dlc") and c["rel"]]
    shared = 0
    if len(parents) > 1:
        while all(len(p) > shared for p in parents) and len({p[shared].casefold() for p in parents}) == 1:
            shared += 1
    for comp in components:
        if comp["kind"] in ("mod", "dlc") and comp["rel"] and len(parents) > 1:
            own = "/".join(comp["rel"].split("/")[shared:-1])
            comp["optional"] = bool(OPTIONAL_HINT.search(own))

    # the same destination offered more than once is a choice between variants
    groups = {}
    for comp in components:
        if comp["kind"] == "bin":
            continue
        groups.setdefault((comp["kind"], comp["name"].casefold()), []).append(comp)
    for members in groups.values():
        members.sort(key=lambda c: (c["optional"], c["rel"].count("/"), c["rel"].casefold()))
        if len(members) > 1:
            gid = "v:" + members[0]["kind"] + ":" + members[0]["name"].casefold()
            for i, comp in enumerate(members):
                comp["variant"] = gid
                comp["selected"] = i == 0
        elif members[0]["optional"]:
            members[0]["selected"] = False
    if components and not any(c["selected"] and c["kind"] in ("mod", "dlc") for c in components):
        for comp in components:
            if comp["kind"] in ("mod", "dlc"):
                comp["selected"] = True       # everything looked optional: start from the first
                break

    # show the mod itself first, then what belongs to it, then the optional parts
    kind_order = {"mod": 0, "dlc": 1, "menu": 2, "bin": 3}
    components.sort(key=lambda c: (bool(c["optional"]), kind_order[c["kind"]], c["name"].casefold(), c["rel"].casefold()))
    for comp in components:
        if comp["kind"] == "mod":
            comp["exists"] = bool(_existing_mod(game, comp["name"]))
        elif comp["kind"] == "dlc":
            comp["exists"] = os.path.isdir(ci_child(game.dlc_dir, comp["name"]))
        elif comp["kind"] == "menu":
            comp["exists"] = os.path.exists(ci_child(game.menu_dir, comp["name"])) or \
                os.path.exists(ci_child(game.menu_dir, comp["name"] + ".disabled"))
        else:
            comp["exists"] = any(os.path.exists(ci_path(game.root, b["target"])) for b in comp.get("entries", []))
    seen = []
    for n in nexus_ids:
        if n not in seen:
            seen.append(n)
    return {
        "components": components, "notes": notes, "bindings": "\n".join(bindings),
        "bindings_count": len(settings_files.parse_bindings("\n".join(bindings))),
        "priorities": priorities, "readme": readme, "nexus_ids": seen[:5],
    }


def _is_menu_xml(path):
    """True for a loose XML that is an options-menu file (a <UserConfig> with a group under Mods)."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
    except OSError:
        return False
    text = util.decode_bytes(head)[0]
    return "<UserConfig" in text and re.search(r'displayName\s*=\s*"\s*Mods?\b', text, re.I) is not None


def _existing_mod(game, name):
    """Path of an installed mod folder with this name, enabled or disabled (~), or ''."""
    for candidate in (name, "~" + name):
        path = ci_child(game.mods_dir, candidate)
        if os.path.isdir(path):
            return path
    return ""


# ------------------------------------------------------------------------ operations

class Ops:
    def __init__(self, game, library, app_dir=None):
        self.game = game
        self.library = library
        self.app_dir = app_dir
        self.work = os.path.join(game.root, WORK_FOLDER)
        self.plans = {}

    # -- small guards ----------------------------------------------------------------

    def _mod_path(self, disk_name):
        if not util.safe_name(disk_name):
            raise OpError("\"%s\" is not a valid folder name." % disk_name)
        return os.path.join(self.game.mods_dir, disk_name)

    def _dlc_path(self, name):
        if not util.safe_name(name) or self.game.is_official_dlc(name):
            raise OpError("\"%s\" is one of the game's own DLC folders; the manager never changes those." % name)
        return os.path.join(self.game.dlc_dir, name)

    def _menu_path(self, disk_name):
        if not util.safe_name(disk_name) or strip_disabled(disk_name).casefold() in GAME_MENUS:
            raise OpError("\"%s\" is one of the game's own menu files; the manager never changes those." % disk_name)
        return os.path.join(self.game.menu_dir, disk_name)

    def _rename(self, src, dst, what):
        if os.path.lexists(dst):
            raise OpError("%s: \"%s\" already exists." % (what, os.path.basename(dst)))
        try:
            os.rename(src, dst)
        except PermissionError:
            raise OpError("%s: Windows would not let go of \"%s\". Close the game (and any window showing that folder) and try again."
                          % (what, os.path.basename(src)))
        except OSError as exc:
            raise OpError("%s: %s" % (what, exc.strerror or exc))

    def _settings(self):
        return settings_files.ModsSettings(self.game.mods_settings_path())

    # -- trash -----------------------------------------------------------------------

    def _trash_dir(self):
        return os.path.join(self.work, "trash")

    def _new_trash(self, title, reason):
        tid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        folder = os.path.join(self._trash_dir(), tid)
        os.makedirs(folder, exist_ok=True)
        return {"id": tid, "title": title, "reason": reason, "time": time.time(), "entries": [], "settings": [],
                "package": None, "folder": folder, "size": 0}

    def _trash_move(self, trash, path, area):
        """Move a file or folder into a trash entry, remembering where it came from. area: mods|dlc|menu|game"""
        base = {"mods": self.game.mods_dir, "dlc": self.game.dlc_dir, "menu": self.game.menu_dir, "game": self.game.root}[area]
        rel = os.path.relpath(path, base)
        stored = os.path.join(area, rel)
        target = util.unique_path(os.path.join(trash["folder"], stored))
        if os.path.isdir(path):
            trash["size"] += util.tree_stats(path)[1]
        else:
            try:
                trash["size"] += os.path.getsize(path)
            except OSError:
                pass
        try:
            util.move(path, target)
        except PermissionError:
            raise OpError("Windows would not let go of \"%s\". Close the game (and any window showing that folder) and try again."
                          % os.path.basename(path))
        except OSError as exc:
            raise OpError("Could not move \"%s\": %s" % (os.path.basename(path), exc.strerror or exc))
        trash["entries"].append({"area": area, "rel": rel.replace("\\", "/"), "stored": os.path.relpath(target, trash["folder"]).replace("\\", "/")})

    def _trash_save(self, trash):
        if not trash["entries"] and not trash["settings"]:
            util.remove_tree(trash["folder"])
            return None
        manifest = {k: v for k, v in trash.items() if k != "folder"}
        util.write_json(os.path.join(trash["folder"], "manifest.json"), manifest)
        return trash["id"]

    def list_trash(self):
        entries = []
        try:
            names = sorted(os.listdir(self._trash_dir()), reverse=True)
        except OSError:
            names = []
        for name in names:
            manifest = util.read_json(os.path.join(self._trash_dir(), name, "manifest.json"))
            if isinstance(manifest, dict) and manifest.get("id") == name:
                entries.append({"id": name, "title": manifest.get("title", name), "reason": manifest.get("reason", ""),
                                "time": manifest.get("time", 0), "size": manifest.get("size", 0),
                                "parts": [e["rel"] for e in manifest.get("entries", [])]})
        return entries

    def restore_trash(self, trash_id):
        if not util.safe_name(trash_id):
            raise OpError("Unknown entry.")
        folder = os.path.join(self._trash_dir(), trash_id)
        manifest = util.read_json(os.path.join(folder, "manifest.json"))
        if not isinstance(manifest, dict):
            raise OpError("That entry is no longer in the trash.")
        bases = {"mods": self.game.mods_dir, "dlc": self.game.dlc_dir, "menu": self.game.menu_dir, "game": self.game.root}
        moves = []
        for entry in manifest.get("entries", []):
            parts = util.rel_parts(entry["rel"])
            if parts is None or entry["area"] not in bases:
                raise OpError("The trash entry is damaged.")
            target = os.path.join(bases[entry["area"]], *parts)
            if os.path.lexists(target):
                raise OpError("Cannot put \"%s\" back: something with that name is installed again. Remove it first." % parts[-1])
            moves.append((os.path.join(folder, *entry["stored"].split("/")), target))
        for src, dst in moves:
            if os.path.lexists(src):
                util.move(src, dst)
        if manifest.get("settings"):
            settings = self._settings()
            for saved in manifest["settings"]:
                settings.restore(saved)
            settings.save(self.library.backups_dir)
        package = manifest.get("package")
        if isinstance(package, dict) and package.get("id") and package["id"] not in self.library.packages:
            self.library.packages[package["id"]] = package["data"]
            self.library.save()
        util.remove_tree(folder)
        return manifest.get("title", "")

    def purge_trash(self, trash_id=None):
        """Delete one trash entry for good, or all of them."""
        if trash_id is None:
            util.remove_tree(self._trash_dir())
            return
        if not util.safe_name(trash_id):
            raise OpError("Unknown entry.")
        util.remove_tree(os.path.join(self._trash_dir(), trash_id))

    def clean_tmp(self):
        util.remove_tree(os.path.join(self.work, "tmp"))
        try:
            if os.path.isdir(self.work) and not os.listdir(self.work):
                os.rmdir(self.work)
        except OSError:
            pass

    # -- install -----------------------------------------------------------------------

    def analyze(self, source, progress=None):
        """Look into an archive or folder and say what installing it would do. Nothing is installed yet."""
        source = util.norm(os.path.expandvars(os.path.expanduser(source.strip().strip('"'))))
        if not os.path.exists(source):
            raise OpError("\"%s\" was not found." % source)
        plan_id = uuid.uuid4().hex[:12]
        plan = {"id": plan_id, "source": source, "work": "", "md5": "", "inside_game": util.is_inside(source, self.game.mods_dir)}
        label, nexus_id, version = parse_nexus_filename(source)
        if os.path.isdir(source):
            if util.is_inside(self.game.root, source):
                raise OpError("That folder contains the game itself. Pick the mod's own folder or its download.")
            root = source
            plan["kind"] = "folder"
        else:
            if not source.casefold().endswith(ARCHIVE_EXT):
                raise OpError("\"%s\" is not a .zip, .7z or .rar archive." % os.path.basename(source))
            size = os.path.getsize(source)
            try:
                os.makedirs(os.path.join(self.work, "tmp"), exist_ok=True)
                free = shutil.disk_usage(self.work).free
            except OSError:
                raise OpError("The game folder cannot be written to. Close the game, or start the manager as administrator.")
            if free < size * 2 + (64 << 20):
                raise OpError("Not enough free space on the game's drive to unpack this download (%.1f GB free)." % (free / 2 ** 30))
            if progress:
                progress("Unpacking %s" % os.path.basename(source), None)
            work = os.path.join(self.work, "tmp", plan_id)
            try:
                extract(source, work, self.app_dir)
            except OpError:
                util.remove_tree(work)
                raise
            plan["work"] = work
            plan["links_dropped"] = util.strip_links(work)
            root = work
            plan["kind"] = "archive"
            if size <= (4 << 30):
                if progress:
                    progress("Identifying the download", None)
                try:
                    plan["md5"] = file_md5(source)
                except OSError:
                    pass
        plan.update(analyze_tree(root, self.game, label))
        if plan.get("links_dropped"):
            plan["notes"].append("%d link%s inside the download left out: a mod is only files and folders."
                                 % (plan["links_dropped"], " was" if plan["links_dropped"] == 1 else "s were"))
        plan["root"] = root
        plan["label"] = util.pretty_name(label) if label else os.path.basename(source)
        plan["nexus_id"] = nexus_id or (plan["nexus_ids"][0] if plan["nexus_ids"] else None)
        plan["version"] = version
        if not plan["components"]:
            self.discard(plan_id, plan)
            raise OpError("No mod was found in \"%s\". A mod download holds a folder starting with \"mod\" (or \"dlc\") "
                          "that has a \"content\" folder inside." % os.path.basename(source))
        self.plans[plan_id] = plan
        return plan

    def discard(self, plan_id, plan=None):
        plan = plan or self.plans.pop(plan_id, None)
        if plan and plan.get("work"):
            util.remove_tree(plan["work"])

    def commit(self, plan_id, selected, apply_bindings=True, apply_priorities=True, then_remove=False, progress=None):
        """Install the chosen parts of an analyzed download. Returns a summary dict."""
        plan = self.plans.get(plan_id)
        if not plan:
            raise OpError("This install has expired. Start it again.")
        chosen = [c for c in plan["components"] if c["key"] in set(selected)]
        if not chosen:
            raise OpError("Nothing is selected to install.")
        targets = set()
        for comp in chosen:
            key = (comp["kind"], comp["name"].casefold())
            if key in targets and comp["kind"] != "bin":
                raise OpError("Two selected parts would both install as \"%s\". Pick one of them." % comp["name"])
            targets.add(key)
        try:
            os.makedirs(self.game.mods_dir, exist_ok=True)
        except OSError:
            raise OpError("The game folder cannot be written to. Close the game, or start the manager as administrator.")
        move_ok = plan["kind"] == "archive" or (plan["inside_game"] and then_remove)
        trash = self._new_trash(plan["label"], "replaced")
        done = []          # (path created) for rollback
        package = None
        for comp in chosen:
            pid = self.library.package_of({"mod": "mods", "dlc": "dlcs", "menu": "menus"}.get(comp["kind"], "bin"), comp["name"])
            if pid:
                package = pid
                break
        summary = {"mods": [], "dlcs": [], "menus": [], "bin": [], "replaced": [], "bindings": None, "priorities": 0}
        try:
            for comp in chosen:
                src = os.path.join(plan["root"], *comp["rel"].split("/")) if comp["rel"] else plan["root"]
                if progress:
                    progress("Installing %s" % comp["name"], None)
                if comp["kind"] == "mod":
                    old = _existing_mod(self.game, comp["name"])
                    if old:
                        self._trash_move(trash, old, "mods")
                        summary["replaced"].append(comp["name"])
                    dst = self._mod_path(comp["name"])
                    if comp.get("wrap_content"):
                        self._place(src, os.path.join(dst, "content"), move_ok)
                    else:
                        self._place(src, dst, move_ok)
                    done.append(dst)
                    summary["mods"].append(comp["name"])
                elif comp["kind"] == "dlc":
                    dst = self._dlc_path(comp["name"])
                    old = ci_child(self.game.dlc_dir, comp["name"])
                    if os.path.isdir(old):
                        self._trash_move(trash, old, "dlc")
                        summary["replaced"].append(comp["name"])
                    self._place(src, dst, move_ok)
                    done.append(dst)
                    summary["dlcs"].append(comp["name"])
                elif comp["kind"] == "menu":
                    dst = self._menu_path(comp["name"])
                    for existing in (ci_child(self.game.menu_dir, comp["name"]), ci_child(self.game.menu_dir, comp["name"] + ".disabled")):
                        if os.path.isfile(existing):
                            self._trash_move(trash, existing, "menu")
                    self._place(src, dst, move_ok)
                    done.append(dst)
                    summary["menus"].append(comp["name"])
                elif comp["kind"] == "bin":
                    for entry in comp["entries"]:
                        parts = util.rel_parts(entry["target"])
                        if parts is None or parts[0].casefold() != "bin":
                            continue
                        dst = ci_path(self.game.root, *parts)
                        if os.path.isfile(dst):
                            self._trash_move(trash, dst, "game")
                        self._place(os.path.join(plan["root"], *entry["rel"].split("/")), dst, move_ok)
                        done.append(dst)
                        summary["bin"].append("/".join(parts))
        except (OpError, OSError) as exc:
            # put things back the way they were
            for path in reversed(done):
                util.remove_tree(path)
            trash_id = self._trash_save(trash)
            if trash_id:
                try:
                    self.restore_trash(trash_id)
                except OpError:
                    pass
            raise exc if isinstance(exc, OpError) else OpError("Installing failed: %s" % (exc.strerror or exc))
        self._trash_save(trash)
        self._update_filelists(add=summary["menus"])

        if apply_bindings and plan.get("bindings"):
            try:
                summary["bindings"] = settings_files.merge_bindings(self.game.input_settings_path(), plan["bindings"], self.library.backups_dir)
            except OSError as exc:
                summary["bindings"] = {"error": str(exc)}
        if apply_priorities and plan.get("priorities"):
            settings = self._settings()
            wanted = {n.casefold() for n in summary["mods"]}
            for name, priority in plan["priorities"]:
                if name.casefold() in wanted and settings.get(name)[1] is None:
                    settings.set(name, priority=priority)
                    summary["priorities"] += 1
            settings.save(self.library.backups_dir)

        # the record that lets the manager show this as one mod and remove all of it later
        if package is None:
            package = self.library.new_package_id()
            self.library.packages[package] = {"mods": [], "dlcs": [], "menus": [], "bin": []}
        record = self.library.packages[package]
        for key in ("mods", "dlcs", "menus", "bin"):
            have = {n.casefold() for n in record.get(key, [])}
            record.setdefault(key, [])
            record[key] += [n for n in summary[key] if n.casefold() not in have]
        record.update({"name": plan["label"], "source": os.path.basename(plan["source"]), "time": time.time(),
                       "version": plan.get("version") or record.get("version", ""), "md5": plan.get("md5", "")})
        if plan.get("bindings"):
            record["bindings"] = plan["bindings"][:65536]
        if plan.get("readme"):
            record["readme"] = plan["readme"]
        if plan.get("nexus_id"):
            record["nexus_id"] = plan["nexus_id"]
        self.library.save()
        summary["package"] = package
        summary["item"] = "p:" + package

        self.plans.pop(plan_id, None)
        if plan.get("work"):
            util.remove_tree(plan["work"])
        # Installed from something that was sitting in the Mods folder (a download unpacked one level too
        # deep, or still packed): what is left of it goes to the trash so it stops cluttering the folder.
        if then_remove and plan["inside_game"] and os.path.lexists(plan["source"]):
            leftover = self._new_trash(os.path.basename(plan["source"]), "leftover" if plan["kind"] == "folder" else "installed")
            try:
                self._trash_move(leftover, plan["source"], "mods")
            except OpError:
                pass
            self._trash_save(leftover)
        return summary

    def _place(self, src, dst, move_ok):
        if os.path.lexists(dst):
            raise OpError("\"%s\" already exists." % os.path.basename(dst))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if move_ok:
            util.move(src, dst)
        elif os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    def _update_filelists(self, add=(), remove=()):
        """Next-Gen (4.x) lists menu files in dx11filelist.txt / dx12filelist.txt. Remastered has no such
        lists, so this does nothing there."""
        for listname in ("dx11filelist.txt", "dx12filelist.txt"):
            path = ci_child(self.game.menu_dir, listname)
            if not os.path.isfile(path):
                continue
            source = util.read_text(path)
            lines = source.text.replace("\r\n", "\n").split("\n")
            have = {line.strip().casefold() for line in lines}
            changed = False
            for name in add:
                if (name + ";").casefold() not in have:
                    while lines and not lines[-1].strip():
                        lines.pop()
                    lines.append(name + ";")
                    lines.append("")
                    changed = True
            for name in remove:
                before = len(lines)
                lines = [line for line in lines if line.strip().casefold() != (name + ";").casefold()]
                changed = changed or len(lines) != before
            if changed:
                util.backup_file(path, self.library.backups_dir)
                source.text = "\n".join(lines)
                util.write_text(path, source)

    # -- enable / disable ----------------------------------------------------------------

    def set_enabled(self, item, on):
        """Switch every part of a mod on or off. Returns {'soft': [...]} for parts switched off through
        mods.settings because their folder could not be renamed."""
        if item.kind != "local":
            raise OpError("Mods from the in-game Mods menu are switched on and off there.")
        renames = []
        soft = []
        settings = self._settings()
        try:
            for folder in item.mods:
                want = folder.name if on else "~" + folder.name
                if folder.disk_name != want:
                    src, dst = self._mod_path(folder.disk_name), self._mod_path(want)
                    try:
                        self._rename(src, dst, "Enabling" if on else "Disabling")
                        renames.append((dst, src))
                    except OpError:
                        if on:
                            raise
                        settings.set(folder.name, enabled=False)       # the game's own off switch
                        soft.append(folder.name)
                if on and not folder.settings_enabled:
                    settings.set(folder.name, enabled=True)
            for dlc in item.dlcs:
                base = self._dlc_path(dlc.name)
                for rel, path in util.walk_files(base):
                    disabled = path.casefold().endswith(".disabled")
                    if on and disabled:
                        self._rename(path, path[:-9], "Enabling")
                        renames.append((path[:-9], path))
                    elif not on and not disabled:
                        self._rename(path, path + ".disabled", "Disabling")
                        renames.append((path + ".disabled", path))
            for menu in item.menus:
                want = menu["file"] if on else menu["file"] + ".disabled"
                if menu["disk_name"] != want:
                    src, dst = self._menu_path(menu["disk_name"]), self._menu_path(want)
                    self._rename(src, dst, "Enabling" if on else "Disabling")
                    renames.append((dst, src))
        except OpError:
            for now, before in reversed(renames):
                try:
                    os.rename(now, before)
                except OSError:
                    pass
            raise
        settings.save(self.library.backups_dir)
        if on:
            self._update_filelists(add=[m["file"] for m in item.menus])
        else:
            self._update_filelists(remove=[m["file"] for m in item.menus])
        return {"soft": soft}

    # -- remove ------------------------------------------------------------------------------

    def uninstall(self, item):
        """Move a mod and everything that belongs to it into the trash. Returns the trash id."""
        if item.kind != "local":
            raise OpError("Mods from the in-game Mods menu are removed there (unsubscribe in the game's Mods menu).")
        title = item.folder_name
        trash = self._new_trash(title, "removed")
        settings = self._settings()
        try:
            for folder in item.mods:
                self._trash_move(trash, self._mod_path(folder.disk_name), "mods")
                saved = settings.remove(folder.name)
                if saved:
                    trash["settings"].append(saved)
            for dlc in item.dlcs:
                self._trash_move(trash, self._dlc_path(dlc.name), "dlc")
            for menu in item.menus:
                self._trash_move(trash, self._menu_path(menu["disk_name"]), "menu")
            if item.package:
                record = self.library.packages.get(item.package) or {}
                others = set()
                for pid, pkg in self.library.packages.items():
                    if pid != item.package:
                        others |= {b.casefold() for b in pkg.get("bin", [])}
                for rel in record.get("bin", []):
                    parts = util.rel_parts(rel)
                    if parts is None or parts[0].casefold() != "bin" or rel.casefold() in others:
                        continue
                    path = ci_path(self.game.root, *parts)
                    if os.path.isfile(path):
                        self._trash_move(trash, path, "game")
                trash["package"] = {"id": item.package, "data": record}
        except OpError:
            tid = self._trash_save(trash)
            if tid:
                try:
                    self.restore_trash(tid)
                except OpError:
                    pass
            raise
        settings.save(self.library.backups_dir)
        self._update_filelists(remove=[m["file"] for m in item.menus])
        if item.package:
            self.library.packages.pop(item.package, None)
            self.library.save()
        return self._trash_save(trash)

    def trash_folder(self, disk_name):
        """Move one folder of the Mods folder to the trash (the spare copy of a mod that is there twice)."""
        if not util.safe_name(disk_name.lstrip("~")):
            raise OpError("Unknown folder.")
        path = self._mod_path(disk_name)
        if not os.path.isdir(path):
            raise OpError("That folder is already gone.")
        trash = self._new_trash(disk_name.lstrip("~"), "removed")
        self._trash_move(trash, path, "mods")
        return self._trash_save(trash)

    def remove_menu(self, disk_name):
        path = self._menu_path(disk_name)
        if not os.path.isfile(path):
            raise OpError("That file is already gone.")
        trash = self._new_trash(strip_disabled(disk_name), "removed")
        self._trash_move(trash, path, "menu")
        self._update_filelists(remove=[strip_disabled(disk_name)])
        return self._trash_save(trash)

    # -- load order ----------------------------------------------------------------------

    def set_order(self, names):
        """Give the listed mod folders the priorities 1, 2, 3... in this order (1 wins)."""
        settings = self._settings()
        seen = set()
        priority = 0
        for name in names:
            if not util.safe_name(name) or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            priority += 1
            settings.set(name.lstrip("~"), priority=priority)
        settings.sort_by_priority()
        settings.save(self.library.backups_dir)
        return priority

    def set_priority(self, name, priority):
        if not util.safe_name(name):
            raise OpError("Unknown mod.")
        if priority is not None and not (0 <= int(priority) <= 9999):
            raise OpError("A priority is a number from 0 to 9999.")
        settings = self._settings()
        settings.set(name.lstrip("~"), priority=None if priority is None else int(priority))
        settings.save(self.library.backups_dir)

    def pin_first(self, scan, name):
        """Give a mod a priority lower than every other mod's, so it loads first."""
        settings = self._settings()
        others = [f.priority for f in scan.local_folders() if f.priority is not None and f.name.casefold() != name.casefold()]
        lowest = min(others) if others else 1
        if lowest <= 0:
            # no room below: shift everyone down by one and take 0
            for folder in scan.local_folders():
                if folder.priority is not None and folder.name.casefold() != name.casefold():
                    settings.set(folder.name, priority=folder.priority + 1 - lowest)
            lowest = 1
        settings.set(name, priority=lowest - 1)
        settings.save(self.library.backups_dir)

    def clear_order(self):
        """Forget every priority: the game goes back to loading mods by name."""
        settings = self._settings()
        for name in list(settings.names()):
            settings.set(name, priority=None)
        settings.save(self.library.backups_dir)

    def fix_order(self, scan, pairs):
        """Reorder so that every mod others build on loads after them, then pin that order."""
        order = [f.name for f in sorted(scan.local_folders(), key=lambda f: f.position or 0)]
        low = [n.casefold() for n in order]
        for _ in range(len(pairs) * 4 + 4):
            moved = False
            for user, provider in pairs:
                if user.casefold() not in low or provider.casefold() not in low:
                    continue
                iu, ip = low.index(user.casefold()), low.index(provider.casefold())
                if ip < iu:
                    name = order.pop(ip)
                    low.pop(ip)
                    order.insert(iu, name)
                    low.insert(iu, name.casefold())
                    moved = True
            if not moved:
                break
        return self.set_order(order)

    def clean_settings(self, names):
        settings = self._settings()
        for name in names:
            settings.remove(name)
        settings.save(self.library.backups_dir)

    # -- fixes --------------------------------------------------------------------------------

    def add_prefix(self, disk_name):
        src = self._mod_path(disk_name)
        if not os.path.isdir(ci_child(src, "content")):
            raise OpError("That folder is no longer there.")
        tilde = "~" if disk_name.startswith("~") else ""
        new = tilde + mod_name_for(disk_name.lstrip("~"))
        self._rename(src, self._mod_path(new), "Renaming")
        return new

    def apply_bindings(self, item):
        fragment = ""
        if item.package:
            fragment = (self.library.packages.get(item.package) or {}).get("bindings", "")
        for folder in item.mods:
            fragment = fragment or folder.data.get("bindings") or ""
        if not fragment:
            raise OpError("This mod did not come with a list of keys. Its page or readme says which lines to add.")
        return settings_files.merge_bindings(self.game.input_settings_path(), fragment, self.library.backups_dir)

    def enable_switches(self):
        changed = settings_files.enable_mod_switches(self.game.user_settings_path(), self.library.backups_dir)
        if not changed:
            raise OpError("The switches are already on in the settings file.")
        return changed
