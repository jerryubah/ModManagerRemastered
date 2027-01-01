"""Small helpers shared by every module: paths, text files, sizes, hidden subprocesses."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

IS_WINDOWS = sys.platform.startswith("win")


# ----------------------------------------------------------------------------- paths

def norm(path):
    """Absolute path with the platform's separators and no trailing separator."""
    return os.path.normpath(os.path.abspath(path))


def ci_child(parent, name):
    """The child of `parent` called `name`, whatever its case on disk.

    Windows does this by itself; doing it here as well keeps every lookup right on a
    case-sensitive file system and returns the name as it is really spelled on disk.
    """
    direct = os.path.join(parent, name)
    try:
        wanted = name.casefold()
        for entry in os.listdir(parent):
            if entry.casefold() == wanted:
                return os.path.join(parent, entry)
    except OSError:
        pass
    return direct


def ci_path(root, *parts):
    """`root` joined with `parts`, each part resolved without regard to case."""
    current = root
    for part in parts:
        for piece in re.split(r"[\\/]+", part):
            if piece:
                current = ci_child(current, piece)
    return current


def is_inside(path, root):
    """True when `path` is `root` or lies inside it (no symlink tricks, no '..')."""
    try:
        path = os.path.normcase(os.path.realpath(path))
        root = os.path.normcase(os.path.realpath(root))
    except OSError:
        return False
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def safe_name(name):
    """True for a plain file or folder name: no separators, no '..', nothing Windows refuses."""
    if not name or name in (".", "..") or name != name.strip() or name.endswith("."):
        return False
    return not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)


def rel_parts(rel):
    """A relative path split into safe parts, or None when it tries to leave its root."""
    parts = [p for p in re.split(r"[\\/]+", rel) if p]
    if not parts or any(not safe_name(p) for p in parts):
        return None
    return parts


def unique_path(path):
    """`path` if free, otherwise the same with ' (2)', ' (3)'... before the extension."""
    if not os.path.lexists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.lexists("%s (%d)%s" % (stem, n, ext)):
        n += 1
    return "%s (%d)%s" % (stem, n, ext)


def tree_stats(path):
    """(file count, total bytes, newest modification time) of a folder, walked once."""
    count = size = 0
    newest = 0.0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            st = entry.stat(follow_symlinks=False)
                            count += 1
                            size += st.st_size
                            if st.st_mtime > newest:
                                newest = st.st_mtime
                    except OSError:
                        continue
        except OSError:
            continue
    return count, size, newest


def tree_signature(path):
    """[file count, total bytes, newest date, checksum of the file names]: changes whenever a file is
    added, removed, renamed, resized or rewritten."""
    import zlib
    count = size = 0
    newest = 0.0
    names = 0
    stack = [("", path)]
    while stack:
        rel, current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    child = rel + "/" + entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((child, entry.path))
                        else:
                            st = entry.stat(follow_symlinks=False)
                            count += 1
                            size += st.st_size
                            if st.st_mtime > newest:
                                newest = st.st_mtime
                            names ^= zlib.crc32(child.encode("utf-8", "replace"))   # order does not matter
                    except OSError:
                        continue
        except OSError:
            continue
    return [count, size, int(newest), names]


