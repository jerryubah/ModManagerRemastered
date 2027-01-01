"""Is there a newer upload of an installed mod on its Nexus Mods page?

A page often holds several files at once (a full and a lite edition, optional parts) and its own version
number is typed in by hand, so comparing that number with the installed one is the last resort. First the
upload the mod was installed from is looked for among the page's files; an update is then a newer upload of
that same file. When nothing certain can be said, this module says so instead of guessing.

Nothing here uses the network: covers.py fetches the file lists.
"""

import difflib
import re

from . import util

ACTIVE = ("MAIN", "UPDATE", "OPTIONAL", "MISCELLANEOUS")        # the rest: OLD_VERSION, ARCHIVED, REMOVED
_IN_NAME = re.compile(r"(?i)(?<![a-z0-9])(?:v\.?\s?\d+(?:[._]\d+)*|\d+(?:[._]\d+)+)[a-z]?(?![a-z0-9])")


def version_key(text):
    """'v4.00.11a' -> ((4, ''), (0, ''), (11, 'a')): comparable, and the same for '1.0' and '1.0.0'."""
    parts = [(int(n), letter) for n, letter in re.findall(r"(\d+)([a-z](?![a-z]))?", str(text or "").casefold())]
    while parts and parts[-1] == (0, ""):
        parts.pop()
    return tuple(parts)


def file_key(name):
    """A file's name without its version, to recognise the next upload of the same file."""
    name = re.sub(r"(?i)\.(zip|7z|rar)$", "", name or "")
    return util.norm_key(_IN_NAME.sub(" ", name)) or util.norm_key(name)


def _likeness(name, labels):
    key = file_key(name)
    return max([difflib.SequenceMatcher(None, key, file_key(label)).ratio() for label in labels if label] or [0.0])


def _successor(installed, files, bonus):
    """The upload that replaces `installed`, or None when it is still the one to have."""
    newer = [f for f in files if f["category"] in ACTIVE and f["date"] > installed["date"]]
    same = [f for f in newer if file_key(f["name"]) == file_key(installed["name"])]
    if installed["category"] in ACTIVE:
        # still offered: only a higher version under the same name counts, the others are other editions
        same = [f for f in same if version_key(f["version"]) > version_key(installed["version"])]
        return max(same, key=lambda f: f["date"]) if same else None
    if same:
        return max(same, key=lambda f: f["date"])
    main = [f for f in newer if f["category"] == "MAIN"]        # retired, and the new one has another name
    return max(main, key=lambda f: (_likeness(f["name"], [installed["name"]]) + bonus(f["name"]), f["date"])) if main else None


def find(files, uploads=(), version="", labels=(), page_version="", bonus=lambda name: 0.0):
    """('update' | 'current' | 'unknown', the newer file or None, the installed version as far as it is known).

    files: the page's files [{'id', 'name', 'version', 'category', 'date'}].
    uploads: ids of the files the mod was installed from; more than one when they hold the same mod files.
    version: the installed version as far as it is known otherwise; labels: names of the mod and its download.
    """
    installed = [f for f in files if f["id"] in set(uploads)]
    wanted = version_key(version)
    if not installed and wanted:
        installed = [f for f in files if version_key(f["version"]) == wanted]
    if installed:
        found = []
        for f in installed:
            newer = _successor(f, files, bonus)
            if newer is None:
                # it may be this one, and this one has no successor; its version is only said when that is certain
                versions = {other["version"] for other in installed}
                return "current", None, versions.pop() if len(versions) == 1 else version
            found.append((_likeness(f["name"], labels), f["date"], f, newer))
        _, _, old, newer = max(found, key=lambda entry: entry[:2])
        return "update", newer, old["version"] or version
    if not wanted:
        return "unknown", None, version
    main = [f for f in files if f["category"] == "MAIN"]
    if main:
        newest = max(main, key=lambda f: (f["date"], f["id"]))
    elif page_version:
        newest = {"id": 0, "name": "", "version": page_version, "category": "", "date": 0}
    else:
        return "unknown", None, version
    if not version_key(newest["version"]):
        return "unknown", None, version
    if version_key(newest["version"]) > wanted:
        return "update", newest, version
    return "current", None, version
