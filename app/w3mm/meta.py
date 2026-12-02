"""Reads a mod's metadata.store, the index the game loads for the bundles next to it, and checks
that the two agree.

The game does not read a bundle's own file list when it starts: it reads metadata.store and trusts
the positions and sizes written there. When that index and the bundle disagree (a bundle that was
repacked without a new index, a half-finished copy, an index written in the wrong layout), the game
reads at the wrong place, and what follows is a crash inside witcher3.exe that names no mod.

Two layouts exist, told apart by the number after the "\\x03VTM" mark:

  version 6 (older tools, most local mods)        version 7 (REDkit for 5.x)
    FileInfo   8 x u32: path, 0, stored size,       8 x u32: path, 0, stored size, size,
               size, first entry, compression,               first entry, 0, 0, compression
               first buffer, buffer count
    FileEntry  5 x u32: FileInfo, bundle,           u64 position, u32 stored size, u32 0,
               position, stored size, next          u32 FileInfo, u32 bundle
    Bundle     6 x u32: name, first entry, count,   u64 data size, u32 data start, u32 name,
               data size, data start, burst         u32 first entry, u32 count

Each table is preceded by its row count as a variable-length number. Both layouts were checked on
real mods; a file that does not read cleanly to its last byte in either layout is left alone here
(reported as unknown, never as damaged), because a format this module has not seen is not a fault.
"""

import os
import struct

from . import bundle as bundle_mod

MARK = b"\x03VTM"
MAX_STORE = 64 << 20


class Unknown(Exception):
    """The file is not laid out in a way this module can vouch for."""


def _count(data, pos):
    """A row count: 6 bits in the first byte (0x40 = more follows, 0x80 = sign), then 7 bits per byte."""
    if pos >= len(data):
        raise Unknown("ends inside a count")
    b = data[pos]
    pos += 1
    value, shift, more = b & 0x3F, 6, b & 0x40
    while more:
        if pos >= len(data):
            raise Unknown("ends inside a count")
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        shift += 7
        more = b & 0x80
    return value, pos


def _table(data, pos, row):
    n, pos = _count(data, pos)
    end = pos + n * row
    if end > len(data):
        raise Unknown("a table runs past the end")
    return n, pos, end


def _text(strings, at):
    if not 0 <= at < len(strings):
        raise Unknown("a name lies outside the name block")
    end = strings.find(b"\0", at)
    if end < 0:
        raise Unknown("a name does not end")
    return strings[at:end].decode("latin-1")


def _parse(data, layout):
    """The store read in one layout. Raises Unknown unless every table fits and the file ends where
    the last table ends."""
    pos = 16
    n, pos = _count(data, pos)
    strings = data[pos:pos + n]
    if len(strings) != n:
        raise Unknown("the name block runs past the end")
    pos += n
    n_info, at_info, pos = _table(data, pos, 32)
    n_entry, at_entry, pos = _table(data, pos, 20 if layout == 6 else 24)
    n_bundle, at_bundle, pos = _table(data, pos, 24)
    _n, _at, pos = _table(data, pos, 4)                  # buffers
    _n, _at, pos = _table(data, pos, 8)                  # folders
    _n, _at, pos = _table(data, pos, 12)                 # files in folders
    _n, _at, pos = _table(data, pos, 16)                 # path hashes
    if pos != len(data):
        raise Unknown("%d bytes are left over" % (len(data) - pos))
    if n_info < 1 or n_entry < 1 or n_bundle < 1:
        raise Unknown("an empty table")
    infos = [struct.unpack_from("<8I", data, at_info + 32 * i) for i in range(n_info)]
    bundles = []
    for i in range(n_bundle):
        if layout == 6:
            name, first, count, size, start, _burst = struct.unpack_from("<6I", data, at_bundle + 24 * i)
        else:
            size, start, name, first, count = struct.unpack_from("<QIIII", data, at_bundle + 24 * i)
        bundles.append({"name": _text(strings, name) if i else "", "first": first, "count": count,
                        "data_size": size, "data_start": start})
    entries = []
    for i in range(1, n_entry):
        if layout == 6:
            info, owner, offset, packed, _next = struct.unpack_from("<5I", data, at_entry + 20 * i)
        else:
            offset, packed, _zero, info, owner = struct.unpack_from("<QIIII", data, at_entry + 24 * i)
        if not 0 < info < n_info or not 0 < owner < n_bundle:
            raise Unknown("a file entry points at a row that does not exist")
        row = infos[info]
        entries.append({"path": _text(strings, row[0]), "bundle": bundles[owner]["name"], "offset": offset,
                        "packed": packed, "size": row[3], "info_packed": row[2], "row": i})
    if any(not e["path"] or "\\" not in e["path"] and "." not in e["path"] for e in entries):
        raise Unknown("a file entry has no path")
    return {"layout": layout, "entries": entries, "bundles": bundles[1:]}


