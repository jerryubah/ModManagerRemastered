"""Health checks: what would stop the installed mods from loading or working together on
Remastered (5.x), each with a plain explanation and, where one exists, a one-click fix.

Every check works from files on disk. None of them runs the game or its script compiler,
so a clean report means "nothing known to break was found", not "guaranteed to work".
"""

import os

from . import compat, meta as store_meta, util
from .scanner import REMASTERED_RELEASE

ERROR, WARNING, INFO = "error", "warning", "info"
MAX_ITEMS = 120


class Finding:
    """One thing found. `fix` is its recommended solution (what the Solve button does); `alt` is a second
    way out, where there is one. Every finding leaves analyze() with a fix: see _add_solutions()."""

    def __init__(self, key, severity, category, title, detail, items=None, mods=None, fix=None, advice="", link=None,
                 alt=None, files=None):
        self.key = key
        self.severity = severity
        self.category = category
        self.title = title
        self.detail = detail
        self.items = list(items or [])
        self.mods = [m for m in (mods or []) if m]
        self.fix = fix
        self.alt = alt
        self.advice = advice
        self.link = link
        self.files = list(files or [])      # (path on disk, name) of files someone helping would need to see

    def to_json(self):
        items = self.items
        if len(items) > MAX_ITEMS:
            items = items[:MAX_ITEMS] + ["... and %d more" % (len(self.items) - MAX_ITEMS)]
        return {"key": self.key, "severity": self.severity, "category": self.category, "title": self.title,
                "detail": self.detail, "items": items, "mods": self.mods, "fix": self.fix, "alt": self.alt,
                "advice": self.advice, "link": self.link}


# What each one-click solution does, in one sentence, shown next to the Solve button.
EXPLAIN = {
    "enable_switches": "Sets Enabled and EnabledLocal back to true in the game's settings file. A dated copy of the file is kept.",
    "install_path": "Opens the install dialog for it, so it is unpacked into the right place.",
    "add_prefix": "Renames the folder so that its name starts with \"mod\".",
    "sync_item": "Switches every part of the mod on.",
    "enable_item": "Switches the mod it needs on.",
    "fix_order": "Writes priorities into mods.settings so that the mod the others build on loads after them.",
    "pin_first": "Gives it the lowest priority number in mods.settings, so it loads first.",
    "clean_settings": "Removes these entries from mods.settings. A dated copy of the file is kept.",
    "apply_bindings": "Adds the key lines the mod ships to input.settings. Keys you chose yourself stay.",
    "remove_menu": "Moves the file to the manager's trash. It can be put back from Settings.",
    "open_merger": "Opens Script Merger, where the copies are merged into one file. Once the merged folder holds "
                   "these files, this entry clears by itself.",
}


def _fix(action, label, explain, kind="auto", **args):
    return {"action": action, "label": label, "explain": explain, "kind": kind, "args": args}


def _off(folders=None, ids=None, names=None):
    """The fallback that is always safe: switch the mod off. Nothing is deleted."""
    ids = ids if ids is not None else _item_ids(folders)
    names = names or _names(folders)
    return _fix("disable_items", "Switch off " + names,
                "Switches %s off. Nothing is deleted: switch it back on from the Mods page once it is sorted out." % names,
                kind="off", items=ids)


def _ack(explain="Nothing has to change. This hides the note."):
    return _fix("acknowledge", "Got it", explain, kind="ack")


def _add_solutions(findings, scan):
    """Give every finding a solution, and every solution its sentence."""
    for f in findings:
        if f.fix is None:
            if f.severity == INFO or not f.mods:
                f.fix = _ack()
            else:
                names = []
                for ident in f.mods:
                    item = scan.item_by_id(ident)
                    if item is not None and item.kind == "local":
                        names.append(item.folder_name)
                f.fix = _off(ids=[i for i in f.mods if scan.item_by_id(i) is not None and scan.item_by_id(i).kind == "local"],
                             names=", ".join(names)) if names else _ack("Marks this as seen.")
        f.fix.setdefault("kind", "guide" if f.fix["action"] in ("open_merger", "install_path") else "auto")
        f.fix.setdefault("explain", EXPLAIN.get(f.fix["action"], ""))
        f.fix.setdefault("args", {})


def _names(folders):
    return ", ".join(f.name for f in folders)


def _item_ids(folders):
    seen = []
    for f in folders:
        if f.item is not None and f.item.id not in seen:
            seen.append(f.item.id)
    return seen


def _plural(n, word, plural=None):
    return "%d %s" % (n, word if n == 1 else (plural or word + "s"))


def _same(n, word, plural=None):
    """'the same script file' / 'the same 3 script files'"""
    return "the same %s" % word if n == 1 else "the same %d %s" % (n, plural or word + "s")


