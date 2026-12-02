"""Do the mods' scripts still fit this version of the game?

A game update changes the game's own script files. Two kinds of mod script break when that happens:
  * a whole copy of a game script (the old way of modding): the copy was made from the previous
    version, so whatever the update added to that file is missing from it;
  * a hook (@wrapMethod / @replaceMethod) on a function the update removed or renamed.
Both can be seen by comparing declarations: the classes, functions and fields each file declares.
That is what this module reads. It is not a compiler; it reports only what such a comparison proves.

It also keeps a copy of every game script a mod replaces, per game version, in the manager's own
data folder. After the next update those copies are the "before" a three-way merge needs, whether
a person, Script Merger or an assistant does the merge.
"""

import os
import re
import shutil

from . import scripts, util

_TOKENS = re.compile(
    r"(?P<open>\{)|(?P<close>\})|(?P<semi>;)"
    r"|@(?P<ann>wrapMethod|replaceMethod|addMethod|addField)\b\s*(?:\(\s*(?P<target>\w*)\s*\))?"
    r"|\b(?P<kind>class|struct|enum)\s+(?P<tname>\w+)(?:\s+extends\s+(?P<base>\w+))?"
    r"|\bstate\s+(?P<sname>\w+)\s+in\s+(?P<sowner>\w+)"
    r"|\b(?P<fkind>function|event)\s+(?P<fname>\w+)"
    r"|\bvar\s+(?P<vars>\w+(?:\s*,\s*\w+)*)\s*:"
)
KEEP_VERSIONS = 4


def declarations(text):
    """What a script file declares: {'types': {name: base}, 'members': {type: [names]}, 'globals': [names],
    'added': {type: [names]}} ('added' = members a mod adds to an existing class with an annotation)."""
    _with_strings, bare = scripts.split_code(text)
    types, members, added, globals_ = {}, {}, {}, set()
    depth = 0
    container = None        # the type whose body we are in (depth 1)
    waiting = None          # a type declaration whose '{' has not come yet: (name or None)
    pending = None          # an annotation waiting for its declaration: (kind, target)
    for m in _TOKENS.finditer(bare):
        if m.group("open"):
            if depth == 0 and waiting is not None:
                container = waiting[0]
            waiting = None
            depth += 1
        elif m.group("close"):
            depth = max(0, depth - 1)
            if depth == 0:
                container = None
        elif m.group("semi"):
            if depth == 0:
                waiting = None
        elif m.group("ann"):
            if depth == 0:
                pending = (m.group("ann"), m.group("target") or "")
        elif m.group("kind"):
            if depth == 0:
                name = m.group("tname")
                types[name] = m.group("base") or ""
                waiting = (None,) if m.group("kind") == "enum" else (name,)
                if m.group("kind") != "enum":
                    members.setdefault(name, set())
                pending = None
        elif m.group("sname"):
            if depth == 0:
                name = "%sState%s" % (m.group("sowner"), m.group("sname"))
                types[name] = ""
                members.setdefault(name, set())
                waiting = (name,)
                pending = None
        elif m.group("fkind"):
            name = m.group("fname")
            if depth == 0:
                if pending and pending[0] == "addMethod" and pending[1]:
                    added.setdefault(pending[1], set()).add(name)
                elif not pending and m.group("fkind") == "function":
                    globals_.add(name)
                pending = None
            elif depth == 1 and container:
                members[container].add(name)
        elif m.group("vars"):
            names = re.split(r"\s*,\s*", m.group("vars"))
            if depth == 0 and pending and pending[0] == "addField" and pending[1]:
                added.setdefault(pending[1], set()).update(names)
                pending = None
            elif depth == 1 and container:
                members[container].update(names)
    return {"types": types, "members": {k: sorted(v) for k, v in members.items()},
            "added": {k: sorted(v) for k, v in added.items()}, "globals": sorted(globals_)}


def keys(decl):
    """A file's declarations as a flat set: 'Type', 'Type.member', '::global'."""
    out = set(decl["types"])
    for type_name, names in decl["members"].items():
        out |= {"%s.%s" % (type_name, n) for n in names}
    out |= {"::" + g for g in decl["globals"]}
    return out