def read_store(path):
    """{'version', 'layout', 'entries', 'bundles'} of a metadata.store. 'version' is what the file says it is,
    'layout' the one it is really written in. Raises Unknown when it reads cleanly in neither."""
    try:
        size = os.path.getsize(path)
        if size > MAX_STORE:
            raise Unknown("too large")
        with open(path, "rb") as f:
            data = f.read()
    except OSError as exc:
        raise Unknown(str(exc))
    if len(data) < 20 or data[:4] != MARK:
        raise Unknown("not a metadata.store")
    version = struct.unpack_from("<I", data, 4)[0]
    if version not in (6, 7):
        raise Unknown("version %d" % version)
    found = {}
    for layout in (version, 13 - version):
        try:
            found[layout] = _parse(data, layout)
        except (Unknown, struct.error):
            pass
    if len(found) != 1:
        # neither reads cleanly, or (for a tiny file) both do: nothing can be said
        raise Unknown("the tables do not fit either layout" if not found else "reads in both layouts")
    store = next(iter(found.values()))
    store["version"] = version
    return store


_cache = {}


def _stamp(path):
    try:
        st = os.stat(path)
        return (st.st_size, int(st.st_mtime))
    except OSError:
        return None


_rows = {}


def bundle_rows(path):
    """bundle.read_rows, remembered until the file changes. Raises bundle.BundleError."""
    key = (path, _stamp(path))
    if key not in _rows:
        if len(_rows) > 400:
            _rows.clear()
        try:
            _rows[key] = bundle_mod.read_rows(path)
        except bundle_mod.BundleError as exc:
            _rows[key] = exc
    if isinstance(_rows[key], Exception):
        raise _rows[key]
    return _rows[key]


def bundle_paths(content):
    """{lower-case name: path} of the bundles a store in this folder can describe."""
    out = {}
    for folder in (content, os.path.join(content, "bundles")):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if name.casefold().endswith(".bundle"):
                out.setdefault(name.casefold(), os.path.join(folder, name))
    return out


def check_folder(content):
    """Compare <content>\\metadata.store with the bundles it describes.

    Returns {'state': 'none' | 'unknown' | 'ok' | 'bad', 'problems': [sentences], 'entries': [...]}.
    'bad' is only said when the store reads cleanly and something in it is plainly untrue."""
    store_path = os.path.join(content, "metadata.store")
    bundles = bundle_paths(content)
    key = (store_path, _stamp(store_path), tuple(sorted((n, _stamp(p)) for n, p in bundles.items())))
    if key in _cache:
        return _cache[key]
    if len(_cache) > 800:
        _cache.clear()
    result = _cache[key] = _check(store_path, bundles)
    return result


def _check(store_path, bundles):
    if not os.path.isfile(store_path):
        return {"state": "none", "problems": [], "entries": []}
    try:
        store = read_store(store_path)
    except Unknown as exc:
        return {"state": "unknown", "problems": [], "entries": [], "why": str(exc)}
    problems = []
    if store["layout"] != store["version"]:
        problems.append("metadata.store says it is version %d but is written in the version %d layout, so the game "
                        "reads every position and size in it from the wrong place"
                        % (store["version"], store["layout"]))
    tables = {}
    shown = 0
    for entry in store["entries"]:
        name = entry["bundle"].replace("/", "\\").rsplit("\\", 1)[-1].casefold()
        path = bundles.get(name)
        if path is None:
            continue                         # a bundle that is not here: nothing to compare with
        if name not in tables:
            try:
                places = {}                  # a path can be in a bundle twice: any of its places will do
                for row in bundle_rows(path):
                    places.setdefault(row["name"].casefold(), []).append((row["offset"], row["packed"]))
                tables[name] = (places, os.path.getsize(path))
            except (bundle_mod.BundleError, OSError):
                tables[name] = None
        if tables[name] is None:
            continue                         # the bundle itself is unreadable: reported by the bundle check
        rows, size = tables[name]
        short = entry["path"].rsplit("\\", 1)[-1]
        problem = None
        if entry["offset"] + entry["packed"] > size:
            problem = ("it puts %s at byte %d of %s, which is only %d bytes long"
                       % (short, entry["offset"] + entry["packed"], os.path.basename(path), size))
        else:
            places = rows.get(entry["path"].casefold())
            if places is None:
                problem = "it lists %s, which %s does not hold" % (short, os.path.basename(path))
            elif (entry["offset"], entry["packed"]) not in places:
                problem = ("it puts %s at byte %d with %d bytes stored, but in %s the file is at byte %d with %d bytes"
                           % (short, entry["offset"], entry["packed"], os.path.basename(path), places[0][0], places[0][1]))
        if problem:
            shown += 1
            if shown <= 4:
                problems.append("metadata.store does not match the bundle: " + problem)
    if shown > 4:
        problems.append("and %d more entries that do not match" % (shown - 4))
    entries = [{"path": e["path"], "bundle": e["bundle"], "offset": e["offset"], "packed": e["packed"], "row": e["row"]}
               for e in store["entries"]]
    return {"state": "bad" if problems else "ok", "problems": problems, "entries": entries,
            "version": store["version"], "layout": store["layout"]}
