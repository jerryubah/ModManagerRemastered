"""What the game's crashes left behind, and what can honestly be said about them.

Sources, none of which needs the game to run:
  * the crash report of W3CrashFix (a folder "W3CrashFix crash report" next to witcher3.exe), when
    that mod is installed;
  * Windows' own record of every crashed program (the Application event log);
  * the game folders: which mods and add-on files are there and when they changed;
  * the save games: the newest one marks the last time the game demonstrably worked.

A crash address inside witcher3.exe does not name a mod, and the manager does not pretend it does.
It reports where the crash happened (the game's own program, an add-on file, a graphics driver),
when (while starting or in play), what changed since the game last worked, and it ranks what to
look at first. Finding the mod for certain is done by switching halves off: see hunt.py.
"""

import calendar
import os
import re
import subprocess
import time
import zipfile

from . import bundle as bundle_mod, meta, util
from .game import exe_version

EXCEPTIONS = {
    0xC0000005: ("access violation", "the program read or wrote memory it does not own"),
    0xC0000006: ("in-page error", "a file the program was using could not be read from the disk"),
    0xC000001D: ("illegal instruction", "the program ran into data that is not code"),
    0xC0000094: ("division by zero", "a calculation divided by zero"),
    0xC00000FD: ("stack overflow", "something called itself without end"),
    0xC0000374: ("heap corruption", "memory was damaged some time before the crash"),
    0xC0000409: ("fast fail", "the program stopped itself after finding damaged data"),
    0xC000041D: ("crash inside a callback", "code called by Windows crashed"),
    0xE06D7363: ("C++ exception", "the program reported an error nothing handled"),
    0x80000003: ("breakpoint", "the program stopped itself on purpose (a failed self-check)"),
}
SYSTEM_MODULES = {
    "kernel32.dll", "kernelbase.dll", "ntdll.dll", "ucrtbase.dll", "user32.dll", "win32u.dll", "gdi32.dll",
    "combase.dll", "msvcrt.dll", "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "d3d12core.dll",
    "d3d12.dll", "dxgi.dll", "dxcore.dll", "d3d11.dll", "rpcrt4.dll", "ole32.dll", "sechost.dll", "advapi32.dll",
}
DRIVER_HINTS = ("nvwgf2um", "nvoglv", "nvgpucomp", "nvppex", "nvapi", "nvlddmkm", "amdxc", "atidxx", "atiuxp", "aticfx",
                "igd10", "igd12", "igc64", "igxelp")
# Files next to witcher3.exe that are never the game's own: plug-ins, and Windows DLL names that only
# appear there when something wants to be loaded in their place.
PLUGIN_EXT = (".asi", ".addon64", ".addon32", ".addon")
PROXY_NAMES = {
    "dinput8.dll", "dxgi.dll", "d3d12.dll", "d3d11.dll", "d3d9.dll", "version.dll", "winmm.dll", "dsound.dll",
    "winhttp.dll", "wininet.dll", "xinput1_3.dll", "xinput1_4.dll", "xinput9_1_0.dll", "reshade64.dll", "reshade.dll",
}
OFF = ".disabled"
START_SECONDS = 150         # a crash this soon after the program started happened while starting
MAX_RAW = 60000
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_VERSION = re.compile(r"^\d+(?:\.\d+)+[a-z]?$", re.I)


# ----------------------------------------------------------------- reading crash reports

def _hex(text):
    try:
        return int(text, 16)
    except (TypeError, ValueError):
        return None


def _parse_when(text):
    """'27 Nov 2026, 09:52 (this PC's time)' as seconds since 1970 in local time, or None."""
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", text or "")
    if not m or m.group(2).casefold() not in _MONTHS:
        return None
    try:
        return time.mktime((int(m.group(3)), _MONTHS[m.group(2).casefold()], int(m.group(1)), int(m.group(4)),
                            int(m.group(5)), int(m.group(6) or 0), 0, 0, -1))
    except (OverflowError, ValueError):
        return None


