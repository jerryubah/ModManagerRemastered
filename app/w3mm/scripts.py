"""A light reader for WitcherScript (.ws): enough to see what a mod's scripts declare,
which game functions they wrap or replace, which menu settings and key actions they use.

It is not a compiler. It finds declarations by their keywords after comments and strings
are taken out, which is what the checks in analysis.py need and no more.
"""

import os
import re

from . import util

_TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'[^\'\n]*\'', re.S)

_STRUCT = re.compile(
    r"(?P<open>\{)|(?P<close>\})"
    r"|@(?P<ann>wrapMethod|replaceMethod|addMethod|addField)\b\s*(?:\(\s*(?P<target>\w*)\s*\))?"
    r"|\b(?P<kind>class|struct|enum)\s+(?P<tname>\w+)(?:\s+extends\s+(?P<base>\w+))?"
    r"|\bstate\s+(?P<sname>\w+)\s+in\s+(?P<sowner>\w+)"
    r"|\b(?P<fkind>function|event)\s+(?P<fname>\w+)"
    r"|\bvar\s+(?P<vars>\w+(?:\s*,\s*\w+)*)\s*:"
)
_VAR_READ = re.compile(r"GetVarValue\s*\(\s*'([^']+)'\s*,\s*'([^']+)'")
_LISTENER = re.compile(r"RegisterListener\s*\(\s*[^,()]+,\s*'[^']*'\s*,\s*'([^']+)'")
_QUOTED = re.compile(r"'([A-Za-z_][A-Za-z0-9_ ]*)'")
_WORD_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_WORD_TYPE = re.compile(r"\b([A-Z]\w*)\b")
_KEYWORDS = {
    "if", "while", "for", "switch", "return", "function", "event", "new", "super", "this", "parent",
    "virtual_parent", "case", "default", "else", "do", "delete", "in", "extends", "class", "state",
}

ANNOTATION_KIND = {"wrapMethod": "wrap", "replaceMethod": "replace", "addMethod": "addMethod", "addField": "addField"}


def split_code(text):
    """(code without comments, code without comments, strings and names)."""
    def keep_strings(m):
        token = m.group(0)
        return " " if token.startswith("/") else token

    def blank_all(m):
        token = m.group(0)
        if token.startswith("/"):
            return " "
        return token[0] + token[-1] if len(token) >= 2 else " "

    return _TOKEN.sub(keep_strings, text), _TOKEN.sub(blank_all, text)


class ScriptInfo:
    """What one script file (or a whole mod's scripts, merged) declares and uses."""

    def __init__(self):
        self.annotations = []      # (kind, target class or '', name)
        self.types = {}            # name -> 'class' | 'struct' | 'enum' | 'state'
        self.globals = set()       # global function names
        self.menu_reads = set()    # (group id, var id)
        self.listens = set()       # input actions
        self.names = set()         # every quoted 'Name'
        self.calls = set()         # identifiers followed by '('
        self.type_words = set()    # identifiers starting with a capital letter

    def merge(self, other):
        self.annotations.extend(other.annotations)
        self.types.update(other.types)
        self.globals |= other.globals
        self.menu_reads |= other.menu_reads
        self.listens |= other.listens
        self.names |= other.names
        self.calls |= other.calls
        self.type_words |= other.type_words

    def to_json(self):
        return {
            "annotations": [list(a) for a in self.annotations], "types": self.types,
            "globals": sorted(self.globals), "menu_reads": sorted(list(x) for x in self.menu_reads),
            "listens": sorted(self.listens), "calls": sorted(self.calls), "type_words": sorted(self.type_words),
        }

    @classmethod
    def from_json(cls, data):
        info = cls()
        info.annotations = [tuple(a) for a in data.get("annotations", [])]
        info.types = dict(data.get("types", {}))
        info.globals = set(data.get("globals", []))
        info.menu_reads = {tuple(x) for x in data.get("menu_reads", [])}
        info.listens = set(data.get("listens", []))
        info.calls = set(data.get("calls", []))
        info.type_words = set(data.get("type_words", []))
        return info