def walk_files(root):
    """Every file under `root` as (relative path with forward slashes, absolute path), sorted."""
    found = []
    stack = [("", root)]
    while stack:
        rel, current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    child_rel = entry.name if not rel else rel + "/" + entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((child_rel, entry.path))
                        else:
                            found.append((child_rel, entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    found.sort(key=lambda item: item[0].casefold())
    return found


def same_volume(a, b):
    """True when a rename from `a` to `b` stays on one volume (instant, no copy)."""
    try:
        if IS_WINDOWS:
            return os.path.splitdrive(norm(a))[0].casefold() == os.path.splitdrive(norm(b))[0].casefold()
        return os.stat(a).st_dev == os.stat(os.path.dirname(norm(b)) or ".").st_dev
    except OSError:
        return False


def move(src, dst):
    """Move a file or folder; a rename when possible, copy then delete otherwise."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
    except OSError:
        shutil.move(src, dst)


def remove_tree(path):
    """Delete a file or folder, clearing read-only flags that Windows trips over."""
    def onerror(func, target, _exc):
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, onerror=onerror)
    elif os.path.lexists(path):
        try:
            os.remove(path)
        except OSError:
            os.chmod(path, 0o600)
            os.remove(path)


# ------------------------------------------------------------------------- text files

class Text:
    """A text file's content with what is needed to write it back the way it was."""

    __slots__ = ("text", "encoding", "bom", "newline")

    def __init__(self, text="", encoding="utf-8", bom=False, newline="\r\n"):
        self.text = text
        self.encoding = encoding
        self.bom = bom
        self.newline = newline


def decode_bytes(data):
    """Bytes to (text, encoding, has BOM). UTF-8 and UTF-16 by BOM, UTF-8 without, then cp1252."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace"), "utf-8", True
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", "replace"), "utf-16-le", True
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace"), "utf-16-be", True
    if len(data) >= 4 and data[1:2] == b"\x00" and data[3:4] == b"\x00" and data[0:1] != b"\x00":
        # UTF-16 LE without a BOM (the game's own files before 5.x)
        try:
            return data.decode("utf-16-le"), "utf-16-le", False
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8"), "utf-8", False
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace"), "cp1252", False


def read_text(path, limit=None):
    """Read a text file into a Text. Missing file: empty Text with UTF-8, CRLF."""
    try:
        with open(path, "rb") as f:
            data = f.read() if limit is None else f.read(limit)
    except OSError:
        return Text()
    text, encoding, bom = decode_bytes(data)
    newline = "\r\n" if "\r\n" in text or "\n" not in text else "\n"
    return Text(text, encoding, bom, newline)


def write_bytes_atomic(path, data):
    """Write through a temporary file in the same folder, then swap it in."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".mmr-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_text(path, text_obj):
    """Write a Text back with its own encoding, BOM and line ends."""
    body = text_obj.text.replace("\r\n", "\n").replace("\r", "\n")
    if text_obj.newline != "\n":
        body = body.replace("\n", text_obj.newline)
    encoding = text_obj.encoding if text_obj.encoding != "cp1252" else "cp1252"
    data = body.encode(encoding, "replace")
    if text_obj.bom:
        data = {"utf-8": b"\xef\xbb\xbf", "utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(encoding, b"") + data
    write_bytes_atomic(path, data)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    write_bytes_atomic(path, json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"))


def created(path):
    """When a file or folder was created (on Windows; elsewhere the nearest thing there is), or 0."""
    try:
        st = os.stat(path)
    except OSError:
        return 0.0
    return getattr(st, "st_birthtime", None) or st.st_ctime


def is_link(path):
    """True for a symbolic link or a Windows junction."""
    try:
        if os.path.islink(path):
            return True
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)     # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def strip_links(root):
    """Remove every link and junction under `root` without following any. Returns how many there were.

    An unpacked download is only ever files and folders; a link in one could point anywhere on the PC.
    """
    removed = 0
    for folder, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for name in list(dirs) + list(files):
            path = os.path.join(folder, name)
            if not is_link(path):
                continue
            if name in dirs:
                dirs.remove(name)               # never walk into it
            try:
                os.unlink(path)
            except OSError:
                try:
                    os.rmdir(path)              # a junction or a link to a folder on Windows
                except OSError:
                    continue
            removed += 1
    return removed


def backup_file(path, backup_dir, keep=12):
    """Copy `path` into `backup_dir` with a time stamp; keep only the newest `keep` copies."""
    if not os.path.isfile(path):
        return None
    try:
        os.makedirs(backup_dir, exist_ok=True)
        base = os.path.basename(path)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = unique_path(os.path.join(backup_dir, "%s.%s.bak" % (base, stamp)))
        shutil.copy2(path, target)
        mine = sorted(f for f in os.listdir(backup_dir) if f.startswith(base + ".") and f.endswith(".bak"))
        for old in mine[:-keep]:
            try:
                os.remove(os.path.join(backup_dir, old))
            except OSError:
                pass
        return target
    except OSError:
        return None


# ------------------------------------------------------------------------------ names

def norm_key(name):
    """Lower-case letters and digits only: 'modHands-Free_Lantern' -> 'modhandsfreelantern'."""
    return re.sub(r"[^a-z0-9]+", "", name.casefold())


def strip_mod_prefix(name):
    """Folder name without '~', a leading 'mod' / 'dlc', and the digits or zzz put there to sort it."""
    base = name.lstrip("~")
    m = re.match(r"(?i)^(mod|dlc)[\s_\-]*", base)
    rest = base[m.end():] if m else base
    rest = re.sub(r"^(\d{3,}[_\-\s]*|\d*[_\-\s]+)(?=[A-Za-z0-9])", "", rest)
    rest = re.sub(r"(?i)^(z{2,}|a{3,})[_\-\s]+(?=[A-Za-z0-9])", "", rest)
    return rest or base


def pretty_name(folder):
    """A readable title from a folder name: 'modHandsFreeLantern' -> 'Hands Free Lantern'."""
    rest = strip_mod_prefix(folder)
    rest = re.sub(r"[_\-.]+", " ", rest)
    rest = re.sub(r"(?<=[a-z0-9])(?=[A-Z][a-z])", " ", rest)     # fooBar -> foo Bar, 4KMod -> 4K Mod
    rest = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", rest)             # fooHUD -> foo HUD
    rest = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", rest)        # HUDMod -> HUD Mod
    rest = re.sub(r"(?<=[a-z]{2})(?=\d)", " ", rest)             # Tweaks4K -> Tweaks 4K, but v2 stays
    rest = re.sub(r"\s+", " ", rest).strip()
    if rest and rest == rest.lower():
        rest = rest.title()
    return rest or folder


# ----------------------------------------------------------------------- subprocesses

def run_hidden(args, timeout=60, cwd=None, input_text=None):
    """Run a console program without flashing a window. Returns (code, stdout, stderr)."""
    kwargs = {}
    if IS_WINDOWS:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL if input_text is None else None,
                              input=input_text, capture_output=True, timeout=timeout, cwd=cwd, **kwargs)
    except subprocess.TimeoutExpired:
        return -1, "", "timed out"
    except OSError as exc:
        return -1, "", str(exc)

    def text(raw):
        if isinstance(raw, str):
            return raw
        for enc in ("utf-8", "mbcs" if IS_WINDOWS else "latin-1"):
            try:
                return raw.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("latin-1", "replace")

    return proc.returncode, text(proc.stdout), text(proc.stderr)


def _let_windows_come_forward():
    """Allow the program opened next to put its window in front of the manager's.

    The click that asks for it lands in the manager's window, which belongs to the browser, so to Windows this
    process is in the background and whatever it opens stays behind. Only the process that had the last input may
    pass on the right to the front: a press of VK_NONAME, a key that does nothing, makes that this one.
    """
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.keybd_event(0xFC, 0, 0, 0)
        user32.keybd_event(0xFC, 0, 2, 0)               # KEYEVENTF_KEYUP
        time.sleep(0.03)                                # until the press has been handled
        user32.AllowSetForegroundWindow(0xFFFFFFFF)     # ASFW_ANY, until the user's next click or key
    except Exception:
        pass                                            # it still opens, only behind


def open_in_shell(target):
    """Open a folder, file or URL with whatever the system uses for it."""
    try:
        if IS_WINDOWS:
            _let_windows_come_forward()
            os.startfile(target)  # noqa: only exists on Windows
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


class Debouncer:
    """Runs `func` once, `delay` seconds after the last call to `trigger`."""

    def __init__(self, delay, func):
        self.delay = delay
        self.func = func
        self._timer = None
        self._lock = threading.Lock()

    def trigger(self):
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.delay, self.func)
            self._timer.daemon = True
            self._timer.start()