def parse_w3crashfix(text, mtime=None, path=""):
    """One W3CrashFix crash report as a dict, or None when the text is not one."""
    if "W3CrashFix" not in text[:400] or not re.search(r"(?mi)^(W3CrashFix crash report|Crash:)", text[:4000]):
        return None
    head, _, log = text.partition("\n---")
    fields = {}
    last = None
    for line in head.splitlines():
        m = re.match(r"^([A-Z][A-Za-z\- ]{1,40}?)(?: \((\d+)\))?:\s?(.*)$", line)
        if m and not line.startswith(" "):
            last = m.group(1).strip().casefold()
            fields[last] = m.group(3).strip()
        elif last and line.strip():
            fields[last] += " " + line.strip()          # a wrapped line (the registers)
    crash_line = fields.get("crash", "")
    m = re.search(r"exception\s+(0x[0-9A-Fa-f]+)\s*(?:\(([^)]*)\))?(?:\s+at\s+(.+?)\+(0x[0-9A-Fa-f]+))?", crash_line)
    code = _hex(m.group(1)) if m else None
    note = (m.group(2) or "") if m else ""
    module = (m.group(3) or "").strip() if m else ""
    offset = (m.group(4) or "") if m else ""
    stack = [s.strip() for s in fields.get("call stack", "").split("<") if s.strip()]
    seconds = None
    marks = re.findall(r"\+\s*(\d+)s\s", log)
    if marks:
        seconds = int(marks[-1])
    minutes = None
    m2 = re.search(r"(\d+)\s*min", fields.get("session length", ""))
    if m2:
        minutes = int(m2.group(1))
        if seconds is None:
            seconds = minutes * 60
    mods = [n.strip() for n in fields.get("in-game mods", "").split(",") if n.strip()]
    files = []
    listed = re.sub(r"^\s*\d+\s*:\s*", "", fields.get("other dll and asi files", ""))
    for entry in [e.strip() for e in listed.split(",") if e.strip()]:
        name, _, version = entry.rpartition(" ")
        if name and _VERSION.match(version):
            files.append({"path": name.strip(), "version": version})
        else:
            files.append({"path": entry, "version": ""})
    when = _parse_when(fields.get("crashed at", ""))
    to_the_second = bool(mtime) and not when
    if when and mtime and 0 <= mtime - when < 180:
        when = mtime        # the report gives the minute; the file was written in the second of the crash
        to_the_second = True
    kind = EXCEPTIONS.get(code, ("", ""))[0] if code is not None else ""
    return {
        "source": "W3CrashFix", "path": path, "time": when or mtime or 0, "time_exact": bool(when),
        "time_second": to_the_second,
        "code": code, "kind": kind or note.split(",")[0].strip(), "note": note,
        "module": module, "offset": offset, "stack": stack,
        "stack_modules": sorted({s.rsplit("+", 1)[0] for s in stack}, key=str.casefold),
        "seconds": seconds, "minutes": minutes, "mods": mods, "files": files,
        "verdict": fields.get("verdict", ""), "gpu": fields.get("gpu state", ""), "card": fields.get("graphics card", ""),
        "memory": fields.get("memory", ""), "settings": fields.get("game settings", ""),
        "tool": fields.get("mod", ""), "game": fields.get("game", ""), "registers": fields.get("registers", ""),
        "raw": text[:MAX_RAW],
    }


def parse_events(lines):
    """Crashes of witcher3.exe from the lines event_lines makes: the time, then the event's values, tab-separated."""
    out = []
    for line in lines or []:
        parts = [p.strip() for p in str(line).split("\t")]
        row, props = parts[0], parts[1:]
        if len(props) < 8 or "witcher3" not in props[0].casefold():
            continue
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)$", row)
        if not m:
            continue
        when = calendar.timegm(tuple(int(g) for g in m.groups()) + (0, 0, 0))
        code = _hex(props[6])
        offset = props[7] if props[7].casefold().startswith("0x") else "0x" + props[7].lstrip("0").upper() if props[7] else ""
        out.append({
            "source": "Windows", "path": "", "time": when, "time_exact": True, "time_second": True, "code": code,
            "kind": EXCEPTIONS.get(code, ("", ""))[0] if code is not None else "", "note": "",
            "module": os.path.basename(props[3].replace("\\", "/")), "offset": offset, "stack": [], "stack_modules": [],
            "seconds": None, "minutes": None, "mods": [], "files": [], "verdict": "", "gpu": "", "card": "", "memory": "",
            "settings": "", "tool": "", "game": props[1] if len(props) > 1 else "",
            "module_path": props[11] if len(props) > 11 else "", "raw": "",
        })
    return out


def find_crash_files(game):
    """Crash reports W3CrashFix left next to the game's program, newest first: [(path, mtime)]."""
    if not game.exe:
        return []
    exe_dir = os.path.dirname(game.exe)
    found = []
    folders = [exe_dir]
    try:
        folders += [os.path.join(exe_dir, n) for n in os.listdir(exe_dir)
                    if n.casefold().startswith("w3crashfix") and os.path.isdir(os.path.join(exe_dir, n))]
    except OSError:
        return []
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            low = name.casefold()
            if low.startswith("w3crashfix") and "crash" in low[len("w3crashfix"):] and low.endswith((".log", ".txt")):
                path = os.path.join(folder, name)
                try:
                    found.append((path, os.path.getmtime(path)))
                except OSError:
                    pass
    return sorted(found, key=lambda f: -f[1])


def read_reports(game):
    out = []
    for path, mtime in find_crash_files(game)[:8]:
        try:
            with open(path, "rb") as f:
                text = util.decode_bytes(f.read(2 << 20))[0]
        except OSError:
            continue
        report = parse_w3crashfix(text, mtime, path)
        if report:
            out.append(report)
    return out