def parse(text):
    """Read one script's text into a ScriptInfo."""
    info = ScriptInfo()
    with_strings, bare = split_code(text)
    depth = 0
    pending = None        # (kind, target) of an annotation waiting for its declaration
    for m in _STRUCT.finditer(bare):
        if m.group("open"):
            depth += 1
        elif m.group("close"):
            depth = max(0, depth - 1)
        elif m.group("ann"):
            if depth == 0:
                pending = (ANNOTATION_KIND[m.group("ann")], m.group("target") or "")
        elif m.group("kind"):
            if depth == 0:
                info.types[m.group("tname")] = m.group("kind")
                pending = None
        elif m.group("sname"):
            if depth == 0:
                # a state is addressed as <Class>State<StateName>
                info.types["%sState%s" % (m.group("sowner"), m.group("sname"))] = "state"
                pending = None
        elif m.group("fkind"):
            if depth == 0:
                if pending and pending[0] != "addField":
                    info.annotations.append((pending[0], pending[1], m.group("fname")))
                elif m.group("fkind") == "function":
                    info.globals.add(m.group("fname"))
                pending = None
        elif m.group("vars"):
            if depth == 0 and pending and pending[0] == "addField":
                for name in re.split(r"\s*,\s*", m.group("vars")):
                    info.annotations.append(("addField", pending[1], name))
                pending = None
    for m in _VAR_READ.finditer(with_strings):
        info.menu_reads.add((m.group(1), m.group(2)))
    for m in _LISTENER.finditer(with_strings):
        info.listens.add(m.group(1))
    info.names = set(_QUOTED.findall(with_strings))
    info.calls = {w for w in _WORD_CALL.findall(bare) if w not in _KEYWORDS}
    info.type_words = set(_WORD_TYPE.findall(bare))
    return info


def parse_file(path):
    try:
        with open(path, "rb") as f:
            data = f.read(8 << 20)
    except OSError:
        return ScriptInfo()
    return parse(util.decode_bytes(data)[0])


# ----------------------------------------------------------------- the game's own scripts

_G_TYPE = re.compile(r"^[ \t]*(?:(?:import|abstract|statemachine|final)\s+)*(?:class|struct|enum)\s+(\w+)", re.M)
_G_STATE = re.compile(r"^[ \t]*(?:(?:import|abstract|final)\s+)*state\s+(\w+)\s+in\s+(\w+)", re.M)
_G_FUNC = re.compile(r"^(?:(?:import|exec|quest|storyscene|latent|reward|final|private|public|protected)\s+)*function\s+(\w+)", re.M)


class GameIndex:
    """What the game's scripts folder holds: its files, types, global functions and quoted names."""

    def __init__(self):
        self.files = set()      # relative paths, lower case, backslashes
        self.types = set()
        self.globals = set()
        self.names = set()      # lower case
        self.signature = None

    @property
    def empty(self):
        return not self.files

    def to_json(self):
        return {"files": sorted(self.files), "types": sorted(self.types), "globals": sorted(self.globals),
                "names": sorted(self.names), "signature": self.signature}

    @classmethod
    def from_json(cls, data):
        index = cls()
        index.files = set(data.get("files", []))
        index.types = set(data.get("types", []))
        index.globals = set(data.get("globals", []))
        index.names = set(data.get("names", []))
        index.signature = data.get("signature")
        return index


def scripts_signature(folder):
    count, size, newest = util.tree_stats(folder)
    return [count, size, int(newest)]


def build_game_index(folder, cache_path=None):
    """Index the game's scripts, reusing a cached index while the folder has not changed."""
    if not os.path.isdir(folder):
        return GameIndex()
    signature = scripts_signature(folder)
    if cache_path:
        cached = util.read_json(cache_path)
        if isinstance(cached, dict) and cached.get("signature") == signature and cached.get("folder") == folder:
            return GameIndex.from_json(cached)
    index = GameIndex()
    index.signature = signature
    for rel, path in util.walk_files(folder):
        if not rel.casefold().endswith(".ws"):
            continue
        index.files.add(rel.replace("/", "\\").casefold())
        try:
            with open(path, "rb") as f:
                text = util.decode_bytes(f.read())[0]
        except OSError:
            continue
        index.types.update(_G_TYPE.findall(text))
        for state, owner in _G_STATE.findall(text):
            index.types.add("%sState%s" % (owner, state))
        index.globals.update(_G_FUNC.findall(text))
        index.names.update(n.casefold() for n in _QUOTED.findall(text))
    if cache_path:
        data = index.to_json()
        data["folder"] = folder
        try:
            util.write_json(cache_path, data)
        except OSError:
            pass
    return index
