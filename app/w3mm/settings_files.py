"""The game's own settings files in Documents\\The Witcher 3.

mods.settings       per mod: Enabled and Priority (lower number wins)
dx12user.settings   [ContentManager/Mods] Enabled / EnabledLocal: the game-wide mod switches
input.settings      key bindings; mods need lines added here
modioModsConfig.json  the in-game Mods menu's own list (read only here)

Every writer changes only the lines it has to, keeps the file's encoding and line ends,
and saves a dated copy first.
"""

import json
import re

from . import util

SECTION = re.compile(r"^\s*\[(.+?)\]\s*(?:[;#].*)?$")
KEYVAL = re.compile(r"^\s*([^=;#\[\]]+?)\s*=\s*(.*?)\s*$")


# ----------------------------------------------------------------------- mods.settings

class ModsSettings:
    """mods.settings as an ordered list of sections, each an ordered list of (key, value)."""

    def __init__(self, path):
        self.path = path
        self.source = util.read_text(path)
        self.sections = []          # [name, [(key, value), ...]]
        self.exists = bool(self.source.text.strip())
        self.dirty = False
        current = None
        for line in self.source.text.splitlines():
            m = SECTION.match(line)
            if m:
                current = [m.group(1).strip(), []]
                self.sections.append(current)
                continue
            m = KEYVAL.match(line)
            if m and current is not None:
                current[1].append((m.group(1), m.group(2)))

    def _find(self, name):
        wanted = name.casefold()
        for section in self.sections:
            if section[0].casefold() == wanted:
                return section
        return None

    def names(self):
        return [s[0] for s in self.sections]

    def _all(self, name):
        wanted = name.casefold()
        return [s for s in self.sections if s[0].casefold() == wanted]

    def get(self, name):
        """(enabled, priority or None) for a mod folder name; (True, None) when it is not listed.
        The game adds its own entry (lower-case name, Enabled=false) when it switches a mod off, so a mod
        can be listed twice: it is off when any of its entries says so."""
        enabled, priority = True, None
        for section in self._all(name):
            for key, value in section[1]:
                if key.casefold() == "enabled":
                    # the manager writes 0; the game itself writes false (5.02 and later)
                    if value.strip().casefold() in ("0", "false", "no", "off"):
                        enabled = False
                elif key.casefold() == "priority" and priority is None:
                    try:
                        priority = int(value.strip())
                    except ValueError:
                        priority = None
        return enabled, priority

    def raw_enabled(self, name):
        """The text after Enabled= for a mod, or None when the file does not say."""
        found = None
        for section in self._all(name):
            for key, value in section[1]:
                if key.casefold() == "enabled":
                    if value.strip().casefold() in ("0", "false", "no", "off"):
                        return value
                    found = found or value
        return found

    def _set_key(self, section, key, value):
        for i, (k, v) in enumerate(section[1]):
            if k.casefold() == key.casefold():
                if (k, v) != (key, value):
                    section[1][i] = (key, value)
                    self.dirty = True
                return
        section[1].append((key, value))
        self.dirty = True

    def _drop_key(self, section, key):
        kept = [(k, v) for k, v in section[1] if k.casefold() != key.casefold()]
        if len(kept) != len(section[1]):
            section[1][:] = kept
            self.dirty = True

    def set(self, name, enabled=None, priority="keep"):
        """Change a mod's entry. priority: an int, None to remove it, or 'keep'."""
        section = self._find(name)
        if section is None:
            if (enabled is None or enabled) and priority in (None, "keep"):
                return  # nothing to record: the defaults already say this
            section = [name, [("Enabled", "1")]]
            self.sections.append(section)
            self.dirty = True
        if enabled is not None:
            for twin in self._all(name):                # a second entry the game added says the same from now on
                self._set_key(twin, "Enabled", "1" if enabled else "0")
        elif not any(k.casefold() == "enabled" for k, _ in section[1]):
            section[1].insert(0, ("Enabled", "1"))
            self.dirty = True
        if priority is None:
            self._drop_key(section, "Priority")
        elif priority != "keep":
            self._set_key(section, "Priority", str(int(priority)))
        # a section that only says "enabled" says nothing: drop it
        en, pr = self.get(name)
        if en and pr is None and all(k.casefold() in ("enabled", "priority") for k, _ in section[1]):
            self.sections.remove(section)
            self.dirty = True

    def remove(self, name):
        section = self._find(name)
        if section is not None:
            self.sections.remove(section)
            self.dirty = True
            return {"name": section[0], "keys": list(section[1])}
        return None

    def restore(self, saved):
        if saved and self._find(saved["name"]) is None:
            self.sections.append([saved["name"], [tuple(kv) for kv in saved["keys"]]])
            self.dirty = True

    def sort_by_priority(self):
        """Put the sections in load order, so the file reads top to bottom the way the game loads."""
        def sort_key(section):
            _, priority = self.get(section[0])
            return (0, priority, section[0].upper()) if priority is not None else (1, 0, section[0].upper())

        ordered = sorted(self.sections, key=sort_key)
        if [s[0] for s in ordered] != [s[0] for s in self.sections]:
            self.sections = ordered
            self.dirty = True

    def render(self):
        lines = []
        for name, keys in self.sections:
            lines.append("[%s]" % name)
            for key, value in keys:
                lines.append("%s=%s" % (key, value))
            lines.append("")
        return "\n".join(lines)

    def save(self, backup_dir=None):
        if not self.dirty:
            return False                    # nothing was changed: leave the file exactly as it is
        text = self.render()
        if backup_dir:
            util.backup_file(self.path, backup_dir)
        out = util.Text(text, self.source.encoding if self.exists else "utf-8",
                        self.source.bom if self.exists else False, self.source.newline if self.exists else "\r\n")
        util.write_text(self.path, out)
        self.source = out
        self.exists = True
        self.dirty = False
        return True