class GameDecls:
    """The declarations of every script file of the game, and of the game as a whole."""

    def __init__(self):
        self.files = {}         # rel (lower case, backslashes) -> declarations()
        self.signature = None
        self._members = None
        self._parents = None

    @property
    def empty(self):
        return not self.files

    def _merge(self):
        self._members, self._parents = {}, {}
        for decl in self.files.values():
            for name, base in decl["types"].items():
                self._parents[name.casefold()] = base.casefold()
            for name, names in decl["members"].items():
                self._members.setdefault(name.casefold(), set()).update(n.casefold() for n in names)

    def members(self, type_name):
        if self._members is None:
            self._merge()
        return self._members.get(type_name.casefold())

    def parent(self, type_name):
        if self._parents is None:
            self._merge()
        return self._parents.get(type_name.casefold())

    def file_of(self, type_name):
        low = type_name.casefold()
        for rel, decl in self.files.items():
            if any(t.casefold() == low for t in decl["types"]):
                return rel
        return None


def build_game_decls(folder, cache_path=None):
    """Read the game's scripts, reusing the cached result while the folder has not changed."""
    out = GameDecls()
    if not os.path.isdir(folder):
        return out
    signature = scripts.scripts_signature(folder)
    out.signature = signature
    if cache_path:
        cached = util.read_json(cache_path)
        if isinstance(cached, dict) and cached.get("signature") == signature and cached.get("folder") == folder \
                and cached.get("v") == 1 and isinstance(cached.get("files"), dict):
            out.files = cached["files"]
            return out
    for rel, path in util.walk_files(folder):
        if not rel.casefold().endswith(".ws"):
            continue
        try:
            with open(path, "rb") as f:
                text = util.decode_bytes(f.read())[0]
        except OSError:
            continue
        out.files[rel.replace("/", "\\").casefold()] = declarations(text)
    if cache_path:
        try:
            util.write_json(cache_path, {"v": 1, "signature": signature, "folder": folder, "files": out.files})
        except OSError:
            pass
    return out


_mod_decl_cache = {}


def mod_script_path(folder, rel):
    return util.ci_path(folder.path, "content", "scripts", *rel.split("\\"))


def mod_file_decls(folder, rel):
    """Declarations of one script file of a mod, remembered by the file's checksum."""
    meta = folder.data["scripts"].get(rel)
    key = (rel, meta[0] if meta else None)
    if key not in _mod_decl_cache:
        if len(_mod_decl_cache) > 600:
            _mod_decl_cache.clear()
        try:
            with open(mod_script_path(folder, rel), "rb") as f:
                text = util.decode_bytes(f.read(8 << 20))[0]
            _mod_decl_cache[key] = declarations(text)
        except OSError:
            _mod_decl_cache[key] = None
    return _mod_decl_cache[key]


_usage_cache = {}


def find_usage(names, scripts_dir, skip, signature):
    """Where the game's own scripts use the given names: {name: file}. Files in `skip` are not read
    (the file the name belongs to, and files a mod replaces anyway)."""
    names = sorted(set(names))
    key = (tuple(signature or ()), tuple(names), tuple(sorted(skip)))
    if key in _usage_cache:
        return _usage_cache[key]
    found = {}
    if names:
        pattern = re.compile(r"\b(%s)\b" % "|".join(re.escape(n) for n in names))
        for rel, path in util.walk_files(scripts_dir):
            low = rel.replace("/", "\\").casefold()
            if not low.endswith(".ws") or low in skip:
                continue
            try:
                with open(path, "rb") as f:
                    text = util.decode_bytes(f.read())[0]
            except OSError:
                continue
            if not pattern.search(text):
                continue
            code = scripts.split_code(text)[1]           # the same text without comments and strings
            for m in pattern.finditer(code):
                found.setdefault(m.group(1), low)
            if len(found) == len(names):
                break
    if len(_usage_cache) > 50:
        _usage_cache.clear()
    _usage_cache[key] = found
    return found


def winners(scripted):
    """For every script path more than nobody ships: the mod whose copy the game uses (first in load order)."""
    out = {}
    for folder in sorted(scripted, key=lambda f: f.order or 0):
        for rel in folder.data["scripts"]:
            out.setdefault(rel, folder)
    return out