def analyze(scan, game_index, library, running=False, writable=True, decls=None):
    """Every finding for a scan, worst first. decls: compat.GameDecls of the game's scripts, when they were read."""
    out = []
    game = scan.game
    folders = scan.mod_folders
    active = [f for f in folders if f.enabled]
    scripted = [f for f in active if f.scripts_used]
    have_game = not game_index.empty

    # ------------------------------------------------------------------ the basics
    sw = scan.switches
    if sw.get("enabled") is False or sw.get("local") is False:
        which = []
        if sw.get("enabled") is False:
            which.append("Enabled")
        if sw.get("local") is False:
            which.append("EnabledLocal")
        out.append(Finding(
            "switch_off", ERROR, "Game settings", "Mods are switched off in the game's settings",
            "%s in the [ContentManager/Mods] section of %s is set to false, so the game loads no mods at all. "
            "This switch can flip by itself after a game update or when the launcher's \"Enable Mods\" option is off."
            % (" and ".join(which), os.path.basename(sw.get("path", "dx12user.settings"))),
            fix={"action": "enable_switches", "label": "Turn mods on"},
            advice="Also check the gear icon next to Play in the CD PROJEKT RED launcher: \"Enable Mods\" must be on."))
    if not writable:
        out.append(Finding(
            "not_writable", ERROR, "Game folder", "The game folder cannot be changed",
            "Windows refused a test write to %s. Installing, enabling and removing mods will fail." % game.mods_dir,
            fix=_fix("rescan", "Check again", "Tests again whether the folder can be written to. Do the steps below first.", kind="guide"),
            advice="Close the game and any program using these folders. If the game is under Program Files, "
                   "start the manager with \"Run as administrator\" or move the game to a folder you own."))
    if running:
        out.append(Finding(
            "running", INFO, "Game", "The game is running",
            "Mods load only when the game starts, and the game rewrites its settings files when it closes. "
            "Changes made now take effect after you restart the game."))
    if game.edition not in ("remastered", "unknown"):
        label = {"nextgen": "Next-Gen (4.x)", "classic": "Classic (1.3x)"}.get(game.edition, game.edition)
        out.append(Finding(
            "edition", INFO, "Game", "This looks like the %s edition" % label,
            "The checks here are written for Remastered (5.x). Installing, ordering and switching mods works the same "
            "way; advice about scripts and menus may not fit this edition."))
    if not have_game and any(f.data["scripts"] for f in folders):
        out.append(Finding(
            "no_game_scripts", INFO, "Game", "The game's own scripts were not found",
            "Without content\\content0\\scripts the manager cannot tell which mod scripts replace game files, "
            "so those checks were skipped."))

    # ---------------------------------------------------------------- folder mistakes
    for stray in scan.strays:
        if stray["kind"] == "archive":
            out.append(Finding(
                "stray_archive:" + stray["name"].casefold(), WARNING, "Not installed",
                "%s is still packed" % stray["name"],
                "This download sits in the Mods folder as an archive. The game only loads unpacked mod folders.",
                fix={"action": "install_path", "label": "Install it", "args": {"path": stray["path"], "then_remove": True}}))
        elif stray["kind"] == "wrapper":
            inner = ", ".join(n.rsplit("/", 1)[-1] for n in stray["nested"][:4])
            out.append(Finding(
                "wrapper:" + stray["name"].casefold(), ERROR, "Not installed",
                "%s is nested one folder too deep" % stray["name"],
                "The game looks for Mods\\<mod folder>\\content. Here the real mod folder%s (%s) sit%s inside \"%s\", "
                "so the game does not load %s." % (
                    "s" if len(stray["nested"]) != 1 else "", inner, "" if len(stray["nested"]) != 1 else "s",
                    stray["name"], "them" if len(stray["nested"]) != 1 else "it"),
                items=stray["nested"],
                fix={"action": "install_path", "label": "Install it properly", "args": {"path": stray["path"], "then_remove": True}}))
        elif stray["files"]:
            out.append(Finding(
                "empty:" + stray["name"].casefold(), INFO, "Not installed",
                "%s is not a mod folder" % stray["name"],
                "It has no \"content\" folder, so the game ignores it (%s inside)." % _plural(stray["files"], "file")))

    local = scan.local_folders()
    by_name = {}
    for f in local:
        by_name.setdefault(f.name.casefold(), []).append(f)
        if not f.valid_name:
            out.append(Finding(
                "prefix:" + f.name.casefold(), ERROR, "Not loaded", "%s will not load" % f.name,
                "The game only loads folders in Mods whose name starts with \"mod\". This one has a content folder "
                "but the wrong name, so it is skipped.",
                mods=_item_ids([f]),
                fix={"action": "add_prefix", "label": "Rename to mod%s" % f.name, "args": {"folder": f.disk_name}}))
    for name, group in by_name.items():
        if len(group) > 1:
            spare = next((f for f in group if f.tilde), group[-1])
            out.append(Finding(
                "twin:" + name, WARNING, "Duplicate", "%s is installed twice" % group[0].name,
                "Both an enabled and a disabled copy (%s) are in the Mods folder. Keep one."
                % ", ".join(f.disk_name for f in group), mods=_item_ids(group),
                fix=_fix("trash_folder", "Remove the spare copy",
                         "Moves the copy that is switched off (%s) to the manager's trash and keeps the other. "
                         "It can be put back from Settings." % spare.disk_name, folder=spare.disk_name)))
    modio_names = {f.name.casefold(): f for f in folders if f.modio_id is not None}
    for f in local:
        twin = modio_names.get(f.name.casefold())
        if twin is not None and f.enabled and twin.enabled:
            out.append(Finding(
                "dup_modio:" + f.name.casefold(), WARNING, "Duplicate", "%s is installed twice" % f.name,
                "One copy is in the Mods folder and one came from the in-game Mods menu (mod.io). "
                "The game loads the in-game one first, so the two can clash.",
                mods=_item_ids([twin, f]), fix=_off([f]),
                advice="Keep one of them: remove the copy in Mods, or unsubscribe in the game's Mods menu."))
    for item in scan.items:
        if item.kind != "local":
            continue
        states = [f.enabled for f in item.mods] + [d.enabled for d in item.dlcs]
        partial = any(d.partial for d in item.dlcs)
        if partial or (states and any(states) and not all(states)):
            out.append(Finding(
                "partial:" + item.id, WARNING, "Half enabled", "%s is only partly switched on" % item.folder_name,
                "Some of its parts are enabled and some are disabled, which usually breaks the mod.",
                mods=[item.id], fix={"action": "sync_item", "label": "Enable all parts", "args": {"item": item.id}}))

    # ------------------------------------------------------------------- loose scripts
    by_path = {}
    for f in scripted:
        for rel, meta in f.data["scripts"].items():
            by_path.setdefault(rel, []).append((f, meta[0]))
    clashes = {}
    for rel, owners in by_path.items():
        mods = sorted({f for f, _h in owners}, key=lambda f: f.order or 0)
        if len(mods) < 2 or len({h for _f, h in owners}) == 1:
            continue
        if mods[0].merged:
            continue        # Script Merger's output wins and already holds every copy
        clashes.setdefault(tuple(m.name for m in mods), (mods, []))[1].append(rel)
    for mods, rels in clashes.values():
        in_game = [r for r in rels if r in game_index.files]
        out.append(Finding(
            "script_clash:" + "|".join(m.name.casefold() for m in mods), ERROR, "Script conflict",
            "%s change %s" % (" and ".join(m.name for m in mods), _same(len(rels), "script file")),
            "Each of these mods ships its own copy of the same script%s. The game uses only the copy of the mod "
            "that loads first (%s) and ignores the rest, which usually ends in a script compilation error or a mod "
            "that silently does nothing." % (" of the game" if in_game else "", mods[0].name),
            items=sorted(rels), mods=_item_ids(mods),
            fix={"action": "open_merger", "label": "Open Script Merger", "kind": "guide"}, alt=_off(mods[1:]),
            advice="Merge them with an edition of Script Merger made for Remastered (Script Merger - Remastered, or the Fresh and Automated Edition), "
                   "or keep only one of the mods."))

    outdated = set()
    if have_game and decls is not None and not decls.empty:
        by_folder = {}
        for folder, rel, used, unused in compat.stale_copies(scripted, decls, game.scripts_dir):
            by_folder.setdefault(folder, []).append((rel, used, unused))
        for folder, rows in by_folder.items():
            outdated.add(folder)
            blocking = [(rel, used) for rel, used, _unused in rows if used]
            lines, files = [], []
            for rel, used, unused in rows:
                lacks = [n for n, _w in used] + unused
                lines.append("%s: lacks %s%s" % (rel, ", ".join(lacks[:6]), " and %d more" % (len(lacks) - 6) if len(lacks) > 6 else ""))
                files.append((compat.mod_script_path(folder, rel), "mods/%s/%s" % (folder.name, rel)))
                files.append((util.ci_path(game.scripts_dir, *rel.split("\\")), "game-now/" + rel))
            detail = ("%s of the game's script files %s replaced here by %s made from an older version of the game: "
                      "%s what the game's current %s." % (
                          "One" if len(rows) == 1 else str(len(rows)), "is" if len(rows) == 1 else "are",
                          "a copy" if len(rows) == 1 else "copies", "it lacks" if len(rows) == 1 else "they lack",
                          "file declares" if len(rows) == 1 else "files declare"))
            if blocking:
                name, where = blocking[0][1][0]
                detail += (" Other game scripts use these (%s, for one, is used by %s), so the scripts cannot be built like "
                           "this: since 5.02 the game switches the mod off at startup and warns, before that it stopped "
                           "with a script compilation error." % (name, where))
            else:
                detail += (" Nothing else was found to use the missing parts, so the game may still start, but this mod "
                           "undoes part of the last game update.")
            # What would stop the scripts from building is switched off. What only leaves something out stays on
            # unless the user says otherwise: switching a working mod off is not a repair.
            keep = _fix("acknowledge", "Keep it on", "Leaves the mod on and marks this as handled: nothing else was found "
                        "to depend on the missing parts.", kind="ack")
            out.append(Finding(
                "outdated:" + folder.name.casefold(), ERROR if blocking else WARNING, "Outdated scripts",
                "%s was made for an older version of the game" % folder.name, detail, items=lines,
                mods=_item_ids([folder]), fix=_off([folder]) if blocking else keep,
                alt=None if blocking else _off([folder]), files=files,
                advice=("These are merged files. Merge the mods again in Script Merger once each of them is updated for "
                        "this game version." if folder.merged else
                        "Look for an update of the mod made for this game version.") +
                       " The help package on the Crashes page holds these files next to the game's own, for whoever updates them."))

        for folder, labels in compat.broken_hooks(scripted, decls):
            out.append(Finding(
                "hook_missing:" + folder.name.casefold(), ERROR, "Script error",
                "%s hooks %s the game no longer has" % (folder.name, _plural(len(labels), "function")),
                "Its scripts wrap or replace %s that neither your game's scripts nor any enabled mod declare, so the hook "
                "has nothing to attach to. Since 5.02 the game switches such a mod off at startup and warns; before that "
                "it stopped with a script compilation error." % ("a function" if len(labels) == 1 else "functions"),
                items=labels, mods=_item_ids([folder]), fix=_off([folder]),
                advice="Usually a game update removed or renamed the function. The mod needs an update for this game version."))

    if have_game:
        for f in scripted:
            over = sorted(r for r in f.data["scripts"] if r in game_index.files)
            if not over or f.merged:
                continue
            old = [r for r in over if f.data["scripts"][r][1] < REMASTERED_RELEASE]
            utf16 = [r for r in over if f.data["scripts"][r][2]]
            stale = game.edition == "remastered" and (len(old) == len(over) or len(utf16) == len(over)) and f not in outdated
            detail = ("This mod replaces whole script files of the game instead of using annotations. "
                      "A replaced file has to match your game version exactly, so mods built this way tend to break "
                      "with every game update, and two of them cannot change the same file without a merge.")
            compared = decls is not None and not decls.empty
            if stale:
                reasons = []
                if len(old) == len(over):
                    reasons.append("none of these files has changed since before Remastered came out (29 September 2026)")
                if len(utf16) == len(over):
                    reasons.append("they are saved in the UTF-16 format the game used before Remastered")
                detail += " Here %s, so this copy was most likely made for an older game version." % " and ".join(reasons)
                if compared:
                    # the file dates are a hint; the comparison with the game's own scripts is the evidence
                    detail += (" Compared with your game's scripts, though, it lacks nothing they declare, so it should "
                               "load. What the game changed inside functions since then is not in it.")
            warn = stale and not compared
            out.append(Finding(
                "override:" + f.name.casefold(), WARNING if warn else INFO, "Old-style scripts",
                "%s replaces %s of the game" % (f.name, _plural(len(over), "script file")),
                detail, items=over, mods=_item_ids([f]), fix=_off([f]) if warn else None,
                alt=_fix("acknowledge", "Keep it on", "Leaves the mod on and marks this as handled.", kind="ack") if warn else None,
                advice="Look for a version of the mod marked \"Remastered Compatible\"." if stale else ""))

        # annotations aimed at classes that do not exist
        known_types = set(game_index.types)
        for f in scripted:
            known_types |= set(f.script.types)
        for f in scripted:
            missing = sorted({"@%s %s.%s" % (kind if kind in ("addMethod", "addField") else kind + "Method", target, name)
                              for kind, target, name in f.script.annotations if target and target not in known_types})
            if missing:
                classes = sorted({m.split(" ", 1)[1].split(".", 1)[0] for m in missing})
                out.append(Finding(
                    "ann_missing:" + f.name.casefold(), ERROR, "Script error",
                    "%s changes %s the game does not have" % (f.name, _plural(len(classes), "class", "classes")),
                    "Its scripts hook into %s, which neither your game's scripts nor any enabled mod define. "
                    "The script compiler stops on this at startup." % ", ".join(classes[:6]),
                    items=missing, mods=_item_ids([f]), fix=_off([f]),
                    advice="The mod was probably written for another game version, or needs a mod that is missing or disabled."))

    # annotations two mods cannot both have
    ann = {}
    for f in scripted:
        for kind, target, name in f.script.annotations:
            ann.setdefault(("field" if kind == "addField" else "func", target.casefold(), name.casefold()), []).append((f, kind, target, name))
    pair_adds, pair_replaces = {}, {}
    for (_what, _t, _n), entries in ann.items():
        adders = sorted({f for f, kind, _t2, _n2 in entries if kind in ("addMethod", "addField")}, key=lambda f: f.name)
        replacers = sorted({f for f, kind, _t2, _n2 in entries if kind == "replace"}, key=lambda f: f.name)
        label = "%s.%s" % (entries[0][2], entries[0][3]) if entries[0][2] else entries[0][3]
        if len(adders) > 1:
            pair_adds.setdefault(tuple(a.name for a in adders), (adders, []))[1].append(label)
        if len(replacers) > 1:
            pair_replaces.setdefault(tuple(a.name for a in replacers), (replacers, []))[1].append(label)
    for mods, labels in pair_adds.values():
        out.append(Finding(
            "ann_add:" + "|".join(m.name.casefold() for m in mods), ERROR, "Script conflict",
            "%s add %s to a class" % (" and ".join(m.name for m in mods), _same(len(labels), "member")),
            "Two mods cannot add a field or method with the same name to one class. The script compiler stops on this at startup.",
            items=sorted(labels), mods=_item_ids(mods), fix=_off([max(mods, key=lambda f: f.order or 0)]),
            advice="Only one of these mods can be enabled at a time."))
    for mods, labels in pair_replaces.values():
        out.append(Finding(
            "ann_replace:" + "|".join(m.name.casefold() for m in mods), ERROR, "Script conflict",
            "%s replace %s" % (" and ".join(m.name for m in mods), _same(len(labels), "function")),
            "Only one mod can use @replaceMethod on a function; with two the scripts do not compile.",
            items=sorted(labels), mods=_item_ids(mods), fix=_off([max(mods, key=lambda f: f.order or 0)]),
            advice="Only one of these mods can be enabled at a time."))

    # the same new type in two mods
    if have_game:
        owners = {}
        for f in scripted:
            if f.merged:
                continue
            for type_name in f.script.types:
                if type_name not in game_index.types:
                    owners.setdefault(type_name, []).append(f)
        twice = {}
        for type_name, defs in owners.items():
            if len(defs) > 1:
                twice.setdefault(tuple(sorted(d.name for d in defs)), (defs, []))[1].append(type_name)
        clash_sets = {frozenset(k) for k in clashes}
        for names, (defs, types) in twice.items():
            if frozenset(names) in clash_sets:
                continue        # already reported as the same file in two mods
            out.append(Finding(
                "type_twice:" + "|".join(n.casefold() for n in names), ERROR, "Script conflict",
                "%s define %s" % (" and ".join(names), _same(len(types), "class", "classes")),
                "Both mods bring their own copy of the same script classes, and the game accepts only one definition of each.",
                items=sorted(types), mods=_item_ids(defs), fix=_off([max(defs, key=lambda f: f.order or 0)]),
                advice="Often a shared library packed into both mods. Remove the duplicate, or disable one of the mods."))

        # one mod building on another: the one built on has to load after
        order_pairs = []
        for user in scripted:
            if user.merged:
                continue
            needs = {}
            for word in user.script.type_words:
                if word in owners and word not in user.script.types:
                    for provider in owners[word]:
                        if provider is not user:
                            needs.setdefault(provider, []).append(word)
            for provider, words in needs.items():
                if provider.modio_id is not None:
                    continue
                if (provider.order or 0) < (user.order or 0):
                    order_pairs.append((user, provider, sorted(words)))
        if order_pairs:
            lines = ["%s uses %s from %s" % (u.name, ", ".join(w[:3]) + (" ..." if len(w) > 3 else ""), p.name)
                     for u, p, w in order_pairs]
            involved = []
            for u, p, _w in order_pairs:
                involved += [u, p]
            out.append(Finding(
                "dep_order", ERROR, "Load order",
                "%s load%s before the mods built on %s" % (
                    ", ".join(sorted({p.name for _u, p, _w in order_pairs})),
                    "s" if len({p.name for _u, p, _w in order_pairs}) == 1 else "",
                    "it" if len({p.name for _u, p, _w in order_pairs}) == 1 else "them"),
                "The game compiles scripts starting from the end of the load order, so a mod that others build on "
                "has to load after them. As it stands the game reports errors such as \"Unknown base class\" at startup.",
                items=lines, mods=_item_ids(involved),
                fix={"action": "fix_order", "label": "Fix the load order",
                     "args": {"pairs": [[u.name, p.name] for u, p, _w in order_pairs]}}))

    # dependencies a mod declares, and types it needs from a disabled mod
    all_local_names = {}
    for f in folders:
        info = f.data.get("info") or {}
        for alias in {f.name, util.strip_mod_prefix(f.name), info.get("id") or "", info.get("name") or ""}:
            if alias:
                all_local_names.setdefault(util.norm_key(alias), f)
    for f in active:
        info = f.data.get("info") or {}
        for dep in info.get("dependencies") or []:
            provider = all_local_names.get(util.norm_key(dep)) or all_local_names.get(util.norm_key(util.strip_mod_prefix(dep)))
            if provider is None:
                out.append(Finding(
                    "dep_missing:%s:%s" % (f.name.casefold(), dep.casefold()), ERROR, "Missing requirement",
                    "%s needs %s, which is not installed" % (f.name, dep),
                    "The mod's own description file (info.json) lists \"%s\" as required." % dep, mods=_item_ids([f]),
                    fix=_off([f]), advice="Install \"%s\", or leave this mod off: without it, it cannot work." % dep))
            elif not provider.enabled and provider is not f:
                out.append(Finding(
                    "dep_off:%s:%s" % (f.name.casefold(), provider.name.casefold()), ERROR, "Missing requirement",
                    "%s needs %s, which is disabled" % (f.name, provider.name),
                    "The mod's own description file (info.json) lists it as required.", mods=_item_ids([f, provider]),
                    fix={"action": "enable_item", "label": "Enable " + provider.name,
                         "args": {"item": provider.item.id if provider.item else ""}}))
    if have_game:
        disabled_types = {}
        for f in folders:
            if not f.enabled and f.data["scripts"]:
                for type_name in f.script.types:
                    if type_name not in game_index.types and type_name not in owners:
                        disabled_types.setdefault(type_name, f)
        for user in scripted:
            lost = {}
            for word in user.script.type_words:
                provider = disabled_types.get(word)
                if provider is not None and word not in user.script.types:
                    lost.setdefault(provider, []).append(word)
            for provider, words in lost.items():
                out.append(Finding(
                    "dep_off:%s:%s" % (user.name.casefold(), provider.name.casefold()), ERROR, "Missing requirement",
                    "%s needs %s, which is disabled" % (user.name, provider.name),
                    "Its scripts use %s, which only %s provides." % (", ".join(sorted(words)[:5]), provider.name),
                    mods=_item_ids([user, provider]),
                    fix={"action": "enable_item", "label": "Enable " + provider.name,
                         "args": {"item": provider.item.id if provider.item else ""}}))

    # compiled and loose scripts side by side
    for f in active:
        info = f.data.get("info") or {}
        if f.data["blobs"] and f.data["scripts"] and info.get("loose") is not True:
            out.append(Finding(
                "blob:" + f.name.casefold(), INFO, "Scripts", "%s runs from its compiled scripts" % f.name,
                "The mod ships compiled scripts (a .rsblob file), so the game ignores its %s."
                % _plural(len(f.data["scripts"]), "loose script file"), mods=_item_ids([f])))
        for rel, message in f.data["bundle_errors"]:
            cut = "cut short" in message
            out.append(Finding(
                "bundle_bad:%s:%s" % (f.name.casefold(), rel.casefold()), ERROR if cut else WARNING, "Damaged file",
                "A bundle of %s %s" % (f.name, "is cut short" if cut else "could not be read"),
                "%s: %s.%s" % (rel, message, " Part of this file is missing, as after a download or copy that was "
                                             "interrupted. The game crashes when it reaches the missing part." if cut else ""),
                mods=_item_ids([f]), fix=_off([f]),
                advice="Reinstall the mod from its download."))

    # the index the game reads instead of the bundle's own file list
    for kind, part in [("m", f) for f in active] + [("d", d) for d in scan.dlc_folders if d.enabled]:
        if part.item is None or not (part.data.get("bundles") or part.data.get("bundle_files")):
            continue
        check = store_meta.check_folder(os.path.join(part.path, "content"))
        if check["state"] != "bad":
            continue
        out.append(Finding(
            "store_bad:%s:%s" % (kind, part.name.casefold()), ERROR, "Damaged file",
            "%s: its file index does not match its bundle" % part.name,
            "The game finds the files inside a mod's bundle through metadata.store, the index that lies next to it, "
            "and trusts every position and size written there. Here the two disagree, so the game reads from the "
            "wrong place. That ends in a crash inside the game's own program, often right at startup, that names "
            "no mod.",
            items=check["problems"], mods=_item_ids([part]),
            fix=_off([part]) if part.item.kind == "local" else None,
            files=[(os.path.join(part.path, "content", "metadata.store"), "index/%s/metadata.store" % part.name)],
            advice="Install the mod again from its download. If its bundle was repacked by hand or by a tool, the "
                   "index has to be written again together with it."))

    # ------------------------------------------------------------------------ bundles
    by_file = {}
    for f in active:
        for depot, size, crc in f.data["bundle_files"]:
            by_file.setdefault(depot, []).append((f, size, crc))
    sets = {}
    for depot, owners_ in by_file.items():
        mods = sorted({f for f, _s, _c in owners_}, key=lambda f: f.order or 0)
        if len(mods) < 2 or len({(s, c) for _f, s, c in owners_}) == 1:
            continue
        sets.setdefault(tuple(m.name for m in mods), (mods, []))[1].append(depot)
    for mods, depots in sets.values():
        winner = mods[0]
        if winner.merged:
            continue
        decided = all(m.priority is not None or m.modio_id is not None for m in mods)
        out.append(Finding(
            "bundle:" + "|".join(m.name.casefold() for m in mods), INFO if decided else WARNING, "File conflict",
            "%s change %s" % (" and ".join(m.name for m in mods), _same(len(depots), "game file")),
            "For each of these files the game uses the copy of the mod that loads first: %s wins, the others' "
            "versions are not shown. %s" % (
                winner.name,
                "You have set the priorities yourself, so this is listed for reference."
                if decided else "Right now the order is decided by the alphabet, not by you."),
            items=sorted(depots), mods=_item_ids(mods),
            fix=None if decided else _fix(
                "keep_order", "Keep %s on top" % winner.name,
                "Writes the order the game uses now into mods.settings as priorities, so %s wins on purpose and not "
                "by its name. Nothing changes in the game." % winner.name),
            advice="" if decided else "If the wrong mod wins, drag it higher on the Load Order page instead."))

    # -------------------------------------------------------------------------- menus
    if scan.menu_dir_exists:
        all_menus = scan.menus
        entries = {}        # first segment under Mods -> {'direct': bool, 'menus': [...]}
        group_files = {}
        options = 0
        for menu in all_menus:
            owner = _menu_owner(scan, menu)
            if menu["error"]:
                out.append(Finding(
                    "menu_broken:" + menu["file"].casefold(), ERROR, "Options menu", "%s is not valid XML" % menu["file"],
                    "The game cannot read this options-menu file (%s). A broken menu file can keep the whole "
                    "Options menu from opening." % menu["error"], mods=[owner] if owner else [],
                    fix=None if owner else _fix("remove_menu", "Remove the file", EXPLAIN["remove_menu"], file=menu["disk_name"]),
                    advice="Reinstall the mod this file came from; its download holds a good copy."))
                continue
            if not menu["enabled"]:
                continue
            for group in menu["groups"]:
                group_files.setdefault(group["id"].casefold(), []).append(menu["file"])
                options += len(group["vars"])
                segments = [s for s in group["display"].split(".") if s]
                if len(segments) >= 2 and segments[0].casefold() == "mods":
                    entry = entries.setdefault(segments[1].casefold(), {"direct": False, "menus": set(), "owner": owner})
                    entry["menus"].add(menu["file"])
                    if len(segments) == 2:
                        entry["direct"] = True
        direct = sorted(k for k, v in entries.items() if v["direct"])
        if len(entries) > 10 and direct:
            out.append(Finding(
                "menu_limit", WARNING, "Options menu",
                "%d mods have a page under Options > Mods; only the first 10 can open" % len(entries),
                "A bug in 5.x: in the Mods list only the first ten entries can open a settings page. From the eleventh "
                "on the page stays empty and the menu stops responding. Entries that open a submenu are not affected. "
                "%s here open their page directly and are at risk." % _plural(len(direct), "entry", "entries"),
                items=["%s  (%s)" % (k, ", ".join(sorted(entries[k]["menus"]))) for k in direct],
                mods=[entries[k]["owner"] for k in direct if entries[k]["owner"]],
                fix=_fix("open_url", "Open the fix's page",
                         "Opens the page of the fix on Nexus Mods. Install it like any other mod, then press Hide here.",
                         kind="guide", url="https://www.nexusmods.com/witcher3/mods/13284"),
                advice="Install \"Mod Settings Menu Fix\" or \"(Remastered) Menu Organizer\" from Nexus Mods; both repair the list for every mod."))
        if options > 230:
            out.append(Finding(
                "menu_options", INFO, "Options menu", "Mod menus add %d settings in total" % options,
                "Mod authors report that the game can open about 230 mod settings across all pages together; "
                "pages past that may not open. This has not been confirmed by CD PROJEKT RED."))
        for gid, files in group_files.items():
            if len(set(files)) > 1 and gid not in scan.game_groups:
                twins = [m for m in all_menus if m["file"] in set(files) and m["enabled"]]

                def age(menu):
                    try:
                        return os.path.getmtime(menu["path"])
                    except OSError:
                        return 0

                older = min(twins, key=age) if twins else None
                out.append(Finding(
                    "menu_group:" + gid, WARNING, "Options menu", "Two menu files define the settings group \"%s\"" % gid,
                    "%s both define it, so one mod's settings page hides the other's." % " and ".join(sorted(set(files))),
                    fix=_fix("remove_menu", "Remove the older file",
                             "Moves the older of the two (%s) to the manager's trash. It can be put back from Settings."
                             % older["file"], file=older["disk_name"]) if older else None,
                    advice="Usually two versions of the same mod's menu file. Remove the older one."))
        defined = set(group_files) | scan.game_groups
        disabled_groups = {}
        for menu in all_menus:
            if not menu["enabled"] and not menu["error"]:
                for group in menu["groups"]:
                    disabled_groups[group["id"].casefold()] = menu["file"]
        if scan.game_groups:
            for item in scan.items:
                if item.kind != "local":
                    continue
                reads = set()
                for f in item.mods:
                    if f.enabled and f.scripts_used:
                        reads |= {g for g, _v in f.script.menu_reads}
                missing = sorted(g for g in reads if g.casefold() not in defined)
                if not missing:
                    continue
                off = [g for g in missing if g.casefold() in disabled_groups]
                if len(off) == len(missing):
                    out.append(Finding(
                        "menu_off:" + item.id, WARNING, "Options menu", "%s has its settings page switched off" % item.folder_name,
                        "The mod is enabled but its menu file (%s) is disabled, so it reads every setting as empty."
                        % ", ".join(sorted({disabled_groups[g.casefold()] for g in off})), mods=[item.id],
                        fix={"action": "sync_item", "label": "Enable all parts", "args": {"item": item.id}}))
                else:
                    out.append(Finding(
                        "menu_missing:" + item.id, WARNING, "Options menu", "%s is missing its settings page" % item.folder_name,
                        "Its scripts read settings from the group%s %s, but no file in bin\\config\\r4game\\user_config_matrix\\pc "
                        "defines %s. Without it the mod has no page under Options > Mods and reads every setting as empty, "
                        "so it may do nothing." % ("s" if len(missing) != 1 else "", ", ".join(missing),
                                                   "them" if len(missing) != 1 else "it"),
                        items=missing, mods=[item.id],
                        fix=_fix("open_install", "Install its download",
                                 "Opens Install so you can pick the mod's download again; its bin folder holds the missing menu file.",
                                 kind="guide"),
                        alt=_off(ids=[item.id], names=item.folder_name),
                        advice="The mod's download has a \"bin\" folder next to its mod folder. Install the whole download "
                               "with the Install button, or copy that bin folder into the game folder."))
    for menu in scan.unassigned_menus:
        if menu["error"]:
            continue
        out.append(Finding(
            "menu_orphan:" + menu["file"].casefold(), INFO, "Options menu", "%s belongs to no installed mod" % menu["file"],
            "This options-menu file is in the game's menu folder, but no installed mod reads its settings. "
            "It is probably left over from a mod that was removed by hand.",
            fix={"action": "remove_menu", "label": "Remove the file", "args": {"file": menu["disk_name"]}}))

    # --------------------------------------------------------------------------- keys
    if have_game and scan.input_actions is not None:
        for item in scan.items:
            if item.kind != "local":
                continue
            wanted = set()
            fragment = ""
            for f in item.mods:
                if f.enabled and f.scripts_used:
                    wanted |= {a for a in f.script.listens if a.casefold() not in game_index.names}
                fragment = fragment or f.data.get("bindings") or ""
            if item.package:
                fragment = (library.packages.get(item.package) or {}).get("bindings") or fragment
            unbound = sorted(a for a in wanted if a.casefold() not in scan.input_actions)
            if not unbound:
                continue
            fix = None
            if fragment:
                from . import settings_files
                offered = {action.casefold() for _c, _k, action, _l in settings_files.parse_bindings(fragment)}
                if offered & {a.casefold() for a in unbound}:
                    fix = {"action": "apply_bindings", "label": "Add the mod's keys", "args": {"item": item.id}}
            out.append(Finding(
                "keys:" + item.id, WARNING if fix else INFO, "Key bindings",
                "%s has %s without a key" % (item.folder_name, _plural(len(unbound), "action")),
                "Its scripts listen for %s, but input.settings binds no key to %s, so nothing happens when you expect it to."
                % (", ".join(unbound[:6]) + (" ..." if len(unbound) > 6 else ""), "them" if len(unbound) != 1 else "it"),
                items=unbound, mods=[item.id], fix=fix,
                advice="" if fix else "The mod's page or readme lists the lines to add to Documents\\The Witcher 3\\input.settings. "
                                      "Some mods also let you pick the key under Options > Key Bindings."))

    # ------------------------------------------------------------------ mods.settings
    if scan.settings is not None:
        on_disk = {f.name.casefold() for f in local}
        dlc_names = {d.name.casefold() for d in scan.dlc_folders}
        stale = [n for n in scan.settings.names() if n.casefold() not in on_disk and n.casefold() not in dlc_names]
        if stale:
            out.append(Finding(
                "stale_settings", INFO, "Load order", "mods.settings lists %s that %s not installed" % (_plural(len(stale), "mod"), "is" if len(stale) == 1 else "are"),
                "Priorities of mods you removed. They do no harm, but they make the file harder to read.",
                items=sorted(stale, key=str.casefold),
                fix={"action": "clean_settings", "label": "Remove these entries", "args": {"names": stale}}))
        # switched off with the word the game itself writes
        for f in local:
            raw = (scan.settings.raw_enabled(f.name) or "").strip().casefold()
            if raw in ("false", "no", "off") and not f.tilde and f.valid_name:
                out.append(Finding(
                    "game_off:" + f.name.casefold(), WARNING, "Switched off", "%s is switched off in mods.settings" % f.name,
                    "Its entry in mods.settings says Enabled=%s. That is how the game itself switches a mod off when the "
                    "mod's scripts fail to build after a game update (5.02 and later); the game shows a warning about "
                    "outdated mods when it does. It can also have been written by hand." % raw,
                    mods=_item_ids([f]),
                    fix=_fix("acknowledge", "Keep it off", "Leaves the mod switched off and marks this as handled.", kind="ack"),
                    alt=_fix("enable_item", "Switch it back on",
                             "Switches the mod on again. If its scripts still do not fit the game, the game will switch it off again.",
                             item=f.item.id if f.item else ""),
                    advice="If the game switched it off, the mod needs an update for this game version."))
    for merged in [f for f in local if f.enabled and f.merged]:
        ahead = [f for f in local if f.enabled and not f.merged and (f.order or 0) < (merged.order or 0)]
        if ahead:
            out.append(Finding(
                "merged_order:" + merged.name.casefold(), WARNING, "Load order", "%s does not load first" % merged.name,
                "This folder holds the files Script Merger merged. It only works when it wins over the mods it was merged "
                "from, but %s load%s before it." % (
                    ", ".join(f.name for f in ahead[:4]) + (" and others" if len(ahead) > 4 else ""), "s" if len(ahead) == 1 else ""),
                mods=_item_ids([merged]),
                fix={"action": "pin_first", "label": "Make it load first", "args": {"folder": merged.name}}))

    _add_solutions(out, scan)
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    out.sort(key=lambda fd: (order[fd.severity], fd.category.casefold(), fd.title.casefold()))
    return out