def event_lines(raw):
    """Windows' crash records as wevtutil writes them (XML, one <Event> after another) -> the lines
    parse_events reads: the time in UTC, then the event's values in their order, tab-separated."""
    import xml.etree.ElementTree as ET
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw[1:2] == b"\x00":
        text = raw.decode("utf-16", "replace")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    text = text.lstrip("\ufeff")
    text = re.sub(r"<\?xml[^>]*\?>", "", text)
    try:
        root = ET.fromstring("<Events>" + text + "</Events>")
    except ET.ParseError:
        return []
    lines = []
    for event in root:
        if not event.tag.endswith("Event"):
            continue
        when, values = "", []
        for node in event.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "TimeCreated":
                stamp = node.get("SystemTime") or ""
                m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", stamp)
                when = m.group(1) if m else ""
            elif tag == "Data":
                values.append(re.sub(r"\s", " ", node.text or ""))
        if when and values:
            lines.append("\t".join([when] + values))
    return lines


def windows_events(days=30):
    """Crashes of the game recorded by Windows ("Application Error", event 1000), read with wevtutil,
    the event-log tool every Windows has. Read-only. Empty on other systems or when it says no."""
    if not util.IS_WINDOWS:
        return []
    exe = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "wevtutil.exe")
    if not os.path.isfile(exe):
        return []
    query = ("*[System[Provider[@Name='Application Error'] and (EventID=1000) and "
             "TimeCreated[timediff(@SystemTime) <= %d]]]" % (int(days) * 86400000))
    try:
        proc = subprocess.run([exe, "qe", "Application", "/q:" + query, "/f:xml", "/rd:true", "/c:500", "/uni:true"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=25, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode:
        return []
    return parse_events(event_lines(proc.stdout))


def merge(reports, events):
    """One list, newest first. A crash both sources saw is kept once, as the fuller W3CrashFix entry."""
    out = list(reports)
    for event in events:
        if any(abs((r["time"] or 0) - event["time"]) < 150 for r in reports if r.get("time")):
            continue
        out.append(event)
    out.sort(key=lambda c: -(c.get("time") or 0))
    return out


def summary_of(crash):
    """The few fields kept in the manager's history of crashes."""
    return {k: crash.get(k) for k in ("source", "time", "code", "kind", "module", "offset", "seconds", "where", "phase")}


# ------------------------------------------------------------------- the game's surroundings

def last_save(game):
    """(time, file name) of the newest save game: the last moment the game is known to have worked."""
    newest, name = 0.0, ""
    folder = util.ci_path(game.docs, "gamesaves")
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if entry.name.casefold().endswith(".sav"):
                    try:
                        m = entry.stat().st_mtime
                    except OSError:
                        continue
                    if m > newest:
                        newest, name = m, entry.name
    except OSError:
        pass
    return newest, name


_version_cache = {}


def _file_version(path, size, mtime):
    key = (path, size, int(mtime))
    if key not in _version_cache:
        if len(_version_cache) > 400:
            _version_cache.clear()
        _version_cache[key] = exe_version(path) if size < (64 << 20) else ""
    return _version_cache[key]


def addon_files(game):
    """Plug-ins and stand-in DLLs next to witcher3.exe: things that load into the game but are no mod folder.

    kind 'loader' = a DLL with a Windows name (ReShade as dxgi.dll, an ASI loader as dinput8.dll);
    kind 'plugin' = what such a loader loads (.asi, .addon64). A name ending in .disabled is switched off.
    """
    if not game.exe:
        return []
    exe_dir = os.path.dirname(game.exe)
    out = []
    for sub in ("", "plugins", "scripts"):
        folder = os.path.join(exe_dir, sub) if sub else exe_dir
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            name = entry.name
            enabled = not name.casefold().endswith(OFF)
            clean = name if enabled else name[:-len(OFF)]
            low = clean.casefold()
            if low.endswith(PLUGIN_EXT):
                kind = "plugin"
            elif low in PROXY_NAMES and not sub:
                kind = "loader"
            else:
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            rel = os.path.relpath(os.path.join(folder, clean), game.root).replace("/", "\\")
            out.append({"id": "a:" + rel.casefold(), "rel": rel, "name": clean, "disk": entry.path, "kind": kind,
                        "enabled": enabled, "size": st.st_size, "mtime": st.st_mtime,
                        "created": util.created(entry.path),
                        "version": _file_version(entry.path, st.st_size, st.st_mtime)})
    # x.asi next to x.asi.disabled (a spare someone kept): the live one is the file, and it cannot be
    # switched by renaming while the spare has the name, so the search leaves it alone
    live = {a["id"] for a in out if a["enabled"]}
    spare = {a["id"] for a in out if not a["enabled"]}
    out = [a for a in out if a["enabled"] or a["id"] not in live]
    for a in out:
        a["twin"] = a["enabled"] and a["id"] in spare
    out.sort(key=lambda a: (a["kind"] != "loader", a["name"].casefold()))
    return out


def set_addon_enabled(addon, on):
    """Switch an add-on file on or off by renaming it (name.dll <-> name.dll.disabled)."""
    path = addon["disk"]
    folder = os.path.dirname(path)
    want = os.path.join(folder, addon["name"] if on else addon["name"] + OFF)
    if os.path.normcase(path) == os.path.normcase(want):
        return want
    if os.path.exists(want):
        raise OSError("%s already exists" % os.path.basename(want))
    os.rename(path, want)
    return want


# ------------------------------------------------------------- what changed since it worked

def fingerprint(items, addons, game_version):
    """A small record of everything that loads into the game, to compare two moments.
    items: the item dicts the interface gets (id, name, folder, enabled, stats, modified)."""
    return {
        "time": time.time(), "game": game_version,
        "items": {i["id"]: {"name": i["name"], "folder": i["folder"], "size": i["stats"]["size"],
                            "files": i["stats"]["files"], "mtime": int(i["modified"]), "on": i["enabled"] is not False}
                  for i in items if i["kind"] == "local"},
        "addons": {a["id"]: {"name": a["name"], "size": a["size"], "mtime": int(a["mtime"]), "on": a["enabled"]}
                   for a in addons},
    }


def diff(old, new):
    """What is different in `new` compared with `old` (two fingerprints)."""
    out = {"added": [], "removed": [], "changed": [], "switched_on": [], "switched_off": [],
           "addons_added": [], "addons_removed": [], "addons_changed": [], "game": None}
    if not old:
        return out
    if old.get("game") and new.get("game") and old["game"] != new["game"]:
        out["game"] = [old["game"], new["game"]]
    for key, bucket in (("items", ""), ("addons", "addons_")):
        before, after = old.get(key) or {}, new.get(key) or {}
        for ident, now in after.items():
            was = before.get(ident)
            if was is None:
                out[bucket + "added"].append(ident)
            elif (was["size"], was["mtime"]) != (now["size"], now["mtime"]) or was.get("files") != now.get("files"):
                out[bucket + "changed"].append(ident)
            elif now["on"] and not was["on"]:
                (out["switched_on"] if not bucket else out["addons_changed"]).append(ident)
            elif was["on"] and not now["on"] and not bucket:
                out["switched_off"].append(ident)
        for ident in before:
            if ident not in after:
                out[bucket + "removed"].append(ident)
    return out


def changed_since(items, addons, records, moment):
    """Without an earlier fingerprint: what the file times say was added or changed after `moment`.
    Returns {id: reason}. An update that kept the old file times cannot be seen this way."""
    out = {}
    if not moment:
        return out
    for item in items:
        if item["kind"] != "local":
            continue
        first = (records.get(item["id"]) or {}).get("first_seen", 0)
        if first > moment or item.get("created", 0) > moment:
            out[item["id"]] = "added"
        elif item["modified"] > moment:
            out[item["id"]] = "changed"
    for addon in addons:
        if addon["created"] > moment and addon["mtime"] > moment:
            out[addon["id"]] = "added"
        elif max(addon["created"], addon["mtime"]) > moment:
            out[addon["id"]] = "changed"
    return out


# ---------------------------------------------------------------- the file behind an address

def register_pairs(crash):
    """Values in the crash record that are too big to be one position in a file but split into two 32-bit
    numbers: [(register, low half, high half)]. A position and a stored size lie next to each other in a
    mod's file index, and a game that reads them as one number ends up at exactly such an address."""
    out = []
    for name, value in re.findall(r"\b([a-z][a-z0-9]{1,3})=0x([0-9A-Fa-f]{9,16})\b", crash.get("registers") or ""):
        number = int(value, 16)
        low, high = number & 0xFFFFFFFF, number >> 32
        if low and high and (name, low, high) not in out:
            out.append((name, low, high))
    return out


def address_parts(crash):
    """How the address the game failed on was put together, when the record shows it: a register that holds
    a block of memory plus a register used as a position in it. Returns {'fault', 'base', 'base_value',
    'register', 'value', 'low', 'high'} or None."""
    m = re.search(r"(?:reading|writing|executing) address (0x[0-9A-Fa-f]+)", crash.get("note") or "")
    fault = _hex(m.group(1)) if m else None
    if not fault:
        return None
    values = {name: int(value, 16) for name, value in
              re.findall(r"\b([a-z][a-z0-9]{1,3})=0x([0-9A-Fa-f]+)\b", crash.get("registers") or "")}
    def company(name):
        """How many other registers point into the same stretch of memory: a real block has neighbours."""
        return sum(1 for other, v in values.items() if other != name and abs(v - values[name]) < (1 << 36))

    for name, low, high in register_pairs(crash):
        value = (high << 32) | low
        for base, base_value in values.items():
            if base != name and base_value and base_value + value == fault and company(base) > company(name):
                return {"fault": fault, "base": base, "base_value": base_value, "register": name, "value": value,
                        "low": low, "high": high}
    return None


def pointed(crash, parts):
    """The files of installed mods whose position and stored size are the two halves of a number in the
    crash record. parts: [(item id, item name, folder name, content folder)].

    Returns (hits, indexes read): hits are [{'id', 'name', 'folder', 'file', 'bundle', 'register', 'offset',
    'packed'}]. Two 32-bit numbers matching one file by chance is next to impossible, so a hit is evidence."""
    pairs = register_pairs(crash)
    if not pairs:
        return [], 0
    wanted = {(low, high): name for name, low, high in pairs}
    hits, read = [], 0
    for ident, item_name, folder_name, content in parts:
        check = meta.check_folder(content)
        rows = [(e["offset"], e["packed"], e["path"], e["bundle"]) for e in check["entries"]]
        if check["state"] in ("ok", "bad"):
            read += 1
        else:
            # no index that can be read: the bundles' own lists hold the same two numbers
            for name, path in sorted(meta.bundle_paths(content).items()):
                try:
                    rows += [(r["offset"], r["packed"], r["name"], os.path.basename(path)) for r in meta.bundle_rows(path)]
                    read += 1
                except bundle_mod.BundleError:
                    pass
        seen = set()
        for offset, packed, path, bundle_name in rows:
            register = wanted.get((offset & 0xFFFFFFFF, packed))
            if register and offset >> 32 == 0 and path not in seen:
                seen.add(path)
                hits.append({"id": ident, "name": item_name, "folder": folder_name, "file": path,
                             "bundle": bundle_name, "register": register, "offset": offset, "packed": packed})
    return hits, read


# ------------------------------------------------------------------------- judging a crash

def classify(crash, addons):
    """Add where and when the crash happened, in words. Changes and returns the dict."""
    module = (crash.get("module") or "").casefold()
    local = {a["name"].casefold(): a for a in addons}
    listed = {os.path.basename(f["path"].replace("\\", "/")).casefold() for f in crash.get("files") or []}
    where, name = "unknown", crash.get("module") or ""
    if module == "witcher3.exe":
        where = "game"
    elif module and (module in local or module in listed):
        where = "addon"
    elif any(module.startswith(h) for h in DRIVER_HINTS):
        where = "driver"
    elif module in SYSTEM_MODULES or module.endswith(".drv"):
        where = "system"
    elif module:
        where = "other"
    crash["where"], crash["where_name"] = where, name
    seconds = crash.get("seconds")
    crash["phase"] = None if seconds is None else "start" if seconds < START_SECONDS else "play"
    # add-on files that appear in the call stack even though the crash address is elsewhere
    crash["stack_addons"] = sorted({m for m in crash.get("stack_modules") or []
                                    if m.casefold() != module and (m.casefold() in local or m.casefold() in listed)
                                    and m.casefold() != "witcher3.exe"})
    return crash


def facts(crash, hits=()):
    """Plain sentences about one crash: only what the record shows. hits: what pointed() found."""
    out = []
    code = crash.get("code")
    kind, meaning = EXCEPTIONS.get(code, (crash.get("kind") or "", ""))
    where = crash.get("where")
    place = "%s+%s" % (crash["module"], crash["offset"]) if crash.get("module") and crash.get("offset") else crash.get("module") or "an unknown place"
    if where == "game":
        out.append("It crashed inside the game's own program (%s). That is where most mod crashes end up, because the "
                   "game's code is what reads a mod's files and runs its scripts; the place in the program does not name a mod." % place)
    elif where == "addon":
        out.append("It crashed inside %s, an add-on file in the game's bin folder (%s). That file is the first thing to "
                   "update or remove." % (crash["where_name"], place))
    elif where == "driver":
        out.append("It crashed inside %s, part of the graphics driver (%s). Mods that change rendering and the driver "
                   "version are the things to look at." % (crash["where_name"], place))
    elif where == "system":
        out.append("It crashed inside %s, a part of Windows (%s), called by the game or an add-on." % (crash["where_name"], place))
    elif crash.get("module"):
        out.append("It crashed inside %s (%s)." % (crash["where_name"], place))
    if kind:
        text = "The error was %s%s" % ("an " if kind[0] in "aeiou" else "a ", kind)
        if code is not None:
            text += " (0x%08X)" % code
        if meaning:
            text += ": " + meaning
        note = crash.get("note") or ""
        m = re.search(r"(reading|writing|executing) address (0x[0-9A-Fa-f]+)", note)
        if m:
            address = _hex(m.group(2)) or 0
            text += ". It was %s address %s, %s" % (
                m.group(1), m.group(2),
                "which is an empty pointer: something the game expected to exist was not there" if address < 0x10000
                else "far outside anything the game had loaded: a position or size it read was wrong")
        out.append(text + ".")
    if crash.get("stack_addons"):
        out.append("Add-on files appear in the steps that led to the crash: %s." % ", ".join(crash["stack_addons"]))
    for hit in list(hits)[:3]:
        out.append("The address it failed on is built from two numbers, {offset:,} and {packed:,} (register {register}). "
                   "Those are exactly the position and the stored size of {short} in {bundle} of {folder}, as that "
                   "mod's file index lists them: the game was working on that entry when it crashed. {name} is "
                   "the mod to switch off or reinstall first.".format(short=hit["file"].rsplit("\\", 1)[-1], **hit))
    seconds = crash.get("seconds")
    if crash.get("phase") == "start" and seconds < 45:
        out.append("It happened %d seconds after the game started, too early for a save to have loaded. That is the "
                   "time in which the game compiles the mods' scripts and reads every mod's files, menus and "
                   "settings." % seconds)
    elif crash.get("phase") == "start":
        out.append("It happened %d seconds after the game started: during start-up, in the main menu or on the first "
                   "loading screen." % seconds)
    elif crash.get("phase") == "play":
        out.append("It happened after about %s of running, so in play rather than while starting."
                   % ("%d minutes" % round(seconds / 60.0) if seconds >= 120 else "%d seconds" % seconds))
    gpu = crash.get("gpu") or ""
    if gpu.casefold().startswith("working"):
        out.append("The graphics card was still working at the time, so it was not a driver reset.")
    elif gpu:
        out.append("Graphics card state at the crash: %s." % gpu)
    m = re.search(r"VRAM\s+(\d+)\s*/\s*(\d+)\s*MB", crash.get("memory") or "")
    if m and int(m.group(2)):
        used = int(m.group(1)) * 100 // int(m.group(2))
        out.append("Graphics memory was %d%% full (%s of %s MB), so it %s." % (
            used, m.group(1), m.group(2), "did not run out" if used < 90 else "was close to running out"))
    return out


def suspects(crash, items, addons, changes, findings, hits=()):
    """What to look at first, most likely first: [{'id', 'kind', 'name', 'score', 'why': [...]}].
    changes: {id: 'added' | 'changed' | 'switched on'}; findings: the Health findings as dicts;
    hits: what pointed() found."""
    scores = {}

    def add(ident, kind, name, points, why):
        entry = scores.setdefault(ident, {"id": ident, "kind": kind, "name": name, "score": 0, "why": []})
        entry["score"] += points
        if why not in entry["why"]:
            entry["why"].append(why)

    for hit in hits:
        scores.setdefault(hit["id"], {"id": hit["id"], "kind": "mod", "name": hit["name"], "score": 0, "why": []})
        scores[hit["id"]]["score"] += 20
        why = "the address of the crash is built from the place and size of %s in this mod" % hit["file"].rsplit("\\", 1)[-1]
        if why not in scores[hit["id"]]["why"]:
            scores[hit["id"]]["why"].append(why)
    where = (crash or {}).get("where")
    at_start = (crash or {}).get("phase") == "start"
    module = ((crash or {}).get("module") or "").casefold()
    in_stack = {m.casefold() for m in (crash or {}).get("stack_addons") or []}
    by_id = {i["id"]: i for i in items}
    for addon in addons:
        if not addon["enabled"]:
            continue
        low = addon["name"].casefold()
        if where == "addon" and low == module:
            add(addon["id"], "addon", addon["name"], 12, "the crash happened inside this file")
        elif low in in_stack:
            add(addon["id"], "addon", addon["name"], 6, "it is in the steps that led to the crash")
        reason = changes.get(addon["id"])
        if reason:
            add(addon["id"], "addon", addon["name"], 6 if reason == "added" else 5,
                "new since the game last worked" if reason == "added" else "changed since the game last worked")
    for ident, reason in changes.items():
        item = by_id.get(ident)
        if item is None or item["enabled"] is False:
            continue
        add(ident, "mod", item["name"], 6 if reason == "added" else 5,
            {"added": "new since the game last worked", "changed": "changed since the game last worked"}.get(reason, reason + " since the game last worked"))
    # What Health found counts once for a mod, by its worst problem: a mod with five warnings is not five
    # times as likely as one with one. A damaged file is the kind of fault that crashes the game outright;
    # a script problem mostly makes the game switch the mod off, so it stays below "new since it worked".
    health = {}
    for finding in findings:
        if finding.get("dismissed") or finding["severity"] not in ("error", "warning"):
            continue
        points = 1 if finding["severity"] == "warning" else 8 if (finding.get("key") or "").startswith("bundle_bad") else 3
        for ident in finding.get("mods") or []:
            item = by_id.get(ident)
            if item is None or item["enabled"] is False:
                continue
            add(ident, "mod", item["name"], 0, "Health: " + finding["title"])
            health[ident] = max(health.get(ident, 0), points)
    for ident, points in health.items():
        scores[ident]["score"] += points
    if at_start:
        for entry in scores.values():
            item = by_id.get(entry["id"])
            if item and (item["stats"]["scripts"] or item["stats"]["blobs"]):
                entry["score"] += 1
    out = sorted(scores.values(), key=lambda e: (-e["score"], e["name"].casefold()))
    return out[:12]


# --------------------------------------------------------------------- the report for Claude

def _date(seconds):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds)) if seconds else "unknown"