def stale_copies(scripted, decls, scripts_dir):
    """Copies of game scripts that lack what the game's current file declares.

    Returns [(folder, rel, [(name, file that uses it)], [names nothing was found to use])], one entry per
    file, only for the copy the game actually uses.
    """
    if decls.empty:
        return []
    win = winners(scripted)
    replaced = set(win) & set(decls.files)
    rows = []
    for rel in sorted(replaced):
        folder = win[rel]
        mine = mod_file_decls(folder, rel)
        if mine is None:
            continue
        missing = keys(decls.files[rel]) - keys(mine)
        # a member is only missing if its type is still there; a whole missing type is reported once
        gone_types = {k for k in missing if "." not in k and not k.startswith("::")}
        missing = {k for k in missing if not ("." in k and k.split(".", 1)[0] in gone_types)}
        if missing:
            rows.append((folder, rel, missing))
    if not rows:
        return []
    wanted = set()
    for _f, _rel, missing in rows:
        wanted |= {k.split(".")[-1].lstrip(":") for k in missing}
    usage = find_usage(wanted, scripts_dir, replaced, decls.signature)
    out = []
    for folder, rel, missing in rows:
        used, unused = [], []
        for key in sorted(missing, key=str.casefold):
            short = key.split(".")[-1].lstrip(":")
            label = key[2:] if key.startswith("::") else key
            if short in usage:
                used.append((label, usage[short]))
            else:
                unused.append(label)
        out.append((folder, rel, used, unused))
    return out


def broken_hooks(scripted, decls):
    """Hooks on functions the game no longer has: [(folder, ['@wrapMethod Class.Name', ...])].

    Only hooks on classes the game's own scripts declare are judged, and only when the whole chain of
    parent classes can be followed; anything uncertain is left alone.
    """
    if decls.empty:
        return []
    win = winners(scripted)
    extra = {}                                   # members mods add or bring in their own copies of game files
    for folder in scripted:
        for kind, target, name in folder.script.annotations:
            if kind in ("addMethod", "addField") and target:
                extra.setdefault(target.casefold(), set()).add(name.casefold())
    for rel, folder in win.items():
        if rel in decls.files:
            mine = mod_file_decls(folder, rel)
            if mine:
                for type_name, names in mine["members"].items():
                    extra.setdefault(type_name.casefold(), set()).update(n.casefold() for n in names)
    out = []
    for folder in scripted:
        bad = []
        for kind, target, name in folder.script.annotations:
            if kind not in ("wrap", "replace") or not target:
                continue
            chain, current = [], target.casefold()
            for _ in range(40):
                if decls.members(current) is None:
                    break                       # the built-in root of every class, or a class of a mod
                chain.append(current)
                current = decls.parent(current)
                if not current:
                    break
            if not chain or "state" in target.casefold():
                continue                        # not a class of the game, or a state: not judged
            if any(name.casefold() in (decls.members(c) or ()) or name.casefold() in extra.get(c, ()) for c in chain):
                continue
            bad.append("@%sMethod %s.%s" % (kind, target, name))
        if bad:
            out.append((folder, sorted(set(bad))))
    return out


def keep_originals(game, folders, library_folder, version):
    """Keep the game's own version of every script a mod replaces, filed under the game's version.
    Returns the folder they are in (or None when the game's scripts are not there)."""
    if not os.path.isdir(game.scripts_dir):
        return None
    root = os.path.join(library_folder, "originals")
    target = os.path.join(root, re.sub(r"[^0-9A-Za-z._-]", "_", version or "unknown"))
    wanted = set()
    for folder in folders:
        wanted |= set(folder.data["scripts"])
    for rel in sorted(wanted):
        source = util.ci_path(game.scripts_dir, *rel.split("\\"))
        if not os.path.isfile(source):
            continue
        dest = os.path.join(target, *rel.split("\\"))
        try:
            if os.path.isfile(dest) and os.path.getsize(dest) == os.path.getsize(source):
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(source, dest)
        except OSError:
            continue
    try:
        versions = sorted((os.path.getmtime(os.path.join(root, n)), n) for n in os.listdir(root)
                          if os.path.isdir(os.path.join(root, n)))
        for _mtime, name in versions[:-KEEP_VERSIONS]:
            if os.path.join(root, name) != target:
                util.remove_tree(os.path.join(root, name))
    except OSError:
        pass
    return target if os.path.isdir(target) else None