def dependency_pairs(scan, game_index):
    """Mods that have to be tested together because one cannot work without the other: [(item id, item id)].
    Used by the crash finder so that it never switches off half of a pair."""
    pairs = []
    folders = [f for f in scan.local_folders() if f.enabled and f.item is not None]
    scripted = [f for f in folders if f.scripts_used]
    # merged files and every mod that has a copy of a file in the merged folder
    for merged in [f for f in scripted if f.merged]:
        for other in scripted:
            if other is not merged and set(other.data["scripts"]) & set(merged.data["scripts"]):
                pairs.append((merged.item.id, other.item.id))
    # a mod and the mod whose classes it uses
    owners = {}
    for f in scripted:
        for type_name in f.script.types:
            if type_name not in game_index.types:
                owners.setdefault(type_name, []).append(f)
    for user in scripted:
        for word in user.script.type_words:
            for provider in owners.get(word, ()):
                if provider is not user and word not in user.script.types:
                    pairs.append((user.item.id, provider.item.id))
    # a mod and the mod whose global functions it calls (shared libraries are used this way)
    functions = {}
    for f in scripted:
        for name in f.script.globals:
            if name not in game_index.globals:
                functions.setdefault(name, []).append(f)
    for user in scripted:
        for name in user.script.calls:
            for provider in functions.get(name, ()):
                if provider is not user and name not in user.script.globals:
                    pairs.append((user.item.id, provider.item.id))
    # a mod that wraps or replaces a function another mod adds
    added = {}
    for f in scripted:
        for kind, target, name in f.script.annotations:
            if kind == "addMethod" and target:
                added.setdefault((target, name), []).append(f)
    for user in scripted:
        for kind, target, name in user.script.annotations:
            if kind in ("wrap", "replace", "wrapMethod", "replaceMethod"):
                for provider in added.get((target, name), ()):
                    if provider is not user:
                        pairs.append((user.item.id, provider.item.id))
    # what a mod's own description file says it needs
    names = {}
    for f in folders:
        info = f.data.get("info") or {}
        for alias in {f.name, util.strip_mod_prefix(f.name), info.get("id") or "", info.get("name") or ""}:
            if alias:
                names.setdefault(util.norm_key(alias), f)
    for f in folders:
        for dep in (f.data.get("info") or {}).get("dependencies") or []:
            provider = names.get(util.norm_key(dep)) or names.get(util.norm_key(util.strip_mod_prefix(dep)))
            if provider is not None and provider is not f:
                pairs.append((f.item.id, provider.item.id))
    return sorted({tuple(sorted(p)) for p in pairs if p[0] != p[1]})


def _menu_owner(scan, menu):
    for item in scan.items:
        if any(m is menu for m in item.menus):
            return item.id
    return None