def _scrub(text):
    """Leave the user's name out of paths: the home folder itself, and any C:\\Users\\<name> or /home/<name>."""
    text = text or ""
    home = os.path.expanduser("~")
    if len(home) > 3 and home != os.sep:
        text = text.replace(home, "<home>")
    text = re.sub(r"(?i)([A-Z]:[\\/]+Users[\\/]+)[^\\/\r\n\"']+", r"\1<user>", text)
    return re.sub(r"(?i)((?:[A-Z]:)?[\\/]home[\\/])[^\\/\r\n\"']+", r"\1<user>", text)


def build_report(state, info):
    """A complete, self-contained request for help, written for an AI assistant (or a person on a forum).

    state: what the interface shows (App.snapshot()); info: App.crash_info().
    """
    game = state["game"]
    crash = info.get("latest")
    lines = []
    w = lines.append
    w("I need help with my modded copy of The Witcher 3: Wild Hunt on PC. The game crashes." if crash else
      "I need help with my modded copy of The Witcher 3: Wild Hunt on PC.")
    w("Below is a report made by my mod manager (Mod Manager Remastered %s) from the files on my PC." % state["app"]["version"])
    w("")
    w("What I'd like from you:")
    w("1. Say what most likely causes the problem and how sure you are, from the evidence below. Do not guess past it.")
    w("2. Give me the exact steps to fix it: which mod or file to update, switch off or change, in order.")
    w("3. If you need a file to be sure (a mod's script, a settings file, a log), name it and I will attach it.")
    w("4. If a mod's script has to be changed for my game version, write the corrected file in full.")
    w("")
    w("== Game ==")
    w("Edition: %s, version %s%s, %s" % (game["edition"], game.get("patch") or game["version"] or "unknown",
                                       " (witcher3.exe %s)" % game["version"] if game.get("patch") and game["version"] else "",
                                       {"steam": "Steam", "gog": "GOG", "epic": "Epic Games"}.get(game["store"], "store unknown")))
    w("Game folder: %s" % game["root"])
    if info.get("update"):
        w("The game was updated from %s to %s (noticed %s)." % (info["update"]["from"], info["update"]["to"], _date(info["update"]["time"])))
    w("Mods are %s in the game's settings." % ("switched OFF" if game["switches"].get("enabled") is False or game["switches"].get("local") is False else "on"))
    w("")
    if crash:
        w("== The latest crash (%s, from %s) ==" % (_date(crash.get("time")), "the W3CrashFix report" if crash["source"] == "W3CrashFix" else "the Windows event log"))
        for fact in info.get("facts") or []:
            w("- " + fact)
        if info.get("repeats", 0) > 1:
            w("- The same address was recorded %d times in the last %d days." % (info["repeats"], info.get("days", 30)))
        if crash.get("verdict"):
            w("- W3CrashFix's own verdict: " + crash["verdict"])
        w("")
        parts = info.get("address")
        hits = info.get("pointed") or []
        if parts or hits:
            w("== The crash address, read as numbers ==")
            if parts:
                w("The game failed on address 0x%X. That is %s (0x%X, a block of memory) plus %s (0x%X): %s was used "
                  "as a position inside that block and is far too large to be one."
                  % (parts["fault"], parts["base"], parts["base_value"], parts["register"], parts["value"], parts["register"]))
                w("Split into two 32-bit numbers, %s is %s and %s. A mod's file index (metadata.store in the older, "
                  "version 6 layout) keeps each file's position in its bundle and its stored size side by side in "
                  "exactly that form; the newer layout starts each entry with a 64-bit position. So the likely reading, "
                  "an inference and not a proof: the game took a file's position and stored size together as one "
                  "position, while working through a mod's file index."
                  % (parts["register"], format(parts["low"], ","), format(parts["high"], ",")))
            for hit in hits:
                w("- MATCH: %s in %s of %s (%s) lies at position %s with %s bytes stored." % (
                    hit["file"], hit["bundle"], hit["folder"], hit["name"], format(hit["offset"], ","), format(hit["packed"], ",")))
            if not hits:
                w("- No file of an installed mod lies at that position with that stored size (%d file indexes and "
                  "bundle lists read: every mod folder and DLC folder the manager lists, not the game's own content)."
                  % info.get("indexes", 0))
            w("")
    older = [c for c in info.get("history") or [] if not crash or c.get("time") != crash.get("time")]
    if older:
        w("== Earlier crashes ==")
        for c in older[:10]:
            w("- %s  %s  %s%s%s" % (_date(c.get("time")), c.get("kind") or "crash", c.get("module") or "?",
                                   "+" + c["offset"] if c.get("offset") else "",
                                   "  (%d s after start)" % c["seconds"] if c.get("seconds") is not None else ""))
        w("")
    w("== When it last worked ==")
    if info.get("good_time"):
        w("%s: %s." % (_date(info["good_time"]), info.get("good_how") or "last known working"))
    else:
        w("Not known.")
    changed = info.get("changes") or []
    if changed:
        w("Added or changed since then:")
        for c in changed:
            w("- %s (%s): %s" % (c["name"], "add-on file" if c["kind"] == "addon" else "mod", c["what"]))
    elif info.get("good_time"):
        w("Nothing was added or changed since then as far as file dates show (an update that kept the old file dates would not show).")
    removed = info.get("removed") or []
    if removed:
        w("Removed since then: " + ", ".join(removed))
    w("")
    sus = info.get("suspects") or []
    if sus:
        w("== What the manager would look at first ==")
        for s in sus:
            w("- %s (%s): %s" % (s["name"], "add-on file" if s["kind"] == "addon" else "mod", "; ".join(s["why"])))
        w("")
    hunt = info.get("hunt_result")
    if hunt:
        w("== Result of the manager's crash finder ==")
        w(hunt)
        w("")
    shown = [f for f in state["findings"] if f["severity"] in ("error", "warning")]
    w("== Problems the manager found by reading the files (%d) ==" % len(shown))
    for f in shown:
        w("- [%s] %s" % ("PROBLEM" if f["severity"] == "error" else "warning", f["title"]))
        w("    " + f["detail"])
        for it in f["items"][:8]:
            w("      " + it)
        if len(f["items"]) > 8:
            w("      ... and %d more" % (len(f["items"]) - 8))
    if not shown:
        w("None.")
    w("")
    items = [i for i in state["items"]]
    w("== Mods (%d, %d enabled), in the order the game loads them ==" % (len(items), sum(1 for i in items if i["enabled"] is True)))
    w("on/off | folder | name | version | what it holds | newest file | first seen | page")

    def order_key(i):
        return (i["order"] is None, i["order"] or 0, i["folder"].casefold())

    for i in sorted(items, key=order_key):
        st = i["stats"]
        holds = []
        if st["scripts"]:
            holds.append("%d scripts" % st["scripts"] + (" (%d replace game files)" % st["overrides"] if st["overrides"] else ""))
        if st["blobs"]:
            holds.append("compiled scripts")
        if st["bundle_files"]:
            holds.append("%d packed files" % st["bundle_files"])
        if st["caches"]:
            holds.append("%d cache files" % st["caches"])
        if st["dlcs"]:
            holds.append("DLC folder " + ", ".join(d["name"] for d in i["dlcs"]))
        if st["menus"]:
            holds.append("menu " + ", ".join(m["file"] for m in i["menus"]))
        w("%s | %s | %s | %s | %s | %s | %s | %s" % (
            "ON " if i["enabled"] is True else "off" if i["enabled"] is False else "PART", i["folder"], i["name"],
            i["version"] or "-", "; ".join(holds) or "-", _date(i["modified"]), _date(i["added"]),
            i["page"]["url"] if i.get("page") else "-"))
    w("")
    addons = info.get("addons") or []
    w("== Add-on files next to witcher3.exe (%d) ==" % len(addons))
    for a in addons:
        w("%s | %s | %s | %s | changed %s" % ("ON " if a["enabled"] else "off", a["rel"], a["version"] or "-",
                                             "loader" if a["kind"] == "loader" else "plug-in", _date(a["mtime"])))
    if not addons:
        w("None.")
    w("")
    if crash and crash.get("raw"):
        w("== The crash report as written by W3CrashFix ==")
        w(crash["raw"].rstrip())
        w("")
    return _scrub("\n".join(lines)).rstrip() + "\n"


def write_package(folder, report_text, files, limit=24 << 20):
    """Zip the report and the files that go with it. files: [(path on disk, name in the zip)]. Returns the zip's path."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "witcher3-help-%s.zip" % time.strftime("%Y%m%d-%H%M%S"))
    total = 0
    skipped = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("REPORT.txt", report_text)
        seen = set()
        for disk, name in files:
            name = name.replace("\\", "/").lstrip("/")
            if name.casefold() in seen or not os.path.isfile(disk):
                continue
            size = os.path.getsize(disk)
            if size > (6 << 20) or total + size > limit:
                skipped.append(name)
                continue
            seen.add(name.casefold())
            total += size
            if name.casefold().endswith(".log"):        # logs name folders: the user's name is taken out of them too
                try:
                    with open(disk, "rb") as f:
                        z.writestr(name, _scrub(util.decode_bytes(f.read())[0]))
                    continue
                except OSError:
                    pass
            z.write(disk, name)
        if skipped:
            z.writestr("NOT-INCLUDED.txt", "Left out because they are large:\n" + "\n".join(skipped) + "\n")
    return path