# ------------------------------------------------------------------- dx12user.settings

def read_mod_switches(path):
    """The game-wide switches. {'exists', 'enabled', 'local'}: True / False, or None when not written."""
    result = {"exists": False, "enabled": None, "local": None, "path": path}
    source = util.read_text(path)
    if not source.text:
        return result
    result["exists"] = True
    section = None
    for line in source.text.splitlines():
        m = SECTION.match(line)
        if m:
            section = m.group(1).strip().casefold()
            continue
        if section == "contentmanager/mods":
            m = KEYVAL.match(line)
            if m:
                key, value = m.group(1).casefold(), m.group(2).strip().casefold()
                flag = value in ("true", "1")
                if key == "enabled":
                    result["enabled"] = flag
                elif key == "enabledlocal":
                    result["local"] = flag
    return result


def enable_mod_switches(path, backup_dir=None):
    """Set Enabled and EnabledLocal to true where the file has them set to false. Returns lines changed."""
    source = util.read_text(path)
    if not source.text:
        return 0
    lines = source.text.split("\n")
    section = None
    changed = 0
    for i, raw in enumerate(lines):
        line = raw.rstrip("\r")
        m = SECTION.match(line)
        if m:
            section = m.group(1).strip().casefold()
            continue
        if section != "contentmanager/mods":
            continue
        m = KEYVAL.match(line)
        if m and m.group(1).casefold() in ("enabled", "enabledlocal") and m.group(2).strip().casefold() in ("false", "0"):
            new_value = "true" if m.group(2).strip().casefold() == "false" else "1"
            lines[i] = "%s=%s" % (m.group(1), new_value) + ("\r" if raw.endswith("\r") else "")
            changed += 1
    if changed:
        if backup_dir:
            util.backup_file(path, backup_dir)
        source.text = "\n".join(lines)
        # the lines still carry their own \r, so write them back untouched
        data = source.text.encode(source.encoding if source.encoding != "cp1252" else "cp1252", "replace")
        if source.bom:
            data = {"utf-8": b"\xef\xbb\xbf", "utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(source.encoding, b"") + data
        util.write_bytes_atomic(path, data)
    return changed


# ---------------------------------------------------------------------- input.settings

BINDING = re.compile(r"^\s*(IK_\w+)\s*=\s*\(\s*Action\s*=\s*([^,)\s]+)\s*([^)]*)\)\s*(?:[;#].*)?$")


def parse_bindings(text):
    """[(context, key, action, clean line)] for every binding line of an input.settings text."""
    found = []
    context = None
    for raw in text.splitlines():
        line = raw.strip()
        m = SECTION.match(line)
        if m:
            context = m.group(1).strip()
            continue
        m = BINDING.match(line)
        if m and context:
            rest = re.sub(r"\s+", "", m.group(3))
            found.append((context, m.group(1), m.group(2), "%s=(Action=%s%s)" % (m.group(1), m.group(2), rest)))
    return found


def bound_actions(path):
    """{action (lower case): [(context, key)]} of input.settings."""
    actions = {}
    for context, key, action, _ in parse_bindings(util.read_text(path).text):
        actions.setdefault(action.casefold(), []).append((context, key))
    return actions


def looks_like_bindings(text):
    """True for a text that holds input.settings sections with key lines (a mod's key fragment)."""
    return len(parse_bindings(text)) > 0


def merge_bindings(path, fragment_text, backup_dir=None):
    """Add a mod's key lines to input.settings. Existing lines are never changed or removed.

    A line is added to its context unless that context already has a line for the same
    action. Returns {'added': n, 'skipped': n, 'contexts_created': n}.
    """
    wanted = parse_bindings(fragment_text)
    result = {"added": 0, "skipped": 0, "contexts_created": 0}
    if not wanted:
        return result
    source = util.read_text(path)
    if not source.text:
        source = util.Text("", "utf-8", False, "\r\n")
    lines = source.text.replace("\r\n", "\n").split("\n")

    have = {}         # context (lower) -> set of actions (lower)
    last_line = {}    # context (lower) -> index of its last non-empty line
    order = []
    context = None
    for i, raw in enumerate(lines):
        m = SECTION.match(raw.strip())
        if m:
            context = m.group(1).strip().casefold()
            have.setdefault(context, set())
            last_line[context] = i
            order.append(context)
            continue
        if context and raw.strip():
            last_line[context] = i
            b = BINDING.match(raw.strip())
            if b:
                have[context].add(b.group(2).casefold())

    additions = {}    # context (lower) -> (display name, [lines])
    for ctx, _key, action, line in wanted:
        low = ctx.casefold()
        if action.casefold() in have.get(low, set()):
            result["skipped"] += 1      # the player already has a key for this action here
            continue
        bucket = additions.setdefault(low, (ctx, []))[1]
        if line in bucket:
            continue                    # the fragment repeats itself
        bucket.append(line)
        result["added"] += 1
    if not result["added"]:
        return result

    # insert from the bottom up so earlier indexes stay right
    for low, (name, new_lines) in sorted(additions.items(), key=lambda kv: last_line.get(kv[0], 10 ** 9), reverse=True):
        if low in last_line:
            at = last_line[low] + 1
            lines[at:at] = new_lines
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            if lines:
                lines.append("")
            lines.append("[%s]" % name)
            lines.extend(new_lines)
            lines.append("")
            result["contexts_created"] += 1
    if backup_dir:
        util.backup_file(path, backup_dir)
    source.text = "\n".join(lines)
    util.write_text(path, source)
    return result


# ------------------------------------------------------------------ mod.io (read only)

def read_modio_config(path):
    """{mod id: (enabled or None, priority or None)} from modioModsConfig.json.

    The game writes one "mod" property per installed mod, all with the same name, so the
    file is read keeping every repeated key.
    """
    result = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = f.read()
        pairs = json.loads(raw, object_pairs_hook=lambda items: items)
    except (OSError, ValueError):
        return result

    def visit(node):
        if isinstance(node, list) and node and all(isinstance(x, tuple) and len(x) == 2 for x in node):
            entry = {}
            for key, value in node:
                if isinstance(value, list):
                    visit(value)
                else:
                    entry[str(key).casefold()] = value
            mod_id = entry.get("modid")
            if isinstance(mod_id, (int, float)) and not isinstance(mod_id, bool):
                enabled = entry.get("isenabled") if isinstance(entry.get("isenabled"), bool) else None
                priority = entry.get("priority")
                priority = int(priority) if isinstance(priority, (int, float)) and not isinstance(priority, bool) else None
                result[int(mod_id)] = (enabled, priority)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(pairs)
    return result
