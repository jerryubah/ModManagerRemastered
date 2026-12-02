"""Finding the game, its edition and store, the Documents folder, and starting it."""

import glob
import json
import os
import re
import subprocess
import time

from . import util
from .util import IS_WINDOWS, ci_path

STEAM_APP_ID = "292030"
MODIO_GAME_ID = "8254"
DOCS_FOLDER = "The Witcher 3"

# The options pages the game ships. Every other XML in the menu folder came with a mod.
GAME_MENUS = {
    "audio.xml", "display.xml", "gameplay.xml", "gamma.xml", "graphics.xml", "graphicsdx11.xml",
    "hdr.xml", "hidden.xml", "hud.xml", "input.xml", "localization.xml", "postprocess.xml", "rendering.xml",
}
# CD PROJEKT's own DLC folders, as older installs keep them in dlc\. Remastered keeps them
# inside content0 and lists them as empty folders in dlc-tombstones instead.
OFFICIAL_DLC = {"bob", "ep1"} | {"dlc%d" % i for i in range(1, 21)}


class Game:
    """One installation of the game and the folders the manager works in."""

    def __init__(self, root, docs=None):
        self.root = util.norm(root)
        self.mods_dir = ci_path(self.root, "Mods")
        self.dlc_dir = ci_path(self.root, "dlc")
        self.menu_dir = ci_path(self.root, "bin", "config", "r4game", "user_config_matrix", "pc")
        self.scripts_dir = ci_path(self.root, "content", "content0", "scripts")
        self.docs = util.norm(docs) if docs else documents_dir()
        self.exe = self._find_exe()
        self.edition = self._edition()
        self.store = self._store()
        self._official = None
        self._version = None

    # -- description -------------------------------------------------------------

    def _find_exe(self):
        for sub in ("x64_dx12", "x64"):
            exe = ci_path(self.root, "bin", sub, "witcher3.exe")
            if os.path.isfile(exe):
                return exe
        return ""

    def launcher_config(self):
        try:
            with open(ci_path(self.root, "launcher-configuration.json"), "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _edition(self):
        cfg = self.launcher_config()
        editions = cfg.get("editions") if isinstance(cfg.get("editions"), list) else []
        if any(isinstance(e, dict) and e.get("name") == "remasteredEdition" for e in editions):
            return "remastered"
        dx12 = os.path.isfile(ci_path(self.root, "bin", "x64_dx12", "witcher3.exe"))
        dx11 = os.path.isfile(ci_path(self.root, "bin", "x64", "witcher3.exe"))
        if os.path.isdir(ci_path(self.root, "dlc-tombstones")) or (dx12 and not dx11):
            return "remastered"
        if dx12 and dx11:
            return "nextgen"
        return "classic" if dx11 else "unknown"

    def _store(self):
        if glob.glob(os.path.join(glob.escape(self.root), "goggame-*.info")):
            return "gog"
        platform = self.launcher_config().get("platform")
        if isinstance(platform, str) and platform.strip():
            return platform.strip().casefold()
        parent = os.path.dirname(self.root)
        if os.path.basename(parent).casefold() == "common" and os.path.isfile(
                os.path.join(os.path.dirname(parent), "appmanifest_%s.acf" % STEAM_APP_ID)):
            return "steam"
        if os.path.isdir(ci_path(self.root, ".egstore")):
            return "epic"
        return "unknown"

    def official_dlc(self):
        """Folder names in dlc\\ that are the game's own, never a mod's."""
        if self._official is None:
            names = set(OFFICIAL_DLC)
            tomb = ci_path(self.root, "dlc-tombstones")
            try:
                names |= {n.casefold() for n in os.listdir(tomb) if os.path.isdir(os.path.join(tomb, n))}
            except OSError:
                pass
            self._official = names
        return self._official

    def is_official_dlc(self, name):
        return name.casefold() in self.official_dlc()

    def version(self):
        """The game's version as written in its executable, or '' when it cannot be read."""
        if self._version is None:
            self._version = exe_version(self.exe) if self.exe else ""
        return self._version

    def writable(self):
        """True when the manager may create things in the game folder."""
        probe_dir = self.mods_dir if os.path.isdir(self.mods_dir) else self.root
        probe = os.path.join(probe_dir, ".mmr-write-test-%d" % os.getpid())
        try:
            with open(probe, "w") as f:
                f.write("x")
            os.remove(probe)
            return True
        except OSError:
            return False

    def describe(self):
        return {
            "root": self.root, "mods_dir": self.mods_dir, "dlc_dir": self.dlc_dir, "menu_dir": self.menu_dir,
            "docs": self.docs, "exe": self.exe, "edition": self.edition, "store": self.store,
            "version": self.version(), "patch": patch_name(self.version()), "has_scripts": os.path.isdir(self.scripts_dir),
        }

    # -- settings files -----------------------------------------------------------

    def mods_settings_path(self):
        return os.path.join(self.docs, "mods.settings")

    def user_settings_path(self):
        dx12 = os.path.join(self.docs, "dx12user.settings")
        if self.edition in ("remastered", "nextgen") or os.path.isfile(dx12):
            return dx12
        return os.path.join(self.docs, "user.settings")

    def input_settings_path(self):
        return os.path.join(self.docs, "input.settings")

    def modio_config_path(self):
        return os.path.join(self.docs, "modioModsConfig.json")


# -------------------------------------------------------------------- finding the game

def game_root_of(path):
    """The game folder `path` is, or is inside (an exe, a bin folder...). None when it is not one."""
    if not path:
        return None
    current = util.norm(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))
    if os.path.isfile(current):
        current = os.path.dirname(current)
    for _ in range(6):
        if os.path.isdir(ci_path(current, "content", "content0")) and os.path.isdir(ci_path(current, "bin")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return None


def _reg_value(root_name, key, value):
    if not IS_WINDOWS:
        return None
    try:
        import winreg
        root = getattr(winreg, root_name)
        for access in (winreg.KEY_READ | winreg.KEY_WOW64_32KEY, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(root, key, 0, access) as handle:
                    data, _ = winreg.QueryValueEx(handle, value)
                    if isinstance(data, str) and data:
                        return data
            except OSError:
                continue
    except Exception:
        return None
    return None


def steam_libraries():
    roots = []
    for found in (_reg_value("HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"),
                  _reg_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                  _reg_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\Valve\Steam", "InstallPath")):
        if found:
            roots.append(found.replace("/", os.sep))
    libraries = []
    for steam in roots:
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        text = util.read_text(vdf).text
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            libraries.append(m.group(1).replace("\\\\", "\\"))
        libraries.append(steam)
    seen, unique = set(), []
    for lib in libraries:
        key = os.path.normcase(util.norm(lib))
        if key not in seen:
            seen.add(key)
            unique.append(lib)
    return unique


def _gog_paths():
    paths = []
    if not IS_WINDOWS:
        return paths
    try:
        import winreg
        for access in (winreg.KEY_READ | winreg.KEY_WOW64_32KEY, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GOG.com\Games", 0, access) as games:
                    index = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(games, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg.OpenKey(games, sub) as game:
                                name, _ = winreg.QueryValueEx(game, "gameName")
                                if "witcher 3" in str(name).casefold() and "redkit" not in str(name).casefold():
                                    path, _ = winreg.QueryValueEx(game, "path")
                                    if path:
                                        paths.append(str(path))
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return paths


def _epic_paths():
    paths = []
    base = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Epic", "EpicGamesLauncher", "Data", "Manifests")
    for item in glob.glob(os.path.join(glob.escape(base), "*.item")):
        data = util.read_json(item, {})
        if isinstance(data, dict) and "witcher 3" in str(data.get("DisplayName", "")).casefold():
            if data.get("InstallLocation"):
                paths.append(str(data["InstallLocation"]))
    return paths


def _drives():
    if not IS_WINDOWS:
        return []
    found = []
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                root = "%s:\\" % chr(65 + i)
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
                    found.append(root)
    except Exception:
        found = ["C:\\"]
    return found


def find_games(extra=()):
    """Every game folder that can be found, most likely first, without duplicates."""
    candidates = [p for p in extra if p]
    env = os.environ.get("W3MM_GAME")
    if env:
        candidates.append(env)
    for library in steam_libraries():
        common = os.path.join(library, "steamapps", "common")
        installdir = "The Witcher 3"
        acf = util.read_text(os.path.join(library, "steamapps", "appmanifest_%s.acf" % STEAM_APP_ID)).text
        m = re.search(r'"installdir"\s+"([^"]+)"', acf)
        if m:
            installdir = m.group(1)
        candidates.append(os.path.join(common, installdir))
        candidates.append(os.path.join(common, "The Witcher 3"))
    candidates += _gog_paths()
    candidates += _epic_paths()
    for drive in _drives():
        for tail in (r"Program Files (x86)\Steam\steamapps\common\The Witcher 3",
                     r"Program Files\Steam\steamapps\common\The Witcher 3",
                     r"SteamLibrary\steamapps\common\The Witcher 3",
                     r"Steam\steamapps\common\The Witcher 3",
                     r"Games\Steam\steamapps\common\The Witcher 3",
                     r"GOG Games\The Witcher 3 Wild Hunt GOTY",
                     r"GOG Games\The Witcher 3 Wild Hunt",
                     r"Games\The Witcher 3 Wild Hunt GOTY",
                     r"Games\The Witcher 3",
                     r"Program Files (x86)\GOG Galaxy\Games\The Witcher 3 Wild Hunt GOTY",
                     r"Program Files (x86)\GOG Galaxy\Games\The Witcher 3 Wild Hunt",
                     r"Program Files\Epic Games\TheWitcher3",
                     r"Program Files\Epic Games\The Witcher 3",
                     r"Epic Games\TheWitcher3"):
            candidates.append(os.path.join(drive, tail))
    seen, games = set(), []
    for candidate in candidates:
        root = game_root_of(candidate)
        if not root:
            continue
        key = os.path.normcase(root)
        if key in seen:
            continue
        seen.add(key)
        games.append(root)
    return games


# --------------------------------------------------------------------- user folders

def documents_dir():
    """Documents\\The Witcher 3, following a Documents folder moved by OneDrive or the user."""
    env = os.environ.get("W3MM_DOCS")
    if env:
        return util.norm(env)
    docs = None
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH + 1)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                docs = buf.value
        except Exception:
            docs = None
        if not docs:
            raw = _reg_value("HKEY_CURRENT_USER",
                             r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", "Personal")
            if raw:
                docs = os.path.expandvars(raw)
    if not docs:
        docs = os.path.join(os.path.expanduser("~"), "Documents")
    return util.norm(os.path.join(docs, DOCS_FOLDER))


def local_appdata():
    env = os.environ.get("W3MM_LOCALAPPDATA")
    if env:
        return env
    if IS_WINDOWS:
        return os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def modio_root():
    """Where the in-game Mods menu (mod.io) keeps what it installs. None when it has not been used."""
    env = os.environ.get("W3MM_MODIO_ROOT")
    if env:
        return env if os.path.isdir(env) else None
    settings = util.read_json(os.path.join(local_appdata(), "mod.io", "globalsettings.json"), {})
    if isinstance(settings, dict):
        path = settings.get("RootLocalStoragePath")
        if isinstance(path, str) and path and os.path.isdir(path):
            return util.norm(path)
    if IS_WINDOWS:
        fallback = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "mod.io")
        if os.path.isdir(fallback):
            return fallback
    return None


# ---------------------------------------------------------------- the running game

_running_cache = [0.0, False]


def is_running():
    """True while witcher3.exe is running (checked at most every few seconds)."""
    now = time.time()
    if now - _running_cache[0] < 4.0:
        return _running_cache[1]
    running = False
    if IS_WINDOWS:
        code, out, _ = util.run_hidden(["tasklist", "/FI", "IMAGENAME eq witcher3.exe", "/FO", "CSV", "/NH"], timeout=8)
        running = code == 0 and "witcher3.exe" in out.casefold()
    elif os.environ.get("W3MM_FAKE_RUNNING"):
        running = True
    _running_cache[0], _running_cache[1] = now, running
    return running


def launch(game, command=""):
    """Start the game. Steam installs go through Steam, as Remastered expects; others run the exe."""
    if command.strip():
        subprocess.Popen(command, shell=True, cwd=game.root)
        return "custom command"
    if game.store == "steam":
        if util.open_in_shell("steam://rungameid/%s" % STEAM_APP_ID):
            return "Steam"
    if not game.exe:
        raise RuntimeError("witcher3.exe was not found in the game's bin folder.")
    subprocess.Popen([game.exe], cwd=os.path.dirname(game.exe))
    return "witcher3.exe"


# The name a patch goes by, from the version written in witcher3.exe. Unknown versions are shown as they are.
PATCH_NAMES = {"5.0.16": "5.01", "5.0.17": "5.02"}


def patch_name(version):
    """'5.02' for '5.0.17.31492'; '' when the version is not one the manager knows by name."""
    return PATCH_NAMES.get(".".join((version or "").split(".")[:3]), "")


def version_label(version):
    """How a game version is written for people: the patch's name when known, else the first three numbers."""
    return patch_name(version) or ".".join((version or "").split(".")[:3])


def exe_version(path):
    """The ProductVersion string stored in a Windows executable, found without parsing the whole file."""
    needle = "ProductVersion".encode("utf-16-le")
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            # the version resource sits near the end of the file
            for start in (max(0, size - (8 << 20)), 0):
                f.seek(start)
                block = f.read(size - start if start else min(size, 256 << 20))
                at = block.rfind(needle)
                if at < 0:
                    continue
                tail = block[at + len(needle): at + len(needle) + 128]
                text = tail.decode("utf-16-le", "ignore")
                m = re.search(r"[0-9][0-9A-Za-z.,_\- ]{0,40}", text)
                if m:
                    return m.group(0).strip().replace(", ", ".").replace(",", ".")
    except OSError:
        pass
    return ""
